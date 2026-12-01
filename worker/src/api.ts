import { createSelfSelectedParticipantActor, isVerifiedLocalTestRuntime } from "./auth.js";
import { MutationError } from "./errors.js";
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
};

export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: SECURITY_HEADERS,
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

async function parseParticipantPostBody(
  request: Request,
  competitionId: string,
) {
  const body = await parseJsonObjectBody(request);
  const participantId = validateScopedId(body.participantId, "participantId");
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
  const actor = createSelfSelectedParticipantActor({ participantId, competitionId });
  return { body, participantId, idempotencyKey, actor };
}

export async function handleWorkerRequest(
  request: Request,
  env: Env,
  serviceOverride?: AuditedPredictionService,
): Promise<Response> {
  if (env.ENVIRONMENT === "local_test" && !isVerifiedLocalTestRuntime()) {
    return jsonResponse(500, {
      error: "MISCONFIGURED_ENVIRONMENT",
      message: "local_test environment is prohibited outside the verified test harness.",
    });
  }

  const url = new URL(request.url);
  const pathname = url.pathname;
  const method = request.method.toUpperCase();

  if (method === "GET" && pathname === "/health") {
    return jsonResponse(200, {
      status: "ok",
      service: "gentlemens-lunch-worker",
      phase: "phase-3-simplified",
      publicSubmissionsEnabled: true,
      adminApiEnabled: false,
    });
  }

  if (pathname === "/api/admin" || pathname.startsWith("/api/admin/")) {
    return jsonResponse(403, {
      error: "ADMIN_API_DISABLED",
      message: "Administrative operations are restricted to authenticated CLI/Cloudflare operators.",
    });
  }

  const service =
    serviceOverride ??
    new AuditedPredictionService({
      db: env.DB,
      environment: env.ENVIRONMENT ?? "local_dev",
    });

  try {
    if (method === "GET" && pathname === "/api/competitions") {
      const competitions = await service.listPublicCompetitions();
      return jsonResponse(200, { competitions });
    }

    const segments = pathname.split("/").filter((s) => s.length > 0);
    if (segments.length >= 3 && segments[0] === "api" && segments[1] === "competitions") {
      const competitionId = decodePathSegment(segments[2]!, "competitionId");

      if (method === "GET" && segments.length === 3) {
        const detail = await service.getPublicCompetitionDetail(competitionId);
        return jsonResponse(200, detail);
      }

      if (method === "GET" && segments.length === 4 && segments[3] === "predictions") {
        const participantFilter = url.searchParams.get("participantId");
        const revealed = await service.listPublicRevealedPredictions(
          competitionId,
          participantFilter,
        );
        return jsonResponse(200, revealed);
      }

      if (method === "GET" && segments.length === 4 && segments[3] === "results") {
        const results = await service.getPublicHistoricalResults(competitionId);
        return jsonResponse(200, results);
      }

      if (method === "POST" && segments.length === 4 && segments[3] === "predictions") {
        const { body, participantId, idempotencyKey, actor } = await parseParticipantPostBody(
          request,
          competitionId,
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
        return jsonResponse(result.status === "committed" ? 201 : 200, result);
      }

      if (method === "POST" && segments.length === 4 && segments[3] === "submissions") {
        const { body, participantId, idempotencyKey, actor } = await parseParticipantPostBody(
          request,
          competitionId,
        );
        const result = await service.submitSelfSelectedBatch(actor, {
          competitionId,
          participantId,
          idempotencyKey,
          submissions: body.submissions as Array<{ questionId: string; answer: PredictionAnswer }>,
        });
        return jsonResponse(result.status === "committed" ? 201 : 200, result);
      }

      if (
        method === "POST" &&
        segments.length === 5 &&
        segments[3] === "predictions" &&
        segments[4] === "withdraw"
      ) {
        const { body, participantId, idempotencyKey, actor } = await parseParticipantPostBody(
          request,
          competitionId,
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
        return jsonResponse(result.status === "committed" ? 201 : 200, result);
      }
    }

    if (
      method === "POST" ||
      method === "PUT" ||
      method === "PATCH" ||
      method === "DELETE"
    ) {
      return jsonResponse(401, {
        error: "UNAUTHENTICATED",
        message: "Unrecognized write endpoint; operation rejected.",
      });
    }

    return jsonResponse(404, {
      error: "NOT_FOUND",
      message: "Route not found.",
    });
  } catch (err) {
    if (err instanceof MutationError) {
      return jsonResponse(err.httpStatus, {
        error: err.code,
        message: sanitizeHttpErrorMessage(err),
      });
    }
    return jsonResponse(500, {
      error: "INTERNAL_ERROR",
      message: "An unexpected internal error occurred.",
    });
  }
}
