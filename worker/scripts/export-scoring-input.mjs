#!/usr/bin/env node
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import {
  canonicalJson,
  extractEmailLikeStrings,
  isPathInsideRepo,
  nowIsoUtcMillis,
  parseCliArgs,
  querySqlRows,
  resolveTargetConfig,
  sqlLiteral,
  validateScopedId,
} from "./_db-cli.mjs";

const REVEALED_LIFECYCLE_STATES = new Set(["revealed", "settling", "final"]);

function sha256Hex(text) {
  return crypto.createHash("sha256").update(text, "utf8").digest("hex");
}

function answerToGlcorePick(answer) {
  if (answer === null || answer === undefined) {
    return null;
  }
  if (typeof answer !== "object" || Array.isArray(answer)) {
    return answer;
  }
  switch (answer.kind) {
    case "text":
      return answer.value;
    case "number":
      return answer.value;
    case "date":
      return answer.value;
    case "ranking":
      return Array.isArray(answer.order)
        ? answer.order.map((item) => String(item).trim().toUpperCase()).join(",")
        : "";
    default:
      throw new Error(`Unsupported canonical answer kind '${String(answer.kind)}'.`);
  }
}

function mapLifecycleToPublicStatus(lifecycleState, isHistorical) {
  if (isHistorical || lifecycleState === "final") {
    return "final";
  }
  if (lifecycleState === "revealed" || lifecycleState === "settling") {
    return "revealed";
  }
  return lifecycleState;
}

function buildCategoryObject(qRow) {
  const cfg = JSON.parse(qRow.config_json || "{}");
  const cat = {
    id: qRow.question_id,
    name: cfg.name ?? qRow.question_id,
    question: qRow.prompt,
    group: cfg.group ?? "General",
    type: qRow.question_type,
    points: cfg.points ?? (qRow.question_type === "exact" ? 3 : [5, 3, 1]),
  };
  if (qRow.question_type === "winner_runnerup" && !Array.isArray(cfg.points)) {
    cat.points = [5, 3];
  }
  if (cfg.date) cat.date = cfg.date;
  if (cfg.unit) cat.unit = cfg.unit;
  if (Array.isArray(cfg.choices)) cat.choices = cfg.choices;
  if (Array.isArray(cfg.items)) cat.items = cfg.items;
  // Question-scoped aliases change scoring, so the export carries them like any other rule.
  if (cfg.aliases && typeof cfg.aliases === "object" && !Array.isArray(cfg.aliases)) cat.aliases = cfg.aliases;
  if (cfg.live && typeof cfg.live === "object") cat.live = cfg.live;
  if (cfg.reference !== undefined) cat.reference = cfg.reference;
  if (cfg.referenceText) cat.reference_text = cfg.referenceText;
  if (cfg.settles) cat.settles = cfg.settles;
  if (cfg.source) cat.source = cfg.source;
  if (cfg.cancelled === true) cat.cancelled = true;
  if (qRow.question_cutoff_at) cat.question_cutoff_at = qRow.question_cutoff_at;
  return cat;
}

function writeJsonSafe(outPath, payload, isPrivate) {
  const absOut = path.resolve(outPath);
  const serialized = `${JSON.stringify(payload, null, 2)}\n`;
  const emailMatches = extractEmailLikeStrings(serialized);
  if (emailMatches.length > 0) {
    throw new Error(
      "PRIVACY_VIOLATION: refusing to write scoring export because an email-like string was detected.",
    );
  }
  fs.mkdirSync(path.dirname(absOut), { recursive: true });
  const tmpPath = `${absOut}.${process.pid}.tmp`;
  fs.writeFileSync(tmpPath, serialized, {
    encoding: "utf8",
    mode: isPrivate ? 0o600 : 0o644,
  });
  fs.renameSync(tmpPath, absOut);
  return { absOut, bytes: Buffer.byteLength(serialized, "utf8"), sha256: sha256Hex(serialized) };
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const rawCompId = flags.get("competition");
  const rawOut = flags.get("out");
  if (!rawCompId || !rawOut) {
    throw new Error(
      "Usage: export-scoring-input.mjs --competition <ID> --out <path> [--mode public-reveal|private-provisional] [--format scoring-input|phase4-public-export] [--as-of <ISO>] [--sqlite <path> | --target local|staging|production]",
    );
  }

  const competitionId = validateScopedId(rawCompId, "competition");
  const mode = flags.get("mode") ?? "public-reveal";
  if (mode !== "public-reveal" && mode !== "private-provisional") {
    throw new Error(`Unsupported --mode '${mode}'; expected 'public-reveal' or 'private-provisional'.`);
  }
  const format = flags.get("format") ?? "scoring-input";
  if (format !== "scoring-input" && format !== "phase4-public-export") {
    throw new Error(`Unsupported --format '${format}'; expected 'scoring-input' or 'phase4-public-export'.`);
  }
  if (mode === "private-provisional" && format === "phase4-public-export") {
    throw new Error("PRIVACY_VIOLATION: phase4-public-export requires --mode public-reveal.");
  }
  if (mode === "private-provisional" && isPathInsideRepo(rawOut)) {
    throw new Error(
      `PRIVACY_VIOLATION: private-provisional export '${rawOut}' must reside outside the Git repository.`,
    );
  }

  const asOf = flags.get("as-of") ?? nowIsoUtcMillis();
  const targetConfig = resolveTargetConfig(flags);

  const compRows = querySqlRows(
    targetConfig,
    `SELECT id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
            reveals_at, settlement_date, scoring_rules_json, is_historical, updated_at
     FROM competitions
     WHERE id = ${sqlLiteral(competitionId)};`,
  );
  if (compRows.length === 0) {
    throw new Error(`NOT_FOUND: competition '${competitionId}' does not exist in target DB.`);
  }
  const comp = compRows[0];
  const isHistorical = comp.is_historical === 1;
  // Native seasons need the same consistent reveal record as scripts/publication.py:
  // a revealed lifecycle, a non-null reveals_at that has passed, and a past cutoff.
  const isRevealed =
    isHistorical ||
    (REVEALED_LIFECYCLE_STATES.has(comp.lifecycle_state) &&
      comp.reveals_at !== null &&
      comp.reveals_at >= comp.exclusive_cutoff_at &&
      asOf >= comp.reveals_at &&
      asOf >= comp.exclusive_cutoff_at);

  if (mode === "public-reveal" && !isRevealed) {
    throw new Error(
      `PREDICTIONS_HIDDEN: competition '${competitionId}' (lifecycle_state='${comp.lifecycle_state}', reveals_at='${comp.reveals_at}') is not revealed as of '${asOf}'.`,
    );
  }

  // Never query users.email in scoring exports.
  const participantRows = querySqlRows(
    targetConfig,
    `SELECT p.participant_id, p.display_name, p.roster_role, u.is_active
     FROM participants p
     JOIN users u ON u.id = p.user_id
     WHERE p.competition_id = ${sqlLiteral(competitionId)}
     ORDER BY p.rowid ASC;`,
  );
  const questionRows = querySqlRows(
    targetConfig,
    `SELECT question_id, prompt, question_type, config_json, question_cutoff_at, sort_order
     FROM questions
     WHERE competition_id = ${sqlLiteral(competitionId)}
     ORDER BY sort_order ASC, question_id ASC;`,
  );

  const playersList = participantRows.map((p) => p.participant_id);
  const categories = questionRows.map(buildCategoryObject);
  const questionIds = categories.map((c) => c.id);

  const picks = {};
  for (const pid of playersList) {
    picks[pid] = {};
    for (const qid of questionIds) {
      picks[pid][qid] = null;
    }
  }

  const effectiveRevisions = [];
  const withdrawnSlots = [];
  const digestRows = [];
  const resultsOut = {};

  if (isHistorical) {
    const histPredRows = querySqlRows(
      targetConfig,
      `SELECT participant_id, question_id, raw_pick_json, normalized_answer_json, imported_at
       FROM historical_predictions
       WHERE competition_id = ${sqlLiteral(competitionId)}
       ORDER BY participant_id ASC, question_id ASC;`,
    );
    for (const row of histPredRows) {
      if (!Object.prototype.hasOwnProperty.call(picks, row.participant_id)) {
        continue;
      }
      let decoded = null;
      if (row.normalized_answer_json) {
        decoded = answerToGlcorePick(JSON.parse(row.normalized_answer_json));
      } else if (row.raw_pick_json && row.raw_pick_json !== "null") {
        decoded = JSON.parse(row.raw_pick_json);
      }
      picks[row.participant_id][row.question_id] = decoded;
      digestRows.push([
        row.participant_id,
        row.question_id,
        "historical",
        0,
        row.normalized_answer_json ?? row.raw_pick_json,
      ]);
    }

    const histResRows = querySqlRows(
      targetConfig,
      `SELECT question_id, status, result_json
       FROM historical_results
       WHERE competition_id = ${sqlLiteral(competitionId)}
       ORDER BY question_id ASC;`,
    );
    for (const row of histResRows) {
      resultsOut[row.question_id] = JSON.parse(row.result_json);
    }
  } else {
    const effRows = querySqlRows(
      targetConfig,
      `SELECT
         ep.participant_id,
         ep.question_id,
         ep.current_version_number,
         ep.current_version_id,
         ep.original_version_id,
         ep.updated_at,
         pv.action_kind,
         pv.value_json
       FROM effective_predictions ep
       JOIN prediction_versions pv ON pv.id = ep.current_version_id
       WHERE ep.competition_id = ${sqlLiteral(competitionId)}
       ORDER BY ep.participant_id ASC, ep.question_id ASC;`,
    );
    for (const row of effRows) {
      if (!Object.prototype.hasOwnProperty.call(picks, row.participant_id)) {
        continue;
      }
      const isWithdrawn = row.action_kind === "withdraw" || row.value_json === "null";
      effectiveRevisions.push({
        participant_id: row.participant_id,
        question_id: row.question_id,
        version_id: row.current_version_id,
        version_number: row.current_version_number,
        original_version_id: row.original_version_id,
        action_kind: row.action_kind,
        updated_at: row.updated_at,
      });
      digestRows.push([
        row.participant_id,
        row.question_id,
        row.current_version_id,
        row.current_version_number,
        row.value_json,
      ]);

      if (isWithdrawn) {
        picks[row.participant_id][row.question_id] = null;
        withdrawnSlots.push({
          participant_id: row.participant_id,
          question_id: row.question_id,
          version_id: row.current_version_id,
          version_number: row.current_version_number,
          updated_at: row.updated_at,
        });
      } else {
        const parsedAnswer = JSON.parse(row.value_json);
        picks[row.participant_id][row.question_id] = answerToGlcorePick(parsedAnswer);
      }
    }

    const resRows = querySqlRows(
      targetConfig,
      `SELECT question_id, status, result_json
       FROM historical_results
       WHERE competition_id = ${sqlLiteral(competitionId)}
       ORDER BY question_id ASC;`,
    );
    for (const row of resRows) {
      resultsOut[row.question_id] = JSON.parse(row.result_json);
    }
  }

  let activePredictionCount = 0;
  let missingCount = 0;
  const perParticipant = {};
  for (const pid of playersList) {
    let submitted = 0;
    let withdrawn = 0;
    let missing = 0;
    for (const qid of questionIds) {
      const val = picks[pid][qid];
      if (val !== null && val !== undefined && val !== "") {
        submitted += 1;
        activePredictionCount += 1;
      } else if (
        withdrawnSlots.some((w) => w.participant_id === pid && w.question_id === qid)
      ) {
        withdrawn += 1;
      } else {
        missing += 1;
        missingCount += 1;
      }
    }
    perParticipant[pid] = { submitted, withdrawn, missing };
  }

  const perQuestion = {};
  for (const qid of questionIds) {
    let submitted = 0;
    let withdrawn = 0;
    let missing = 0;
    for (const pid of playersList) {
      const val = picks[pid][qid];
      if (val !== null && val !== undefined && val !== "") {
        submitted += 1;
      } else if (
        withdrawnSlots.some((w) => w.participant_id === pid && w.question_id === qid)
      ) {
        withdrawn += 1;
      } else {
        missing += 1;
      }
    }
    perQuestion[qid] = { submitted, withdrawn, missing };
  }

  const rulesMeta = JSON.parse(comp.scoring_rules_json || "{}");
  const publicStatus = mapLifecycleToPublicStatus(comp.lifecycle_state, isHistorical);
  const competitionObj = {
    id: comp.id,
    year: comp.year,
    title: comp.title,
    status: publicStatus,
    lifecycle_state: comp.lifecycle_state,
    picks_open: comp.opens_at,
    picks_close: comp.exclusive_cutoff_at,
    reveals_at: comp.reveals_at,
    settlement_date: comp.settlement_date,
    ...(isHistorical ? { historical: true } : {}),
    players: playersList,
    ...(rulesMeta.tiebreak ? { tiebreak: rulesMeta.tiebreak } : {}),
    ...(rulesMeta.defending_champion ? { defending_champion: rulesMeta.defending_champion } : {}),
    ...(rulesMeta.tiebreak_note ? { tiebreak_note: rulesMeta.tiebreak_note } : {}),
    ...(rulesMeta.settlement_note ? { settlement_note: rulesMeta.settlement_note } : {}),
  };

  const participantsPublic = participantRows.map((p) => ({
    id: p.participant_id,
    display_name: p.display_name,
  }));

  const effectiveSetSha256 = sha256Hex(canonicalJson(digestRows));
  const coverage = {
    participant_count: playersList.length,
    question_count: questionIds.length,
    total_slots: playersList.length * questionIds.length,
    active_prediction_count: activePredictionCount,
    withdrawn_count: withdrawnSlots.length,
    missing_count: missingCount,
    per_participant: perParticipant,
    per_question: perQuestion,
  };

  let payload;
  if (format === "phase4-public-export") {
    payload = {
      schema_version: "1.0.0",
      exported_at: asOf,
      source: "d1_export_scoring_input",
      competitions: [
        {
          ...competitionObj,
          participants: participantsPublic,
          categories,
          revealed_predictions: picks,
          results: resultsOut,
          updated_at: comp.updated_at,
        },
      ],
    };
  } else {
    payload = {
      schema_version: "1.0.0",
      export_type: "d1_scoring_input",
      export_mode: mode,
      public_export_allowed: mode === "public-reveal",
      exported_at: asOf,
      source: {
        target: targetConfig.target,
        competition_id: comp.id,
        is_historical: isHistorical,
        revealed: isRevealed,
      },
      effective_set_sha256: effectiveSetSha256,
      competition: competitionObj,
      participants: participantsPublic,
      questions: categories,
      picks,
      results: resultsOut,
      withdrawn_slots: withdrawnSlots,
      effective_revisions: effectiveRevisions,
      coverage,
    };
  }

  const writeInfo = writeJsonSafe(rawOut, payload, mode === "private-provisional");
  // Never emit prediction values or emails in CLI stdout.
  process.stdout.write(
    `${JSON.stringify(
      {
        ok: true,
        competitionId: comp.id,
        mode,
        format,
        publicExportAllowed: mode === "public-reveal",
        revealed: isRevealed,
        outPath: writeInfo.absOut,
        bytes: writeInfo.bytes,
        fileSha256: writeInfo.sha256,
        effectiveSetSha256,
        coverage: {
          participant_count: coverage.participant_count,
          question_count: coverage.question_count,
          active_prediction_count: coverage.active_prediction_count,
          withdrawn_count: coverage.withdrawn_count,
          missing_count: coverage.missing_count,
        },
      },
      null,
      2,
    )}\n`,
  );
}

try {
  main();
} catch (err) {
  const message = err instanceof Error ? err.message : String(err);
  process.stderr.write(`export-scoring-input error: ${message}\n`);
  process.exit(1);
}
