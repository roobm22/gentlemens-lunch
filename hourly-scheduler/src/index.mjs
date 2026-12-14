/**
 * Isolated Cloudflare Scheduled Worker for Gentlemen's Lunch hourly price refreshes (#102).
 *
 * Isolation & safety boundaries:
 * - Zero D1, KV, R2, Resend, or submission secrets/bindings; no public HTTP routes.
 * - Only dispatches `mode=hourly` on the verified default branch (`main`).
 * - The workflow (`refresh-and-deploy.yml`) enforces `vars.PHASE6_HOURLY_PRICES == 'true'`
 *   as an execution-time kill switch and never commits on hourly dispatches.
 * - Uses manual redirect handling so the GitHub token is never forwarded on 3xx redirects.
 * - Avoids duplicate runs by skipping dispatch whenever a workflow run is already active
 *   or a non-skipped/non-cancelled scheduled/dispatched run started within the dedupe window.
 */

const GITHUB_API_BASE = "https://api.github.com";
const GITHUB_API_VERSION = "2022-11-28";
const USER_AGENT = "gentlemens-lunch-hourly-scheduler/1.0";
const DEFAULT_REQUEST_TIMEOUT_MS = 10_000;
const DEFAULT_MIN_INTERVAL_MINUTES = 45;
const MAX_MIN_INTERVAL_MINUTES = 180;

const ALLOWED_REF = "main";
const ALLOWED_MODE = "hourly";
const ACTIVE_STATUSES = new Set(["queued", "in_progress", "waiting", "requested", "pending"]);
const REFRESH_EVENTS = new Set(["schedule", "workflow_dispatch"]);
const IGNORED_RECENT_CONCLUSIONS = new Set(["skipped", "cancelled"]);

const OWNER_RE = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/;
const REPO_RE = /^[A-Za-z0-9._-]{1,100}$/;
const WORKFLOW_RE = /^[A-Za-z0-9._-]{1,100}\.ya?ml$/;

function sanitizeSegment(text) {
  return String(text ?? "")
    .replace(/[\r\n\t]+/g, " ")
    .trim()
    .slice(0, 160);
}

export function validateConfig(env) {
  const owner = String(env?.GITHUB_OWNER ?? "").trim();
  const repo = String(env?.GITHUB_REPO ?? "").trim();
  const workflow = String(env?.GITHUB_WORKFLOW ?? "").trim();
  const ref = String(env?.GITHUB_REF ?? "").trim();
  const mode = String(env?.DISPATCH_MODE ?? "").trim();
  const token = String(env?.GITHUB_DISPATCH_TOKEN ?? "").trim();

  if (!OWNER_RE.test(owner)) {
    throw new Error("INVALID_CONFIG: GITHUB_OWNER is missing or invalid.");
  }
  if (!REPO_RE.test(repo)) {
    throw new Error("INVALID_CONFIG: GITHUB_REPO is missing or invalid.");
  }
  if (!WORKFLOW_RE.test(workflow)) {
    throw new Error("INVALID_CONFIG: GITHUB_WORKFLOW must be a valid .yml/.yaml filename.");
  }
  if (ref !== ALLOWED_REF) {
    throw new Error(`INVALID_CONFIG: GITHUB_REF must be '${ALLOWED_REF}'.`);
  }
  if (mode !== ALLOWED_MODE) {
    throw new Error(`INVALID_CONFIG: DISPATCH_MODE must be '${ALLOWED_MODE}'.`);
  }
  if (!token) {
    throw new Error("MISSING_SECRET: GITHUB_DISPATCH_TOKEN is not configured.");
  }

  let minIntervalMinutes = DEFAULT_MIN_INTERVAL_MINUTES;
  if (env?.MIN_DISPATCH_INTERVAL_MINUTES !== undefined && String(env.MIN_DISPATCH_INTERVAL_MINUTES).trim() !== "") {
    const parsed = Number(env.MIN_DISPATCH_INTERVAL_MINUTES);
    if (!Number.isFinite(parsed) || parsed < 0 || parsed > MAX_MIN_INTERVAL_MINUTES) {
      throw new Error(
        `INVALID_CONFIG: MIN_DISPATCH_INTERVAL_MINUTES must be between 0 and ${MAX_MIN_INTERVAL_MINUTES}.`,
      );
    }
    minIntervalMinutes = parsed;
  }

  return { owner, repo, workflow, ref, mode, token, minIntervalMinutes };
}

function githubHeaders(token, hasJsonBody = false) {
  const headers = {
    Accept: "application/vnd.github+json",
    Authorization: `Bearer ${token}`,
    "User-Agent": USER_AGENT,
    "X-GitHub-Api-Version": GITHUB_API_VERSION,
  };
  if (hasJsonBody) {
    headers["Content-Type"] = "application/json";
  }
  return headers;
}

async function githubFetch(fetchImpl, url, { method, token, body, timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS }) {
  const init = {
    method,
    headers: githubHeaders(token, body !== undefined),
    redirect: "manual",
  };
  if (body !== undefined) {
    init.body = JSON.stringify(body);
  }
  if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
    init.signal = AbortSignal.timeout(timeoutMs);
  }

  let response;
  try {
    response = await fetchImpl(url, init);
  } catch (err) {
    const name = sanitizeSegment(err?.name || "FetchError");
    throw new Error(`GITHUB_NETWORK_ERROR: ${method} request failed (${name}).`);
  }

  if (response.status >= 300 && response.status < 400) {
    throw new Error(`GITHUB_REDIRECT_REFUSED: ${method} received unexpected redirect HTTP ${response.status}.`);
  }
  return response;
}

async function readSanitizedErrorMessage(response) {
  try {
    const data = await response.json();
    if (data && typeof data.message === "string") {
      return sanitizeSegment(data.message);
    }
  } catch {
    // Ignore parse errors; status code alone is sufficient.
  }
  return "";
}

export async function runHourlyDispatch(env, options = {}) {
  const fetchImpl = options.fetch ?? fetch;
  const nowMs = options.nowMs ?? Date.now();
  const logger = options.logger ?? console;
  const cron = sanitizeSegment(options.cron ?? "");

  const config = validateConfig(env);
  const { owner, repo, workflow, ref, mode, token, minIntervalMinutes } = config;
  const repoSlug = `${owner}/${repo}`;

  // 1. Verify the repository's default branch matches GITHUB_REF ('main').
  const repoUrl = `${GITHUB_API_BASE}/repos/${owner}/${repo}`;
  const repoResp = await githubFetch(fetchImpl, repoUrl, { method: "GET", token });
  if (repoResp.status !== 200) {
    const detail = await readSanitizedErrorMessage(repoResp);
    throw new Error(
      `GITHUB_REPO_CHECK_FAILED: HTTP ${repoResp.status}${detail ? ` (${detail})` : ""}`,
    );
  }
  let repoData;
  try {
    repoData = await repoResp.json();
  } catch {
    throw new Error("GITHUB_REPO_CHECK_FAILED: invalid JSON payload.");
  }
  if (repoData?.default_branch !== ref) {
    throw new Error(
      `DEFAULT_BRANCH_MISMATCH: expected '${ref}', repository reports '${sanitizeSegment(repoData?.default_branch)}'.`,
    );
  }

  // 2. Check recent workflow runs on main to prevent duplicate runs or displacing a queued daily run.
  const runsUrl = `${GITHUB_API_BASE}/repos/${owner}/${repo}/actions/workflows/${encodeURIComponent(workflow)}/runs?branch=${encodeURIComponent(ref)}&per_page=10`;
  const runsResp = await githubFetch(fetchImpl, runsUrl, { method: "GET", token });
  if (runsResp.status !== 200) {
    const detail = await readSanitizedErrorMessage(runsResp);
    throw new Error(
      `GITHUB_RUNS_CHECK_FAILED: HTTP ${runsResp.status}${detail ? ` (${detail})` : ""}`,
    );
  }
  let runsData;
  try {
    runsData = await runsResp.json();
  } catch {
    throw new Error("GITHUB_RUNS_CHECK_FAILED: invalid JSON payload.");
  }
  const runs = Array.isArray(runsData?.workflow_runs) ? runsData.workflow_runs : [];

  const activeRun = runs.find((run) => ACTIVE_STATUSES.has(String(run?.status ?? "")));
  if (activeRun) {
    const outcome = {
      service: "gentlemens-lunch-hourly-scheduler",
      cron,
      repo: repoSlug,
      workflow,
      ref,
      mode,
      action: "skipped",
      reason: "active_run",
      activeRunId: activeRun.id ?? null,
      activeStatus: sanitizeSegment(activeRun.status),
      activeEvent: sanitizeSegment(activeRun.event),
    };
    logger.log(JSON.stringify(outcome));
    return outcome;
  }

  if (minIntervalMinutes > 0) {
    const minIntervalMs = minIntervalMinutes * 60_000;
    for (const run of runs) {
      const event = String(run?.event ?? "");
      const conclusion = String(run?.conclusion ?? "");
      if (!REFRESH_EVENTS.has(event) || IGNORED_RECENT_CONCLUSIONS.has(conclusion)) {
        continue;
      }
      const createdMs = Date.parse(String(run?.created_at ?? ""));
      if (!Number.isFinite(createdMs)) {
        continue;
      }
      const ageMs = nowMs - createdMs;
      if (ageMs >= 0 && ageMs < minIntervalMs) {
        const outcome = {
          service: "gentlemens-lunch-hourly-scheduler",
          cron,
          repo: repoSlug,
          workflow,
          ref,
          mode,
          action: "skipped",
          reason: "recent_run",
          recentRunId: run.id ?? null,
          recentEvent: sanitizeSegment(event),
          recentCreatedAt: sanitizeSegment(run.created_at),
          ageMinutes: Math.round((ageMs / 60_000) * 10) / 10,
        };
        logger.log(JSON.stringify(outcome));
        return outcome;
      }
    }
  }

  // 3. Dispatch the workflow in hourly mode on the verified default branch.
  const dispatchUrl = `${GITHUB_API_BASE}/repos/${owner}/${repo}/actions/workflows/${encodeURIComponent(workflow)}/dispatches`;
  const dispatchResp = await githubFetch(fetchImpl, dispatchUrl, {
    method: "POST",
    token,
    body: { ref, inputs: { mode } },
  });
  if (dispatchResp.status !== 204) {
    const detail = await readSanitizedErrorMessage(dispatchResp);
    throw new Error(
      `GITHUB_DISPATCH_FAILED: HTTP ${dispatchResp.status}${detail ? ` (${detail})` : ""}`,
    );
  }

  const outcome = {
    service: "gentlemens-lunch-hourly-scheduler",
    cron,
    repo: repoSlug,
    workflow,
    ref,
    mode,
    action: "dispatched",
    status: 204,
  };
  logger.log(JSON.stringify(outcome));
  return outcome;
}

export default {
  async fetch() {
    return new Response("Not Found", {
      status: 404,
      headers: {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
      },
    });
  },

  async scheduled(controller, env) {
    await runHourlyDispatch(env, { cron: controller?.cron ?? "" });
  },
};
