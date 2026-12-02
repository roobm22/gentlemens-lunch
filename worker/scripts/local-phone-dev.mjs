#!/usr/bin/env node
import { execFile, execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { REPO_ROOT, WORKER_DIR, parseCliArgs } from "./_db-cli.mjs";
import {
  DEFAULT_API_PORT,
  DEFAULT_WEB_PORT,
  REVIEW_STATE_DIR,
  WRANGLER_CLI,
  assertStrictlyLocalOnly,
  ensureLocalPhoneDb,
  findAvailablePort,
  getCompetitionOverview,
  getLocalPhonePaths,
  isProcessAlive,
  readRuntimeState,
  resolveLanIp,
  sanitizedLocalChildEnv,
} from "./_local-phone-lib.mjs";

const SITE_DIR = path.join(REPO_ROOT, "site");
const OVERLAY_ALLOWED_PATHS = new Set(["/data/GL27.json", "/data/index.json"]);

function prepareReview() {
  const major = Number(process.versions.node.split(".")[0]);
  if (major < 22 || major % 2) throw new Error("Install Node.js 22 or 24 LTS to run the review.");
  for (const [command, args, hint] of [
    ["python3", ["-c", "import sys; from zoneinfo import ZoneInfo; assert sys.version_info >= (3, 10); ZoneInfo('America/New_York')"], "Install Python 3.10 or newer and system time zone data."],
    ["sqlite3", ["-json", ":memory:", "SELECT 1"], "Install the SQLite 3.38 or newer command-line tool."],
  ]) {
    try {
      execFileSync(command, args, { stdio: "ignore" });
    } catch {
      throw new Error(hint);
    }
  }

  const npm = process.env.npm_execpath;
  if (!npm) throw new Error("Start the reviewer environment with npm run review.");
  const lockfile = path.join(WORKER_DIR, "package-lock.json");
  const stamp = path.join(WORKER_DIR, "node_modules", ".review-lock");
  const fingerprint = createHash("sha256").update(fs.readFileSync(lockfile))
    .update(`${process.platform}/${process.arch}/${major}`).digest("hex");
  if (fs.existsSync(WRANGLER_CLI) && fs.existsSync(stamp) && fs.readFileSync(stamp, "utf8") === fingerprint) return;
  console.log("Installing locked project dependencies (first run or dependency update)...");
  execFileSync(process.execPath, [npm, "ci", "--include=dev", "--no-audit", "--no-fund"], {
    cwd: WORKER_DIR, stdio: "inherit", env: sanitizedLocalChildEnv(),
  });
  fs.writeFileSync(stamp, fingerprint);
}

function openReviewBrowser(url) {
  const command = process.platform === "darwin" ? "open" : "xdg-open";
  execFile(command, [url], { timeout: 5000 }, (error) => {
    if (error) console.log("Open the Local URL above in your browser.");
  });
}

const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".ico": "image/x-icon",
  ".webp": "image/webp",
  ".txt": "text/plain; charset=utf-8",
};

function parsePositivePort(raw, flagName, fallback) {
  if (raw === undefined) return fallback;
  const num = Number(raw);
  if (!Number.isInteger(num) || num < 1024 || num > 65535) {
    throw new Error(`Invalid --${flagName} '${raw}': expected integer port between 1024 and 65535.`);
  }
  return num;
}

function createStaticSiteServer(paths) {
  return http.createServer((req, res) => {
    const method = (req.method || "GET").toUpperCase();
    if (method !== "GET" && method !== "HEAD") {
      res.writeHead(405, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Method Not Allowed");
      return;
    }

    let pathname;
    try {
      const parsed = new URL(req.url || "/", "http://127.0.0.1");
      pathname = decodeURIComponent(parsed.pathname);
    } catch {
      res.writeHead(400, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Bad Request");
      return;
    }

    if (pathname === "/" || pathname === "") {
      pathname = "/index.html";
    }

    let targetFile = null;
    if (OVERLAY_ALLOWED_PATHS.has(pathname)) {
      const overlayCandidate = path.resolve(
        paths.overlayDir,
        pathname.replace(/^\/+/, ""),
      );
      if (
        overlayCandidate.startsWith(paths.overlayDir + path.sep) &&
        fs.existsSync(overlayCandidate) &&
        fs.statSync(overlayCandidate).isFile()
      ) {
        targetFile = overlayCandidate;
      }
    }

    if (!targetFile) {
      const siteCandidate = path.resolve(SITE_DIR, pathname.replace(/^\/+/, ""));
      if (!siteCandidate.startsWith(SITE_DIR + path.sep)) {
        res.writeHead(403, { "Content-Type": "text/plain; charset=utf-8" });
        res.end("Forbidden");
        return;
      }
      if (fs.existsSync(siteCandidate) && fs.statSync(siteCandidate).isDirectory()) {
        const indexCandidate = path.join(siteCandidate, "index.html");
        if (fs.existsSync(indexCandidate) && fs.statSync(indexCandidate).isFile()) {
          targetFile = indexCandidate;
        }
      } else if (fs.existsSync(siteCandidate) && fs.statSync(siteCandidate).isFile()) {
        targetFile = siteCandidate;
      }
    }

    if (!targetFile) {
      res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Not Found");
      return;
    }

    const ext = path.extname(targetFile).toLowerCase();
    const contentType = MIME_TYPES[ext] || "application/octet-stream";
    const headers = {
      "Content-Type": contentType,
      "Cache-Control": "no-store, no-cache, must-revalidate",
      Pragma: "no-cache",
      "X-Content-Type-Options": "nosniff",
    };

    if (method === "HEAD") {
      res.writeHead(200, headers);
      res.end();
      return;
    }

    try {
      const data = fs.readFileSync(targetFile);
      res.writeHead(200, { ...headers, "Content-Length": String(data.byteLength) });
      res.end(data);
    } catch {
      res.writeHead(500, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Internal Server Error");
    }
  });
}

async function waitForHttpReady(url, timeoutMs = 20000, isChildExited) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (isChildExited && isChildExited()) {
      throw new Error("Local Worker process exited before becoming ready.");
    }
    try {
      const res = await fetch(url, { method: "GET" });
      if (res.ok) return;
    } catch {
      // retry until timeout
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for ${url} after ${timeoutMs}ms.`);
}

function killProcessTree(child) {
  if (!child || child.exitCode !== null || child.killed) return;
  try {
    if (process.platform !== "win32" && child.pid) {
      process.kill(-child.pid, "SIGTERM");
    } else {
      child.kill("SIGTERM");
    }
  } catch {
    // ignore if already gone
  }
  setTimeout(() => {
    try {
      if (child.exitCode === null) {
        if (process.platform !== "win32" && child.pid) {
          process.kill(-child.pid, "SIGKILL");
        } else {
          child.kill("SIGKILL");
        }
      }
    } catch {
      // ignore
    }
  }, 2500).unref();
}

async function main() {
  const rawArgv = process.argv.slice(2);
  assertStrictlyLocalOnly(rawArgv);
  const { flags } = parseCliArgs(rawArgv);

  const review = rawArgv.includes("--review=true");
  if (review && !["darwin", "linux"].includes(process.platform)) {
    throw new Error("Use macOS or Linux (including WSL2) for npm run review.");
  }
  const paths = getLocalPhonePaths(review ? REVIEW_STATE_DIR : flags.get("state-dir"));
  const existing = readRuntimeState(paths);
  if (existing && isProcessAlive(existing.pid)) {
    console.error(
      `Local phone test environment is already running (PID ${existing.pid}).\n` +
        `Desktop URL: ${existing.desktopUrl}\n` +
        `iPhone URL:  ${existing.phoneUrl || "(no LAN IP detected)"}\n` +
        `Stop it first with: ${review ? "npm run review:ctl -- stop" : "npm run local-phone:stop"}`,
    );
    process.exit(1);
  }

  const preferredWebPort = parsePositivePort(flags.get("web-port"), "web-port", DEFAULT_WEB_PORT);
  const preferredApiPort = parsePositivePort(flags.get("api-port"), "api-port", DEFAULT_API_PORT);
  const useLan = !review || flags.get("lan") === "true" || flags.has("lan-ip");
  const { selected: lanChoice, all: allLanIps } = useLan
    ? resolveLanIp(flags.get("lan-ip")) : { selected: null, all: [] };
  const bindHost = lanChoice || !review ? "0.0.0.0" : "127.0.0.1";

  if (review) prepareReview();
  console.log("Initializing local-only Gentlemen's Lunch test environment...");
  const { sqlitePath, initializedNow } = ensureLocalPhoneDb(paths, { forceReset: false });
  const overview = getCompetitionOverview(sqlitePath);
  const reviewEnvFile = path.join(paths.stateDir, "review.env");
  // Wrangler's Node bootstrap requires this file to exist and skips .dev.vars
  // when a specific env file is supplied.
  if (review) fs.writeFileSync(reviewEnvFile, "", { mode: 0o600 });

  const webPort = await findAvailablePort(preferredWebPort, bindHost);
  const apiPort = await findAvailablePort(
    preferredApiPort === webPort ? preferredApiPort + 1 : preferredApiPort,
    bindHost,
  );

  const allowedOrigins = [
    `http://127.0.0.1:${webPort}`,
    `http://localhost:${webPort}`,
  ];
  if (lanChoice) {
    allowedOrigins.push(`http://${lanChoice.address}:${webPort}`);
  }
  const allowedOriginsCsv = allowedOrigins.join(",");

  const desktopUrl = `http://127.0.0.1:${webPort}/?api=http://127.0.0.1:${apiPort}#picks/GL27`;
  const phoneUrl = lanChoice
    ? `http://${lanChoice.address}:${webPort}/?api=http://${lanChoice.address}:${apiPort}#picks/GL27`
    : null;

  const staticServer = createStaticSiteServer(paths);
  await new Promise((resolve, reject) => {
    staticServer.once("error", reject);
    staticServer.listen(webPort, bindHost, () => resolve());
  });

  let workerExited = false;
  let workerOutput = "";

  const workerChild = spawn(
    process.execPath,
    [
      WRANGLER_CLI,
      "dev",
      "--local",
      "--ip",
      bindHost,
      "--port",
      String(apiPort),
      "--persist-to",
      paths.d1Dir,
      ...(review ? ["--env-file", reviewEnvFile] : []),
      "--var",
      "ENVIRONMENT:local_dev",
      "--var",
      `ALLOWED_ORIGINS:${allowedOriginsCsv}`,
      "--show-interactive-dev-session=false",
    ],
    {
      cwd: WORKER_DIR,
      env: sanitizedLocalChildEnv({
        X_LOCAL_EXPLORER: "false",
        X_LOCAL_OBSERVABILITY: "false",
        ...(review ? {
          CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV: "false",
          CLOUDFLARE_INCLUDE_PROCESS_ENV: "false",
        } : {}),
      }),
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
    },
  );

  const verbose = flags.get("verbose") === "true";
  workerChild.stdout.on("data", (chunk) => {
    const text = chunk.toString("utf8");
    workerOutput += text;
    if (workerOutput.length > 8000) workerOutput = workerOutput.slice(-8000);
    if (verbose) process.stdout.write(`[worker] ${text}`);
  });
  workerChild.stderr.on("data", (chunk) => {
    const text = chunk.toString("utf8");
    workerOutput += text;
    if (workerOutput.length > 8000) workerOutput = workerOutput.slice(-8000);
    if (verbose) process.stderr.write(`[worker] ${text}`);
  });
  workerChild.on("exit", () => {
    workerExited = true;
  });

  let shuttingDown = false;
  function cleanupAndExit(exitCode = 0) {
    if (shuttingDown) return;
    shuttingDown = true;
    console.log("\nStopping local-phone website and Worker...");
    killProcessTree(workerChild);
    staticServer.close(() => {
      try {
        const current = readRuntimeState(paths);
        if (current && current.pid === process.pid) {
          fs.rmSync(paths.runtimeFile, { force: true });
        }
      } catch {
        // ignore
      }
      console.log("Local-phone environment stopped cleanly. Synthetic submissions were preserved.");
      process.exit(exitCode);
    });
    setTimeout(() => process.exit(exitCode), 3500).unref();
  }

  process.on("SIGINT", () => cleanupAndExit(0));
  process.on("SIGTERM", () => cleanupAndExit(0));

  try {
    await waitForHttpReady(
      `http://127.0.0.1:${apiPort}/health`,
      25000,
      () => workerExited,
    );
    await waitForHttpReady(`http://127.0.0.1:${webPort}/`, 5000);
  } catch (err) {
    killProcessTree(workerChild);
    staticServer.close();
    console.error(`Failed to start local-phone environment: ${err.message}`);
    if (workerOutput.trim()) {
      console.error("\nWorker startup output:\n" + workerOutput.trim());
    }
    process.exit(1);
  }

  workerChild.on("exit", (code, signal) => {
    if (!shuttingDown) {
      console.error(
        `\nLocal Worker exited unexpectedly (code=${code}, signal=${signal}). Shutting down static server.`,
      );
      cleanupAndExit(1);
    }
  });

  const runtimeState = {
    pid: process.pid,
    workerPid: workerChild.pid ?? null,
    startedAt: new Date().toISOString(),
    initializedNow,
    stateDir: paths.stateDir,
    sqlitePath,
    webPort,
    apiPort,
    lanIp: lanChoice ? lanChoice.address : null,
    lanInterface: lanChoice ? lanChoice.interface : null,
    allowedOrigins,
    desktopUrl,
    phoneUrl,
  };
  fs.writeFileSync(paths.runtimeFile, `${JSON.stringify(runtimeState, null, 2)}\n`, "utf8");

  const altIps = allLanIps.filter((item) => !lanChoice || item.address !== lanChoice.address);
  console.log("");
  console.log("========================================================================");
  console.log("  Gentlemen's Lunch — Local Website & iPhone Testing (local_dev only)");
  console.log("========================================================================");
  console.log(
    `  Database:    ${initializedNow ? "Freshly initialized (GL16-GL26 + synthetic GL27)" : "Existing local DB preserved"}`,
  );
  console.log(
    `  GL27 State:  ${overview.competition.lifecycle_state} | ${overview.counts.active_participants} contestants | ${overview.counts.question_count} questions | ${overview.counts.active_predictions} active picks`,
  );
  console.log(`  CORS Allow:  ${allowedOrigins.join(", ")}`);
  console.log("");
  console.log(`  ${review ? "Local" : "Mac"} URL:   ${desktopUrl}`);
  if (phoneUrl) {
    console.log(`  iPhone URL:  ${phoneUrl}`);
    console.log(`               (Detected private LAN IP ${lanChoice.address} on ${lanChoice.interface})`);
  } else {
    console.log(review
      ? "  iPhone URL:  Start with npm run review -- --lan to enable trusted Wi-Fi access."
      : "  iPhone URL:  (No private Wi-Fi/LAN IP detected; pass --lan-ip <private-ip>)");
  }
  if (altIps.length > 0) {
    console.log(
      `  Other LAN:   ${altIps.map((i) => `${i.address} (${i.interface})`).join(", ")} (use --lan-ip <ip> to switch)`,
    );
  }
  console.log("");
  if (review) {
    console.log("  Status: npm run review:ctl -- status");
    console.log("  Private email preview: npm run review:invite -- --player jack");
    console.log("  See REVIEW_GUIDE.md for lifecycle commands. Press Ctrl+C to stop.");
    if (flags.get("no-browser") !== "true") openReviewBrowser(desktopUrl);
    return;
  }
  console.log("  Controls (run in another terminal):");
  console.log("    npm run local-phone:status      # Show URLs, state, and counts");
  console.log("    npm run local-phone:invite -- --player jack  # Create a private local preview");
  console.log("    npm run local-phone:inspect     # View active synthetic predictions");
  console.log("    npm run local-phone:history     # View revision history");
  console.log("    npm run local-phone:withdrawn   # View withdrawn predictions");
  console.log("    npm run local-phone:audit       # Verify SHA-256 audit chain");
  console.log("    npm run local-phone:open        # Reopen GL27 submission window");
  console.log("    npm run local-phone:expire      # Simulate expired deadline");
  console.log("    npm run local-phone:reveal      # Simulate reveal + standings overlay");
  console.log("    npm run local-phone:settle      # Simulate full results + backups");
  console.log("    npm run local-phone:reset -- --confirm  # Wipe & reseed local DB");
  console.log("    npm run local-phone:stop        # Stop cleanly (or press Ctrl+C)");
  console.log("========================================================================");
  console.log("Press Ctrl+C to stop both services cleanly.");
}

main().catch((err) => {
  console.error(`ERROR: ${err.message}`);
  process.exit(1);
});
