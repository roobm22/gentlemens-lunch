import { canonicalJson } from "./canonical-hash.js";
import { MutationError } from "./errors.js";
import type { PredictionAnswer, QuestionConfig, QuestionType } from "./types.js";

const SCOPED_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const IDEMPOTENCY_KEY_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
const ISO_UTC_MILLIS_PATTERN = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;
const ISO_DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;
const EMAIL_PATTERN =
  /^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;
const EMBEDDED_EMAIL_PATTERN = /\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}\b/;
const MAX_NUMERIC_PREDICTION_ABS = 1e12;

const FORBIDDEN_SECRET_PATTERNS = [
  "claim_code",
  "claimcode",
  "session_secret",
  "sessionsecret",
  "session_token",
  "sessiontoken",
  "private_key",
  "privatekey",
  "password",
  "bearer ",
  "set-cookie",
  "cookie:",
  "authorization:",
] as const;

export function parseQuestionConfig(rawJson: string): QuestionConfig {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawJson);
  } catch {
    throw new MutationError("INVALID_INPUT", "Invalid question configuration JSON object.");
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new MutationError("INVALID_INPUT", "Invalid question configuration JSON object.");
  }
  return parsed as QuestionConfig;
}

export function validateScopedId(raw: unknown, fieldName: string): string {
  if (typeof raw !== "string" || !SCOPED_ID_PATTERN.test(raw)) {
    throw new MutationError(
      "INVALID_INPUT",
      `Invalid identifier for '${fieldName}'; expected 1-64 alphanumeric, underscore, or hyphen characters.`,
    );
  }
  return raw;
}

export function validateIdempotencyKey(raw: unknown): string {
  if (typeof raw !== "string" || !IDEMPOTENCY_KEY_PATTERN.test(raw)) {
    throw new MutationError(
      "INVALID_INPUT",
      "Invalid 'idempotencyKey'; expected 1-128 safe ASCII token characters.",
    );
  }
  assertNoSecretMaterial(raw, "idempotencyKey");
  assertNoEmailMaterial(raw, "idempotencyKey");
  return raw;
}

export function validateExpectedVersion(raw: unknown): number {
  if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 0) {
    throw new MutationError(
      "INVALID_INPUT",
      "Invalid 'expectedVersion'; expected a non-negative integer.",
    );
  }
  return raw;
}

export function validateIsoUtcMillisTimestamp(raw: unknown, fieldName: string): string {
  if (typeof raw !== "string" || !ISO_UTC_MILLIS_PATTERN.test(raw)) {
    throw new MutationError(
      "INVALID_INPUT",
      `Invalid '${fieldName}'; expected canonical 24-char UTC timestamp YYYY-MM-DDTHH:MM:SS.SSSZ.`,
    );
  }
  const parsed = Date.parse(raw);
  if (Number.isNaN(parsed) || new Date(parsed).toISOString() !== raw) {
    throw new MutationError("INVALID_INPUT", `Invalid calendar instant in '${fieldName}'.`);
  }
  return raw;
}

/**
 * Validates and lowercases an email address without ever echoing the raw
 * email string in thrown error messages.
 */
export function validateAndNormalizeEmail(raw: unknown): string {
  if (typeof raw !== "string") {
    throw new MutationError("INVALID_INPUT", "Email address must be a string.");
  }
  const normalized = raw.trim().toLowerCase();
  if (normalized.length < 5 || normalized.length > 254) {
    throw new MutationError("INVALID_INPUT", "Invalid email address length.");
  }
  if (/[\s\u0000-\u001f\u007f]/.test(normalized) || !EMAIL_PATTERN.test(normalized)) {
    throw new MutationError("INVALID_INPUT", "Invalid email address format.");
  }
  const atIndex = normalized.indexOf("@");
  const local = normalized.slice(0, atIndex);
  const domain = normalized.slice(atIndex + 1);
  if (
    local.length === 0 ||
    local.length > 64 ||
    local.startsWith(".") ||
    local.endsWith(".") ||
    local.includes("..") ||
    domain.length > 253
  ) {
    throw new MutationError("INVALID_INPUT", "Invalid email address format.");
  }
  const lastDot = domain.lastIndexOf(".");
  if (lastDot < 1 || domain.length - lastDot - 1 < 2) {
    throw new MutationError("INVALID_INPUT", "Invalid email address domain.");
  }
  return normalized;
}

export function assertNoSecretMaterial(value: unknown, contextLabel: string): void {
  if (value === null || value === undefined) {
    return;
  }
  if (typeof value === "string") {
    const lowered = value.toLowerCase();
    for (const forbidden of FORBIDDEN_SECRET_PATTERNS) {
      if (lowered.includes(forbidden)) {
        throw new MutationError(
          "SECRET_MATERIAL_FORBIDDEN",
          `Input in '${contextLabel}' contains a forbidden credential or session marker.`,
        );
      }
    }
    return;
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      assertNoSecretMaterial(item, contextLabel);
    }
    return;
  }
  if (typeof value === "object") {
    for (const [key, prop] of Object.entries(value as Record<string, unknown>)) {
      assertNoSecretMaterial(key, contextLabel);
      assertNoSecretMaterial(prop, contextLabel);
    }
  }
}

/**
 * Rejects email addresses in prediction values and audit metadata so private
 * contact information cannot leak into prediction_versions or audit_events.
 */
export function assertNoEmailMaterial(value: unknown, contextLabel: string): void {
  if (value === null || value === undefined) {
    return;
  }
  if (typeof value === "string") {
    if (EMBEDDED_EMAIL_PATTERN.test(value)) {
      throw new MutationError(
        "INVALID_INPUT",
        `Input in '${contextLabel}' must not contain an email address.`,
      );
    }
    return;
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      assertNoEmailMaterial(item, contextLabel);
    }
    return;
  }
  if (typeof value === "object") {
    for (const [key, prop] of Object.entries(value as Record<string, unknown>)) {
      assertNoEmailMaterial(key, contextLabel);
      assertNoEmailMaterial(prop, contextLabel);
    }
  }
}

function isValidCalendarDate(isoDate: string): boolean {
  const match = ISO_DATE_PATTERN.exec(isoDate);
  if (!match) {
    return false;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) {
    return false;
  }
  const utc = new Date(Date.UTC(year, month - 1, day));
  return (
    utc.getUTCFullYear() === year &&
    utc.getUTCMonth() === month - 1 &&
    utc.getUTCDate() === day
  );
}

export function validateAndCanonicalizeAnswer(
  questionType: QuestionType,
  config: QuestionConfig,
  rawAnswer: unknown,
): { readonly answer: PredictionAnswer; readonly canonicalValueJson: string } {
  assertNoSecretMaterial(rawAnswer, "answer");
  assertNoEmailMaterial(rawAnswer, "answer");

  if (typeof rawAnswer !== "object" || rawAnswer === null || Array.isArray(rawAnswer)) {
    throw new MutationError("INVALID_INPUT", "Prediction answer must be a typed object.");
  }

  const candidate = rawAnswer as Record<string, unknown>;
  const allowedKeys =
    candidate.kind === "ranking" ? ["kind", "order"] : ["kind", "value"];
  for (const key of Object.keys(candidate)) {
    if (!allowedKeys.includes(key)) {
      throw new MutationError("INVALID_INPUT", `Unexpected property '${key}' in prediction answer.`);
    }
  }

  switch (questionType) {
    case "winner_runnerup":
    case "exact": {
      if (candidate.kind !== "text" || typeof candidate.value !== "string") {
        throw new MutationError(
          "INVALID_INPUT",
          `Question type '${questionType}' requires a text answer.`,
        );
      }
      const trimmed = candidate.value.trim();
      if (trimmed.length === 0 || trimmed.length > 200) {
        throw new MutationError(
          "INVALID_INPUT",
          "Text prediction must be between 1 and 200 non-whitespace characters.",
        );
      }
      let normalizedValue = trimmed;
      if (config.choices && config.choices.length > 0) {
        const matched = config.choices.find(
          (choice) => choice.toLowerCase() === trimmed.toLowerCase(),
        );
        if (!matched) {
          throw new MutationError(
            "INVALID_INPUT",
            "Submitted choice is not among the allowed options for this question.",
          );
        }
        normalizedValue = matched;
      }
      const answer: PredictionAnswer = { kind: "text", value: normalizedValue };
      return { answer, canonicalValueJson: canonicalJson(answer) };
    }

    case "closest": {
      if (config.unit === "date") {
        if (candidate.kind !== "date" || typeof candidate.value !== "string") {
          throw new MutationError("INVALID_INPUT", "Date question requires a 'date' answer.");
        }
        const trimmed = candidate.value.trim();
        if (!isValidCalendarDate(trimmed)) {
          throw new MutationError(
            "INVALID_INPUT",
            "Date prediction must be a valid calendar date in YYYY-MM-DD format.",
          );
        }
        const answer: PredictionAnswer = { kind: "date", value: trimmed };
        return { answer, canonicalValueJson: canonicalJson(answer) };
      }

      if (
        candidate.kind !== "number" ||
        typeof candidate.value !== "number" ||
        !Number.isFinite(candidate.value) ||
        Math.abs(candidate.value) > MAX_NUMERIC_PREDICTION_ABS
      ) {
        throw new MutationError(
          "INVALID_INPUT",
          "Numeric closest question requires a finite number within bounds.",
        );
      }
      const normalizedNumber = Object.is(candidate.value, -0) ? 0 : candidate.value;
      const answer: PredictionAnswer = { kind: "number", value: normalizedNumber };
      return { answer, canonicalValueJson: canonicalJson(answer) };
    }

    case "ranking": {
      if (candidate.kind !== "ranking" || !Array.isArray(candidate.order)) {
        throw new MutationError(
          "INVALID_INPUT",
          "Ranking question requires an ordered list of items.",
        );
      }
      const expectedItems = config.items;
      if (!expectedItems || expectedItems.length === 0) {
        throw new MutationError(
          "INVALID_INPUT",
          "Ranking question definition is missing configured items.",
        );
      }
      if (candidate.order.length !== expectedItems.length) {
        throw new MutationError(
          "INVALID_INPUT",
          "Ranking prediction must include every configured item exactly once.",
        );
      }
      const canonicalItemsByLower = new Map<string, string>();
      for (const item of expectedItems) {
        canonicalItemsByLower.set(item.toLowerCase(), item);
      }
      const seen = new Set<string>();
      const normalizedOrder: string[] = [];
      for (const rawItem of candidate.order) {
        if (typeof rawItem !== "string") {
          throw new MutationError("INVALID_INPUT", "Every ranking entry must be a string.");
        }
        const canonical = canonicalItemsByLower.get(rawItem.trim().toLowerCase());
        if (!canonical || seen.has(canonical)) {
          throw new MutationError(
            "INVALID_INPUT",
            "Ranking prediction must be an exact permutation of the configured items.",
          );
        }
        seen.add(canonical);
        normalizedOrder.push(canonical);
      }
      const answer: PredictionAnswer = { kind: "ranking", order: normalizedOrder };
      return { answer, canonicalValueJson: canonicalJson(answer) };
    }
  }
}

export function validateRequiredNonEmptyText(
  raw: unknown,
  fieldName: string,
  maxLength = 500,
): string {
  if (typeof raw !== "string") {
    throw new MutationError("INVALID_INPUT", `'${fieldName}' must be a non-empty string.`);
  }
  const trimmed = raw.trim();
  if (trimmed.length === 0 || trimmed.length > maxLength) {
    throw new MutationError(
      "INVALID_INPUT",
      `'${fieldName}' must be between 1 and ${maxLength} characters.`,
    );
  }
  assertNoSecretMaterial(trimmed, fieldName);
  assertNoEmailMaterial(trimmed, fieldName);
  return trimmed;
}
