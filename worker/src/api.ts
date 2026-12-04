import { createSelfSelectedParticipantActor, isVerifiedLocalTestRuntime } from "./auth.js";
import { MutationError } from "./errors.js";
import { allowsInvitationOperator, runInvitationOperator } from "./invitation-operator.js";
import {
  INVITATION_HEADER,
  type ResolvedInvitation,
  assertInvitationScope,
  listOwnCurrentPredictions,
  resolveInvitationToken,
} from "./invitations.js";
import { AuditedPredictionService } from "./prediction-service.js";
import type { Env, PredictionAnswer } from "./types.js";
import { validateScopedId } from "./validation.js";

const MAX_REQUEST_BODY_BYTES = 64 * 1024;
const EMAIL_LEAK_GUARD = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;

export const SECURITY_HEADERS: Record<string, string> = {
  "Content-Type": "application/json; charset=utf-8",
  "Cache-Control": "no-store, no-cache, must-revalidate, private",
  "Pragma": "no-cache",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
};

const DEFAULT_ALLOWED_ORIGINS_BY_ENV: Record<string, readonly string[]> = {
  local_test: [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:8787",
    "http://localhost:8787",
    "https://molinagentlemen.us",
  ],
  local_dev: [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:8787",
    "http://localhost:8787",
    "https://molinagentlemen.us",
  ],
  staging: [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:8787",
    "http://localhost:8787",
    "https://molinagentlemen.us",
    "https://www.molinagentlemen.us",
  ],
  production: [
    "https://molinagentlemen.us",
    "https://www.molinagentlemen.us",
  ],
};

export function isPrivateLanIpv4(hostname: string): boolean {
  const parts = hostname.split(".");
  if (parts.length !== 4) return false;
  const octets: number[] = [];
  for (const part of parts) {
    if (!/^(?:0|[1-9]\d{0,2})$/.test(part)) return false;
    const value = Number(part);
    if (!Number.isInteger(value) || value < 0 || value > 255) return false;
    octets.push(value);
  }
  const [a, b] = octets;
  if (a === undefined || b === undefined) return false;
  if (a === 10) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  if (a === 192 && b === 168) return true;
  return false;
}

function isOriginAllowedForEnvironment(origin: string, envName: string): boolean {
  if (!origin || origin === "*") return false;
  let parsed: URL;
  try {
    parsed = new URL(origin);
  } catch {
    return false;
  }
  if (parsed.origin !== origin || parsed.username || parsed.password) {
    return false;
  }
  const isLocalRuntime = envName === "local_dev" || envName === "local_test";
  if (isPrivateLanIpv4(parsed.hostname)) {
    return isLocalRuntime && parsed.protocol === "http:";
  }
  if (envName === "production") {
    return parsed.protocol === "https:";
  }
  return parsed.protocol === "https:" || parsed.protocol === "http:";
}

function parseAllowedOrigins(env: Env): Set<string> {
  const envName = env.ENVIRONMENT ?? "local_dev";
  if (typeof env.ALLOWED_ORIGINS === "string" && env.ALLOWED_ORIGINS.trim().length > 0) {
    const out = new Set<string>();
    for (const part of env.ALLOWED_ORIGINS.split(",")) {
      const origin = part.trim();
      if (isOriginAllowedForEnvironment(origin, envName)) {
        out.add(origin);
      }
    }
    return out;
  }
  return new Set(DEFAULT_ALLOWED_ORIGINS_BY_ENV[envName] ?? DEFAULT_ALLOWED_ORIGINS_BY_ENV.production);
}

function buildCorsHeaders(
  originHeader: string | null,
  isAllowedOrigin: boolean,
): Record<string, string> {
  const headers: Record<string, string> = {
    Vary: "Origin",
  };
  if (originHeader !== null && isAllowedOrigin) {
    headers["Access-Control-Allow-Origin"] = originHeader;
    headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS";
    headers["Access-Control-Allow-Headers"] = `Content-Type, Idempotency-Key, ${INVITATION_HEADER}`;
    headers["Access-Control-Max-Age"] = "600";
  }
  return headers;
}

export function jsonResponse(
  status: number,
  body: unknown,
  extraHeaders?: Record<string, string>,
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      ...SECURITY_HEADERS,
      ...extraHeaders,
    },
  });
}

function sanitizeHttpErrorMessage(err: MutationError): string {
  if (EMAIL_LEAK_GUARD.test(err.message)) {
    return "Request rejected due to invalid input.";
  }
  return err.message;
}

async function parseJsonObjectBody(request: Request): Promise<Record<string, unknown>> {
  const contentType = request.headers.get("Content-Type") ?? "";
  const mediaType = contentType.split(";")[0]?.trim().toLowerCase() ?? "";
  if (mediaType !== "application/json") {
    throw new MutationError(
      "UNSUPPORTED_MEDIA_TYPE",
      "Content-Type must be application/json.",
    );
  }

  const contentLengthHeader = request.headers.get("Content-Length");
  if (contentLengthHeader !== null) {
    const declaredLength = Number(contentLengthHeader);
    if (Number.isFinite(declaredLength) && declaredLength > MAX_REQUEST_BODY_BYTES) {
      throw new MutationError(
        "PAYLOAD_TOO_LARGE",
        "Request payload exceeds the maximum allowed size.",
      );
    }
  }

  const bytes = await request.arrayBuffer();
  if (bytes.byteLength > MAX_REQUEST_BODY_BYTES) {
    throw new MutationError(
      "PAYLOAD_TOO_LARGE",
      "Request payload exceeds the maximum allowed size.",
    );
  }
  if (bytes.byteLength === 0) {
    throw new MutationError("INVALID_INPUT", "Request body must be a JSON object.");
  }

  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: false }).decode(bytes);
  } catch {
    throw new MutationError("INVALID_INPUT", "Request body must be valid UTF-8 JSON.");
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new MutationError("INVALID_INPUT", "Malformed JSON request body.");
  }

  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new MutationError("INVALID_INPUT", "Request body must be a JSON object.");
  }

  return parsed as Record<string, unknown>;
}

function decodePathSegment(segment: string, fieldName: string): string {
  try {
    return validateScopedId(decodeURIComponent(segment), fieldName);
  } catch {
    throw new MutationError("INVALID_INPUT", `Invalid '${fieldName}' path parameter.`);
  }
}

/**
 * Every participant write must carry the contestant's own private invitation
 * token (decision of 2026-12-04, superseding the earlier name-selection fallback).
 * The token is resolved first, before the body is read, so an unauthenticated
 * request learns nothing and costs nothing. A missing, malformed, unknown,
 * revoked or replaced token is `401`, an expired one is `401`, and a token for
 * another competition is `403 INVITATION_MISMATCH`. There is no environment
 * that skips this check: local and staging runtimes mint synthetic invitations.
 */
async function requireInvitationForWrite(
  request: Request,
  env: Env,
  service: AuditedPredictionService,
  competitionId: string,
): Promise<ResolvedInvitation> {
  const rawToken = request.headers.get(INVITATION_HEADER);
  if (rawToken === null || rawToken.trim().length === 0) {
    throw new MutationError(
      "INVITATION_REQUIRED",
      "Picks can only be saved from your private invitation link. Open the link from your invitation email, or contact the commissioner.",
    );
  }
  const invitation = await resolveInvitationToken(env.DB, rawToken.trim(), service.nowIsoUtc());
  if (invitation.competitionId !== competitionId) {
    throw new MutationError(
      "INVITATION_MISMATCH",
      "This invitation link belongs to a different contestant or competition.",
    );
  }
  return invitation;
}

/**
 * Parses and validates a participant write body. The acting participant is the
 * invitation's participant (never a name the caller chose); the body's
 * `participantId` must agree with it.
 */
async function parseParticipantPostBody(
  request: Request,
  invitation: ResolvedInvitation,
) {
  const body = await parseJsonObjectBody(request);
  const participantId = validateScopedId(body.participantId, "participantId");
  assertInvitationScope(invitation, invitation.competitionId, participantId);
  const headerKey = request.headers.get("Idempotency-Key");
  const bodyKey = body.idempotencyKey;
  if (
    headerKey !== null &&
    bodyKey !== undefined &&
    typeof bodyKey === "string" &&
    headerKey.trim() !== bodyKey.trim()
  ) {
    throw new MutationError(
      "INVALID_INPUT",
      "Conflicting Idempotency-Key header and body idempotencyKey.",
    );
  }
  const idempotencyKey = (bodyKey !== undefined ? bodyKey : headerKey) as string;
  const actor = createSelfSelectedParticipantActor({
    participantId: invitation.participantId,
    competitionId: invitation.competitionId,
  });
  return { body, participantId: invitation.participantId, idempotencyKey, actor };
}

const SUBMISSIONS_PAUSED_MESSAGE =
  "Online picks are paused for maintenance. Saved picks are safe; try again later.";

export function submissionsPaused(env: Env): boolean {
  return env.SUBMISSIONS_PAUSED === "true";
}

export async function handleWorkerRequest(
  request: Request,
  env: Env,
  serviceOverride?: AuditedPredictionService,
): Promise<Response> {
  const allowedOrigins = parseAllowedOrigins(env);
  const rawOrigin = request.headers.get("Origin");
  const originHeader = rawOrigin !== null ? rawOrigin.trim() : null;
  const isAllowedOrigin = originHeader !== null && allowedOrigins.has(originHeader);
  const corsHeaders = buildCorsHeaders(originHeader, isAllowedOrigin);

  if (env.ENVIRONMENT === "local_test" && !isVerifiedLocalTestRuntime()) {
    return jsonResponse(
      500,
      {
        error: "MISCONFIGURED_ENVIRONMENT",
        message: "local_test environment is prohibited outside the verified test harness.",
      },
      corsHeaders,
    );
  }

  const url = new URL(request.url);
  const pathname = url.pathname;
  const method = request.method.toUpperCase();

  // GL-16: deployed environments are HTTPS-only. Safe reads are redirected with the
  // same method; anything else is refused rather than silently upgraded.
  const deployed = env.ENVIRONMENT === "production" || env.ENVIRONMENT === "staging";
  if (deployed && url.protocol === "http:") {
    if (method === "GET" || method === "HEAD") {
      const secure = new URL(url.toString());
      secure.protocol = "https:";
      return new Response(null, {
        status: 308,
        headers: { Location: secure.toString(), "Cache-Control": "no-store" },
      });
    }
    return jsonResponse(
      403,
      { error: "HTTPS_REQUIRED", message: "This service only accepts HTTPS requests." },
      corsHeaders,
    );
  }
  const invitationOperator = pathname === "/api/operator/invitations";
  if (invitationOperator && !allowsInvitationOperator(request, env)) {
    return jsonResponse(404, { error: "NOT_FOUND", message: "Route not found." });
  }

  if (method === "OPTIONS") {
    if (originHeader !== null && !isAllowedOrigin) {
      return jsonResponse(
        403,
        {
          error: "FORBIDDEN_ORIGIN",
          message: "Origin is not allowed.",
        },
        corsHeaders,
      );
    }
    return new Response(null, {
      status: 204,
      headers: {
        ...SECURITY_HEADERS,
        ...corsHeaders,
      },
    });
  }

  if (
    (method === "POST" || method === "PUT" || method === "PATCH" || method === "DELETE") &&
    originHeader !== null &&
    !isAllowedOrigin
  ) {
    return jsonResponse(
      403,
      {
        error: "FORBIDDEN_ORIGIN",
        message: "Cross-origin write from disallowed origin rejected.",
      },
      corsHeaders,
    );
  }

  if (method === "GET" && pathname === "/health") {
    return jsonResponse(
      200,
      {
        status: "ok",
        service: "gentlemens-lunch-worker",
        phase: "phase-3-simplified",
        publicSubmissionsEnabled: !submissionsPaused(env),
        adminApiEnabled: false,
      },
      corsHeaders,
    );
  }

  if (pathname === "/api/admin" || pathname.startsWith("/api/admin/")) {
    return jsonResponse(
      403,
      {
        error: "ADMIN_API_DISABLED",
        message: "Administrative operations are restricted to authenticated CLI/Cloudflare operators.",
      },
      corsHeaders,
    );
  }

  const service =
    serviceOverride ??
    new AuditedPredictionService({
      db: env.DB,
      environment: env.ENVIRONMENT ?? "local_dev",
    });

  try {
    if (invitationOperator) {
      const command = await parseJsonObjectBody(request);
      const result = await runInvitationOperator(command, env, service);
      return jsonResponse(result.status, result.body);
    }

    if (method === "GET" && pathname === "/api/competitions") {
      const competitions = await service.listPublicCompetitions();
      const listed = submissionsPaused(env)
        ? competitions.map((c) => ({ ...c, acceptingSubmissions: false, submissionsPaused: true }))
        : competitions;
      return jsonResponse(200, { competitions: listed }, corsHeaders);
    }

    if (method === "POST" && pathname === "/api/invitations/resolve" && submissionsPaused(env)) {
      // During an incident (including a database restore) private links stay frozen too.
      return jsonResponse(503, { error: "SUBMISSIONS_PAUSED", message: SUBMISSIONS_PAUSED_MESSAGE },
        { ...corsHeaders, "Retry-After": "3600" });
    }

    if (method === "POST" && pathname === "/api/invitations/resolve") {
      const token = request.headers.get(INVITATION_HEADER);
      const invitation = await resolveInvitationToken(env.DB, token, service.nowIsoUtc());
      const predictions = await listOwnCurrentPredictions(env.DB, invitation);
      return jsonResponse(
        200,
        {
          invitation: {
            competitionId: invitation.competitionId,
            participantId: invitation.participantId,
            displayName: invitation.displayName,
            expiresAt: invitation.expiresAt,
          },
          predictions,
        },
        corsHeaders,
      );
    }

    const segments = pathname.split("/").filter((s) => s.length > 0);
    if (segments.length >= 3 && segments[0] === "api" && segments[1] === "competitions") {
      const competitionId = decodePathSegment(segments[2]!, "competitionId");

      if (method === "GET" && segments.length === 3) {
        const detail = await service.getPublicCompetitionDetail(competitionId);
        if (submissionsPaused(env)) {
          return jsonResponse(200, {
            ...detail,
            competition: { ...detail.competition, acceptingSubmissions: false, submissionsPaused: true },
            questions: detail.questions.map((q) => ({ ...q, acceptingSubmissions: false })),
          }, corsHeaders);
        }
        return jsonResponse(200, detail, corsHeaders);
      }

      // GL-08: the server-side stop applies to every client, including stale cached pages.
      if (method === "POST" && submissionsPaused(env)) {
        return jsonResponse(
          503,
          { error: "SUBMISSIONS_PAUSED", message: SUBMISSIONS_PAUSED_MESSAGE },
          { ...corsHeaders, "Retry-After": "3600" },
        );
      }

      if (method === "GET" && segments.length === 4 && segments[3] === "predictions") {
        const participantFilter = url.searchParams.get("participantId");
        const revealed = await service.listPublicRevealedPredictions(
          competitionId,
          participantFilter,
        );
        return jsonResponse(200, revealed, corsHeaders);
      }

      if (method === "GET" && segments.length === 4 && segments[3] === "results") {
        const results = await service.getPublicHistoricalResults(competitionId);
        return jsonResponse(200, results, corsHeaders);
      }

      if (method === "POST" && segments.length === 4 && segments[3] === "predictions") {
        const invitation = await requireInvitationForWrite(request, env, service, competitionId);
        const { body, participantId, idempotencyKey, actor } = await parseParticipantPostBody(
          request,
          invitation,
        );
        const result = await service.submitSelfSelectedPrediction(actor, {
          competitionId,
          participantId,
          questionId: body.questionId as string,
          ...(body.expectedVersion !== undefined
            ? { expectedVersion: body.expectedVersion as number }
            : {}),
          answer: body.answer as PredictionAnswer,
          idempotencyKey,
        });
        return jsonResponse(result.status === "committed" ? 201 : 200, result, corsHeaders);
      }

      if (method === "POST" && segments.length === 4 && segments[3] === "submissions") {
        const invitation = await requireInvitationForWrite(request, env, service, competitionId);
        const { body, participantId, idempotencyKey, actor } = await parseParticipantPostBody(
          request,
          invitation,
        );
        const result = await service.submitSelfSelectedBatch(actor, {
          competitionId,
          participantId,
          idempotencyKey,
          submissions: body.submissions as Array<{ questionId: string; answer: PredictionAnswer }>,
        });
        return jsonResponse(result.status === "committed" ? 201 : 200, result, corsHeaders);
      }

      if (
        method === "POST" &&
        segments.length === 5 &&
        segments[3] === "predictions" &&
        segments[4] === "withdraw"
      ) {
        const invitation = await requireInvitationForWrite(request, env, service, competitionId);
        const { body, participantId, idempotencyKey, actor } = await parseParticipantPostBody(
          request,
          invitation,
        );
        const result = await service.withdrawSelfSelectedPrediction(actor, {
          competitionId,
          participantId,
          questionId: body.questionId as string,
          ...(body.expectedVersion !== undefined
            ? { expectedVersion: body.expectedVersion as number }
            : {}),
          idempotencyKey,
        });
        return jsonResponse(result.status === "committed" ? 201 : 200, result, corsHeaders);
      }
    }

    if (
      method === "POST" ||
      method === "PUT" ||
      method === "PATCH" ||
      method === "DELETE"
    ) {
      return jsonResponse(
        401,
        {
          error: "UNAUTHENTICATED",
          message: "Unrecognized write endpoint; operation rejected.",
        },
        corsHeaders,
      );
    }

    return jsonResponse(
      404,
      {
        error: "NOT_FOUND",
        message: "Route not found.",
      },
      corsHeaders,
    );
  } catch (err) {
    if (err instanceof MutationError) {
      return jsonResponse(
        err.httpStatus,
        {
          error: err.code,
          message: sanitizeHttpErrorMessage(err),
        },
        corsHeaders,
      );
    }
    return jsonResponse(
      500,
      {
        error: "INTERNAL_ERROR",
        message: "An unexpected internal error occurred.",
      },
      corsHeaders,
    );
  }
}
