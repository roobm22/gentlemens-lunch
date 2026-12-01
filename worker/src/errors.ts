export type MutationErrorCode =
  | "UNAUTHENTICATED"
  | "UNAUTHORIZED"
  | "INVALID_INPUT"
  | "SECRET_MATERIAL_FORBIDDEN"
  | "NOT_FOUND"
  | "COMPETITION_NOT_OPEN"
  | "DEADLINE_PASSED"
  | "STALE_VERSION"
  | "IDEMPOTENCY_CONFLICT"
  | "IMMUTABLE_RECORD"
  | "AUDIT_CHAIN_CONFLICT"
  | "TRANSACTION_ABORTED";

export class MutationError extends Error {
  public readonly code: MutationErrorCode;
  public readonly httpStatus: number;

  public constructor(code: MutationErrorCode, message: string) {
    super(message);
    this.name = "MutationError";
    this.code = code;
    this.httpStatus = statusForCode(code);
  }
}

function statusForCode(code: MutationErrorCode): number {
  switch (code) {
    case "UNAUTHENTICATED":
      return 401;
    case "UNAUTHORIZED":
      return 403;
    case "INVALID_INPUT":
    case "SECRET_MATERIAL_FORBIDDEN":
      return 400;
    case "NOT_FOUND":
      return 404;
    case "COMPETITION_NOT_OPEN":
    case "DEADLINE_PASSED":
    case "STALE_VERSION":
    case "IDEMPOTENCY_CONFLICT":
    case "IMMUTABLE_RECORD":
    case "AUDIT_CHAIN_CONFLICT":
      return 409;
    case "TRANSACTION_ABORTED":
      return 500;
  }
}
