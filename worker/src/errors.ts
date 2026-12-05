export type MutationErrorCode =
  | "UNAUTHENTICATED"
  | "UNAUTHORIZED"
  | "ADMIN_API_DISABLED"
  | "PREDICTIONS_HIDDEN"
  | "INVALID_INPUT"
  | "SECRET_MATERIAL_FORBIDDEN"
  | "PAYLOAD_TOO_LARGE"
  | "UNSUPPORTED_MEDIA_TYPE"
  | "NOT_FOUND"
  | "COMPETITION_NOT_OPEN"
  | "DEADLINE_PASSED"
  | "STALE_VERSION"
  | "NO_SUBMISSION_TO_WITHDRAW"
  | "IDEMPOTENCY_CONFLICT"
  | "EMAIL_CONFLICT"
  | "IMMUTABLE_RECORD"
  | "AUDIT_CHAIN_CONFLICT"
  | "RAPID_DUPLICATE_SUBMISSION"
  | "INVITATION_REQUIRED"
  | "INVITATION_INVALID"
  | "INVITATION_EXPIRED"
  | "INVITATION_MISMATCH"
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
    case "INVITATION_REQUIRED":
    case "INVITATION_INVALID":
    case "INVITATION_EXPIRED":
      return 401;
    case "UNAUTHORIZED":
    case "ADMIN_API_DISABLED":
    case "PREDICTIONS_HIDDEN":
    case "INVITATION_MISMATCH":
      return 403;
    case "INVALID_INPUT":
    case "SECRET_MATERIAL_FORBIDDEN":
      return 400;
    case "PAYLOAD_TOO_LARGE":
      return 413;
    case "UNSUPPORTED_MEDIA_TYPE":
      return 415;
    case "NOT_FOUND":
      return 404;
    case "COMPETITION_NOT_OPEN":
    case "DEADLINE_PASSED":
    case "STALE_VERSION":
    case "NO_SUBMISSION_TO_WITHDRAW":
    case "IDEMPOTENCY_CONFLICT":
    case "EMAIL_CONFLICT":
    case "IMMUTABLE_RECORD":
    case "AUDIT_CHAIN_CONFLICT":
      return 409;
    case "RAPID_DUPLICATE_SUBMISSION":
      return 429;
    case "TRANSACTION_ABORTED":
      return 500;
  }
}
