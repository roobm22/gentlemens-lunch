import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import worker, { runHourlyDispatch, validateConfig } from "../src/index.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SCHEDULER_DIR = path.resolve(__dirname, "..");

const BASE_ENV = Object.freeze({
  GITHUB_OWNER: "roobm22",
  GITHUB_REPO: "gentlemens-lunch",
  GITHUB_WORKFLOW: "refresh-and-deploy.yml",
  GITHUB_REF: "main",
  DISPATCH_MODE: "hourly",
  MIN_DISPATCH_INTERVAL_MINUTES: "45",
  GITHUB_DISPATCH_TOKEN: "github_pat_synthetic_test_token_do_not_leak",
});

const NOW_MS = Date.parse("2026-12-13T18:17:00.000Z");

function jsonResponse(status, body) {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function captureLogger() {
  const entries = [];
  return {
    entries,
    log: (line) => entries.push(String(line)),
  };
}

describe("hourly-scheduler config validation", () => {
  it("accepts valid config", () => {
    const cfg = validateConfig(BASE_ENV);
    assert.equal(cfg.owner, "roobm22");
    assert.equal(cfg.repo, "gentlemens-lunch");
    assert.equal(cfg.workflow, "refresh-and-deploy.yml");
    assert.equal(cfg.ref, "main");
    assert.equal(cfg.mode, "hourly");
    assert.equal(cfg.minIntervalMinutes, 45);
  });

  it("rejects non-main ref and non-hourly mode before any network call", async () => {
    let called = false;
    const fakeFetch = async () => {
      called = true;
      return jsonResponse(200, {});
    };

    await assert.rejects(
      runHourlyDispatch({ ...BASE_ENV, GITHUB_REF: "feat/other" }, { fetch: fakeFetch, nowMs: NOW_MS }),
      /GITHUB_REF must be 'main'/,
    );
    await assert.rejects(
      runHourlyDispatch({ ...BASE_ENV, DISPATCH_MODE: "daily" }, { fetch: fakeFetch, nowMs: NOW_MS }),
      /DISPATCH_MODE must be 'hourly'/,
    );
    await assert.rejects(
      runHourlyDispatch({ ...BASE_ENV, GITHUB_DISPATCH_TOKEN: "   " }, { fetch: fakeFetch, nowMs: NOW_MS }),
      /MISSING_SECRET/,
    );
    await assert.rejects(
      runHourlyDispatch({ ...BASE_ENV, GITHUB_WORKFLOW: "../bad.yml" }, { fetch: fakeFetch, nowMs: NOW_MS }),
      /GITHUB_WORKFLOW/,
    );
    assert.equal(called, false);
  });
});

describe("hourly-scheduler dispatch flow", () => {
  it("verifies default branch, checks runs, and dispatches hourly mode on main with manual redirects", async () => {
    const requests = [];
    const logger = captureLogger();

    const fakeFetch = async (url, init) => {
      requests.push({ url, init });
      if (url === "https://api.github.com/repos/roobm22/gentlemens-lunch") {
        return jsonResponse(200, { default_branch: "main" });
      }
      if (url.includes("/actions/workflows/refresh-and-deploy.yml/runs?")) {
        return jsonResponse(200, {
          workflow_runs: [
            {
              id: 1001,
              event: "push",
              status: "completed",
              conclusion: "success",
              created_at: "2026-12-13T18:10:00.000Z", // push does not fetch prices, must not block hourly
            },
            {
              id: 1002,
              event: "workflow_dispatch",
              status: "completed",
              conclusion: "skipped",
              created_at: "2026-12-13T18:05:00.000Z", // skipped run must not block hourly
            },
            {
              id: 1003,
              event: "schedule",
              status: "completed",
              conclusion: "success",
              created_at: "2026-12-13T17:17:00.000Z", // 60 minutes ago -> outside 45-min dedupe window
            },
          ],
        });
      }
      if (url === "https://api.github.com/repos/roobm22/gentlemens-lunch/actions/workflows/refresh-and-deploy.yml/dispatches") {
        return new Response(null, { status: 204 });
      }
      throw new Error(`Unexpected URL: ${url}`);
    };

    const result = await runHourlyDispatch(BASE_ENV, {
      fetch: fakeFetch,
      nowMs: NOW_MS,
      logger,
      cron: "17 * * * *",
    });

    assert.equal(result.action, "dispatched");
    assert.equal(result.status, 204);
    assert.equal(requests.length, 3);
    for (const req of requests) {
      assert.equal(req.init.redirect, "manual");
      assert.equal(req.init.headers.Authorization, `Bearer ${BASE_ENV.GITHUB_DISPATCH_TOKEN}`);
    }
    assert.equal(requests[2].init.method, "POST");
    assert.deepEqual(JSON.parse(requests[2].init.body), {
      ref: "main",
      inputs: { mode: "hourly" },
    });
    assert.equal(logger.entries.length, 1);
    assert.ok(!logger.entries[0].includes(BASE_ENV.GITHUB_DISPATCH_TOKEN));
  });

  it("skips dispatch when any run on main is already active (queued/in_progress)", async () => {
    const requests = [];
    const logger = captureLogger();

    const fakeFetch = async (url) => {
      requests.push(url);
      if (url.endsWith("/repos/roobm22/gentlemens-lunch")) {
        return jsonResponse(200, { default_branch: "main" });
      }
      return jsonResponse(200, {
        workflow_runs: [
          {
            id: 2001,
            event: "schedule",
            status: "queued",
            conclusion: null,
            created_at: "2026-12-13T18:16:00.000Z",
          },
        ],
      });
    };

    const result = await runHourlyDispatch(BASE_ENV, { fetch: fakeFetch, nowMs: NOW_MS, logger });
    assert.equal(result.action, "skipped");
    assert.equal(result.reason, "active_run");
    assert.equal(result.activeRunId, 2001);
    assert.equal(requests.length, 2); // never called /dispatches
  });

  it("skips dispatch when a recent scheduled or dispatched run started within dedupe window", async () => {
    const requests = [];
    const logger = captureLogger();

    const fakeFetch = async (url) => {
      requests.push(url);
      if (url.endsWith("/repos/roobm22/gentlemens-lunch")) {
        return jsonResponse(200, { default_branch: "main" });
      }
      return jsonResponse(200, {
        workflow_runs: [
          {
            id: 3001,
            event: "schedule",
            status: "completed",
            conclusion: "success",
            created_at: "2026-12-13T17:50:00.000Z", // 27 minutes ago (< 45)
          },
        ],
      });
    };

    const result = await runHourlyDispatch(BASE_ENV, { fetch: fakeFetch, nowMs: NOW_MS, logger });
    assert.equal(result.action, "skipped");
    assert.equal(result.reason, "recent_run");
    assert.equal(result.recentRunId, 3001);
    assert.equal(requests.length, 2);
  });

  it("fails closed when repository default_branch does not match main", async () => {
    const requests = [];
    const fakeFetch = async (url) => {
      requests.push(url);
      return jsonResponse(200, { default_branch: "master" });
    };

    await assert.rejects(
      runHourlyDispatch(BASE_ENV, { fetch: fakeFetch, nowMs: NOW_MS }),
      /DEFAULT_BRANCH_MISMATCH/,
    );
    assert.equal(requests.length, 1);
  });

  it("refuses 3xx redirects so the token is never forwarded", async () => {
    const fakeFetch = async () => new Response(null, { status: 302, headers: { Location: "https://evil.example/" } });

    await assert.rejects(
      runHourlyDispatch(BASE_ENV, { fetch: fakeFetch, nowMs: NOW_MS }),
      /GITHUB_REDIRECT_REFUSED/,
    );
  });

  it("propagates sanitized errors on 401/403/422/500 without leaking the token", async () => {
    for (const status of [401, 403, 422, 500]) {
      const fakeFetch = async (url) => {
        if (url.endsWith("/repos/roobm22/gentlemens-lunch")) {
          return jsonResponse(200, { default_branch: "main" });
        }
        if (url.includes("/runs?")) {
          return jsonResponse(200, { workflow_runs: [] });
        }
        return jsonResponse(status, { message: "Forbidden or invalid dispatch" });
      };

      await assert.rejects(
        runHourlyDispatch(BASE_ENV, { fetch: fakeFetch, nowMs: NOW_MS }),
        (err) => {
          assert.match(err.message, new RegExp(`GITHUB_DISPATCH_FAILED: HTTP ${status}`));
          assert.ok(!err.message.includes(BASE_ENV.GITHUB_DISPATCH_TOKEN));
          return true;
        },
      );
    }
  });

  it("refuses HTTP fetch requests with 404 and no-store", async () => {
    const resp = await worker.fetch();
    assert.equal(resp.status, 404);
    assert.equal(resp.headers.get("Cache-Control"), "no-store");
  });
});

describe("hourly-scheduler wrangler.jsonc isolation checks", () => {
  it("declares no routes, no D1 bindings, no workers.dev, and no credentials", () => {
    const raw = fs.readFileSync(path.join(SCHEDULER_DIR, "wrangler.jsonc"), "utf8");
    const stripped = raw.replace(/^\s*\/\/.*$/gm, "");
    const cfg = JSON.parse(stripped);

    assert.equal(cfg.name, "gentlemens-lunch-hourly-scheduler");
    assert.equal(cfg.workers_dev, false);
    assert.equal(cfg.preview_urls, false);
    assert.equal(cfg.routes, undefined);
    assert.equal(cfg.d1_databases, undefined);
    assert.equal(cfg.kv_namespaces, undefined);
    assert.equal(cfg.r2_buckets, undefined);
    assert.deepEqual(cfg.triggers, { crons: ["17 * * * *"] });
    assert.equal(cfg.vars.GITHUB_OWNER, "roobm22");
    assert.equal(cfg.vars.GITHUB_REPO, "gentlemens-lunch");
    assert.equal(cfg.vars.GITHUB_WORKFLOW, "refresh-and-deploy.yml");
    assert.equal(cfg.vars.GITHUB_REF, "main");
    assert.equal(cfg.vars.DISPATCH_MODE, "hourly");
    assert.equal(cfg.vars.GITHUB_DISPATCH_TOKEN, undefined);
    assert.ok(!/gh[pousr]_|github_pat_/i.test(raw));
  });
});
