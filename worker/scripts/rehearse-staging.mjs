#!/usr/bin/env node
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { certifySyntheticResults, createLocalInvitation } from "./_local-phone-lib.mjs";
import {
  REPO_ROOT,
  WORKER_DIR,
  canonicalJson,
  executeSqlScript,
  extractEmailLikeStrings,
  parseCliArgs,
  querySqlRows,
  sqlLiteral,
  validateScopedId,
  wranglerBin,
} from "./_db-cli.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REHEARSAL_ROOT = "/tmp/gl-stage-rehearsal";

function runCmd(cmd, args, cwd, expectOk = true) {
  try {
    const stdout = execFileSync(cmd, args, {
      cwd,
      encoding: "utf8",
      env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
      maxBuffer: 32 * 1024 * 1024,
      stdio: ["ignore", "pipe", "pipe"],
    });
    return { status: 0, stdout, stderr: "" };
  } catch (err) {
    if (!expectOk) {
      return {
        status: err.status ?? 1,
        stdout: String(err.stdout ?? ""),
        stderr: String(err.stderr ?? ""),
      };
    }
    throw new Error(
      `Command failed: ${cmd} ${args.join(" ")}\nstdout: ${err.stdout ?? ""}\nstderr: ${err.stderr ?? ""}`,
    );
  }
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

function buildAuditedMutationSql({
  competitionId,
  participantId,
  questionId,
  actionKind,
  serverTimestamp,
  previousVersionId,
  previousVersionNumber,
  beforeValueJson,
  afterValue,
  originalVersionId,
  seq,
  prevEventId,
  prevEventHash,
  tag,
}) {
  const versionNumber = previousVersionNumber + 1;
  const versionId = `pv_${tag}_${participantId}_${questionId}_v${versionNumber}`;
  const eventId = `ev_${tag}_${seq}`;
  const requestId = `req_${tag}_${seq}`;
  const idempotencyKey = `idem_${tag}_${participantId}_${questionId}_v${versionNumber}`;
  const afterValueJson = actionKind === "withdraw" ? "null" : canonicalJson(afterValue);
  const resolvedOrigId = previousVersionNumber === 0 ? versionId : originalVersionId;
  const actionType =
    actionKind === "submit"
      ? "prediction.submitted"
      : actionKind === "revise"
        ? "prediction.revised"
        : "prediction.withdrawn";

  const eventHash = computeAuditHash({
    id: eventId,
    competitionId,
    sequenceNumber: seq,
    actionType,
    actorId: participantId,
    actorRole: "participant",
    identityAssurance: "synthetic_local_test",
    participantId,
    questionId,
    serverTimestamp,
    previousVersionId,
    newVersionId: versionId,
    previousVersionNumber,
    newVersionNumber: versionNumber,
    beforeValueJson,
    afterValueJson,
    reason: null,
    evidenceRef: null,
    requestId,
    idempotencyKey,
    previousEventId: prevEventId,
    previousEventHash: prevEventHash,
  });

  const stmts = [
    `INSERT INTO audit_events (
      id, schema_version, competition_id, sequence_number, action_type,
      actor_id, actor_role, identity_assurance, participant_id, question_id,
      server_timestamp, previous_version_id, new_version_id,
      previous_version_number, new_version_number, before_value_json,
      after_value_json, reason, evidence_ref, request_id, idempotency_key,
      previous_event_id, previous_event_hash, event_hash
    ) VALUES (
      ${sqlLiteral(eventId)}, 1, ${sqlLiteral(competitionId)}, ${seq}, ${sqlLiteral(actionType)},
      ${sqlLiteral(participantId)}, 'participant', 'synthetic_local_test', ${sqlLiteral(participantId)}, ${sqlLiteral(questionId)},
      ${sqlLiteral(serverTimestamp)}, ${sqlLiteral(previousVersionId)}, ${sqlLiteral(versionId)},
      ${previousVersionNumber}, ${versionNumber}, ${sqlLiteral(beforeValueJson)},
      ${sqlLiteral(afterValueJson)}, NULL, NULL, ${sqlLiteral(requestId)}, ${sqlLiteral(idempotencyKey)},
      ${sqlLiteral(prevEventId)}, ${sqlLiteral(prevEventHash)}, ${sqlLiteral(eventHash)}
    );`,
    `UPDATE competitions SET
      audit_head_seq = ${seq},
      audit_head_event_id = ${sqlLiteral(eventId)},
      audit_head_hash = ${sqlLiteral(eventHash)},
      updated_at = ${sqlLiteral(serverTimestamp)}
    WHERE id = ${sqlLiteral(competitionId)};`,
    `INSERT INTO prediction_versions (
      id, competition_id, participant_id, question_id, version_number,
      action_kind, value_json, previous_version_id, audit_event_id,
      created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
    ) VALUES (
      ${sqlLiteral(versionId)}, ${sqlLiteral(competitionId)}, ${sqlLiteral(participantId)}, ${sqlLiteral(questionId)}, ${versionNumber},
      ${sqlLiteral(actionKind)}, ${sqlLiteral(afterValueJson)}, ${sqlLiteral(previousVersionId)}, ${sqlLiteral(eventId)},
      ${sqlLiteral(serverTimestamp)}, ${sqlLiteral(participantId)}, 'participant', 'synthetic_local_test', ${sqlLiteral(requestId)}
    );`,
  ];

  if (versionNumber === 1) {
    stmts.push(
      `INSERT INTO effective_predictions (
        competition_id, participant_id, question_id,
        current_version_number, current_version_id, original_version_id,
        last_audit_event_id, updated_at
      ) VALUES (
        ${sqlLiteral(competitionId)}, ${sqlLiteral(participantId)}, ${sqlLiteral(questionId)},
        1, ${sqlLiteral(versionId)}, ${sqlLiteral(versionId)},
        ${sqlLiteral(eventId)}, ${sqlLiteral(serverTimestamp)}
      );`,
    );
  } else {
    stmts.push(
      `UPDATE effective_predictions SET
        current_version_number = ${versionNumber},
        current_version_id = ${sqlLiteral(versionId)},
        last_audit_event_id = ${sqlLiteral(eventId)},
        updated_at = ${sqlLiteral(serverTimestamp)}
      WHERE competition_id = ${sqlLiteral(competitionId)}
        AND participant_id = ${sqlLiteral(participantId)}
        AND question_id = ${sqlLiteral(questionId)};`,
    );
  }

  return {
    stmts,
    nextSeq: seq,
    nextEventId: eventId,
    nextEventHash: eventHash,
    versionId,
    originalVersionId: resolvedOrigId,
    versionNumber,
    afterValueJson,
  };
}

function buildMinimalRepoCopy(destRepo) {
  fs.mkdirSync(destRepo, { recursive: true });
  for (const fname of ["players.json", "aliases.json", "history.json"]) {
    fs.copyFileSync(path.join(REPO_ROOT, fname), path.join(destRepo, fname));
  }
  fs.cpSync(path.join(REPO_ROOT, "seasons"), path.join(destRepo, "seasons"), { recursive: true });
  fs.cpSync(path.join(REPO_ROOT, "site", "data"), path.join(destRepo, "site", "data"), { recursive: true });
  fs.cpSync(path.join(REPO_ROOT, "archive", "historical-data"), path.join(destRepo, "archive", "historical-data"), {
    recursive: true,
  });
  fs.cpSync(
    path.join(REPO_ROOT, "archive", "historical-sources"),
    path.join(destRepo, "archive", "historical-sources"),
    { recursive: true },
  );
}

function getSyntheticSheets() {
  return {
    mike: {
      cfp: { kind: "text", value: "Ohio State" },
      super_bowl: { kind: "text", value: "Buffalo Bills" },
      sb_coin_flip: { kind: "text", value: "Heads" },
      march_madness: { kind: "text", value: "Duke" },
      masters: { kind: "text", value: "Scottie Scheffler" },
      ucl: { kind: "text", value: "Arsenal" },
      stanley_cup: { kind: "text", value: "Colorado Avalanche" },
      nba: { kind: "text", value: "Oklahoma City Thunder" },
      wimbledon: { kind: "text", value: "Carlos Alcaraz" },
      ryder_cup: { kind: "text", value: "USA" },
      world_series: { kind: "text", value: "Los Angeles Dodgers" },
      sp500: { kind: "number", value: 6200 },
      gold: { kind: "number", value: 2950 },
      oil: { kind: "number", value: 72.5 },
      bitcoin: { kind: "number", value: 115000 },
      aapl: { kind: "number", value: 255 },
      spcx: { kind: "number", value: 420 },
      ant: { kind: "number", value: 195 },
      nvda: { kind: "number", value: 165 },
      mag7: { kind: "ranking", order: ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"] },
      fed_rate: { kind: "number", value: 4.25 },
      mlb_opening: { kind: "date", value: "2027-03-25" },
      scotus: { kind: "text", value: "No" },
    },
    carlos: {
      cfp: { kind: "text", value: "Texas" },
      super_bowl: { kind: "text", value: "Kansas City Chiefs" },
      sb_coin_flip: { kind: "text", value: "Tails" },
      march_madness: { kind: "text", value: "Houston" },
      masters: { kind: "text", value: "Rory McIlroy" },
      ucl: { kind: "text", value: "Real Madrid" },
      stanley_cup: { kind: "text", value: "Florida Panthers" },
      nba: { kind: "text", value: "Boston Celtics" },
      wimbledon: { kind: "text", value: "Jannik Sinner" },
      ryder_cup: { kind: "text", value: "Europe" },
      world_series: { kind: "text", value: "New York Yankees" },
      sp500: { kind: "number", value: 6400 },
      gold: { kind: "number", value: 2800 },
      oil: { kind: "number", value: 68 },
      bitcoin: { kind: "number", value: 105000 },
      aapl: { kind: "number", value: 245 },
      spcx: { kind: "number", value: 390 },
      ant: { kind: "number", value: 180 },
      nvda: { kind: "number", value: 155 },
      mag7: { kind: "ranking", order: ["AAPL", "NVDA", "MSFT", "GOOG", "AMZN", "META", "TSLA"] },
      fed_rate: { kind: "number", value: 3.75 },
      mlb_opening: { kind: "date", value: "2027-03-26" },
      scotus: { kind: "text", value: "Yes" },
    },
    bob: {
      cfp: { kind: "text", value: "Oregon" },
      super_bowl: { kind: "text", value: "Philadelphia Eagles" },
      sb_coin_flip: { kind: "text", value: "Heads" },
      march_madness: { kind: "text", value: "Florida" },
      masters: { kind: "text", value: "Jon Rahm" },
      ucl: { kind: "text", value: "Barcelona" },
      stanley_cup: { kind: "text", value: "Edmonton Oilers" },
      nba: { kind: "text", value: "Denver Nuggets" },
      wimbledon: { kind: "text", value: "Novak Djokovic" },
      ryder_cup: { kind: "text", value: "USA" },
      world_series: { kind: "text", value: "Atlanta Braves" },
      sp500: { kind: "number", value: 6550 },
      gold: { kind: "number", value: 2700 },
      oil: { kind: "number", value: 75 },
      bitcoin: { kind: "number", value: 98000 },
      aapl: { kind: "number", value: 235 },
      spcx: { kind: "number", value: 375 },
      ant: { kind: "number", value: 170 },
      nvda: { kind: "number", value: 145 },
      mag7: { kind: "ranking", order: ["MSFT", "AAPL", "NVDA", "AMZN", "GOOG", "META", "TSLA"] },
      fed_rate: { kind: "number", value: 3.5 },
      mlb_opening: { kind: "date", value: "2027-03-27" },
      scotus: { kind: "text", value: "No" },
    },
  };
}

function findMiniflareSqlite(persistDir) {
  const dir = path.join(persistDir, "v3", "d1", "miniflare-D1DatabaseObject");
  if (!fs.existsSync(dir)) return null;
  const f = fs.readdirSync(dir).find((n) => n.endsWith(".sqlite") && n !== "metadata.sqlite");
  return f ? path.join(dir, f) : null;
}

// The bridge needs a recorded reveal authorization for native competitions
// (scripts/publication.py). The rehearsal is synthetic, so derive a matching
// season config from the export itself with a synthetic authorization.
function writeSyntheticSeasonConfig(exportPath, approvedAt) {
  const exported = JSON.parse(fs.readFileSync(exportPath, "utf8"));
  const comp = exported.competition ?? {};
  const config = {
    ...comp,
    categories: exported.questions ?? [],
    reveal_authorization: { approved_by: "Staging synthetic rehearsal", approved_at: approvedAt, scope: "season" },
  };
  const outPath = `${exportPath}.synthetic-season.json`;
  fs.writeFileSync(outPath, `${JSON.stringify(config, null, 2)}\n`, "utf8");
  return outPath;
}

async function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const requestedComp = flags.get("competition") ?? "SYNTH-STAGE-GL27-20261201";
  validateScopedId(requestedComp, "competition");

  fs.rmSync(REHEARSAL_ROOT, { recursive: true, force: true });
  fs.mkdirSync(REHEARSAL_ROOT, { recursive: true, mode: 0o700 });

  const workerdDir = path.join(REHEARSAL_ROOT, "workerd-d1");
  const repoCopy = path.join(REHEARSAL_ROOT, "repo-copy");
  buildMinimalRepoCopy(repoCopy);

  const stagingConfig = { target: "staging", sqlitePath: null, persistTo: null };
  const prodConfig = { target: "production", sqlitePath: null, persistTo: null };

  // Pre-check: ensure production is empty (0 migrations applied)
  const prodMigrationsBefore = runCmd(
    wranglerBin(),
    ["d1", "migrations", "list", "gentlemens-lunch-production", "--remote", "--env", "production"],
    WORKER_DIR,
  );
  assert(
    prodMigrationsBefore.stdout.includes("0001_audited_foundation.sql"),
    "Production should have 0001 still unapplied before rehearsal",
  );

  // Choose an unused synthetic competition ID on staging so reruns keep immutable history clean
  const existingRows = querySqlRows(
    stagingConfig,
    `SELECT id FROM competitions WHERE id LIKE ${sqlLiteral(`${requestedComp}%`)};`,
  );
  const existingIds = new Set(existingRows.map((r) => r.id));
  let compId = requestedComp;
  let suffix = 2;
  while (existingIds.has(compId)) {
    compId = `${requestedComp}-r${suffix}`;
    suffix += 1;
  }

  // Ensure GL16-GL26 history is migrated onto staging if missing
  const histChamps = querySqlRows(stagingConfig, "SELECT COUNT(*) AS c FROM historical_champions;");
  const histFounding = querySqlRows(stagingConfig, "SELECT COUNT(*) AS c FROM historical_founding_seasons;");
  if ((histChamps[0]?.c ?? 0) < 10 || (histFounding[0]?.c ?? 0) < 1) {
    runCmd(
      process.execPath,
      [path.join(WORKER_DIR, "scripts/migrate-history.mjs"), "--target", "staging", "--apply", "--reconcile"],
      WORKER_DIR,
    );
  }

  // Prepare local workerd D1 on port 18789 for live HTTP API surface verification (Steps 2-7)
  // while executing identical authoritative D1 state, export, scoring & Phase 4 steps on remote staging.
  const workerdPort = 18789;
  runCmd(
    wranglerBin(),
    ["d1", "migrations", "apply", "gentlemens-lunch-local-synth", "--local", "--persist-to", workerdDir],
    WORKER_DIR,
  );
  const localSqlitePath = findMiniflareSqlite(workerdDir);
  assert(localSqlitePath, "Failed to locate local Miniflare SQLite file for workerd");
  const localConfig = { target: "sqlite", sqlitePath: localSqlitePath, persistTo: null };

  const rosterFixture = path.join(WORKER_DIR, "test/fixtures/synthetic-gl27-roster.json");
  const report = { ok: true, competitionId: compId, steps: {} };

  // Step 1: Competition configuration (staging remote + local workerd)
  runCmd(
    process.execPath,
    [
      path.join(WORKER_DIR, "scripts/import-roster.mjs"),
      "--target",
      "staging",
      "--file",
      rosterFixture,
      "--competition",
      compId,
      "--season-source",
      "GL27",
      "--title",
      "Synthetic Staging GL27 Rehearsal",
      "--ensure-competition",
      "--verify-history",
      "--apply",
    ],
    WORKER_DIR,
  );
  runCmd(
    process.execPath,
    [
      path.join(WORKER_DIR, "scripts/import-roster.mjs"),
      "--sqlite",
      localSqlitePath,
      "--file",
      rosterFixture,
      "--competition",
      compId,
      "--season-source",
      "GL27",
      "--title",
      "Synthetic Staging GL27 Rehearsal",
      "--ensure-competition",
      "--verify-history",
      "--apply",
    ],
    WORKER_DIR,
  );

  // Every participant write requires the contestant's own private invitation (2026-12-04).
  // The rehearsal mints synthetic invitations in its disposable local workerd database only.
  const inviteTokens = new Map();
  const inviteToken = (participantId) => {
    if (!inviteTokens.has(participantId)) {
      inviteTokens.set(
        participantId,
        createLocalInvitation(localSqlitePath, participantId, "2099-01-01T00:00:00.000Z", compId).token,
      );
    }
    return inviteTokens.get(participantId);
  };

  const openWindowSql = [
    `UPDATE competitions SET
      lifecycle_state = 'open',
      opens_at = '2026-11-20T00:00:00.000Z',
      exclusive_cutoff_at = '2026-12-05T04:59:00.000Z',
      reveals_at = '2026-12-05T05:00:00.000Z',
      settlement_date = '2027-12-23'
    WHERE id = ${sqlLiteral(compId)};`,
  ];
  executeSqlScript(stagingConfig, openWindowSql);
  executeSqlScript(localConfig, openWindowSql);
  report.steps["1_configuration"] = { competitionId: compId, contestants: 9, questions: 23, status: "open" };

  // Spawn local workerd for HTTP endpoint rehearsal (Steps 2-7)
  const devProc = spawn(
    wranglerBin(),
    ["dev", "--local", "--ip", "127.0.0.1", "--port", String(workerdPort), "--persist-to", workerdDir],
    {
      cwd: WORKER_DIR,
      env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  const apiBase = `http://127.0.0.1:${workerdPort}`;

  try {
    let apiReady = false;
    for (let i = 0; i < 40; i += 1) {
      try {
        const res = await fetch(`${apiBase}/health`);
        if (res.ok) {
          apiReady = true;
          break;
        }
      } catch {
        // retry
      }
      await new Promise((r) => setTimeout(r, 250));
    }
    assert(apiReady, "Local workerd HTTP server failed to start");

    // Step 2: Participant selection & pre-reveal hide
    const detailRes = await fetch(`${apiBase}/api/competitions/${compId}`);
    assert.equal(detailRes.status, 200);
    const detailBody = await detailRes.json();
    assert.equal(detailBody.roster.length, 9);
    assert.equal(detailBody.questions.length, 23);
    assert.equal(detailBody.competition.acceptingSubmissions, true);
    assert.equal(detailBody.competition.predictionsRevealed, false);
    assert.equal(extractEmailLikeStrings(JSON.stringify(detailBody)).length, 0);

    const preRevealHttp = await fetch(`${apiBase}/api/competitions/${compId}/predictions`);
    assert.equal(preRevealHttp.status, 403);
    const preRevealErr = await preRevealHttp.json();
    assert.equal(preRevealErr.error, "PREDICTIONS_HIDDEN");

    const preRevealRemoteExport = runCmd(
      process.execPath,
      [
        path.join(WORKER_DIR, "scripts/export-scoring-input.mjs"),
        "--target",
        "staging",
        "--competition",
        compId,
        "--mode",
        "public-reveal",
        "--out",
        path.join(REHEARSAL_ROOT, "must-fail.json"),
      ],
      WORKER_DIR,
      false,
    );
    assert.notEqual(preRevealRemoteExport.status, 0);
    assert(preRevealRemoteExport.stderr.includes("PREDICTIONS_HIDDEN"));
    report.steps["2_participant_selection"] = {
      rosterCount: 9,
      questionsCount: 23,
      httpPreRevealStatus: 403,
      remoteExportPreRevealBlocked: true,
    };

    // Step 3: Prediction submissions (mike, carlos, bob) on workerd HTTP + matching audited commits on remote staging D1
    const sheets = getSyntheticSheets();
    const mikeKey = `rehearse-${compId}-mike-init`;
    const mikeSubs = Object.entries(sheets.mike).map(([questionId, answer]) => ({ questionId, answer }));

    for (const [pid, sheet] of Object.entries(sheets)) {
      const key = pid === "mike" ? mikeKey : `rehearse-${compId}-${pid}-init`;
      const subs = Object.entries(sheet).map(([questionId, answer]) => ({ questionId, answer }));
      const subRes = await fetch(`${apiBase}/api/competitions/${compId}/submissions`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Origin: "https://molinagentlemen.us",
          "Idempotency-Key": key,
          "X-GL-Invitation": inviteToken(pid),
        },
        body: JSON.stringify({ participantId: pid, idempotencyKey: key, submissions: subs }),
      });
      assert.equal(subRes.status, 201);
      const subBody = await subRes.json();
      assert.equal(subBody.status, "committed");
      assert.equal(subBody.confirmations.length, 23);
    }

    // Step 5 (part 1): Duplicate replay, conflict, and rapid second write (<3s cooldown)
    // Run immediately after Mike's HTTP commit before remote D1 batch sync introduces >3s delay.
    const replayRes = await fetch(`${apiBase}/api/competitions/${compId}/submissions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://molinagentlemen.us",
        "Idempotency-Key": mikeKey,
        "X-GL-Invitation": inviteToken("mike"),
      },
      body: JSON.stringify({ participantId: "mike", idempotencyKey: mikeKey, submissions: mikeSubs }),
    });
    assert.equal(replayRes.status, 200);
    assert.equal((await replayRes.json()).status, "replayed");

    const conflictSubs = mikeSubs.map((s) =>
      s.questionId === "sp500" ? { questionId: "sp500", answer: { kind: "number", value: 9999 } } : s,
    );
    const conflictRes = await fetch(`${apiBase}/api/competitions/${compId}/submissions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://molinagentlemen.us",
        "Idempotency-Key": mikeKey,
        "X-GL-Invitation": inviteToken("mike"),
      },
      body: JSON.stringify({ participantId: "mike", idempotencyKey: mikeKey, submissions: conflictSubs }),
    });
    assert.equal(conflictRes.status, 409);
    assert.equal((await conflictRes.json()).error, "IDEMPOTENCY_CONFLICT");

    const rapidKey = `rehearse-${compId}-mike-rapid`;
    const rapidRes = await fetch(`${apiBase}/api/competitions/${compId}/predictions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://molinagentlemen.us",
        "Idempotency-Key": rapidKey,
        "X-GL-Invitation": inviteToken("mike"),
      },
      body: JSON.stringify({
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 6650 },
        idempotencyKey: rapidKey,
      }),
    });
    assert.equal(rapidRes.status, 429);
    assert.equal((await rapidRes.json()).error, "RAPID_DUPLICATE_SUBMISSION");

    // Replicate identical 69 initial audited predictions onto remote gentlemens-lunch-staging
    const compHeadRows = querySqlRows(
      stagingConfig,
      `SELECT audit_head_seq, audit_head_event_id, audit_head_hash FROM competitions WHERE id = ${sqlLiteral(compId)};`,
    );
    let seq = Number(compHeadRows[0].audit_head_seq);
    let prevEventId = compHeadRows[0].audit_head_event_id;
    let prevEventHash = compHeadRows[0].audit_head_hash;
    const tag = Date.now().toString(36);
    const trackedMike = {};

    const remoteInitStmts = [];
    for (const [pid, sheet] of Object.entries(sheets)) {
      for (const [qid, answer] of Object.entries(sheet)) {
        seq += 1;
        const built = buildAuditedMutationSql({
          competitionId: compId,
          participantId: pid,
          questionId: qid,
          actionKind: "submit",
          serverTimestamp: "2026-12-01T18:00:00.000Z",
          previousVersionId: null,
          previousVersionNumber: 0,
          beforeValueJson: null,
          afterValue: answer,
          originalVersionId: "",
          seq,
          prevEventId,
          prevEventHash,
          tag,
        });
        remoteInitStmts.push(...built.stmts);
        prevEventId = built.nextEventId;
        prevEventHash = built.nextEventHash;
        if (pid === "mike") {
          trackedMike[qid] = built;
        }
      }
    }
    executeSqlScript(stagingConfig, remoteInitStmts.slice(0, 92));
    executeSqlScript(stagingConfig, remoteInitStmts.slice(92, 184));
    executeSqlScript(stagingConfig, remoteInitStmts.slice(184));
    report.steps["3_submissions"] = {
      httpFullSheetsSubmitted: 3,
      remoteStagingPredictionsInserted: 69,
    };

    // Step 4: Wait >3.2s cooldown, revise sp500 = 6650 & withdraw scotus for mike
    await new Promise((r) => setTimeout(r, 3400));

    const revKey = `rehearse-${compId}-mike-rev-sp500`;
    const revRes = await fetch(`${apiBase}/api/competitions/${compId}/predictions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://molinagentlemen.us",
        "Idempotency-Key": revKey,
        "X-GL-Invitation": inviteToken("mike"),
      },
      body: JSON.stringify({
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 6650 },
        idempotencyKey: revKey,
      }),
    });
    assert.equal(revRes.status, 201);

    const wdKey = `rehearse-${compId}-mike-wd-scotus`;
    const wdRes = await fetch(`${apiBase}/api/competitions/${compId}/predictions/withdraw`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://molinagentlemen.us",
        "Idempotency-Key": wdKey,
        "X-GL-Invitation": inviteToken("mike"),
      },
      body: JSON.stringify({
        participantId: "mike",
        questionId: "scotus",
        idempotencyKey: wdKey,
      }),
    });
    assert.equal(wdRes.status, 201);

    // Apply matching revision & withdrawal on remote staging
    seq += 1;
    const spPrev = trackedMike.sp500;
    const revBuilt = buildAuditedMutationSql({
      competitionId: compId,
      participantId: "mike",
      questionId: "sp500",
      actionKind: "revise",
      serverTimestamp: "2026-12-01T18:01:00.000Z",
      previousVersionId: spPrev.versionId,
      previousVersionNumber: spPrev.versionNumber,
      beforeValueJson: spPrev.afterValueJson,
      afterValue: { kind: "number", value: 6650 },
      originalVersionId: spPrev.originalVersionId,
      seq,
      prevEventId,
      prevEventHash,
      tag,
    });
    prevEventId = revBuilt.nextEventId;
    prevEventHash = revBuilt.nextEventHash;

    seq += 1;
    const scPrev = trackedMike.scotus;
    const wdBuilt = buildAuditedMutationSql({
      competitionId: compId,
      participantId: "mike",
      questionId: "scotus",
      actionKind: "withdraw",
      serverTimestamp: "2026-12-01T18:02:00.000Z",
      previousVersionId: scPrev.versionId,
      previousVersionNumber: scPrev.versionNumber,
      beforeValueJson: scPrev.afterValueJson,
      afterValue: null,
      originalVersionId: scPrev.originalVersionId,
      seq,
      prevEventId,
      prevEventHash,
      tag,
    });
    prevEventId = wdBuilt.nextEventId;
    prevEventHash = wdBuilt.nextEventHash;

    executeSqlScript(stagingConfig, [...revBuilt.stmts, ...wdBuilt.stmts]);

    report.steps["4_revision_and_withdrawal"] = {
      sp500RevisedTo: 6650,
      scotusWithdrawn: true,
      unrelatedPreserved: 21,
    };
    report.steps["5_duplicate_protection"] = {
      identicalReplayStatus: 200,
      conflictStatus: 409,
      rapidCooldownStatus: 429,
    };

    // Step 6: Deadline enforcement
    const pastCutoffSql = [`UPDATE competitions SET exclusive_cutoff_at = '2026-11-30T00:00:00.000Z' WHERE id = ${sqlLiteral(compId)};`];
    executeSqlScript(localConfig, pastCutoffSql);
    executeSqlScript(stagingConfig, pastCutoffSql);

    const lateKey = `rehearse-${compId}-late`;
    const lateRes = await fetch(`${apiBase}/api/competitions/${compId}/predictions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://molinagentlemen.us",
        "Idempotency-Key": lateKey,
        "X-GL-Invitation": inviteToken("carlos"),
      },
      body: JSON.stringify({
        participantId: "carlos",
        questionId: "fed_rate",
        answer: { kind: "number", value: 4.5 },
        idempotencyKey: lateKey,
      }),
    });
    assert.equal(lateRes.status, 409);
    assert.equal((await lateRes.json()).error, "DEADLINE_PASSED");

    const lockSql = [`UPDATE competitions SET lifecycle_state = 'locked' WHERE id = ${sqlLiteral(compId)};`];
    executeSqlScript(localConfig, lockSql);
    executeSqlScript(stagingConfig, lockSql);

    const lockedWriteRes = await fetch(`${apiBase}/api/competitions/${compId}/predictions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://molinagentlemen.us",
        "Idempotency-Key": `${lateKey}-2`,
        "X-GL-Invitation": inviteToken("carlos"),
      },
      body: JSON.stringify({
        participantId: "carlos",
        questionId: "fed_rate",
        answer: { kind: "number", value: 4.5 },
        idempotencyKey: `${lateKey}-2`,
      }),
    });
    assert.equal(lockedWriteRes.status, 409);
    assert.equal((await lockedWriteRes.json()).error, "COMPETITION_NOT_OPEN");
    assert.equal((await fetch(`${apiBase}/api/competitions/${compId}/predictions`)).status, 403);

    report.steps["6_deadline_enforcement"] = {
      pastCutoffStatus: 409,
      lockedWriteStatus: 409,
      lockedPredictionsHidden: 403,
    };

    // Step 7: Prediction reveal
    const revealSql = [
      `UPDATE competitions SET lifecycle_state = 'revealed', reveals_at = '2026-12-01T00:00:00.000Z' WHERE id = ${sqlLiteral(compId)};`,
    ];
    executeSqlScript(localConfig, revealSql);
    executeSqlScript(stagingConfig, revealSql);

    const revHttp = await fetch(`${apiBase}/api/competitions/${compId}/predictions`);
    assert.equal(revHttp.status, 200);
    const revJson = await revHttp.json();
    assert.equal(revJson.revealed, true);
    assert.equal(revJson.predictions.length, 68);
    assert.equal(extractEmailLikeStrings(JSON.stringify(revJson)).length, 0);
    assert(!JSON.stringify(revJson).includes("audit_head_hash"));
    const mikeSp = revJson.predictions.find((p) => p.participantId === "mike" && p.questionId === "sp500");
    assert.deepEqual(mikeSp.answer, { kind: "number", value: 6650 });
    assert.equal(
      revJson.predictions.find((p) => p.participantId === "mike" && p.questionId === "scotus"),
      undefined,
    );

    report.steps["7_reveal"] = {
      httpRevealStatus: 200,
      revealedActivePredictions: 68,
      withdrawnExcluded: true,
      emailLeaks: 0,
    };

    // Step 8 & 9: Export directly from REMOTE gentlemens-lunch-staging -> Python glcore bridge
    const w1Export = path.join(REHEARSAL_ROOT, "w1-d1-export.json");
    runCmd(
      process.execPath,
      [
        path.join(WORKER_DIR, "scripts/export-scoring-input.mjs"),
        "--target",
        "staging",
        "--competition",
        compId,
        "--mode",
        "public-reveal",
        "--out",
        w1Export,
      ],
      WORKER_DIR,
    );

    const w1Results = {
      cfp: { status: "final", winner: "Ohio State", runner_up: "Texas" },
      super_bowl: { status: "final", winner: "Buffalo Bills", runner_up: "Philadelphia Eagles" },
      sb_coin_flip: { status: "final", answer: "Heads" },
      scotus: { status: "final", answer: "No" },
    };
    const w1Prices = {
      as_of: "2027-02-15T21:30:00Z",
      start: {
        date: "2026-12-04",
        values: { "^GSPC": 6100, "GC=F": 2800, "CL=F": 70, "BTC-USD": 100000, AAPL: 240, SPCX: 390, ANT: 180, NVDA: 150 },
      },
      latest: { "^GSPC": 6650, "GC=F": 2940, "CL=F": 72, "BTC-USD": 114000, AAPL: 254, SPCX: 418, ANT: 194, NVDA: 164 },
      market_caps: { NVDA: 4.1e12, AAPL: 3.9e12, MSFT: 3.6e12, GOOG: 2.7e12, AMZN: 2.4e12, META: 1.7e12, TSLA: 1.1e12 },
    };
    const w1ResultsPath = path.join(REHEARSAL_ROOT, "w1-results.json");
    const w1PricesPath = path.join(REHEARSAL_ROOT, "w1-prices.json");
    const w1SiteOut = path.join(REHEARSAL_ROOT, "w1-site.json");
    const w1Phase4Out = path.join(REHEARSAL_ROOT, "w1-phase4.json");
    fs.writeFileSync(w1ResultsPath, JSON.stringify(certifySyntheticResults(w1Results), null, 2));
    fs.writeFileSync(w1PricesPath, JSON.stringify(w1Prices, null, 2));

    runCmd(
      "python3",
      [
        path.join(REPO_ROOT, "scripts/d1_scoring_bridge.py"),
        "--d1-export",
        w1Export,
        "--season-config",
        writeSyntheticSeasonConfig(w1Export, JSON.parse(fs.readFileSync(w1Export, "utf8")).competition.reveals_at),
        "--results",
        w1ResultsPath,
        "--prices",
        w1PricesPath,
        "--as-of",
        "2027-02-15T22:00:00Z",
        "--out-site-json",
        w1SiteOut,
        "--out-phase4-export",
        w1Phase4Out,
      ],
      REPO_ROOT,
    );

    const w1Site = JSON.parse(fs.readFileSync(w1SiteOut, "utf8"));
    const w1Scotus = w1Site.categories.find((c) => c.id === "scotus");
    assert.equal(w1Scotus.points_awarded.mike, 0, "Withdrawn scotus MUST score 0");
    assert.equal(w1Scotus.points_awarded.bob, 3);
    assert.notEqual(
      JSON.stringify(w1Site.standings_current),
      JSON.stringify(w1Site.standings_projected),
    );
    report.steps["8_scoring_bridge"] = {
      scorerEngine: w1Site.scoring_provenance.scorer_engine,
      semanticSha256: w1Site.scoring_provenance.semantic_sha256,
      withdrawnExcludedInPython: true,
    };
    report.steps["9_current_vs_projected_parity"] = {
      currentLeader: w1Site.standings_current[0],
      projectedLeader: w1Site.standings_projected[0],
    };

    // Step 10: 2 synthetic Weekly Snapshots + --verify
    const weeklyDir = path.join(REHEARSAL_ROOT, "weekly");
    const healthPath = path.join(REHEARSAL_ROOT, "health.json");
    runCmd(
      "python3",
      [
        path.join(REPO_ROOT, "scripts/weekly_snapshot.py"),
        "--root",
        repoCopy,
        "--out-root",
        weeklyDir,
        "--health-path",
        healthPath,
        "--d1-public-export",
        w1Phase4Out,
        "--season",
        compId,
        "--period-date",
        "2027-02-15",
        "--provenance",
        "manual",
      ],
      REPO_ROOT,
    );

    const w2Results = {
      ...w1Results,
      masters: { status: "final", winner: "Scottie Scheffler", runner_up: "Rory McIlroy" },
      mlb_opening: { status: "final", value: "2027-03-25" },
    };
    const w2Prices = {
      ...w1Prices,
      as_of: "2027-06-21T21:30:00Z",
      latest: { "^GSPC": 6405, "GC=F": 2805, "CL=F": 68.5, "BTC-USD": 105500, AAPL: 245, SPCX: 391, ANT: 181, NVDA: 155 },
    };
    const w2ResultsPath = path.join(REHEARSAL_ROOT, "w2-results.json");
    const w2PricesPath = path.join(REHEARSAL_ROOT, "w2-prices.json");
    const w2Phase4Out = path.join(REHEARSAL_ROOT, "w2-phase4.json");
    fs.writeFileSync(w2ResultsPath, JSON.stringify(certifySyntheticResults(w2Results), null, 2));
    fs.writeFileSync(w2PricesPath, JSON.stringify(w2Prices, null, 2));

    runCmd(
      "python3",
      [
        path.join(REPO_ROOT, "scripts/d1_scoring_bridge.py"),
        "--d1-export",
        w1Export,
        "--season-config",
        writeSyntheticSeasonConfig(w1Export, JSON.parse(fs.readFileSync(w1Export, "utf8")).competition.reveals_at),
        "--results",
        w2ResultsPath,
        "--prices",
        w2PricesPath,
        "--as-of",
        "2027-06-21T22:00:00Z",
        "--out-phase4-export",
        w2Phase4Out,
      ],
      REPO_ROOT,
    );
    runCmd(
      "python3",
      [
        path.join(REPO_ROOT, "scripts/weekly_snapshot.py"),
        "--root",
        repoCopy,
        "--out-root",
        weeklyDir,
        "--health-path",
        healthPath,
        "--d1-public-export",
        w2Phase4Out,
        "--season",
        compId,
        "--period-date",
        "2027-06-21",
        "--provenance",
        "manual",
      ],
      REPO_ROOT,
    );
    const w2Snap = JSON.parse(fs.readFileSync(path.join(weeklyDir, compId, "2027-06-21.json"), "utf8"));
    assert.equal(w2Snap.week_over_week_summary.comparable, true);
    runCmd(
      "python3",
      [path.join(REPO_ROOT, "scripts/weekly_snapshot.py"), "--verify", "--out-root", weeklyDir],
      REPO_ROOT,
    );
    report.steps["10_weekly_snapshots"] = { weeksCaptured: 2, wowComparable: true, verified: true };

    // Step 11: Monthly Public Backup + --verify
    const monthlyDir = path.join(REHEARSAL_ROOT, "monthly");
    const finalDir = path.join(REHEARSAL_ROOT, "final");
    runCmd(
      "python3",
      [
        path.join(REPO_ROOT, "scripts/monthly_backup.py"),
        "--period",
        "2027-06",
        "--root",
        repoCopy,
        "--out-root",
        monthlyDir,
        "--final-out-dir",
        finalDir,
        "--health-path",
        healthPath,
        "--d1-public-export",
        w2Phase4Out,
      ],
      REPO_ROOT,
    );
    const mbVerify = runCmd(
      "python3",
      [
        path.join(REPO_ROOT, "scripts/monthly_backup.py"),
        "--verify",
        "--root",
        repoCopy,
        "--out-root",
        monthlyDir,
      ],
      REPO_ROOT,
    );
    const mbVerifyObj = JSON.parse(mbVerify.stdout);
    assert.equal(mbVerifyObj.ok, true);
    const mbPayload = JSON.parse(fs.readFileSync(path.join(monthlyDir, "2027/06/backup.json"), "utf8"));
    assert.equal(mbPayload.official_champions.length, 11);
    assert.equal(mbPayload.data_completeness.gl21_redaction_verified, true);
    report.steps["11_monthly_backup"] = {
      championsCount: mbPayload.official_champions.length,
      gl21Redacted: mbPayload.data_completeness.gl21_redaction_verified,
      verified: true,
    };

    // Step 12: Final Competition Snapshot on remote gentlemens-lunch-staging
    executeSqlScript(stagingConfig, [
      `UPDATE competitions SET lifecycle_state = 'final', settlement_date = '2027-12-23' WHERE id = ${sqlLiteral(compId)};`,
    ]);
    const finalExport = path.join(REHEARSAL_ROOT, "final-d1-export.json");
    runCmd(
      process.execPath,
      [
        path.join(WORKER_DIR, "scripts/export-scoring-input.mjs"),
        "--target",
        "staging",
        "--competition",
        compId,
        "--mode",
        "public-reveal",
        "--out",
        finalExport,
      ],
      WORKER_DIR,
    );

    const finalResults = {
      ...w2Results,
      march_madness: { status: "final", winner: "Duke", runner_up: "Houston" },
      ucl: { status: "final", winner: "Arsenal", runner_up: "Real Madrid" },
      stanley_cup: { status: "final", winner: "Colorado Avalanche", runner_up: "Florida Panthers" },
      nba: { status: "final", winner: "Oklahoma City Thunder", runner_up: "Boston Celtics" },
      wimbledon: { status: "final", winner: "Carlos Alcaraz", runner_up: "Jannik Sinner" },
      ryder_cup: { status: "final", answer: "USA" },
      world_series: { status: "final", winner: "Los Angeles Dodgers", runner_up: "New York Yankees" },
      sp500: { status: "final", value: 6650 },
      gold: { status: "final", value: 2950 },
      oil: { status: "final", value: 72.5 },
      bitcoin: { status: "final", value: 115000 },
      aapl: { status: "final", value: 255 },
      spcx: { status: "final", value: 420 },
      ant: { status: "final", value: 195 },
      nvda: { status: "final", value: 165 },
      mag7: { status: "final", order: ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"] },
      fed_rate: { status: "final", value: 4.25 },
    };
    const finalResultsPath = path.join(REHEARSAL_ROOT, "final-results.json");
    const finalSiteOut = path.join(REHEARSAL_ROOT, "final-site.json");
    const finalPhase4Out = path.join(REHEARSAL_ROOT, "final-phase4.json");
    fs.writeFileSync(finalResultsPath, JSON.stringify(certifySyntheticResults(finalResults), null, 2));

    runCmd(
      "python3",
      [
        path.join(REPO_ROOT, "scripts/d1_scoring_bridge.py"),
        "--d1-export",
        finalExport,
        "--season-config",
        writeSyntheticSeasonConfig(finalExport, JSON.parse(fs.readFileSync(finalExport, "utf8")).competition.reveals_at),
        "--results",
        finalResultsPath,
        "--as-of",
        "2027-12-24T00:00:00Z",
        "--out-site-json",
        finalSiteOut,
        "--out-phase4-export",
        finalPhase4Out,
      ],
      REPO_ROOT,
    );

    const finalSnapsDir = path.join(REHEARSAL_ROOT, "final-snaps");
    runCmd(
      "python3",
      [
        path.join(REPO_ROOT, "scripts/final_snapshot.py"),
        "--season",
        compId,
        "--root",
        repoCopy,
        "--out-dir",
        finalSnapsDir,
        "--d1-public-export",
        finalPhase4Out,
      ],
      REPO_ROOT,
    );
    const fsVerify = runCmd(
      "python3",
      [path.join(REPO_ROOT, "scripts/final_snapshot.py"), "--verify", "--out-dir", finalSnapsDir],
      REPO_ROOT,
    );
    const fsVerifyObj = JSON.parse(fsVerify.stdout);
    assert.equal(fsVerifyObj.verified, true);
    assert(fsVerifyObj.count >= 1);
    const finalSite = JSON.parse(fs.readFileSync(finalSiteOut, "utf8"));
    report.steps["12_final_snapshot"] = {
      champions: finalSite.champions,
      winningPoints: finalSite.standings_current[0].points,
      verifiedCount: fsVerifyObj.count,
      verified: true,
    };

    // Confirm production DB remained untouched (0 migrations applied)
    const prodMigrationsAfter = runCmd(
      wranglerBin(),
      ["d1", "migrations", "list", "gentlemens-lunch-production", "--remote", "--env", "production"],
      WORKER_DIR,
    );
    assert(prodMigrationsAfter.stdout.includes("0001_audited_foundation.sql"));
    report.productionIsolatedUntouched = true;

    assert.equal(extractEmailLikeStrings(JSON.stringify(report)).length, 0);
    process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
  } finally {
    devProc.kill("SIGTERM");
    fs.rmSync(REHEARSAL_ROOT, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
