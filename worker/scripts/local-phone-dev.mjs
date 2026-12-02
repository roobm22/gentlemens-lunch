#!/usr/bin/env node
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { REPO_ROOT, WORKER_DIR, parseCliArgs } from "./_db-cli.mjs";
import {
  DEFAULT_API_PORT,
  DEFAULT_WEB_PORT,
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

  const paths = getLocalPhonePaths(flags.get("state-dir"));
  const existing = readRuntimeState(paths);
  if (existing && isProcessAlive(existing.pid)) {
    console.error(
      `Local phone test environment is already running (PID ${existing.pid}).\n` +
        `Desktop URL: ${existing.desktopUrl}\n` +
        `iPhone URL:  ${existing.phoneUrl || "(no LAN IP detected)"}\n` +
        `Stop it first with: npm run local-phone:stop`,
    );
    process.exit(1);
  }

  const preferredWebPort = parsePositivePort(flags.get("web-port"), "web-port", DEFAULT_WEB_PORT);
  const preferredApiPort = parsePositivePort(flags.get("api-port"), "api-port", DEFAULT_API_PORT);
  const { selected: lanChoice, all: allLanIps } = resolveLanIp(flags.get("lan-ip"));

  console.log("Initializing local-only Gentlemen's Lunch test environment...");
  const { sqlitePath, initializedNow } = ensureLocalPhoneDb(paths, { forceReset: false });
  const overview = getCompetitionOverview(sqlitePath);

  const webPort = await findAvailablePort(preferredWebPort, "0.0.0.0");
  const apiPort = await findAvailablePort(
    preferredApiPort === webPort ? preferredApiPort + 1 : preferredApiPort,
    "0.0.0.0",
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
    staticServer.listen(webPort, "0.0.0.0", () => resolve());
  });

  const npxCmd = process.platform === "win32" ? "npx.cmd" : "npx";
  let workerExited = false;
  let workerOutput = "";

  const workerChild = spawn(
    npxCmd,
    [
      "wrangler",
      "dev",
      "--local",
      "--ip",
      "0.0.0.0",
      "--port",
      String(apiPort),
      "--persist-to",
      paths.d1Dir,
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
  console.log(`  Mac URL:     ${desktopUrl}`);
  if (phoneUrl) {
    console.log(`  iPhone URL:  ${phoneUrl}`);
    console.log(`               (Detected private LAN IP ${lanChoice.address} on ${lanChoice.interface})`);
  } else {
    console.log("  iPhone URL:  (No private Wi-Fi/LAN IP detected; pass --lan-ip <private-ip>)");
  }
  if (altIps.length > 0) {
    console.log(
      `  Other LAN:   ${altIps.map((i) => `${i.address} (${i.interface})`).join(", ")} (use --lan-ip <ip> to switch)`,
    );
  }
  console.log("");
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
