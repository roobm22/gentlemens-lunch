#!/usr/bin/env node
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { REPO_ROOT, WORKER_DIR } from "./_db-cli.mjs";
import {
  assertStrictlyLocalOnly,
  createLocalInvitation,
  detectMacLanIps,
  findMiniflareSqlitePath,
  getLocalPhonePaths,
  findAvailablePort,
  isPrivateLanIpv4,
  resolveLanIp,
  sanitizedLocalChildEnv,
} from "./_local-phone-lib.mjs";

const CTL_SCRIPT = path.join(WORKER_DIR, "scripts", "local-phone-ctl.mjs");
const DEV_SCRIPT = path.join(WORKER_DIR, "scripts", "local-phone-dev.mjs");
const INVITE_SCRIPT = path.join(WORKER_DIR, "scripts", "local-phone-invite.mjs");

function runCtl(args, stateDir, expectFail = false) {
  try {
    const stdout = execFileSync(
      process.execPath,
      [CTL_SCRIPT, ...args, "--state-dir", stateDir],
      {
        cwd: WORKER_DIR,
        env: sanitizedLocalChildEnv(),
        encoding: "utf8",
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    if (expectFail) {
      throw new Error(`Expected local-phone-ctl to fail for args: ${args.join(" ")}`);
    }
    return stdout;
  } catch (err) {
    if (!expectFail) {
      throw new Error(
        `local-phone-ctl failed (${args.join(" ")}): ${err.stderr || err.message}`,
      );
    }
    return `${err.stdout || ""}\n${err.stderr || ""}`;
  }
}

async function waitForFile(filePath, timeoutMs = 30000, isExited) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (isExited && isExited()) {
      throw new Error("local-phone-dev exited before becoming ready.");
    }
    if (fs.existsSync(filePath)) {
      return JSON.parse(fs.readFileSync(filePath, "utf8"));
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for ${filePath}`);
}

async function waitForExit(child, timeoutMs = 10000) {
  if (child.exitCode !== null) return child.exitCode;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new Error("Timed out waiting for local-phone-dev to exit cleanly.")),
      timeoutMs,
    );
    child.once("exit", (code) => {
      clearTimeout(timer);
      resolve(code);
    });
  });
}

function buildAll23Answers() {
  return [
    { questionId: "cfp", answer: { kind: "text", value: "Ohio State" } },
    { questionId: "super_bowl", answer: { kind: "text", value: "Buffalo Bills" } },
    { questionId: "sb_coin_flip", answer: { kind: "text", value: "Heads" } },
    { questionId: "march_madness", answer: { kind: "text", value: "Duke" } },
    { questionId: "masters", answer: { kind: "text", value: "Scottie Scheffler" } },
    { questionId: "ucl", answer: { kind: "text", value: "Arsenal" } },
    { questionId: "stanley_cup", answer: { kind: "text", value: "Colorado Avalanche" } },
    { questionId: "nba", answer: { kind: "text", value: "Oklahoma City Thunder" } },
    { questionId: "wimbledon", answer: { kind: "text", value: "Carlos Alcaraz" } },
    { questionId: "ryder_cup", answer: { kind: "text", value: "USA" } },
    { questionId: "world_series", answer: { kind: "text", value: "Los Angeles Dodgers" } },
    { questionId: "sp500", answer: { kind: "number", value: 6250 } },
    { questionId: "gold", answer: { kind: "number", value: 2950 } },
    { questionId: "oil", answer: { kind: "number", value: 71.5 } },
    { questionId: "bitcoin", answer: { kind: "number", value: 115000 } },
    { questionId: "aapl", answer: { kind: "number", value: 265 } },
    { questionId: "spcx", answer: { kind: "number", value: 420 } },
    { questionId: "ant", answer: { kind: "number", value: 195 } },
    { questionId: "nvda", answer: { kind: "number", value: 175 } },
    {
      questionId: "mag7",
      answer: { kind: "ranking", order: ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"] },
    },
    { questionId: "fed_rate", answer: { kind: "number", value: 4.25 } },
    { questionId: "mlb_opening", answer: { kind: "date", value: "2027-03-25" } },
    { questionId: "scotus", answer: { kind: "text", value: "No" } },
  ];
}

async function main() {
  // 1. Unit checks: RFC-1918 LAN IP validation & interface prioritization
  assert.equal(isPrivateLanIpv4("10.0.0.1"), true);
  assert.equal(isPrivateLanIpv4("172.16.4.8"), true);
  assert.equal(isPrivateLanIpv4("172.31.255.1"), true);
  assert.equal(isPrivateLanIpv4("192.168.0.56"), true);
  assert.equal(isPrivateLanIpv4("100.121.42.3"), false);
  assert.equal(isPrivateLanIpv4("169.254.10.20"), false);
  assert.equal(isPrivateLanIpv4("127.0.0.1"), false);
  assert.equal(isPrivateLanIpv4("8.8.8.8"), false);

  const mockIfaces = {
    lo0: [{ address: "127.0.0.1", family: "IPv4", internal: true }],
    utun0: [{ address: "100.121.42.3", family: "IPv4", internal: false }],
    en1: [{ address: "192.168.0.83", family: "IPv4", internal: false }],
    en0: [{ address: "192.168.0.56", family: "IPv4", internal: false }],
    awdl0: [{ address: "10.0.0.9", family: "IPv4", internal: false }],
  };
  const detected = detectMacLanIps(mockIfaces);
  assert.equal(detected.length, 2);
  assert.equal(detected[0].address, "192.168.0.56");
  assert.equal(detected[1].address, "192.168.0.83");
  assert.throws(() => resolveLanIp("8.8.8.8", mockIfaces), /RFC-1918/);
  assert.throws(() => resolveLanIp("100.64.1.2", mockIfaces), /RFC-1918/);

  // 2. Strict local-only guard checks
  assert.throws(() => assertStrictlyLocalOnly(["--target", "production"]), /REFUSED/);
  assert.throws(() => assertStrictlyLocalOnly(["--target=staging"]), /REFUSED/);
  assert.throws(() => assertStrictlyLocalOnly(["--remote"]), /REFUSED/);
  assert.throws(() => assertStrictlyLocalOnly(["--env", "production"]), /REFUSED/);

  const tempStateDir = fs.mkdtempSync(path.join(os.tmpdir(), "gl-local-phone-test-"));
  let devProc = null;
  // The simulation must never write the tracked season file; snapshot it to compare later.
  // (Its contents depend on the real season state, e.g. GL27 is revealed since 2026-12-09.)
  const trackedGl27Path = path.join(REPO_ROOT, "site", "data", "GL27.json");
  const trackedGl27Before = fs.readFileSync(trackedGl27Path, "utf8");
  const trackedGl27Status = JSON.parse(trackedGl27Before).season.status;

  try {
    // 3. CLI guards: refuse production/staging and refuse reset without --confirm
    const prodRefusal = runCtl(["status", "--target", "production"], tempStateDir, true);
    assert(prodRefusal.includes("REFUSED"), prodRefusal);

    const stagingRefusal = runCtl(["open", "--target=staging"], tempStateDir, true);
    assert(stagingRefusal.includes("REFUSED"), stagingRefusal);

    const resetRefusal = runCtl(["reset"], tempStateDir, true);
    assert(resetRefusal.includes("--confirm"), resetRefusal);

    // 4. Launch one-command local-phone-dev runner against isolated temp state dir
    const webPort = await findAvailablePort(18100, "0.0.0.0");
    const apiPort = await findAvailablePort(18200, "0.0.0.0");
    const realLan = detectMacLanIps()[0]?.address ?? null;
    const lanIp = realLan || "192.168.1.50";
    const lanOrigin = `http://${lanIp}:${webPort}`;

    let devExited = false;
    let devLogs = "";
    const startRunner = async () => {
      devExited = false;
      devLogs = "";
      const child = spawn(
        process.execPath,
        [
          DEV_SCRIPT,
          "--state-dir",
          tempStateDir,
          "--web-port",
          String(webPort),
          "--api-port",
          String(apiPort),
          "--lan-ip",
          lanIp,
        ],
        {
          cwd: WORKER_DIR,
          env: sanitizedLocalChildEnv(),
          stdio: ["ignore", "pipe", "pipe"],
        },
      );
      child.stdout.on("data", (d) => {
        devLogs += d.toString("utf8");
      });
      child.stderr.on("data", (d) => {
        devLogs += d.toString("utf8");
      });
      child.on("exit", () => {
        devExited = true;
      });
      const runtime = await waitForFile(
        path.join(tempStateDir, "runtime.json"),
        30000,
        () => devExited,
      ).catch((err) => {
        throw new Error(`${err.message}\nRunner output:\n${devLogs}`);
      });
      return { child, runtime };
    };

    const run1 = await startRunner();
    devProc = run1.child;
    assert.equal(run1.runtime.webPort, webPort);
    assert.equal(run1.runtime.apiPort, apiPort);
    assert.equal(run1.runtime.lanIp, lanIp);
    assert(run1.runtime.allowedOrigins.includes(lanOrigin));
    assert(!run1.runtime.allowedOrigins.includes("*"));

    // 5. Verify health, CORS, static site, GL27 roster/questions, and historical redactions
    const healthRes = await fetch(`http://127.0.0.1:${apiPort}/health`);
    assert.equal(healthRes.status, 200);
    const healthJson = await healthRes.json();
    assert.equal(healthJson.status, "ok");
    assert.equal(healthJson.publicSubmissionsEnabled, true);

    const lanOpt = await fetch(`http://127.0.0.1:${apiPort}/api/competitions/GL27`, {
      method: "OPTIONS",
      headers: { Origin: lanOrigin },
    });
    assert.equal(lanOpt.status, 204);
    assert.equal(lanOpt.headers.get("access-control-allow-origin"), lanOrigin);

    const evilOpt = await fetch(`http://127.0.0.1:${apiPort}/api/competitions/GL27`, {
      method: "OPTIONS",
      headers: { Origin: "https://evil.example" },
    });
    assert.equal(evilOpt.status, 403);
    assert.equal(evilOpt.headers.get("access-control-allow-origin"), null);

    const compRes = await fetch(`http://127.0.0.1:${apiPort}/api/competitions/GL27`, {
      headers: { Origin: lanOrigin },
    });
    assert.equal(compRes.status, 200);
    const compRaw = await compRes.text();
    assert(!compRaw.includes("@"), "Public competition detail must never expose emails.");
    const compJson = JSON.parse(compRaw);
    assert.equal(compJson.competition.acceptingSubmissions, true);
    assert.equal(compJson.roster.length, 9);
    assert.equal(compJson.questions.length, 23);

    // Static site checks (including GL21 privacy redaction & live LAN fetch if host has real LAN IP)
    const siteBase = realLan ? `http://${realLan}:${webPort}` : `http://127.0.0.1:${webPort}`;
    const apiBase = realLan ? `http://${realLan}:${apiPort}` : `http://127.0.0.1:${apiPort}`;

    const explorer = await fetch(`http://127.0.0.1:${apiPort}/cdn-cgi/local/explorer/api`);
    assert.equal(explorer.status, 404, "Wrangler Explorer must be disabled for a LAN runner.");

    if (realLan) {
      const inviteCli = (...args) => execFileSync(
        process.execPath, [INVITE_SCRIPT, ...args, "--state-dir", tempStateDir],
        { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] },
      );
      assert.throws(() => inviteCli("--player", "mike", "--send-test"), /restricted to Jack/);
      assert.throws(() => inviteCli("--player", "jack", "--remote"), /strictly local-only/);
      const result = inviteCli("--player", "jack");
      const id = result.match(/Local invitation ID: ([a-z0-9-]+)/)?.[1];
      assert(id, "The command should return an invitation ID.");
      assert.throws(() => inviteCli("--review", "--player", "jack", "--send-test"), /delivery is simulated/);
      assert.throws(() => inviteCli("--review", "--player", "robert", "--send-test"), /approve the exact local preview/i);
      assert.throws(() => inviteCli("--player", "jack", "--send-test", "--id", id), /approve the exact local preview/i);
      assert.throws(() => inviteCli("--player", "jack", "--send-test", "--id", "unknown", "--confirm"), /review a current local invitation/i);
      const file = path.join(tempStateDir, "invitations", `${id}.html`);
      assert.equal(fs.statSync(file).mode & 0o777, 0o600);
      const preview = fs.readFileSync(file, "utf8");
      assert(preview.includes("Make Your Picks") && preview.includes("Eastern time (ET)"));
      const href = preview.match(/href="([^"]+)"/)?.[1];
      assert(href, "The email preview should have a private link.");
      const link = new URL(href);
      assert(link.origin === siteBase && link.searchParams.get("api") === apiBase, "Wrong LAN address or ports.");
      const token = link.hash.split("/").at(-1);
      assert(token?.length === 43 && !result.includes(token), "The token should only appear in the preview.");
      const scanner = await fetch(link);
      assert.equal(scanner.status, 200);
      const resolve = () => fetch(`${apiBase}/api/invitations/resolve`, {
        method: "POST", headers: { Origin: siteBase, "X-GL-Invitation": token },
      });
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const response = await resolve();
        assert.equal(response.status, 200);
        const entry = await response.json();
        assert.equal(entry.invitation.participantId, "jack");
        assert.equal(entry.predictions.length, 0);
      }
      inviteCli("revoke", "--id", id);
      assert.equal((await resolve()).status, 401);
      assert(!fs.existsSync(file));
    }

    const indexHtmlRes = await fetch(`${siteBase}/`);
    assert.equal(indexHtmlRes.status, 200);
    const gl21Res = await fetch(`${siteBase}/data/GL21.json`);
    assert.equal(gl21Res.status, 200);
    const gl21Json = await gl21Res.json();
    const gl21Redacted = gl21Json.categories.find((c) => c.result?.value_redacted_for_privacy);
    assert(gl21Redacted, "GL21 historical privacy redaction must remain intact.");

    // Every participant write requires the contestant's own private invitation (2026-12-04).
    // The local test mints synthetic invitations in its disposable database; name selection is gone.
    const sqlitePath = findMiniflareSqlitePath(getLocalPhonePaths(tempStateDir).d1Dir);
    assert(sqlitePath, "The local database should exist.");
    const invitationExpiry = compJson.competition.exclusiveCutoffAt;
    const tokens = Object.fromEntries(
      ["mike", "robert", "jack"].map((pid) => [pid, createLocalInvitation(sqlitePath, pid, invitationExpiry).token]),
    );
    const writeHeaders = (pid, extra = {}) => ({
      Origin: lanOrigin,
      "Content-Type": "application/json",
      ...(pid ? { "X-GL-Invitation": tokens[pid] } : {}),
      ...extra,
    });
    const tokenless = await fetch(`${apiBase}/api/competitions/GL27/submissions`, {
      method: "POST",
      headers: writeHeaders(null),
      body: JSON.stringify({ participantId: "mike", idempotencyKey: "local-phone-no-token", submissions: buildAll23Answers() }),
    });
    assert.equal(tokenless.status, 401);
    assert.equal((await tokenless.json()).error, "INVITATION_REQUIRED");
    const wrongPerson = await fetch(`${apiBase}/api/competitions/GL27/submissions`, {
      method: "POST",
      headers: writeHeaders("jack"),
      body: JSON.stringify({ participantId: "mike", idempotencyKey: "local-phone-wrong-token", submissions: buildAll23Answers() }),
    });
    assert.equal(wrongPerson.status, 403);
    assert.equal((await wrongPerson.json()).error, "INVITATION_MISMATCH");
    assert.equal(
      JSON.parse(runCtl(["inspect", "--json"], tempStateDir)).activeCount ?? 0,
      0,
      "Rejected writes must store nothing.",
    );

    // 6. Submit full 23 predictions for mike + duplicate replay + confidentiality before reveal
    const batchPayload = {
      participantId: "mike",
      idempotencyKey: "local-phone-mike-full-1",
      submissions: buildAll23Answers(),
    };
    const subRes = await fetch(`${apiBase}/api/competitions/GL27/submissions`, {
      method: "POST",
      headers: writeHeaders("mike", { "Idempotency-Key": "local-phone-mike-full-1" }),
      body: JSON.stringify(batchPayload),
    });
    assert.equal(subRes.status, 201);

    const replayRes = await fetch(`${apiBase}/api/competitions/GL27/submissions`, {
      method: "POST",
      headers: writeHeaders("mike", { "Idempotency-Key": "local-phone-mike-full-1" }),
      body: JSON.stringify(batchPayload),
    });
    assert.equal(replayRes.status, 200);
    assert.equal((await replayRes.json()).status, "replayed");

    // Pre-reveal confidentiality
    const preReveal = await fetch(`${apiBase}/api/competitions/GL27/predictions`, {
      headers: { Origin: lanOrigin },
    });
    assert.equal(preReveal.status, 403);
    assert.equal((await preReveal.json()).error, "PREDICTIONS_HIDDEN");

    // Submit one pick for robert so we can test withdrawal without waiting extra cooldown cycles
    const robSub = await fetch(`${apiBase}/api/competitions/GL27/predictions`, {
      method: "POST",
      headers: writeHeaders("robert"),
      body: JSON.stringify({
        participantId: "robert",
        questionId: "scotus",
        answer: { kind: "text", value: "Yes" },
        idempotencyKey: "local-phone-robert-scotus-v1",
      }),
    });
    assert.equal(robSub.status, 201);

    // Wait just over the 3s rapid duplicate window, then revise mike's sp500 and withdraw robert's scotus
    await new Promise((r) => setTimeout(r, 3200));

    const reviseRes = await fetch(`${apiBase}/api/competitions/GL27/predictions`, {
      method: "POST",
      headers: writeHeaders("mike"),
      body: JSON.stringify({
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 6425 },
        idempotencyKey: "local-phone-mike-sp500-v2",
      }),
    });
    assert.equal(reviseRes.status, 201);

    const withdrawRes = await fetch(`${apiBase}/api/competitions/GL27/predictions/withdraw`, {
      method: "POST",
      headers: writeHeaders("robert"),
      body: JSON.stringify({
        participantId: "robert",
        questionId: "scotus",
        idempotencyKey: "local-phone-robert-scotus-wd",
      }),
    });
    assert.equal(withdrawRes.status, 201);

    // 7. Test inspection, history, withdrawn, and audit CLI controls
    const inspectOut = JSON.parse(runCtl(["inspect", "--player", "mike", "--json"], tempStateDir));
    assert.equal(inspectOut.activeCount, 23);
    const sp500Pick = inspectOut.predictions.find((p) => p.questionId === "sp500");
    assert.deepEqual(sp500Pick.answer, { kind: "number", value: 6425 });
    assert.equal(sp500Pick.versionNumber, 2);

    const histOut = JSON.parse(
      runCtl(["history", "--player", "mike", "--question", "sp500", "--json"], tempStateDir),
    );
    assert.equal(histOut.versionCount, 2);
    assert.equal(histOut.versions[0].actionKind, "submit");
    assert.equal(histOut.versions[1].actionKind, "revise");

    const wdOut = JSON.parse(runCtl(["withdrawn", "--json"], tempStateDir));
    assert.equal(wdOut.withdrawnCount, 1);
    assert.equal(wdOut.withdrawn[0].participantId, "robert");
    assert.equal(wdOut.withdrawn[0].questionId, "scotus");

    const auditOut = JSON.parse(runCtl(["audit", "--json"], tempStateDir));
    assert.equal(auditOut.valid, true);
    assert.equal(auditOut.eventCount, 26);

    // 8. Clean shutdown + restart persistence check
    runCtl(["stop", "--json"], tempStateDir);
    await waitForExit(devProc);
    devProc = null;
    assert.equal(fs.existsSync(path.join(tempStateDir, "runtime.json")), false);

    const run2 = await startRunner();
    devProc = run2.child;
    assert.equal(run2.runtime.initializedNow, false, "Restart must preserve local DB.");
    const inspectAfterRestart = JSON.parse(
      runCtl(["inspect", "--player", "mike", "--json"], tempStateDir),
    );
    assert.equal(inspectAfterRestart.activeCount, 23);

    // 9. Simulate expired deadline -> verify 409 DEADLINE_PASSED on live Worker
    runCtl(["expire", "--json"], tempStateDir);
    const lateRes = await fetch(`${apiBase}/api/competitions/GL27/predictions`, {
      method: "POST",
      headers: writeHeaders("jack"),
      body: JSON.stringify({
        participantId: "jack",
        questionId: "scotus",
        answer: { kind: "text", value: "Yes" },
        idempotencyKey: "local-phone-jack-late",
      }),
    });
    assert.equal(lateRes.status, 409);
    assert.equal((await lateRes.json()).error, "DEADLINE_PASSED");

    // 10. Simulate reveal -> verify API reveal + local overlay GL27.json via glcore.py
    const revealOut = JSON.parse(runCtl(["reveal", "--json"], tempStateDir));
    assert.equal(revealOut.ok, true);
    const revealedApi = await fetch(`${apiBase}/api/competitions/GL27/predictions`, {
      headers: { Origin: lanOrigin },
    });
    assert.equal(revealedApi.status, 200);
    const revealedApiJson = await revealedApi.json();
    assert.equal(revealedApiJson.predictions.length, 23);

    const overlaySeasonRes = await fetch(`${siteBase}/data/GL27.json`);
    assert.equal(overlaySeasonRes.status, 200);
    const overlaySeasonJson = await overlaySeasonRes.json();
    assert.equal(overlaySeasonJson.season.status, "revealed");
    assert(overlaySeasonJson.standings_projected.length === 9);

    // Verify tracked site/data/GL27.json remained completely untouched
    assert.equal(fs.readFileSync(trackedGl27Path, "utf8"), trackedGl27Before);

    // 11. Simulate final settlement + weekly snapshot + monthly backup verification
    const settleOut = JSON.parse(runCtl(["settle", "--final", "--json"], tempStateDir));
    assert.equal(settleOut.ok, true);
    assert.equal(settleOut.mode, "final");
    assert.equal(settleOut.backups.weekly.verifiedCount, 1);
    assert.equal(settleOut.backups.monthly.monthlyVerified, 1);

    // 12. Reopen window -> overlay cleared & submissions accepted again
    runCtl(["open", "--json"], tempStateDir);
    const reopenedRes = await fetch(`${siteBase}/data/GL27.json`);
    assert.equal((await reopenedRes.json()).season.status, trackedGl27Status);

    // 13. Stop cleanly and run confirmed reset -> back to 0 active picks
    runCtl(["stop", "--json"], tempStateDir);
    await waitForExit(devProc);
    devProc = null;

    const resetOut = JSON.parse(runCtl(["reset", "--confirm", "--json"], tempStateDir));
    assert.equal(resetOut.ok, true);
    assert.equal(resetOut.counts.active_predictions, 0);
    assert.equal(resetOut.counts.active_participants, 9);
    assert.equal(resetOut.counts.question_count, 23);

    console.log(
      JSON.stringify(
        {
          ok: true,
          testedLiveLanIp: realLan,
          checks: [
            "rfc1918-lan-validation",
            "staging-production-refusal",
            "reset-confirm-guard",
            "one-command-startup-cors-and-disabled-explorer",
            ...(realLan ? ["private-email-preview-lan-link-reuse-and-revocation"] : []),
          "tokenless-and-wrong-contestant-writes-refused",
          "full-23-question-submit-replay-revise-withdraw",
            "inspect-history-withdrawn-audit-cli",
            "restart-persistence",
            "expired-deadline-409",
            "reveal-overlay-and-glcore-standings",
            "final-settlement-and-local-backups",
            "clean-shutdown-and-confirmed-reset",
          ],
        },
        null,
        2,
      ),
    );
  } finally {
    if (devProc && devProc.exitCode === null) {
      try {
        runCtl(["stop", "--json"], tempStateDir, true);
        await waitForExit(devProc, 5000);
      } catch {
        try {
          devProc.kill("SIGKILL");
        } catch {
          // ignore
        }
      }
    }
    fs.rmSync(tempStateDir, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
