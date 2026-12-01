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

const HISTORICAL_SEASON_IDS = ["GL23", "GL24", "GL25", "GL26"];

function loadJson(relPath) {
  return JSON.parse(fs.readFileSync(path.join(REPO_ROOT, relPath), "utf8"));
}

function normalizeHistoricalAnswer(cat, rawPick) {
  if (rawPick === null || rawPick === undefined) {
    return null;
  }
  if (cat.type === "winner_runnerup" || cat.type === "exact") {
    return { kind: "text", value: String(rawPick).trim() };
  }
  if (cat.type === "closest") {
    if (cat.unit === "date") {
      return { kind: "date", value: String(rawPick).trim() };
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
    if (id.startsWith("_")) continue;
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

  const seasons = [];
  const unresolvedFindings = [
    {
      scope: "GL17-GL21 (2017-2021)",
      severity: "missing",
      detail:
        "2017-2021 season records are not present in this repository (requires separate maintainer-authorized archive recovery; not fabricated).",
    },
    {
      scope: "GL22 (2022)",
      severity: "partial",
      detail:
        "Champion summary only in history.json (Jack 40 pts; Pablo and Carlos 37 noted); full 8-player standings, categories, picks, and results are unavailable in this repository.",
    },
  ];

  // Add GL22 champion summary competition
  const gl22History = historyBySeason.get("GL22");
  if (!gl22History) {
    throw new Error("Expected GL22 entry in history.json.");
  }

  const gl22ChampionId = gl22History.champions[0];
  seasons.push({
    competitionId: "GL22",
    year: 2022,
    title: "Gentlemen's Lunch 2022",
    provenance: "champion_summary_only",
    opensAt: "2021-11-26T12:00:00.000Z",
    cutoffAt: "2021-12-31T23:59:59.000Z",
    revealsAt: "2022-12-23T23:59:59.000Z",
    settlementDate: "2022-12-23",
    scoringRules: {
      provenance: "champion_summary_only",
      source: "history.json",
      note: gl22History.note ?? null,
    },
    participants: [
      {
        participantId: gl22ChampionId,
        userId: gl22ChampionId,
        displayName: players.get(gl22ChampionId).displayName,
        rosterRole: gl22ChampionId === "robert" || gl22ChampionId === "jack" ? "admin" : "participant",
      },
    ],
    questions: [],
    predictions: [],
    results: [],
    standings: [
      {
        participantId: gl22ChampionId,
        userId: gl22ChampionId,
        displayName: players.get(gl22ChampionId).displayName,
        finalRank: 1,
        totalPoints: gl22History.points,
        isChampion: true,
        tiebreakNote: gl22History.note ?? null,
        provenance: "champion_summary_only",
        sourceRef: "history.json#GL22",
      },
    ],
    champions: [
      {
        participantId: gl22ChampionId,
        userId: gl22ChampionId,
        displayName: players.get(gl22ChampionId).displayName,
        winningPoints: gl22History.points,
        note: gl22History.note ?? null,
        provenance: "champion_summary_only",
        sourceRef: "history.json#GL22",
      },
    ],
  });

  for (const sid of HISTORICAL_SEASON_IDS) {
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

  if (fs.existsSync(path.join(REPO_ROOT, "docs/maintainer-notes.md"))) {
    unresolvedFindings.push({
      scope: "GL26 external cross-project reconciliation",
      severity: "note",
      detail:
        "docs/maintainer-notes.md records that full item-level comparison against external Molina v2 audit records requires an external authorized snapshot (not present in this checkout).",
    });
  }

  return { players, aliases, seasons, unresolvedFindings };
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

  const statements = [];
  const counts = {
    users: 0,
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

  const seasonSummaries = [];
  for (const season of archive.seasons) {
    const dbComp = dbCompMap.get(season.competitionId);
    if (!dbComp || dbComp.year !== season.year || dbComp.lifecycle_state !== "final") {
      errors.push(`Competition '${season.competitionId}' missing or invalid in DB.`);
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
