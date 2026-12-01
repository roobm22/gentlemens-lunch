import { MutationError } from "./errors.js";
import type {
  ActorRole,
  AuditActionType,
  IdentityAssurance,
  PredictionActionKind,
} from "./types.js";

/**
 * Deterministic canonical JSON serialization (sorted object keys, preserved array order).
 * Rejects non-JSON primitives such as undefined, NaN, Infinity, symbols, or functions.
 */
export function canonicalJson(value: unknown): string {
  if (value === null) {
    return "null";
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw new MutationError("INVALID_INPUT", "Non-finite numbers cannot be serialized.");
    }
    return JSON.stringify(Object.is(value, -0) ? 0 : value);
  }
  if (typeof value === "string") {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    const serializedItems = value.map((item) => canonicalJson(item));
    return `[${serializedItems.join(",")}]`;
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    const keys = Object.keys(record).sort();
    const pairs: string[] = [];
    for (const key of keys) {
      const prop = record[key];
      if (prop === undefined) {
        throw new MutationError("INVALID_INPUT", `Undefined value not permitted in canonical JSON at key '${key}'.`);
      }
      pairs.push(`${JSON.stringify(key)}:${canonicalJson(prop)}`);
    }
    return `{${pairs.join(",")}}`;
  }
  throw new MutationError("INVALID_INPUT", `Unsupported value type '${typeof value}' in canonical JSON.`);
}

export async function sha256Hex(canonicalInput: string): Promise<string> {
  const bytes = new TextEncoder().encode(canonicalInput);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const view = new Uint8Array(digest);
  let hex = "";
  for (const byte of view) {
    hex += byte.toString(16).padStart(2, "0");
  }
  return hex;
}

export interface AuditEventHashInput {
  readonly schemaVersion: 1;
  readonly id: string;
  readonly competitionId: string;
  readonly sequenceNumber: number;
  readonly actionType: AuditActionType;
  readonly actorId: string;
  readonly actorRole: ActorRole;
  readonly identityAssurance?: IdentityAssurance;
  readonly participantId: string | null;
  readonly questionId: string | null;
  readonly serverTimestamp: string;
  readonly previousVersionId: string | null;
  readonly newVersionId: string | null;
  readonly previousVersionNumber: number | null;
  readonly newVersionNumber: number | null;
  readonly beforeValueJson: string | null;
  readonly afterValueJson: string | null;
  readonly reason: string | null;
  readonly evidenceRef: string | null;
  readonly requestId: string;
  readonly idempotencyKey: string | null;
  readonly previousEventId: string | null;
  readonly previousEventHash: string;
}

export async function computeAuditEventHash(input: AuditEventHashInput): Promise<string> {
  const payload: Record<string, unknown> = {
    domain: "gentlemens-lunch.audit-event.v1",
    schemaVersion: input.schemaVersion,
    id: input.id,
    competitionId: input.competitionId,
    sequenceNumber: input.sequenceNumber,
    actionType: input.actionType,
    actorId: input.actorId,
    actorRole: input.actorRole,
    participantId: input.participantId,
    questionId: input.questionId,
    serverTimestamp: input.serverTimestamp,
    previousVersionId: input.previousVersionId,
    newVersionId: input.newVersionId,
    previousVersionNumber: input.previousVersionNumber,
    newVersionNumber: input.newVersionNumber,
    beforeValueJson: input.beforeValueJson,
    afterValueJson: input.afterValueJson,
    reason: input.reason,
    evidenceRef: input.evidenceRef,
    requestId: input.requestId,
    idempotencyKey: input.idempotencyKey,
    previousEventId: input.previousEventId,
    previousEventHash: input.previousEventHash,
  };
  if (input.identityAssurance && input.identityAssurance !== "legacy_unclassified") {
    payload.identityAssurance = input.identityAssurance;
  }
  return sha256Hex(canonicalJson(payload));
}

export interface RequestFingerprintInput {
  readonly competitionId: string;
  readonly actorId: string;
  readonly actorRole: "participant" | "admin";
  readonly participantId: string;
  readonly questionId: string;
  readonly actionKind: PredictionActionKind | "submit_or_revise";
  readonly expectedVersion: number | null;
  readonly canonicalValueJson: string;
  readonly reason: string | null;
  readonly evidenceRef: string | null;
  readonly batchDigest?: string;
}

export async function computeRequestFingerprint(input: RequestFingerprintInput): Promise<string> {
  const payload: Record<string, unknown> = {
    domain: "gentlemens-lunch.idempotency.v1",
    competitionId: input.competitionId,
    actorId: input.actorId,
    actorRole: input.actorRole,
    participantId: input.participantId,
    questionId: input.questionId,
    actionKind: input.actionKind,
    expectedVersion: input.expectedVersion,
    canonicalValueJson: input.canonicalValueJson,
    reason: input.reason,
    evidenceRef: input.evidenceRef,
  };
  if (input.batchDigest !== undefined) {
    payload.batchDigest = input.batchDigest;
  }
  return sha256Hex(canonicalJson(payload));
}
