#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import {
  REPO_ROOT,
  assertProductionWriteAuthorized,
  executeSqlScript,
  nowIsoUtcMillis,
  parseCliArgs,
  querySqlRows,
  resolveTargetConfig,
  sqlLiteral,
  validateScopedId,
} from "./_db-cli.mjs";

const ARCHIVE_INDEX_PATH = "archive/historical-data/index.json";
const GL27_ONLY_USER_IDS = new Set(["mike"]);

function loadJson(relPath) {
  return JSON.parse(fs.readFileSync(path.join(REPO_ROOT, relPath), "utf8"));
}

function normalizeHistoricalAnswer(cat, rawPick) {
  if (rawPick === null || rawPick === undefined) {
    return null;
  }
  if (cat.type === "winner_runnerup" || cat.type === "exact") {
    const trimmed = String(rawPick).trim();
    return trimmed ? { kind: "text", value: trimmed } : null;
  }
  if (cat.type === "closest") {
    if (cat.unit === "date") {
      const trimmed = String(rawPick).trim();
      return trimmed ? { kind: "date", value: trimmed } : null;
    }
    const num = Number(rawPick);
    if (!Number.isFinite(num)) {
      return null;
    }
    return { kind: "number", value: Object.is(num, -0) ? 0 : num };
  }
  if (cat.type === "ranking") {
    const items = Array.isArray(rawPick)
      ? rawPick.map((v) => String(v).trim().toUpperCase()).filter(Boolean)
      : String(rawPick)
          .replace(/;/g, ",")
          .split(",")
          .map((v) => v.trim().toUpperCase())
          .filter(Boolean);
    return { kind: "ranking", order: items };
  }
  throw new Error(`Unsupported historical category type '${cat.type}' on '${cat.id}'.`);
}

function deriveHistoricalWindow(season) {
  const year = Number(season.year);
  let opensAt = `${year - 1}-11-26T12:00:00.000Z`;
  let cutoffAt = `${year - 1}-12-28T05:00:00.000Z`;
  if (typeof season.picks_close === "string" && /^\d{4}-\d{2}-\d{2}$/.test(season.picks_close)) {
    cutoffAt = `${season.picks_close}T23:59:59.000Z`;
  }
  const revealsAt = season.settlement_date
    ? `${season.settlement_date}T23:59:59.000Z`
    : `${year}-12-31T23:59:59.000Z`;
  if (cutoffAt <= opensAt) {
    opensAt = `${year - 1}-11-01T12:00:00.000Z`;
  }
  return { opensAt, cutoffAt, revealsAt };
}

function loadAuthoritativeArchive() {
  const playersRaw = loadJson("players.json");
  const players = new Map();
  for (const [id, info] of Object.entries(playersRaw)) {
    if (id.startsWith("_") || GL27_ONLY_USER_IDS.has(id)) continue;
    validateScopedId(id, "playerId");
    players.set(id, {
      id,
      displayName: info.name,
      roleNote: info.role ?? null,
    });
  }

  const historyList = loadJson("history.json");
  const historyBySeason = new Map();
  for (const entry of historyList) {
    for (const champ of entry.champions ?? []) {
      if (!players.has(champ)) {
        throw new Error(
          `UNRESOLVED_IDENTITY: champion '${champ}' in history.json for '${entry.season}' is not in players.json.`,
        );
      }
    }
    historyBySeason.set(entry.season, entry);
  }

  const aliasesRaw = loadJson("aliases.json");
  const aliases = [];
  const seenAliasKeys = new Set();
  for (const [canonicalValue, variants] of Object.entries(aliasesRaw)) {
    if (canonicalValue.startsWith("_")) continue;
    for (const variant of [canonicalValue, ...(variants ?? [])]) {
      const normalized = String(variant).trim().toLowerCase();
      if (!normalized || seenAliasKeys.has(normalized)) continue;
      seenAliasKeys.add(normalized);
      aliases.push({
        normalizedAlias: normalized,
        canonicalValue,
        aliasValue: String(variant).trim(),
      });
    }
  }

  const archiveIndex = loadJson(ARCHIVE_INDEX_PATH);
  const seasons = [];
  const foundingSeasons = [];
  const unresolvedFindings = [];

  for (const indexEntry of archiveIndex.seasons ?? []) {
    const sid = indexEntry.id;
    validateScopedId(sid, "competitionId");

    if (indexEntry.source_type === "historical_founding_json") {
      const dataRelPath = indexEntry.data_path;
      const arch = loadJson(dataRelPath);
      const seasonPlayers = arch.players ?? [];

      for (const pid of seasonPlayers) {
        if (GL27_ONLY_USER_IDS.has(pid)) {
          throw new Error(`IDENTITY_SCOPE_VIOLATION: '${pid}' must not appear in historical season '${sid}'.`);
        }
        if (!players.has(pid)) {
          throw new Error(
            `UNRESOLVED_IDENTITY: player '${pid}' in ${dataRelPath} is missing from players.json.`,
          );
        }
      }
      const champs = arch.official_champions ?? [];
      if (champs.length !== 1 || !players.has(champs[0])) {
        throw new Error(`UNRESOLVED_IDENTITY: invalid founding champion in ${dataRelPath}.`);
      }
      const histEntry = historyBySeason.get(sid);
      if (histEntry) {
        if (JSON.stringify(champs) !== JSON.stringify(histEntry.champions)) {
          throw new Error(
            `HISTORICAL_MISMATCH: ${sid} archive champions (${JSON.stringify(champs)}) != history.json (${JSON.stringify(histEntry.champions)}).`,
          );
        }
        if ((arch.official_winning_points ?? null) !== (histEntry.points ?? null)) {
          throw new Error(
            `HISTORICAL_MISMATCH: ${sid} archive winning points (${arch.official_winning_points}) != history.json (${histEntry.points}).`,
          );
        }
      }

      unresolvedFindings.push({
        scope: `${sid} (${arch.year}) partial founding archive`,
        severity: "partial",
        detail:
          arch.champion_notes ??
          `${sid} confirmed champion ${champs[0]}; full pick sheets and exact final point total were not recovered.`,
      });

      foundingSeasons.push({
        competitionId: sid,
        year: arch.year,
        edition: arch.edition ?? "1st Annual",
        title: arch.title ?? sid,
        officialChampionUserId: champs[0],
        officialChampionDisplayName: players.get(champs[0]).displayName,
        winningPoints: arch.official_winning_points ?? null,
        participantIds: seasonPlayers,
        intermediateStandings: arch.intermediate_standings_recorded ?? null,
        knownCategories: arch.known_categories_from_emails ?? [],
        metadata: {
          venue: arch.venue ?? null,
          completeness: arch.completeness ?? {},
          source_documents: arch.source_documents ?? [],
          historical_display_names: arch.historical_display_names ?? {},
          champion_confirmation_status: arch.champion_confirmation_status ?? null,
          champion_notes: arch.champion_notes ?? null,
          roster_note: arch.roster_note ?? null,
        },
        provenance: arch.provenance ?? "partial_archive",
        sourceRef: dataRelPath,
      });
      continue;
    }

    if (indexEntry.source_type === "historical_archive_json") {
      const dataRelPath = indexEntry.data_path;
      const arch = loadJson(dataRelPath);
      const seasonPlayers = arch.players ?? [];

      for (const pid of seasonPlayers) {
        if (GL27_ONLY_USER_IDS.has(pid)) {
          throw new Error(`IDENTITY_SCOPE_VIOLATION: '${pid}' must not appear in historical season '${sid}'.`);
        }
        if (!players.has(pid)) {
          throw new Error(
            `UNRESOLVED_IDENTITY: player '${pid}' in ${dataRelPath} is missing from players.json.`,
          );
        }
      }
      for (const champ of arch.official_champions ?? []) {
        if (!players.has(champ)) {
          throw new Error(
            `UNRESOLVED_IDENTITY: champion '${champ}' in ${dataRelPath} is missing from players.json.`,
          );
        }
      }

      // If season also exists in history.json (e.g. GL22), verify official champion agreement without overwriting
      const histEntry = historyBySeason.get(sid);
      if (histEntry) {
        if (JSON.stringify(arch.official_champions) !== JSON.stringify(histEntry.champions)) {
          throw new Error(
            `HISTORICAL_MISMATCH: ${sid} archive champions (${JSON.stringify(arch.official_champions)}) != history.json (${JSON.stringify(histEntry.champions)}).`,
          );
        }
        if (arch.official_winning_points !== histEntry.points) {
          throw new Error(
            `HISTORICAL_MISMATCH: ${sid} archive winning points (${arch.official_winning_points}) != history.json (${histEntry.points}).`,
          );
        }
      }

      if ((arch.official_champions ?? []).length === 0) {
        unresolvedFindings.push({
          scope: `${sid} (${arch.year}) official champion`,
          severity: "unconfirmed",
          detail: arch.champion_notes ?? `${sid} champion requires commissioner confirmation.`,
        });
      }
      const withdrawnPlayers = arch.withdrawn_dnp_players ?? arch.legacy_unscored_players ?? [];
      if (withdrawnPlayers.length > 0) {
        unresolvedFindings.push({
          scope: `${sid} (${arch.year}) withdrawn/DNP player`,
          severity: "note",
          detail:
            arch.withdrawn_dnp_note ??
            `${sid} preserved original picks for ${withdrawnPlayers.join(", ")}; excluded from official standings.`,
        });
      }
      if ((arch.independent_verification?.discrepancies ?? []).length > 0) {
        unresolvedFindings.push({
          scope: `${sid} (${arch.year}) independent verification findings`,
          severity: "discrepancy",
          detail: `${arch.independent_verification.discrepancies.length} documented audit finding(s) recorded separately (official scores and champion preserved).`,
        });
      }
      if (
        arch.completeness?.results === "complete_with_category_15_redacted_for_privacy" ||
        arch.completeness?.results === "complete_with_privacy_redacted_personal_date"
      ) {
        unresolvedFindings.push({
          scope: `${sid} (${arch.year}) privacy-redacted non-contestant category`,
          severity: "note",
          detail:
            "All 24 category scores, 12/23/2021 settlement closes, and 184 non-redacted picks recovered; Category 15 prompt, date, and guesses are redacted from public Git and raw GL21 binaries are withheld offline for non-contestant privacy.",
        });
      }

      const { opensAt, cutoffAt, revealsAt } = deriveHistoricalWindow(arch);
      const participants = seasonPlayers.map((pid) => ({
        participantId: pid,
        userId: pid,
        displayName: players.get(pid).displayName,
        rosterRole: pid === "robert" || pid === "jack" ? "admin" : "participant",
      }));

      const questions = [];
      const predictions = [];
      const resultsList = [];
      const perPlayerOfficialSum = new Map(seasonPlayers.map((p) => [p, 0]));
      const withdrawnPlayersSet = new Set(withdrawnPlayers);

      for (let idx = 0; idx < (arch.categories ?? []).length; idx += 1) {
        const cat = arch.categories[idx];
        const cfg = {};
        if (cat.name) cfg.name = cat.name;
        if (cat.group) cfg.group = cat.group;
        if (cat.unit) cfg.unit = cat.unit;
        if (cat.points !== undefined) cfg.points = cat.points;
        if (cat.date) cfg.date = cat.date;
        if (cat.cancelled) cfg.cancelled = true;
        if (cat.notes) cfg.notes = cat.notes;

        questions.push({
          questionId: cat.id,
          prompt: cat.question ?? cat.name ?? cat.id,
          questionType: cat.type,
          config: cfg,
          sortOrder: cat.sort_order ?? idx + 1,
        });

        const resObj = cat.result ?? { status: "unavailable" };
        const resStatus =
          resObj.status === "final"
            ? "final"
            : resObj.status === "partial"
              ? "partial"
              : "unavailable";
        resultsList.push({
          questionId: cat.id,
          status: resStatus,
          resultObj: resObj,
          sourceRef: `${dataRelPath}#categories.${cat.id}.result`,
        });

        const officialScoreMap = cat.official_recorded_scores ?? cat.legacy_recorded_scores ?? null;

        for (const pid of seasonPlayers) {
          const pickEntry = cat.picks ? (cat.picks[pid] ?? null) : null;
          const rawPick = pickEntry ? (pickEntry.raw ?? null) : null;
          const normalizedVal = pickEntry ? (pickEntry.normalized ?? null) : null;
          const normalizedAnswer = normalizeHistoricalAnswer(cat, normalizedVal);

          const officialPts =
            officialScoreMap && Object.prototype.hasOwnProperty.call(officialScoreMap, pid)
              ? officialScoreMap[pid]
              : null;
          const legacyPts =
            cat.legacy_recorded_scores && Object.prototype.hasOwnProperty.call(cat.legacy_recorded_scores, pid)
              ? cat.legacy_recorded_scores[pid]
              : null;
          const indepPts =
            cat.independent_verified_scores &&
            Object.prototype.hasOwnProperty.call(cat.independent_verified_scores, pid)
              ? cat.independent_verified_scores[pid]
              : null;

          let pointsStatus = "recorded_official";
          if (cat.cancelled) {
            pointsStatus = "cancelled_event";
          } else if (withdrawnPlayersSet.has(pid)) {
            pointsStatus = "withdrawn_dnp";
          } else if (officialPts === null || officialPts === undefined) {
            pointsStatus = "unrecorded";
          } else if (cat.result?.value_redacted_for_privacy && rawPick === null) {
            pointsStatus = "recorded_official_redacted_pick";
          } else if (cat.picks === null) {
            pointsStatus = "recorded_score_only";
          }

          const numericPoints =
            withdrawnPlayersSet.has(pid) || officialPts === null || officialPts === undefined
              ? 0
              : Number(officialPts);
          if (!withdrawnPlayersSet.has(pid)) {
            perPlayerOfficialSum.set(pid, (perPlayerOfficialSum.get(pid) ?? 0) + numericPoints);
          }

          const detailObj = {
            points_status: pointsStatus,
            official_recorded_points: officialPts,
            legacy_family_bets_points: legacyPts,
            independent_verified_points: indepPts,
          };
          if (pickEntry?.page !== undefined) detailObj.source_page = pickEntry.page;
          if (pickEntry?.source_table_row !== undefined) {
            detailObj.source_table_row = pickEntry.source_table_row;
          }
          if (pickEntry?.note) detailObj.note = pickEntry.note;

          const primarySrc = indexEntry.primary_source_path ?? dataRelPath;
          const predSourceRef =
            pickEntry?.page !== undefined
              ? `${primarySrc}#page=${pickEntry.page};${dataRelPath}#categories.${cat.id}.picks.${pid}`
              : pickEntry?.source_table_row !== undefined
                ? `${primarySrc}#row=${pickEntry.source_table_row};${dataRelPath}#categories.${cat.id}.picks.${pid}`
                : `${dataRelPath}#categories.${cat.id}.picks.${pid}`;

          predictions.push({
            participantId: pid,
            userId: pid,
            questionId: cat.id,
            rawPickJson: JSON.stringify(rawPick),
            normalizedAnswerJson: normalizedAnswer ? JSON.stringify(normalizedAnswer) : null,
            pointsAwarded: numericPoints,
            scoringDetailJson: JSON.stringify(detailObj),
            sourceRef: predSourceRef,
          });
        }
      }

      const officialStandingsList = arch.official_recorded_standings ?? arch.legacy_recorded_standings ?? [];
      const standingsSourceField = arch.official_recorded_standings
        ? "official_recorded_standings"
        : "legacy_recorded_standings";

      const standings = [];
      for (const row of officialStandingsList) {
        const pid = row.player;
        if (perPlayerOfficialSum.get(pid) !== row.points) {
          throw new Error(
            `SUM_MISMATCH: ${sid} player '${pid}' sum of official category points (${perPlayerOfficialSum.get(pid)}) != ${standingsSourceField} (${row.points}).`,
          );
        }
        const isChamp = (arch.official_champions ?? []).includes(pid);
        let tiebreakNote = null;
        if (sid === "GL22" && (pid === "jack" || pid === "carlos" || pid === "pablo")) {
          tiebreakNote = arch.champion_notes ?? histEntry?.note ?? null;
        } else if (isChamp && arch.champion_notes) {
          tiebreakNote = arch.champion_notes;
        }
        standings.push({
          participantId: pid,
          userId: pid,
          displayName: players.get(pid).displayName,
          finalRank: row.rank,
          totalPoints: row.points,
          isChampion: isChamp,
          tiebreakNote,
          provenance: "partial_archive",
          sourceRef: `${dataRelPath}#${standingsSourceField}`,
        });
      }

      const champions = (arch.official_champions ?? []).map((pid) => ({
        participantId: pid,
        userId: pid,
        displayName: players.get(pid).displayName,
        winningPoints: arch.official_winning_points,
        note: arch.champion_notes ?? histEntry?.note ?? null,
        provenance: "partial_archive",
        sourceRef: histEntry ? `history.json#${sid}` : `${dataRelPath}#official_champions`,
      }));

      seasons.push({
        competitionId: sid,
        year: arch.year,
        title: arch.title ?? sid,
        provenance: "partial_archive",
        opensAt,
        cutoffAt,
        revealsAt,
        settlementDate: arch.settlement_date ?? null,
        scoringRules: {
          provenance: "partial_archive",
          edition: arch.edition ?? null,
          venue: arch.venue ?? null,
          completeness: arch.completeness ?? {},
          scoring_rules_historical: arch.scoring_rules_historical ?? null,
          source_documents: arch.source_documents ?? [],
          historical_display_names: arch.historical_display_names ?? {},
          champion_confirmation_status: arch.champion_confirmation_status ?? null,
          champion_notes: arch.champion_notes ?? null,
          withdrawn_dnp_players: withdrawnPlayers,
          independent_verification_status: arch.independent_verification?.status ?? null,
          independent_verification_standings: arch.independent_verification?.standings ?? [],
          independent_verification_discrepancy_count:
            (arch.independent_verification?.discrepancies ?? []).length,
        },
        participants,
        questions,
        predictions,
        results: resultsList,
        standings,
        champions,
      });
      continue;
    }

    // Authoritative full-season directory (GL23-GL26)
    const season = loadJson(`seasons/${sid}/season.json`);
    const picks = loadJson(`seasons/${sid}/picks.json`);
    const results = loadJson(`seasons/${sid}/results.json`);
    const siteData = loadJson(`site/data/${sid}.json`);
    const histEntry = historyBySeason.get(sid);

    if (!histEntry) {
      throw new Error(`Missing history.json entry for '${sid}'.`);
    }

    if (!season.picks_open && !season.picks_close) {
      unresolvedFindings.push({
        scope: `${sid} submission window`,
        severity: "ambiguous",
        detail: `${sid} omits exact picks_open and picks_close UTC timestamps in season.json (derived archival window recorded in scoring_rules_json).`,
      });
    } else {
      if (!season.picks_open) {
        unresolvedFindings.push({
          scope: `${sid} opening timestamp`,
          severity: "ambiguous",
          detail: `${sid} omits picks_open in season.json (derived archival opens_at recorded in scoring_rules_json).`,
        });
      }
      if (!season.picks_close) {
        unresolvedFindings.push({
          scope: `${sid} closing timestamp`,
          severity: "ambiguous",
          detail: `${sid} omits picks_close in season.json.`,
        });
      } else if (/^\d{4}-\d{2}-\d{2}$/.test(String(season.picks_close))) {
        unresolvedFindings.push({
          scope: `${sid} close time-of-day`,
          severity: "ambiguous",
          detail: `${sid} stores date-only picks_close (${season.picks_close}) without an exact UTC time-of-day.`,
        });
      }
    }

    const seasonPlayers = season.players ?? [];
    for (const pid of seasonPlayers) {
      if (GL27_ONLY_USER_IDS.has(pid)) {
        throw new Error(`IDENTITY_SCOPE_VIOLATION: '${pid}' must not appear in historical season '${sid}'.`);
      }
      if (!players.has(pid)) {
        throw new Error(
          `UNRESOLVED_IDENTITY: player '${pid}' in seasons/${sid}/season.json is missing from players.json.`,
        );
      }
    }
    for (const pid of Object.keys(picks)) {
      if (!players.has(pid)) {
        throw new Error(
          `UNRESOLVED_IDENTITY: pick key '${pid}' in seasons/${sid}/picks.json is missing from players.json.`,
        );
      }
    }

    // Verify official siteData champions & top points match history.json without recalculation
    if (JSON.stringify(siteData.champions) !== JSON.stringify(histEntry.champions)) {
      throw new Error(
        `HISTORICAL_MISMATCH: ${sid} siteData.champions (${JSON.stringify(siteData.champions)}) != history.json (${JSON.stringify(histEntry.champions)}).`,
      );
    }
    if (siteData.standings_current?.[0]?.points !== histEntry.points) {
      throw new Error(
        `HISTORICAL_MISMATCH: ${sid} top points (${siteData.standings_current?.[0]?.points}) != history.json (${histEntry.points}).`,
      );
    }

    const { opensAt, cutoffAt, revealsAt } = deriveHistoricalWindow(season);
    const participants = seasonPlayers.map((pid) => ({
      participantId: pid,
      userId: pid,
      displayName: players.get(pid).displayName,
      rosterRole: pid === "robert" || pid === "jack" ? "admin" : "participant",
    }));

    const questions = [];
    const predictions = [];
    const resultsList = [];
    const perPlayerSum = new Map(seasonPlayers.map((p) => [p, 0]));

    const siteCategoriesById = new Map(
      (siteData.categories ?? []).map((c) => [c.id, c]),
    );

    for (let idx = 0; idx < (season.categories ?? []).length; idx += 1) {
      const cat = season.categories[idx];
      const siteCat = siteCategoriesById.get(cat.id);
      if (!siteCat) {
        throw new Error(`Missing scored category '${cat.id}' in site/data/${sid}.json.`);
      }
      const cfg = {};
      if (cat.name) cfg.name = cat.name;
      if (cat.group) cfg.group = cat.group;
      if (Array.isArray(cat.choices)) cfg.choices = cat.choices;
      if (cat.unit) cfg.unit = cat.unit;
      if (Array.isArray(cat.items)) cfg.items = cat.items;
      if (cat.points !== undefined) cfg.points = cat.points;
      if (cat.date) cfg.date = cat.date;
      if (cat.source) cfg.source = cat.source;

      questions.push({
        questionId: cat.id,
        prompt: cat.question ?? cat.name ?? cat.id,
        questionType: cat.type,
        config: cfg,
        sortOrder: idx + 1,
      });

      const resObj = results[cat.id];
      if (!resObj) {
        throw new Error(`Missing official result for ${sid}.${cat.id} in results.json.`);
      }
      const resStatus = resObj.status === "final" ? "final" : "partial";
      resultsList.push({
        questionId: cat.id,
        status: resStatus,
        resultObj: resObj,
        sourceRef: `seasons/${sid}/results.json#${cat.id}`,
      });

      for (const pid of seasonPlayers) {
        const rawPick = (picks[pid] ?? {})[cat.id] ?? null;
        const normalizedAnswer = normalizeHistoricalAnswer(cat, rawPick);
        const ptsAwarded = Number((siteCat.points_awarded ?? {})[pid] ?? 0);
        const detail = (siteCat.detail ?? {})[pid] ?? {};
        perPlayerSum.set(pid, (perPlayerSum.get(pid) ?? 0) + ptsAwarded);
        predictions.push({
          participantId: pid,
          userId: pid,
          questionId: cat.id,
          rawPickJson: JSON.stringify(rawPick),
          normalizedAnswerJson: normalizedAnswer ? JSON.stringify(normalizedAnswer) : null,
          pointsAwarded: ptsAwarded,
          scoringDetailJson: JSON.stringify(detail),
          sourceRef: `seasons/${sid}/picks.json#${pid}.${cat.id}`,
        });
      }
    }

    const standings = [];
    for (const row of siteData.standings_current ?? []) {
      const pid = row.player;
      if (perPlayerSum.get(pid) !== row.points) {
        throw new Error(
          `SUM_MISMATCH: ${sid} player '${pid}' sum of category points (${perPlayerSum.get(pid)}) != standings_current (${row.points}).`,
        );
      }
      const isChamp = (histEntry.champions ?? []).includes(pid);
      standings.push({
        participantId: pid,
        userId: pid,
        displayName: players.get(pid).displayName,
        finalRank: row.rank,
        totalPoints: row.points,
        isChampion: isChamp,
        tiebreakNote: isChamp && season.tiebreak_note ? season.tiebreak_note : null,
        provenance: "full_season_record",
        sourceRef: `site/data/${sid}.json#standings_current`,
      });
    }

    const champions = (histEntry.champions ?? []).map((pid) => ({
      participantId: pid,
      userId: pid,
      displayName: players.get(pid).displayName,
      winningPoints: histEntry.points,
      note: histEntry.note ?? null,
      provenance: "full_season_record",
      sourceRef: `history.json#${sid}`,
    }));

    seasons.push({
      competitionId: sid,
      year: season.year,
      title: season.title ?? sid,
      provenance: "full_season_record",
      opensAt,
      cutoffAt,
      revealsAt,
      settlementDate: season.settlement_date ?? null,
      scoringRules: {
        provenance: "full_season_record",
        tiebreak: season.tiebreak ?? "defending_champion",
        defending_champion: season.defending_champion ?? null,
        tiebreak_note: season.tiebreak_note ?? null,
        settlement_note: season.settlement_note ?? null,
        source_files: season.source_files ?? [],
      },
      participants,
      questions,
      predictions,
      results: resultsList,
      standings,
      champions,
    });
  }

  if (archiveIndex.reconciliation_path && fs.existsSync(path.join(REPO_ROOT, archiveIndex.reconciliation_path))) {
    unresolvedFindings.push({
      scope: "GL23-GL26 workbook and cross-project reconciliation",
      severity: "note",
      detail:
        "Reconciled against recovered GL23-GL26 workbooks, dated championship emails, external legacy DB, and Molina-2026-Full-Scoring-Audit.pdf (GL24/GL25/GL26 exact match; GL23 Row 15 Biden Approval difference recorded in archive/historical-data/reconciliation-GL23-GL26.json; official gentlemens-lunch records preserved unchanged).",
    });
  }

  return { players, aliases, seasons, foundingSeasons, unresolvedFindings };
}

function hasFoundingSeasonsTable(targetConfig) {
  const rows = querySqlRows(
    targetConfig,
    `SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'historical_founding_seasons';`,
  );
  return rows.length > 0;
}

function buildMigrationStatements(archive, targetConfig, now) {
  const existingUsers = new Set(
    querySqlRows(targetConfig, `SELECT id FROM users;`).map((r) => r.id),
  );
  const existingComps = new Set(
    querySqlRows(targetConfig, `SELECT id FROM competitions;`).map((r) => r.id),
  );
  const existingParticipants = new Set(
    querySqlRows(targetConfig, `SELECT competition_id, participant_id FROM participants;`).map(
      (r) => `${r.competition_id}::${r.participant_id}`,
    ),
  );
  const existingQuestions = new Set(
    querySqlRows(targetConfig, `SELECT competition_id, question_id FROM questions;`).map(
      (r) => `${r.competition_id}::${r.question_id}`,
    ),
  );
  const existingHistPreds = new Set(
    querySqlRows(
      targetConfig,
      `SELECT competition_id, participant_id, question_id FROM historical_predictions;`,
    ).map((r) => `${r.competition_id}::${r.participant_id}::${r.question_id}`),
  );
  const existingHistResults = new Set(
    querySqlRows(
      targetConfig,
      `SELECT competition_id, question_id FROM historical_results;`,
    ).map((r) => `${r.competition_id}::${r.question_id}`),
  );
  const existingHistStandings = new Set(
    querySqlRows(
      targetConfig,
      `SELECT competition_id, participant_id FROM historical_standings;`,
    ).map((r) => `${r.competition_id}::${r.participant_id}`),
  );
  const existingHistChampions = new Set(
    querySqlRows(
      targetConfig,
      `SELECT competition_id, participant_id FROM historical_champions;`,
    ).map((r) => `${r.competition_id}::${r.participant_id}`),
  );
  const existingAliases = new Set(
    querySqlRows(targetConfig, `SELECT normalized_alias FROM answer_aliases;`).map(
      (r) => r.normalized_alias,
    ),
  );

  const foundingTableExists = hasFoundingSeasonsTable(targetConfig);
  if ((archive.foundingSeasons ?? []).length > 0 && !foundingTableExists) {
    throw new Error(
      "MISSING_MIGRATION_0003: historical_founding_seasons table not found. Apply worker/migrations/0003_historical_founding_seasons.sql first.",
    );
  }
  const existingFounding = foundingTableExists
    ? new Set(
        querySqlRows(targetConfig, `SELECT competition_id FROM historical_founding_seasons;`).map(
          (r) => r.competition_id,
        ),
      )
    : new Set();

  const statements = [];
  const counts = {
    users: 0,
    foundingSeasons: 0,
    competitions: 0,
    participants: 0,
    questions: 0,
    historicalPredictions: 0,
    historicalResults: 0,
    historicalStandings: 0,
    historicalChampions: 0,
    answerAliases: 0,
  };

  for (const user of archive.players.values()) {
    if (!existingUsers.has(user.id)) {
      existingUsers.add(user.id);
      counts.users += 1;
      statements.push(
        `INSERT INTO users (
          id, display_name, full_name, email, email_opt_in, is_active, created_at, updated_at
        ) VALUES (
          ${sqlLiteral(user.id)},
          ${sqlLiteral(user.displayName)},
          NULL,
          NULL,
          1,
          1,
          ${sqlLiteral(now)},
          ${sqlLiteral(now)}
        );`,
      );
    }
  }

  for (const fsSeason of archive.foundingSeasons ?? []) {
    if (!existingFounding.has(fsSeason.competitionId)) {
      existingFounding.add(fsSeason.competitionId);
      counts.foundingSeasons += 1;
      statements.push(
        `INSERT INTO historical_founding_seasons (
          competition_id, year, edition, title,
          official_champion_user_id, official_champion_display_name, winning_points,
          participant_ids_json, intermediate_standings_json, known_categories_json,
          metadata_json, provenance, source_ref, imported_at
        ) VALUES (
          ${sqlLiteral(fsSeason.competitionId)},
          ${sqlLiteral(fsSeason.year)},
          ${sqlLiteral(fsSeason.edition)},
          ${sqlLiteral(fsSeason.title)},
          ${sqlLiteral(fsSeason.officialChampionUserId)},
          ${sqlLiteral(fsSeason.officialChampionDisplayName)},
          ${sqlLiteral(fsSeason.winningPoints)},
          ${sqlLiteral(JSON.stringify(fsSeason.participantIds))},
          ${sqlLiteral(fsSeason.intermediateStandings ? JSON.stringify(fsSeason.intermediateStandings) : null)},
          ${sqlLiteral(JSON.stringify(fsSeason.knownCategories))},
          ${sqlLiteral(JSON.stringify(fsSeason.metadata))},
          ${sqlLiteral(fsSeason.provenance)},
          ${sqlLiteral(fsSeason.sourceRef)},
          ${sqlLiteral(now)}
        );`,
      );
    }
  }

  for (const season of archive.seasons) {
    if (!existingComps.has(season.competitionId)) {
      existingComps.add(season.competitionId);
      counts.competitions += 1;
      statements.push(
        `INSERT INTO competitions (
          id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
          reveals_at, settlement_date, scoring_rules_json, is_historical,
          audit_head_seq, audit_head_event_id, audit_head_hash, created_at, updated_at
        ) VALUES (
          ${sqlLiteral(season.competitionId)},
          ${sqlLiteral(season.year)},
          ${sqlLiteral(season.title)},
          'final',
          ${sqlLiteral(season.opensAt)},
          ${sqlLiteral(season.cutoffAt)},
          ${sqlLiteral(season.revealsAt)},
          ${sqlLiteral(season.settlementDate)},
          ${sqlLiteral(JSON.stringify(season.scoringRules))},
          1,
          0,
          NULL,
          'GENESIS',
          ${sqlLiteral(now)},
          ${sqlLiteral(now)}
        );`,
      );
    }

    for (const p of season.participants) {
      const pk = `${season.competitionId}::${p.participantId}`;
      if (!existingParticipants.has(pk)) {
        existingParticipants.add(pk);
        counts.participants += 1;
        statements.push(
          `INSERT INTO participants (
            competition_id, participant_id, user_id, display_name, roster_role, created_at
          ) VALUES (
            ${sqlLiteral(season.competitionId)},
            ${sqlLiteral(p.participantId)},
            ${sqlLiteral(p.userId)},
            ${sqlLiteral(p.displayName)},
            ${sqlLiteral(p.rosterRole)},
            ${sqlLiteral(now)}
          );`,
        );
      }
    }

    for (const q of season.questions) {
      const qk = `${season.competitionId}::${q.questionId}`;
      if (!existingQuestions.has(qk)) {
        existingQuestions.add(qk);
        counts.questions += 1;
        statements.push(
          `INSERT INTO questions (
            competition_id, question_id, prompt, question_type, config_json,
            question_cutoff_at, sort_order, created_at
          ) VALUES (
            ${sqlLiteral(season.competitionId)},
            ${sqlLiteral(q.questionId)},
            ${sqlLiteral(q.prompt)},
            ${sqlLiteral(q.questionType)},
            ${sqlLiteral(JSON.stringify(q.config))},
            NULL,
            ${sqlLiteral(q.sortOrder)},
            ${sqlLiteral(now)}
          );`,
        );
      }
    }

    for (const res of season.results) {
      const rk = `${season.competitionId}::${res.questionId}`;
      if (!existingHistResults.has(rk)) {
        existingHistResults.add(rk);
        counts.historicalResults += 1;
        statements.push(
          `INSERT INTO historical_results (
            competition_id, question_id, status, result_json, source_ref, imported_at
          ) VALUES (
            ${sqlLiteral(season.competitionId)},
            ${sqlLiteral(res.questionId)},
            ${sqlLiteral(res.status)},
            ${sqlLiteral(JSON.stringify(res.resultObj))},
            ${sqlLiteral(res.sourceRef)},
            ${sqlLiteral(now)}
          );`,
        );
      }
    }

    for (const pred of season.predictions) {
      const hpk = `${season.competitionId}::${pred.participantId}::${pred.questionId}`;
      if (!existingHistPreds.has(hpk)) {
        existingHistPreds.add(hpk);
        counts.historicalPredictions += 1;
        statements.push(
          `INSERT INTO historical_predictions (
            competition_id, participant_id, user_id, question_id,
            raw_pick_json, normalized_answer_json, points_awarded,
            scoring_detail_json, source_ref, imported_at
          ) VALUES (
            ${sqlLiteral(season.competitionId)},
            ${sqlLiteral(pred.participantId)},
            ${sqlLiteral(pred.userId)},
            ${sqlLiteral(pred.questionId)},
            ${sqlLiteral(pred.rawPickJson)},
            ${sqlLiteral(pred.normalizedAnswerJson)},
            ${sqlLiteral(pred.pointsAwarded)},
            ${sqlLiteral(pred.scoringDetailJson)},
            ${sqlLiteral(pred.sourceRef)},
            ${sqlLiteral(now)}
          );`,
        );
      }
    }

    for (const st of season.standings) {
      const sk = `${season.competitionId}::${st.participantId}`;
      if (!existingHistStandings.has(sk)) {
        existingHistStandings.add(sk);
        counts.historicalStandings += 1;
        statements.push(
          `INSERT INTO historical_standings (
            competition_id, participant_id, user_id, display_name,
            final_rank, total_points, is_champion, tiebreak_note,
            provenance, source_ref, imported_at
          ) VALUES (
            ${sqlLiteral(season.competitionId)},
            ${sqlLiteral(st.participantId)},
            ${sqlLiteral(st.userId)},
            ${sqlLiteral(st.displayName)},
            ${sqlLiteral(st.finalRank)},
            ${sqlLiteral(st.totalPoints)},
            ${sqlLiteral(st.isChampion)},
            ${sqlLiteral(st.tiebreakNote)},
            ${sqlLiteral(st.provenance)},
            ${sqlLiteral(st.sourceRef)},
            ${sqlLiteral(now)}
          );`,
        );
      }
    }

    for (const ch of season.champions) {
      const ck = `${season.competitionId}::${ch.participantId}`;
      if (!existingHistChampions.has(ck)) {
        existingHistChampions.add(ck);
        counts.historicalChampions += 1;
        statements.push(
          `INSERT INTO historical_champions (
            competition_id, year, user_id, participant_id, display_name,
            winning_points, note, provenance, source_ref, imported_at
          ) VALUES (
            ${sqlLiteral(season.competitionId)},
            ${sqlLiteral(season.year)},
            ${sqlLiteral(ch.userId)},
            ${sqlLiteral(ch.participantId)},
            ${sqlLiteral(ch.displayName)},
            ${sqlLiteral(ch.winningPoints)},
            ${sqlLiteral(ch.note)},
            ${sqlLiteral(ch.provenance)},
            ${sqlLiteral(ch.sourceRef)},
            ${sqlLiteral(now)}
          );`,
        );
      }
    }
  }

  for (const alias of archive.aliases) {
    if (!existingAliases.has(alias.normalizedAlias)) {
      existingAliases.add(alias.normalizedAlias);
      counts.answerAliases += 1;
      statements.push(
        `INSERT INTO answer_aliases (
          normalized_alias, canonical_value, alias_value, source_ref, imported_at
        ) VALUES (
          ${sqlLiteral(alias.normalizedAlias)},
          ${sqlLiteral(alias.canonicalValue)},
          ${sqlLiteral(alias.aliasValue)},
          'aliases.json',
          ${sqlLiteral(now)}
        );`,
      );
    }
  }

  return { statements, counts };
}

function reconcileDatabase(archive, targetConfig) {
  const errors = [];
  const dbComps = querySqlRows(
    targetConfig,
    `SELECT id, year, lifecycle_state, is_historical FROM competitions WHERE is_historical = 1;`,
  );
  const dbCompMap = new Map(dbComps.map((r) => [r.id, r]));

  const dbStandings = querySqlRows(
    targetConfig,
    `SELECT competition_id, participant_id, user_id, final_rank, total_points, is_champion FROM historical_standings;`,
  );
  const dbStandingsMap = new Map(
    dbStandings.map((r) => [`${r.competition_id}::${r.participant_id}`, r]),
  );

  const dbChampions = querySqlRows(
    targetConfig,
    `SELECT competition_id, participant_id, user_id, winning_points FROM historical_champions;`,
  );
  const dbChampionsMap = new Map(
    dbChampions.map((r) => [`${r.competition_id}::${r.participant_id}`, r]),
  );

  const dbPredSums = querySqlRows(
    targetConfig,
    `SELECT competition_id, participant_id, COUNT(*) AS cnt, SUM(points_awarded) AS pts
     FROM historical_predictions
     GROUP BY competition_id, participant_id;`,
  );
  const dbPredSumMap = new Map(
    dbPredSums.map((r) => [`${r.competition_id}::${r.participant_id}`, r]),
  );

  const dbResultCounts = querySqlRows(
    targetConfig,
    `SELECT competition_id, COUNT(*) AS cnt FROM historical_results GROUP BY competition_id;`,
  );
  const dbResultCountMap = new Map(dbResultCounts.map((r) => [r.competition_id, r.cnt]));

  const dbParticipantCounts = querySqlRows(
    targetConfig,
    `SELECT p.competition_id, COUNT(*) AS cnt
     FROM participants p
     JOIN competitions c ON c.id = p.competition_id
     WHERE c.is_historical = 1
     GROUP BY p.competition_id;`,
  );
  const dbParticipantCountMap = new Map(dbParticipantCounts.map((r) => [r.competition_id, r.cnt]));

  const dbPredCountsByComp = querySqlRows(
    targetConfig,
    `SELECT competition_id, COUNT(*) AS cnt FROM historical_predictions GROUP BY competition_id;`,
  );
  const dbPredCountCompMap = new Map(dbPredCountsByComp.map((r) => [r.competition_id, r.cnt]));

  const dbFounding = hasFoundingSeasonsTable(targetConfig)
    ? querySqlRows(
        targetConfig,
        `SELECT competition_id, year, official_champion_user_id, winning_points, participant_ids_json, provenance
         FROM historical_founding_seasons;`,
      )
    : [];
  const dbFoundingMap = new Map(dbFounding.map((r) => [r.competition_id, r]));

  const foundingSummaries = [];
  for (const fsSeason of archive.foundingSeasons ?? []) {
    const row = dbFoundingMap.get(fsSeason.competitionId);
    if (
      !row ||
      row.year !== fsSeason.year ||
      row.official_champion_user_id !== fsSeason.officialChampionUserId ||
      (row.winning_points ?? null) !== (fsSeason.winningPoints ?? null)
    ) {
      errors.push(`Founding historical season '${fsSeason.competitionId}' missing or mismatched in DB.`);
    } else {
      const parsedPlayers = JSON.parse(row.participant_ids_json);
      if (parsedPlayers.includes("mike")) {
        errors.push(`IDENTITY_SCOPE_VIOLATION: 'mike' found in founding season '${fsSeason.competitionId}'.`);
      }
    }
    foundingSummaries.push({
      competitionId: fsSeason.competitionId,
      year: fsSeason.year,
      provenance: fsSeason.provenance,
      participants: fsSeason.participantIds.length,
      champions: [
        `${fsSeason.officialChampionUserId} (${fsSeason.winningPoints === null ? "unrecovered_final_total" : fsSeason.winningPoints})`,
      ],
    });
  }

  // Verify GL22 recovered original picks are non-null in historical_predictions
  const gl22NullPicks = querySqlRows(
    targetConfig,
    `SELECT COUNT(*) AS cnt FROM historical_predictions WHERE competition_id = 'GL22' AND raw_pick_json = 'null';`,
  )[0]?.cnt ?? 0;
  if (gl22NullPicks > 0) {
    errors.push(`GL22 recovered picks check failed: ${gl22NullPicks} rows still have raw_pick_json = 'null'.`);
  }

  // Verify GL27-only users (e.g. mike) do not appear in any historical competition
  const leakedGl27Only = querySqlRows(
    targetConfig,
    `SELECT p.competition_id, p.participant_id, p.user_id
     FROM participants p
     JOIN competitions c ON c.id = p.competition_id
     WHERE c.is_historical = 1 AND p.user_id = 'mike';`,
  );
  if (leakedGl27Only.length > 0) {
    errors.push(`IDENTITY_SCOPE_VIOLATION: 'mike' found in historical competitions: ${JSON.stringify(leakedGl27Only)}.`);
  }

  const seasonSummaries = [];
  for (const season of archive.seasons) {
    const dbComp = dbCompMap.get(season.competitionId);
    if (!dbComp || dbComp.year !== season.year || dbComp.lifecycle_state !== "final") {
      errors.push(`Competition '${season.competitionId}' missing or invalid in DB.`);
    }

    const participantCount = dbParticipantCountMap.get(season.competitionId) ?? 0;
    if (participantCount !== season.participants.length) {
      errors.push(
        `Historical participant count mismatch for ${season.competitionId}: expected ${season.participants.length}, got ${participantCount}.`,
      );
    }

    const predCountComp = dbPredCountCompMap.get(season.competitionId) ?? 0;
    if (predCountComp !== season.predictions.length) {
      errors.push(
        `Historical prediction count mismatch for ${season.competitionId}: expected ${season.predictions.length}, got ${predCountComp}.`,
      );
    }

    const resultCount = dbResultCountMap.get(season.competitionId) ?? 0;
    if (resultCount !== season.results.length) {
      errors.push(
        `Historical result count mismatch for ${season.competitionId}: expected ${season.results.length}, got ${resultCount}.`,
      );
    }

    for (const ch of season.champions) {
      const dbCh = dbChampionsMap.get(`${season.competitionId}::${ch.participantId}`);
      if (!dbCh || dbCh.winning_points !== ch.winningPoints || dbCh.user_id !== ch.userId) {
        errors.push(
          `Champion mismatch for ${season.competitionId}/${ch.participantId}.`,
        );
      }
    }

    for (const st of season.standings) {
      const key = `${season.competitionId}::${st.participantId}`;
      const dbSt = dbStandingsMap.get(key);
      if (
        !dbSt ||
        dbSt.final_rank !== st.finalRank ||
        dbSt.total_points !== st.totalPoints ||
        Boolean(dbSt.is_champion) !== st.isChampion ||
        dbSt.user_id !== st.userId
      ) {
        errors.push(`Standing mismatch for ${key}.`);
      }

      if (season.questions.length > 0) {
        const predAgg = dbPredSumMap.get(key);
        if (!predAgg || predAgg.cnt !== season.questions.length || predAgg.pts !== st.totalPoints) {
          errors.push(
            `Prediction sum mismatch for ${key}: expected ${season.questions.length} picks / ${st.totalPoints} pts.`,
          );
        }
      }
    }

    seasonSummaries.push({
      competitionId: season.competitionId,
      year: season.year,
      provenance: season.provenance,
      questions: season.questions.length,
      predictions: season.predictions.length,
      results: season.results.length,
      standings: season.standings.length,
      champions: season.champions.map((c) => `${c.participantId} (${c.winningPoints})`),
    });
  }

  return {
    reconciled: errors.length === 0,
    errors,
    foundingSeasons: foundingSummaries,
    seasons: seasonSummaries,
    unresolvedFindings: archive.unresolvedFindings,
  };
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const apply = flags.get("apply") === "true";
  const reconcile = flags.get("reconcile") === "true";
  const preview = flags.get("preview") === "true" || (!apply && !reconcile);
  const hasTarget = flags.has("sqlite") || flags.has("target");
  const targetConfig = hasTarget ? resolveTargetConfig(flags) : null;

  const archive = loadAuthoritativeArchive();

  if (apply) {
    if (!targetConfig) {
      throw new Error("--apply requires --sqlite <path> or --target <local|staging|production>.");
    }
    assertProductionWriteAuthorized(flags, targetConfig);
    const now = nowIsoUtcMillis();
    const { statements, counts } = buildMigrationStatements(archive, targetConfig, now);
    executeSqlScript(targetConfig, statements);
    const reconciliation = reconcileDatabase(archive, targetConfig);
    if (!reconciliation.reconciled) {
      throw new Error(`Post-apply reconciliation failed: ${reconciliation.errors.join("; ")}`);
    }
    process.stdout.write(
      `${JSON.stringify(
        {
          mode: "applied",
          target: targetConfig.target,
          statementsExecuted: statements.length,
          insertedCounts: counts,
          reconciliation,
        },
        null,
        2,
      )}\n`,
    );
    return;
  }

  if (reconcile) {
    if (!targetConfig) {
      throw new Error("--reconcile requires --sqlite <path> or --target <local|staging|production>.");
    }
    const reconciliation = reconcileDatabase(archive, targetConfig);
    process.stdout.write(`${JSON.stringify({ mode: "reconcile", ...reconciliation }, null, 2)}\n`);
    if (!reconciliation.reconciled) {
      process.exit(1);
    }
    return;
  }

  if (preview) {
    const dbPlanned = targetConfig
      ? buildMigrationStatements(archive, targetConfig, nowIsoUtcMillis())
      : null;
    process.stdout.write(
      `${JSON.stringify(
        {
          mode: "preview",
          target: targetConfig ? targetConfig.target : "offline-archive-only",
          permanentUsersCount: archive.players.size,
          aliasesCount: archive.aliases.length,
          foundingSeasons: (archive.foundingSeasons ?? []).map((fsSeason) => ({
            competitionId: fsSeason.competitionId,
            year: fsSeason.year,
            provenance: fsSeason.provenance,
            participants: fsSeason.participantIds.length,
            champions: [
              {
                participantId: fsSeason.officialChampionUserId,
                winningPoints: fsSeason.winningPoints,
              },
            ],
          })),
          seasons: archive.seasons.map((s) => ({
            competitionId: s.competitionId,
            year: s.year,
            provenance: s.provenance,
            participants: s.participants.length,
            questions: s.questions.length,
            predictions: s.predictions.length,
            results: s.results.length,
            standings: s.standings.length,
            champions: s.champions.map((c) => ({
              participantId: c.participantId,
              winningPoints: c.winningPoints,
            })),
          })),
          plannedStatements: dbPlanned ? dbPlanned.statements.length : undefined,
          plannedInserts: dbPlanned ? dbPlanned.counts : undefined,
          unresolvedFindings: archive.unresolvedFindings,
        },
        null,
        2,
      )}\n`,
    );
  }
}

try {
  main();
} catch (err) {
  const message = err instanceof Error ? err.message : String(err);
  process.stderr.write(`migrate-history error: ${message}\n`);
  process.exit(1);
}
