#!/usr/bin/env node
import fs from "node:fs";
import { parseCliArgs, querySqlRows, sqlLiteral, validateScopedId } from "./_db-cli.mjs";
import {
  LOCAL_COMPETITION_ID,
  REVIEW_STATE_DIR,
  assertStrictlyLocalOnly,
  clearLocalOverlay,
  ensureLocalPhoneDb,
  findMiniflareSqlitePath,
  getCompetitionOverview,
  getLocalPhonePaths,
  isProcessAlive,
  readRuntimeState,
  setCompetitionWindow,
  syncLocalOverlayAndBackups,
  verifyLocalAuditChain,
} from "./_local-phone-lib.mjs";

function formatAnswerValue(rawJson) {
  if (!rawJson) return "(none)";
  try {
    const parsed = JSON.parse(rawJson);
    if (parsed && typeof parsed === "object") {
      if (parsed.kind === "ranking" && Array.isArray(parsed.order)) {
        return parsed.order.join(" > ");
      }
      if ("value" in parsed) {
        return String(parsed.value);
      }
    }
    return JSON.stringify(parsed);
  } catch {
    return String(rawJson);
  }
}

function stopRunningInstance(paths) {
  const runtime = readRuntimeState(paths);
  if (!runtime) {
    return { stopped: false, message: "No running local-phone instance recorded." };
  }
  let signaled = false;
  if (isProcessAlive(runtime.pid)) {
    try {
      process.kill(runtime.pid, "SIGTERM");
      signaled = true;
    } catch {
      // ignore
    }
  }
  if (runtime.workerPid && isProcessAlive(runtime.workerPid)) {
    try {
      if (process.platform !== "win32") {
        process.kill(-runtime.workerPid, "SIGTERM");
      } else {
        process.kill(runtime.workerPid, "SIGTERM");
      }
      signaled = true;
    } catch {
      // ignore
    }
  }
  if (!signaled) {
    fs.rmSync(paths.runtimeFile, { force: true });
    return { stopped: false, message: "Cleared stale runtime.json (processes were already stopped)." };
  }
  return {
    stopped: true,
    pid: runtime.pid,
    workerPid: runtime.workerPid,
    message: `Sent SIGTERM to local-phone runner (PID ${runtime.pid}).`,
  };
}

function printJsonOrPretty(data, asJson) {
  if (asJson) {
    console.log(JSON.stringify(data, null, 2));
    return true;
  }
  return false;
}

function main() {
  const rawArgv = process.argv.slice(2);
  assertStrictlyLocalOnly(rawArgv);
  const { flags, positionals } = parseCliArgs(rawArgv);
  const command = positionals[0] || "status";
  const asJson = flags.get("json") === "true";
  const review = rawArgv.includes("--review=true");
  const paths = getLocalPhonePaths(review ? REVIEW_STATE_DIR : flags.get("state-dir"));

  if (command === "stop") {
    const result = stopRunningInstance(paths);
    if (!printJsonOrPretty(result, asJson)) {
      console.log(result.message);
    }
    return;
  }

  if (command === "reset") {
    if (flags.get("confirm") !== "true") {
      throw new Error(
        "Resetting local synthetic submissions requires explicit confirmation.\n" +
          (review ? "Re-run with: npm run review:ctl -- reset --confirm"
            : "Re-run with: npm run local-phone:reset -- --confirm"),
      );
    }
    if (review && !findMiniflareSqlitePath(paths.d1Dir)) {
      console.log("There is no review database to reset. Run npm run review to start.");
      return;
    }
    const runtime = readRuntimeState(paths);
    if (runtime && isProcessAlive(runtime.pid)) {
      throw new Error(
        `Stop the server (PID ${runtime.pid}) before resetting the local database.`,
      );
    }
    const { sqlitePath } = ensureLocalPhoneDb(paths, { forceReset: true });
    const overview = getCompetitionOverview(sqlitePath);
    const result = {
      ok: true,
      action: "reset",
      stateDir: paths.stateDir,
      sqlitePath,
      competition: overview.competition,
      counts: overview.counts,
    };
    if (!printJsonOrPretty(result, asJson)) {
      console.log(
        `Local synthetic database reset and re-seeded (${overview.counts.competition_count} competitions, ` +
          `${overview.counts.active_participants} GL27 contestants, ${overview.counts.question_count} questions, 0 submissions).`,
      );
    }
    return;
  }

  const sqlitePath = review ? findMiniflareSqlitePath(paths.d1Dir)
    : ensureLocalPhoneDb(paths, { forceReset: false }).sqlitePath;
  if (!sqlitePath) {
    if (command !== "status") throw new Error("Run npm run review to initialize the database.");
    console.log("Review has not started. Run npm run review.");
    return;
  }
  const target = { target: "sqlite", sqlitePath };

  if (command === "status") {
    const runtime = readRuntimeState(paths);
    const running = Boolean(runtime && isProcessAlive(runtime.pid));
    const overview = getCompetitionOverview(sqlitePath);
    const hasOverlay = fs.existsSync(`${paths.overlayDataDir}/GL27.json`);
    const result = {
      ok: true,
      running,
      runtime: running ? runtime : null,
      stateDir: paths.stateDir,
      sqlitePath,
      overlayActive: hasOverlay,
      competition: overview.competition,
      counts: overview.counts,
    };
    if (!printJsonOrPretty(result, asJson)) {
      console.log(`Status:      ${running ? `RUNNING (PID ${runtime.pid})` : "STOPPED"}`);
      if (running) {
        console.log(`${review ? "Local URL:" : "Mac URL:  "}   ${runtime.desktopUrl}`);
        console.log(`iPhone URL:  ${runtime.phoneUrl || "(none)"}`);
      }
      console.log(`GL27 State:  ${overview.competition.lifecycle_state} (cutoff: ${overview.competition.exclusive_cutoff_at})`);
      console.log(
        `Submissions: ${overview.counts.active_predictions} active picks across ${overview.counts.participants_with_picks}/${overview.counts.active_participants} contestants (${overview.counts.total_versions} total versions, ${overview.counts.withdrawn_versions} withdrawn)`,
      );
      console.log(`Audit Chain: ${overview.counts.audit_event_count} events (head seq ${overview.competition.audit_head_seq})`);
      console.log(`Site Overlay:${hasOverlay ? " ACTIVE (revealed/settled local GL27.json)" : " inactive (live Picks form)"}`);
    }
    return;
  }

  if (command === "inspect") {
    const playerFilter = flags.get("player")
      ? validateScopedId(flags.get("player"), "player")
      : null;
    const whereClause = playerFilter ? ` AND ep.participant_id = ${sqlLiteral(playerFilter)}` : "";
    const rows = querySqlRows(
      target,
      `SELECT ep.participant_id, p.display_name, ep.question_id, q.sort_order,
              pv.version_number, pv.action_kind, pv.value_json, pv.created_at
       FROM effective_predictions ep
       JOIN prediction_versions pv ON pv.id = ep.current_version_id
       JOIN participants p ON p.competition_id = ep.competition_id AND p.participant_id = ep.participant_id
       JOIN questions q ON q.competition_id = ep.competition_id AND q.question_id = ep.question_id
       WHERE ep.competition_id = ${sqlLiteral(LOCAL_COMPETITION_ID)}
         AND pv.action_kind != 'withdraw'${whereClause}
       ORDER BY ep.participant_id ASC, q.sort_order ASC;`,
    );
    const result = {
      ok: true,
      competitionId: LOCAL_COMPETITION_ID,
      activeCount: rows.length,
      predictions: rows.map((r) => ({
        participantId: r.participant_id,
        displayName: r.display_name,
        questionId: r.question_id,
        versionNumber: Number(r.version_number),
        actionKind: r.action_kind,
        answer: JSON.parse(r.value_json),
        submittedAt: r.created_at,
      })),
    };
    if (!printJsonOrPretty(result, asJson)) {
      if (rows.length === 0) {
        console.log("No active synthetic predictions recorded yet for GL27.");
        return;
      }
      let lastPlayer = null;
      for (const r of rows) {
        if (r.participant_id !== lastPlayer) {
          console.log(`\n${r.display_name} (${r.participant_id}):`);
          lastPlayer = r.participant_id;
        }
        console.log(
          `  - ${r.question_id.padEnd(15)} = ${formatAnswerValue(r.value_json)}  [v${r.version_number}, ${r.created_at}]`,
        );
      }
    }
    return;
  }

  if (command === "history") {
    const playerFilter = flags.get("player")
      ? validateScopedId(flags.get("player"), "player")
      : null;
    const questionFilter = flags.get("question")
      ? validateScopedId(flags.get("question"), "question")
      : null;
    const extra = [
      playerFilter ? ` AND pv.participant_id = ${sqlLiteral(playerFilter)}` : "",
      questionFilter ? ` AND pv.question_id = ${sqlLiteral(questionFilter)}` : "",
    ].join("");
    const rows = querySqlRows(
      target,
      `SELECT pv.participant_id, p.display_name, pv.question_id, pv.version_number,
              pv.action_kind,
              CASE WHEN ep.current_version_id = pv.id THEN 1 ELSE 0 END AS is_current,
              pv.value_json, pv.created_at
       FROM prediction_versions pv
       JOIN participants p ON p.competition_id = pv.competition_id AND p.participant_id = pv.participant_id
       LEFT JOIN effective_predictions ep
         ON ep.competition_id = pv.competition_id
        AND ep.participant_id = pv.participant_id
        AND ep.question_id = pv.question_id
       WHERE pv.competition_id = ${sqlLiteral(LOCAL_COMPETITION_ID)}${extra}
       ORDER BY pv.created_at ASC, pv.version_number ASC;`,
    );
    const result = {
      ok: true,
      competitionId: LOCAL_COMPETITION_ID,
      versionCount: rows.length,
      versions: rows.map((r) => ({
        participantId: r.participant_id,
        displayName: r.display_name,
        questionId: r.question_id,
        versionNumber: Number(r.version_number),
        actionKind: r.action_kind,
        isCurrent: Number(r.is_current) === 1,
        answer: r.value_json && r.value_json !== "null" ? JSON.parse(r.value_json) : null,
        submittedAt: r.created_at,
      })),
    };
    if (!printJsonOrPretty(result, asJson)) {
      if (rows.length === 0) {
        console.log("No prediction revision history recorded yet for GL27.");
        return;
      }
      for (const r of rows) {
        const cur = Number(r.is_current) === 1 ? "CURRENT" : "superseded";
        console.log(
          `${r.created_at}  ${r.participant_id.padEnd(8)} ${r.question_id.padEnd(15)} v${r.version_number} (${r.action_kind}, ${cur}) -> ${formatAnswerValue(r.value_json)}`,
        );
      }
    }
    return;
  }

  if (command === "withdrawn") {
    const playerFilter = flags.get("player")
      ? validateScopedId(flags.get("player"), "player")
      : null;
    const whereClause = playerFilter ? ` AND pv.participant_id = ${sqlLiteral(playerFilter)}` : "";
    const rows = querySqlRows(
      target,
      `SELECT pv.participant_id, p.display_name, pv.question_id, pv.version_number,
              CASE WHEN ep.current_version_id = pv.id THEN 1 ELSE 0 END AS is_current,
              pv.created_at
       FROM prediction_versions pv
       JOIN participants p ON p.competition_id = pv.competition_id AND p.participant_id = pv.participant_id
       LEFT JOIN effective_predictions ep
         ON ep.competition_id = pv.competition_id
        AND ep.participant_id = pv.participant_id
        AND ep.question_id = pv.question_id
       WHERE pv.competition_id = ${sqlLiteral(LOCAL_COMPETITION_ID)}
         AND pv.action_kind = 'withdraw'${whereClause}
       ORDER BY pv.created_at ASC;`,
    );
    const result = {
      ok: true,
      competitionId: LOCAL_COMPETITION_ID,
      withdrawnCount: rows.length,
      withdrawn: rows.map((r) => ({
        participantId: r.participant_id,
        displayName: r.display_name,
        questionId: r.question_id,
        versionNumber: Number(r.version_number),
        stillWithdrawn: Number(r.is_current) === 1,
        submittedAt: r.created_at,
      })),
    };
    if (!printJsonOrPretty(result, asJson)) {
      if (rows.length === 0) {
        console.log("No withdrawn predictions recorded for GL27.");
        return;
      }
      for (const r of rows) {
        const state = Number(r.is_current) === 1 ? "currently withdrawn" : "later re-submitted";
        console.log(
          `${r.created_at}  ${r.participant_id.padEnd(8)} ${r.question_id.padEnd(15)} v${r.version_number} (${state})`,
        );
      }
    }
    return;
  }

  if (command === "audit") {
    const verification = verifyLocalAuditChain(sqlitePath, LOCAL_COMPETITION_ID);
    if (!printJsonOrPretty(verification, asJson)) {
      if (verification.valid) {
        console.log(
          `AUDIT CHAIN VALID: ${verification.eventCount} events verified for ${verification.competitionId} (head seq ${verification.headSequence}, hash ${verification.headHash.slice(0, 16)}...).`,
        );
      } else {
        console.error(`AUDIT CHAIN INVALID: ${verification.failureReason}`);
      }
    }
    if (!verification.valid) {
      process.exit(1);
    }
    return;
  }

  if (command === "open") {
    const state = setCompetitionWindow(sqlitePath, "open");
    clearLocalOverlay(paths);
    const result = { ok: true, action: "open", ...state, overlayCleared: true };
    if (!printJsonOrPretty(result, asJson)) {
      console.log(
        `GL27 is now OPEN for local submissions (cutoff: ${state.exclusiveCutoffAt}). Local reveal overlay cleared — refresh the browser to see the live Picks form.`,
      );
    }
    return;
  }

  if (command === "expire") {
    const lock = flags.get("lock") === "true";
    const state = setCompetitionWindow(sqlitePath, "expired", { lock });
    clearLocalOverlay(paths);
    const result = { ok: true, action: "expire", locked: lock, ...state };
    if (!printJsonOrPretty(result, asJson)) {
      console.log(
        `GL27 deadline simulated as EXPIRED (lifecycle=${state.lifecycleState}, cutoff=${state.exclusiveCutoffAt}). New submissions will now receive 409 DEADLINE_PASSED${lock ? " / COMPETITION_NOT_OPEN" : ""}.`,
      );
    }
    return;
  }

  if (command === "reveal") {
    const state = setCompetitionWindow(sqlitePath, "revealed");
    const synced = syncLocalOverlayAndBackups(paths, sqlitePath, {
      mode: "revealed",
      runBackups: flags.get("with-backups") === "true",
    });
    const result = {
      ok: true,
      action: "reveal",
      window: state,
      overlaySeasonPath: synced.overlaySeasonPath,
      standingsCurrent: synced.bridgeSummary.standings_current,
      standingsProjected: synced.bridgeSummary.standings_projected,
      backups: synced.backups,
    };
    if (!printJsonOrPretty(result, asJson)) {
      console.log(
        `GL27 is now REVEALED locally (GET /api/competitions/GL27/predictions enabled + local GL27.json overlay generated via glcore.py).`,
      );
      console.log("Refresh your Mac or iPhone browser to view revealed picks, live markets, and current vs expected standings.");
    }
    return;
  }

  if (command === "settle") {
    const isFinal = flags.get("final") === "true" || flags.get("partial") !== "true";
    const mode = isFinal ? "final" : "settling";
    const state = setCompetitionWindow(sqlitePath, mode);
    const synced = syncLocalOverlayAndBackups(paths, sqlitePath, {
      mode,
      runBackups: true,
    });
    const result = {
      ok: true,
      action: "settle",
      mode,
      window: state,
      overlaySeasonPath: synced.overlaySeasonPath,
      champions: synced.bridgeSummary.champions,
      standingsCurrent: synced.bridgeSummary.standings_current,
      standingsProjected: synced.bridgeSummary.standings_projected,
      backups: synced.backups,
    };
    if (!printJsonOrPretty(result, asJson)) {
      console.log(
        `GL27 simulated as ${mode.toUpperCase()} using real glcore.py scoring.`,
      );
      console.log(`Champions / Leaders: ${(synced.bridgeSummary.champions || []).join(", ") || "(none yet)"}`);
      console.log(`Local overlay updated: ${synced.overlaySeasonPath}`);
      if (synced.backups) {
        console.log(
          `Verified local weekly snapshot (${synced.backups.weekly.verifiedCount} valid) and monthly backup (${synced.backups.monthly.monthlyVerified} monthly, ${synced.backups.monthly.finalVerified} final valid) under ${paths.snapshotsDir}.`,
        );
      }
      console.log("Refresh your Mac or iPhone browser to inspect final standings and category results.");
    }
    return;
  }

  if (command === "backups") {
    const overview = getCompetitionOverview(sqlitePath);
    const lifecycle = overview.competition.lifecycle_state;
    if (lifecycle !== "revealed" && lifecycle !== "settling" && lifecycle !== "final") {
      throw new Error(
        `GL27 is currently '${lifecycle}' (unrevealed). Run '${review ? "npm run review:ctl -- reveal" : "npm run local-phone:reveal"}' first to test revealed snapshots and backups.`,
      );
    }
    const mode = lifecycle === "final" ? "final" : lifecycle === "settling" ? "settling" : "revealed";
    const synced = syncLocalOverlayAndBackups(paths, sqlitePath, {
      mode,
      runBackups: true,
    });
    const result = {
      ok: true,
      action: "backups",
      mode,
      backups: synced.backups,
    };
    if (!printJsonOrPretty(result, asJson)) {
      console.log(
        `Verified local weekly snapshot and monthly backup under ${paths.snapshotsDir}.`,
      );
    }
    return;
  }

  throw new Error(
    `Unknown local-phone command '${command}'. Expected one of: status, stop, reset, inspect, history, withdrawn, audit, open, expire, reveal, settle, backups.`,
  );
}

try {
  main();
} catch (err) {
  console.error(`ERROR: ${err.message}`);
  process.exit(1);
}
