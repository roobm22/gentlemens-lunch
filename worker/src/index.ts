import type { Env } from "./types.js";

export * from "./audit-verifier.js";
export * from "./auth.js";
export * from "./canonical-hash.js";
export * from "./errors.js";
export * from "./prediction-service.js";
export * from "./seed.js";
export * from "./types.js";
export * from "./validation.js";

const SECURITY_HEADERS: Record<string, string> = {
  "Content-Type": "application/json; charset=utf-8",
  "Cache-Control": "no-store, no-cache, must-revalidate, private",
  "Pragma": "no-cache",
  "X-Content-Type-Options": "nosniff",
};

function jsonResponse(status: number, body: Record<string, unknown>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: SECURITY_HEADERS,
  });
}

/**
 * Phase 1 Cloudflare Worker entrypoint.
 *
 * Intentionally exposes NO unauthenticated or public write endpoints.
 * Authenticated participant claim/session routes and administrator routes
 * belong to Phase 2 (#4, #22) after origin/cookie review (#21).
 */
export default {
  async fetch(request: Request, _env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return jsonResponse(200, {
        status: "ok",
        service: "gentlemens-lunch-worker",
        phase: "foundation",
        publicWritesEnabled: false,
      });
    }

    if (
      request.method === "POST" ||
      request.method === "PUT" ||
      request.method === "PATCH" ||
      request.method === "DELETE"
    ) {
      return jsonResponse(401, {
        error: "UNAUTHENTICATED",
        message: "Public write endpoints are disabled; authenticated session required.",
      });
    }

    return jsonResponse(404, {
      error: "NOT_FOUND",
      message: "Route not found.",
    });
  },
} satisfies ExportedHandler<Env>;
