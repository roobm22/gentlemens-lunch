#!/usr/bin/env node
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import {
  REPO_ROOT,
  assertProductionWriteAuthorized,
  canonicalJson,
  executeSqlScript,
  extractEmailLikeStrings,
  isPathInsideRepo,
  nowIsoUtcMillis,
  parseCliArgs,
  querySqlRows,
  resolveTargetConfig,
  sqlLiteral,
  validateScopedId,
} from "./_db-cli.mjs";

const MAX_NUMERIC_ABS = 1e12;
const MONTH_NAMES = {
  january: 1, jan: 1,
  february: 2, feb: 2,
  march: 3, mar: 3,
  april: 4, apr: 4,
  may: 5,
  june: 6, jun: 6,
  july: 7, jul: 7,
  august: 8, aug: 8,
  september: 9, sep: 9, sept: 9,
  october: 10, oct: 10,
  november: 11, nov: 11,
  december: 12, dec: 12,
};

function parseCsv(text) {
  const clean = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
  const rows = [];
  let row = [];
  let field = "";
  let inQuotes = false;

  for (let i = 0; i < clean.length; i += 1) {
    const ch = clean[i];
    if (inQuotes) {
      if (ch === '"') {
        if (clean[i + 1] === '"') {
          field += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
      continue;
    }

    if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\r") {
      if (clean[i + 1] === "\n") i += 1;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else if (ch === "\n") {
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += ch;
    }
  }

  if (inQuotes) {
    throw new Error("Malformed CSV: unterminated quoted field.");
  }
  if (field.length > 0 || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows.filter((r) => !(r.length === 1 && r[0].trim() === ""));
}

function getTzParts(epochMs, timeZone) {
  const fmt = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  const parts = {};
  for (const p of fmt.formatToParts(new Date(epochMs))) {
    if (p.type !== "literal") parts[p.type] = Number(p.value);
  }
  if (parts.hour === 24) parts.hour = 0;
  return parts;
}

function zonedWallTimeToIsoUtc(year, month, day, hour, minute, second, timeZone) {
  let guess = Date.UTC(year, month - 1, day, hour, minute, second);
  for (let i = 0; i < 3; i += 1) {
    const actual = getTzParts(guess, timeZone);
    const actualAsUtc = Date.UTC(
      actual.year,
      actual.month - 1,
      actual.day,
      actual.hour,
      actual.minute,
      actual.second,
    );
    const desiredAsUtc = Date.UTC(year, month - 1, day, hour, minute, second);
    const diff = desiredAsUtc - actualAsUtc;
    if (diff === 0) break;
    guess += diff;
  }
  return new Date(guess).toISOString();
}

function parseFormsTimestamp(raw, defaultTz) {
  const text = String(raw ?? "").trim();
  if (!text) {
    throw new Error("Encountered CSV row with empty Timestamp.");
  }
  if (/^\d{4}-\d{2}-\d{2}T/.test(text)) {
    const ms = Date.parse(text);
    if (Number.isNaN(ms)) throw new Error(`Invalid ISO timestamp '${text}'.`);
    return new Date(ms).toISOString();
  }
  const directExport = /^(\d{4})\/(\d{1,2})\/(\d{1,2})\s+(0?[1-9]|1[0-2]):([0-5]\d):([0-5]\d)\s+(am|pm)\s+GMT(?:([+-])(\d{1,2})(?::([0-5]\d))?)?$/i.exec(text);
  if (directExport) {
    const [, year, month, day, hour, minute, second, period,
      sign, offsetHour = "0", offsetMinute = "0"] = directExport;
    const hour24 = Number(hour) % 12 + (period.toLowerCase() === "pm" ? 12 : 0);
    const wallClock = new Date(Date.UTC(
      Number(year), Number(month) - 1, Number(day), hour24, Number(minute), Number(second),
    ));
    if (wallClock.getUTCFullYear() !== Number(year) || wallClock.getUTCMonth() + 1 !== Number(month)
        || wallClock.getUTCDate() !== Number(day) || Number(offsetHour) > 23) {
      throw new Error(`Invalid Google Forms timestamp '${text}'.`);
    }
    const offsetMinutes = (sign === "-" ? -1 : 1) * (Number(offsetHour) * 60 + Number(offsetMinute));
    return new Date(wallClock.getTime() - offsetMinutes * 60_000).toISOString();
  }
  const m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(text);
  if (!m) {
    throw new Error(`Unsupported Google Forms timestamp format: '${text}'.`);
  }
  const month = Number(m[1]);
  const day = Number(m[2]);
  const year = Number(m[3]);
  const hour = Number(m[4]);
  const minute = Number(m[5]);
  const second = Number(m[6] ?? "0");
  return zonedWallTimeToIsoUtc(year, month, day, hour, minute, second, defaultTz);
}

function parseCalendarDate(raw) {
  const text = String(raw ?? "").trim();
  let y, m, d;
  let match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (match) {
    y = Number(match[1]); m = Number(match[2]); d = Number(match[3]);
  } else if ((match = /^(\d{1,2})\/(\d{1,2})\/(\d{2,4})$/.exec(text))) {
    m = Number(match[1]); d = Number(match[2]);
    y = match[3].length === 2 ? 2000 + Number(match[3]) : Number(match[3]);
  } else if ((match = /^([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})$/.exec(text))) {
    m = MONTH_NAMES[match[1].toLowerCase()];
    d = Number(match[2]); y = Number(match[3]);
  }
  if (!y || !m || !d || m < 1 || m > 12 || d < 1 || d > 31) {
    throw new Error(`Invalid date value '${text}'.`);
  }
  const utc = new Date(Date.UTC(y, m - 1, d));
  if (utc.getUTCFullYear() !== y || utc.getUTCMonth() !== m - 1 || utc.getUTCDate() !== d) {
    throw new Error(`Invalid calendar date '${text}'.`);
  }
  return `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function parseAnswerForQuestion(question, rawValue) {
  const qType = question.question_type;
  const cfg = JSON.parse(question.config_json || "{}");
  const emailCheck = extractEmailLikeStrings(String(rawValue ?? ""));
  if (emailCheck.length > 0) {
    throw new Error(`PRIVACY_VIOLATION: embedded email detected in answer for '${question.question_id}'.`);
  }

  if (qType === "winner_runnerup" || qType === "exact") {
    const trimmed = String(rawValue ?? "").trim();
    if (!trimmed) throw new Error(`Missing answer for '${question.question_id}'.`);
    let normalized = trimmed;
    if (Array.isArray(cfg.choices) && cfg.choices.length > 0) {
      const matched = cfg.choices.find((c) => c.toLowerCase() === trimmed.toLowerCase());
      if (!matched) {
        throw new Error(`Choice '${trimmed}' is not allowed for '${question.question_id}'.`);
      }
      normalized = matched;
    }
    return { kind: "text", value: normalized };
  }

  if (qType === "closest") {
    if (cfg.unit === "date") {
      return { kind: "date", value: parseCalendarDate(rawValue) };
    }
    const rawStr = String(rawValue ?? "").replace(/[$,]/g, "").trim();
    const hasPct = rawStr.endsWith("%");
    const numStr = rawStr.replace(/%$/, "").trim();
    if (!numStr) throw new Error(`Missing numeric answer for '${question.question_id}'.`);
    let num = Number(numStr);
    if (!Number.isFinite(num)) {
      throw new Error(`Invalid numeric answer for '${question.question_id}'.`);
    }
    if (hasPct && cfg.unit === "pct") {
      num /= 100;
    }
    if (Math.abs(num) > MAX_NUMERIC_ABS) {
      throw new Error(`Out-of-bounds numeric answer for '${question.question_id}'.`);
    }
    return { kind: "number", value: Object.is(num, -0) ? 0 : num };
  }

  if (qType === "ranking") {
    const items = cfg.items ?? [];
    if (!Array.isArray(rawValue) || rawValue.length !== items.length) {
      throw new Error(`Incomplete ranking answer for '${question.question_id}'.`);
    }
    const byLower = new Map(items.map((t) => [t.toLowerCase(), t]));
    const seen = new Set();
    const order = [];
    for (const v of rawValue) {
      const canon = byLower.get(String(v ?? "").trim().toLowerCase());
      if (!canon || seen.has(canon)) {
        throw new Error(`Invalid ranking permutation for '${question.question_id}'.`);
      }
      seen.add(canon);
      order.push(canon);
    }
    return { kind: "ranking", order };
  }

  throw new Error(`Unsupported question type '${qType}'.`);
}

function sha256Hex(str) {
  return crypto.createHash("sha256").update(str, "utf8").digest("hex");
}

function computeAuditHash(event) {
  return sha256Hex(
    canonicalJson({
      domain: "gentlemens-lunch.audit-event.v1",
      schemaVersion: 1,
      id: event.id,
      competitionId: event.competitionId,
      sequenceNumber: event.sequenceNumber,
      actionType: event.actionType,
      actorId: event.actorId,
      actorRole: event.actorRole,
      identityAssurance: event.identityAssurance,
      participantId: event.participantId,
      questionId: event.questionId,
      serverTimestamp: event.serverTimestamp,
      previousVersionId: event.previousVersionId,
      newVersionId: event.newVersionId,
      previousVersionNumber: event.previousVersionNumber,
      newVersionNumber: event.newVersionNumber,
      beforeValueJson: event.beforeValueJson,
      afterValueJson: event.afterValueJson,
      reason: event.reason,
      evidenceRef: event.evidenceRef,
      requestId: event.requestId,
      idempotencyKey: event.idempotencyKey,
      previousEventId: event.previousEventId,
      previousEventHash: event.previousEventHash,
    }),
  );
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const rawCsvPath = flags.get("csv");
  if (!rawCsvPath) {
    throw new Error(
      "Usage: import-google-forms-csv.mjs --csv <outside-repo-csv> [--competition GL27] [--form-map forms/GL27/form_map.json] [--tz America/New_York] [--apply] [--sqlite <path> | --target local|staging|production]",
    );
  }
  const absCsvPath = path.resolve(rawCsvPath);
  if (isPathInsideRepo(absCsvPath)) {
    throw new Error(
      `PRIVACY_VIOLATION: Google Forms CSV '${rawCsvPath}' must reside outside the Git repository.`,
    );
  }
  if (!fs.existsSync(absCsvPath)) {
    throw new Error(`CSV file not found: '${absCsvPath}'.`);
  }

  const competitionId = validateScopedId(flags.get("competition") ?? "GL27", "competition");
  const formMapPath = path.resolve(
    flags.get("form-map") ?? path.join(REPO_ROOT, "forms", competitionId, "form_map.json"),
  );
  if (!fs.existsSync(formMapPath)) {
    throw new Error(`Form map not found: '${formMapPath}'.`);
  }
  const timeZone = flags.get("tz") ?? "America/New_York";
  const apply = flags.get("apply") === "true";
  const dryRun = flags.get("dry-run") === "true" || !apply;
  const targetConfig = resolveTargetConfig(flags);

  if (apply) {
    assertProductionWriteAuthorized(flags, targetConfig);
  }

  const formMap = JSON.parse(fs.readFileSync(formMapPath, "utf8"));
  const csvRows = parseCsv(fs.readFileSync(absCsvPath, "utf8"));
  if (csvRows.length < 2) {
    throw new Error("CSV contains no response rows.");
  }

  const headers = csvRows[0].map((h) => h.trim());
  const timestampIdx = headers.findIndex((h) => h.toLowerCase() === "timestamp");
  if (timestampIdx === -1) {
    throw new Error("CSV missing 'Timestamp' header column.");
  }

  let playerIdx = -1;
  const questionColMap = new Map(); // qid -> { kind: 'scalar', idx } | { kind: 'grid', indices: [] }

  for (const [title, mapping] of Object.entries(formMap)) {
    if (mapping === "_player") {
      playerIdx = headers.indexOf(title);
      if (playerIdx === -1) {
        throw new Error(`CSV missing player selector column '${title}'.`);
      }
      continue;
    }
    if (typeof mapping === "string") {
      const idx = headers.indexOf(title);
      if (idx === -1) {
        throw new Error(`CSV missing question column '${title}' (questionId='${mapping}').`);
      }
      questionColMap.set(mapping, { kind: "scalar", idx });
      continue;
    }
    if (mapping && typeof mapping === "object" && Array.isArray(mapping.grid_rows)) {
      const indices = mapping.grid_rows.map((rowLabel) => {
        const colHeader = `${title} [${rowLabel}]`;
        const idx = headers.indexOf(colHeader);
        if (idx === -1) {
          throw new Error(`CSV missing grid column '${colHeader}' (questionId='${mapping.id}').`);
        }
        return idx;
      });
      questionColMap.set(mapping.id, { kind: "grid", indices });
    }
  }

  const compRows = querySqlRows(
    targetConfig,
    `SELECT id, lifecycle_state, opens_at, exclusive_cutoff_at, is_historical,
            audit_head_seq, audit_head_event_id, audit_head_hash
     FROM competitions
     WHERE id = ${sqlLiteral(competitionId)};`,
  );
  if (compRows.length === 0) {
    throw new Error(`Competition '${competitionId}' does not exist in target DB.`);
  }
  const comp = compRows[0];
  if (comp.is_historical === 1) {
    throw new Error(`HISTORICAL_COMPETITION_READ_ONLY: cannot import into '${competitionId}'.`);
  }

  const participantRows = querySqlRows(
    targetConfig,
    `SELECT p.participant_id, p.display_name, u.is_active
     FROM participants p
     JOIN users u ON u.id = p.user_id
     WHERE p.competition_id = ${sqlLiteral(competitionId)};`,
  );
  const byNameOrId = new Map();
  for (const p of participantRows) {
    byNameOrId.set(p.participant_id.toLowerCase(), p);
    byNameOrId.set(p.display_name.trim().toLowerCase(), p);
  }

  const questionRows = querySqlRows(
    targetConfig,
    `SELECT question_id, question_type, config_json, question_cutoff_at
     FROM questions
     WHERE competition_id = ${sqlLiteral(competitionId)}
     ORDER BY sort_order ASC, question_id ASC;`,
  );
  const questionById = new Map(questionRows.map((q) => [q.question_id, q]));

  for (const qid of questionColMap.keys()) {
    if (!questionById.has(qid)) {
      throw new Error(`form_map references unknown D1 question '${qid}'.`);
    }
  }

  const latestRowByParticipant = new Map();
  let skippedPostCutoffCount = 0;
  let duplicateRowsCollapsed = 0;

  for (let r = 1; r < csvRows.length; r += 1) {
    const cells = csvRows[r];
    const submittedAtIso = parseFormsTimestamp(cells[timestampIdx], timeZone);
    const rawPlayer = String(cells[playerIdx] ?? "").trim();
    const participant = byNameOrId.get(rawPlayer.toLowerCase());
    if (!participant) {
      throw new Error(`CSV row ${r + 1}: unknown contestant '${rawPlayer}'.`);
    }
    if (participant.is_active !== 1) {
      throw new Error(`CSV row ${r + 1}: participant '${participant.participant_id}' is inactive.`);
    }

    if (submittedAtIso < comp.opens_at) {
      throw new Error(
        `CSV row ${r + 1}: submission timestamp '${submittedAtIso}' precedes competition opens_at '${comp.opens_at}'.`,
      );
    }
    if (submittedAtIso >= comp.exclusive_cutoff_at) {
      skippedPostCutoffCount += 1;
      continue;
    }

    const existing = latestRowByParticipant.get(participant.participant_id);
    if (existing) {
      duplicateRowsCollapsed += 1;
      if (submittedAtIso >= existing.submittedAtIso) {
        latestRowByParticipant.set(participant.participant_id, {
          rowNumber: r + 1,
          submittedAtIso,
          cells,
        });
      }
    } else {
      latestRowByParticipant.set(participant.participant_id, {
        rowNumber: r + 1,
        submittedAtIso,
        cells,
      });
    }
  }

  const effectiveRows = querySqlRows(
    targetConfig,
    `SELECT ep.participant_id, ep.question_id, ep.current_version_number,
            ep.current_version_id, ep.original_version_id, pv.value_json
     FROM effective_predictions ep
     JOIN prediction_versions pv ON pv.id = ep.current_version_id
     WHERE ep.competition_id = ${sqlLiteral(competitionId)};`,
  );
  const effectiveMap = new Map(
    effectiveRows.map((e) => [`${e.participant_id}::${e.question_id}`, e]),
  );

  let headSeq = comp.audit_head_seq;
  let headEventId = comp.audit_head_event_id;
  let headHash = comp.audit_head_hash;
  const statements = [];
  const participantSummaries = [];
  let unchangedSkipped = 0;
  let mutationsPlanned = 0;

  for (const [pid, entry] of [...latestRowByParticipant.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    let submittedCount = 0;
    let revisedCount = 0;
    let unchangedCount = 0;

    for (const [qid, colSpec] of questionColMap.entries()) {
      const q = questionById.get(qid);
      const qCutoff =
        q.question_cutoff_at && q.question_cutoff_at < comp.exclusive_cutoff_at
          ? q.question_cutoff_at
          : comp.exclusive_cutoff_at;
      if (entry.submittedAtIso >= qCutoff) {
        skippedPostCutoffCount += 1;
        continue;
      }

      const rawVal =
        colSpec.kind === "grid"
          ? colSpec.indices.map((idx) => entry.cells[idx] ?? "")
          : entry.cells[colSpec.idx] ?? "";
      const answer = parseAnswerForQuestion(q, rawVal);
      const canonicalValueJson = canonicalJson(answer);
      const key = `${pid}::${qid}`;
      const existingEff = effectiveMap.get(key);

      if (existingEff && existingEff.value_json === canonicalValueJson) {
        unchangedCount += 1;
        unchangedSkipped += 1;
        continue;
      }

      const expectedVersion = existingEff ? existingEff.current_version_number : 0;
      const newVersionNumber = expectedVersion + 1;
      const actionKind = expectedVersion === 0 ? "submit" : "revise";
      const actionType = expectedVersion === 0 ? "prediction.submitted" : "prediction.revised";
      const newVersionId = `pv_${crypto.randomUUID()}`;
      const auditEventId = `evt_${crypto.randomUUID()}`;
      const requestId = `req_${crypto.randomUUID()}`;
      const originalVersionId = existingEff ? existingEff.original_version_id : newVersionId;
      const prevVersionId = existingEff ? existingEff.current_version_id : null;
      const beforeValueJson = existingEff ? existingEff.value_json : null;
      const serverTs = entry.submittedAtIso;
      const idempotencyKey = `forms-csv:${sha256Hex(`${competitionId}:${pid}:${qid}:${serverTs}:${canonicalValueJson}`).slice(0, 32)}`;
      const reqFingerprint = sha256Hex(
        canonicalJson({
          domain: "gentlemens-lunch.forms-csv-import.v1",
          competitionId,
          pid,
          qid,
          actionKind,
          expectedVersion,
          canonicalValueJson,
        }),
      );

      headSeq += 1;
      const eventHash = computeAuditHash({
        id: auditEventId,
        competitionId,
        sequenceNumber: headSeq,
        actionType,
        actorId: pid,
        actorRole: "participant",
        identityAssurance: "self_selected",
        participantId: pid,
        questionId: qid,
        serverTimestamp: serverTs,
        previousVersionId: prevVersionId,
        newVersionId,
        previousVersionNumber: expectedVersion,
        newVersionNumber,
        beforeValueJson,
        afterValueJson: canonicalValueJson,
        reason: null,
        evidenceRef: null,
        requestId,
        idempotencyKey,
        previousEventId: headEventId,
        previousEventHash: headHash,
      });

      statements.push(
        `INSERT INTO audit_events (
           id, schema_version, competition_id, sequence_number, action_type,
           actor_id, actor_role, identity_assurance, participant_id, question_id,
           server_timestamp, previous_version_id, new_version_id,
           previous_version_number, new_version_number,
           before_value_json, after_value_json, reason, evidence_ref,
           request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
         ) VALUES (
           ${sqlLiteral(auditEventId)}, 1, ${sqlLiteral(competitionId)}, ${headSeq}, ${sqlLiteral(actionType)},
           ${sqlLiteral(pid)}, 'participant', 'self_selected', ${sqlLiteral(pid)}, ${sqlLiteral(qid)},
           ${sqlLiteral(serverTs)}, ${sqlLiteral(prevVersionId)}, ${sqlLiteral(newVersionId)},
           ${expectedVersion}, ${newVersionNumber},
           ${sqlLiteral(beforeValueJson)}, ${sqlLiteral(canonicalValueJson)}, NULL, NULL,
           ${sqlLiteral(requestId)}, ${sqlLiteral(idempotencyKey)}, ${sqlLiteral(headEventId)}, ${sqlLiteral(headHash)}, ${sqlLiteral(eventHash)}
         );`,
        `UPDATE competitions
         SET audit_head_seq = ${headSeq},
             audit_head_event_id = ${sqlLiteral(auditEventId)},
             audit_head_hash = ${sqlLiteral(eventHash)},
             updated_at = ${sqlLiteral(nowIsoUtcMillis())}
         WHERE id = ${sqlLiteral(competitionId)};`,
        `INSERT INTO prediction_versions (
           id, competition_id, participant_id, question_id, version_number,
           action_kind, value_json, previous_version_id, audit_event_id,
           created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
         ) VALUES (
           ${sqlLiteral(newVersionId)}, ${sqlLiteral(competitionId)}, ${sqlLiteral(pid)}, ${sqlLiteral(qid)}, ${newVersionNumber},
           ${sqlLiteral(actionKind)}, ${sqlLiteral(canonicalValueJson)}, ${sqlLiteral(prevVersionId)}, ${sqlLiteral(auditEventId)},
           ${sqlLiteral(serverTs)}, ${sqlLiteral(pid)}, 'participant', 'self_selected', ${sqlLiteral(requestId)}
         );`,
        existingEff
          ? `UPDATE effective_predictions
             SET current_version_number = ${newVersionNumber},
                 current_version_id = ${sqlLiteral(newVersionId)},
                 last_audit_event_id = ${sqlLiteral(auditEventId)},
                 updated_at = ${sqlLiteral(serverTs)}
             WHERE competition_id = ${sqlLiteral(competitionId)}
               AND participant_id = ${sqlLiteral(pid)}
               AND question_id = ${sqlLiteral(qid)};`
          : `INSERT INTO effective_predictions (
               competition_id, participant_id, question_id,
               current_version_number, current_version_id, original_version_id,
               last_audit_event_id, updated_at
             ) VALUES (
               ${sqlLiteral(competitionId)}, ${sqlLiteral(pid)}, ${sqlLiteral(qid)},
               1, ${sqlLiteral(newVersionId)}, ${sqlLiteral(originalVersionId)},
               ${sqlLiteral(auditEventId)}, ${sqlLiteral(serverTs)}
             );`,
        `INSERT INTO idempotency_records (
           competition_id, actor_id, idempotency_key, request_id,
           request_fingerprint, action_kind, participant_id, question_id,
           resulting_version_id, resulting_version_number, audit_event_id, recorded_at
         ) VALUES (
           ${sqlLiteral(competitionId)}, ${sqlLiteral(pid)}, ${sqlLiteral(idempotencyKey)}, ${sqlLiteral(requestId)},
           ${sqlLiteral(reqFingerprint)}, ${sqlLiteral(actionKind)}, ${sqlLiteral(pid)}, ${sqlLiteral(qid)},
           ${sqlLiteral(newVersionId)}, ${newVersionNumber}, ${sqlLiteral(auditEventId)}, ${sqlLiteral(serverTs)}
         );`,
      );

      headEventId = auditEventId;
      headHash = eventHash;
      mutationsPlanned += 1;
      if (actionKind === "submit") submittedCount += 1;
      else revisedCount += 1;
    }

    participantSummaries.push({
      participantId: pid,
      acceptedTimestamp: entry.submittedAtIso,
      submittedCount,
      revisedCount,
      unchangedCount,
    });
  }

  if (!dryRun && statements.length > 0) {
    executeSqlScript(targetConfig, statements);
  }

  // Privacy invariant: NEVER log answer values or emails to stdout.
  process.stdout.write(
    `${JSON.stringify(
      {
        ok: true,
        mode: dryRun ? "dry-run" : "applied",
        target: targetConfig.target,
        competitionId,
        csvRowsProcessed: csvRows.length - 1,
        acceptedParticipantsCount: latestRowByParticipant.size,
        duplicateRowsCollapsed,
        skippedPostCutoffCount,
        mutationsPlanned,
        unchangedSkipped,
        participants: participantSummaries,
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
  process.stderr.write(`import-google-forms-csv error: ${message}\n`);
  process.exit(1);
}
