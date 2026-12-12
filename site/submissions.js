/* Gentlemen's Lunch native submission helpers.
 * Pure, dependency-free validation, formatting, and Worker API request helpers
 * shared between the browser site (window.GLSubmissions) and Node tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.GLSubmissions = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const EMBEDDED_EMAIL_PATTERN =
    /\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}\b/;
  const ISO_DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;
  const NUMERIC_INPUT_PATTERN = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;
  const MAX_NUMERIC_ABS = 1e12;
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function isLoopbackHost(hostname) {
    return hostname === "127.0.0.1" || hostname === "localhost";
  }

  function isPrivateLanIpv4(hostname) {
    if (typeof hostname !== "string") return false;
    const parts = hostname.split(".");
    if (parts.length !== 4) return false;
    const octets = [];
    for (const part of parts) {
      if (!/^(?:0|[1-9]\d{0,2})$/.test(part)) return false;
      const value = Number(part);
      if (!Number.isInteger(value) || value < 0 || value > 255) return false;
      octets.push(value);
    }
    const [a, b] = octets;
    if (a === 10) return true;
    if (a === 172 && b >= 16 && b <= 31) return true;
    if (a === 192 && b === 168) return true;
    return false;
  }

  function isLocalOrPrivateLanHost(hostname) {
    return isLoopbackHost(hostname) || isPrivateLanIpv4(hostname);
  }

  function sanitizeHttpBaseUrl(raw, allowHttpNonLoopback) {
    if (typeof raw !== "string") return null;
    const trimmed = raw.trim();
    if (!trimmed) return null;
    let parsed;
    try {
      parsed = new URL(trimmed);
    } catch {
      return null;
    }
    if (parsed.username || parsed.password) return null;
    if (parsed.protocol === "https:") {
      return (parsed.origin + parsed.pathname).replace(/\/+$/, "");
    }
    if (parsed.protocol === "http:" && (allowHttpNonLoopback || isLoopbackHost(parsed.hostname))) {
      return (parsed.origin + parsed.pathname).replace(/\/+$/, "");
    }
    return null;
  }

  function resolveApiBaseUrl(config, loc) {
    const locationObj =
      loc !== undefined ? loc : typeof globalThis !== "undefined" ? globalThis.location : null;
    if (locationObj && isLocalOrPrivateLanHost(locationObj.hostname)) {
      const search = typeof locationObj.search === "string" ? locationObj.search : "";
      if (search) {
        const params = new URLSearchParams(search);
        const override = params.get("api");
        if (override !== null) {
          let parsed;
          try {
            parsed = new URL(override.trim());
          } catch {
            parsed = null;
          }
          if (
            parsed &&
            !parsed.username &&
            !parsed.password &&
            parsed.protocol === "http:" &&
            isLocalOrPrivateLanHost(parsed.hostname)
          ) {
            return (parsed.origin + parsed.pathname).replace(/\/+$/, "");
          }
        }
      }
    }
    return sanitizeHttpBaseUrl(config && config.apiBaseUrl, false);
  }

  function isNativeSubmissionSeason(seasonId, config) {
    const list =
      config && Array.isArray(config.nativeSubmissionSeasons)
        ? config.nativeSubmissionSeasons
        : []; // no config, no ballot: each season is listed in site/config.js
    return list.includes(seasonId);
  }

  function getEtParts(dateObj) {
    const dtf = new Intl.DateTimeFormat("en-US", {
      timeZone: "America/New_York",
      weekday: "short",
      month: "short",
      day: "numeric",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
    });
    const out = {};
    for (const part of dtf.formatToParts(dateObj)) {
      if (part.type !== "literal") out[part.type] = part.value;
    }
    return out;
  }

  function formatCutoffDisplayET(isoString) {
    if (!isoString) return "";
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) return String(isoString);

    const rawParts = getEtParts(parsed);
    const isExclusiveMidnight =
      (rawParts.hour === "00" || rawParts.hour === "24") &&
      rawParts.minute === "00" &&
      rawParts.second === "00";
    const displayDate = isExclusiveMidnight ? new Date(parsed.getTime() - 60_000) : parsed;

    const dtf12 = new Intl.DateTimeFormat("en-US", {
      timeZone: "America/New_York",
      weekday: "short",
      month: "short",
      day: "numeric",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
    });
    const parts = {};
    for (const part of dtf12.formatToParts(displayDate)) {
      if (part.type !== "literal") parts[part.type] = part.value;
    }
    const dayPeriod = String(parts.dayPeriod || "").toLowerCase();
    return `${parts.weekday}, ${parts.month} ${parts.day}, ${parts.year} at ${parts.hour}:${parts.minute} ${dayPeriod} ET`;
  }

  function isValidCalendarDate(isoDate) {
    const match = ISO_DATE_PATTERN.exec(isoDate);
    if (!match) return false;
    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    if (month < 1 || month > 12 || day < 1 || day > 31) return false;
    const utc = new Date(Date.UTC(year, month - 1, day));
    return (
      utc.getUTCFullYear() === year &&
      utc.getUTCMonth() === month - 1 &&
      utc.getUTCDate() === day
    );
  }

  function formatDateDisplay(isoDate) {
    const match = ISO_DATE_PATTERN.exec(isoDate);
    if (!match) return isoDate;
    return `${MONTHS[Number(match[2]) - 1]} ${Number(match[3])}, ${match[1]}`;
  }

  function resolveNumericDisplayUnit(question) {
    const cfg = (question && question.config) || question || {};
    if (cfg.displayUnit) return cfg.displayUnit;
    const qid = question && (question.questionId || question.id);
    if (qid === "sp500" && cfg.unit === "index") return "usd";
    return cfg.unit;
  }

  function formatUsd(number) {
    const amount = Math.abs(number).toLocaleString("en-US", { maximumSignificantDigits: 21 });
    const [whole, decimals = ""] = amount.split(".");
    return `${number < 0 ? "-" : ""}$${whole}.${decimals.padEnd(2, "0")}`;
  }

  function formatNumericDisplay(num, unit) {
    if (unit === "usd") return formatUsd(num);
    if (unit === "rate" || unit === "pct") {
      return `${Number(num.toFixed(4))}%`;
    }
    return num.toLocaleString("en-US", { maximumFractionDigits: 6 });
  }

  function rankingStarter(items, caps, saved) {
    if (Array.isArray(saved) && saved.length === items.length
        && new Set(saved).size === items.length && saved.every((ticker) => items.includes(ticker))) {
      return [...saved];
    }
    const cap = (ticker) => Number.isFinite(caps[ticker]) && caps[ticker] > 0 ? caps[ticker] : 0;
    return [...items].sort((a, b) => cap(b) - cap(a) || a.localeCompare(b, "en"));
  }

  function teamSearchWords(text) {
    return text.toLowerCase().normalize("NFD")
      .replace(/\p{Diacritic}/gu, "").replace(/['’]/g, "").split(/[^a-z0-9]+/).filter(Boolean);
  }

  function teamNickname(questionId, school, collegeNicknames) {
    if (questionId !== "cfp" && questionId !== "march_madness") return "";
    return collegeNicknames && Object.hasOwn(collegeNicknames, school) ? collegeNicknames[school] : "";
  }

  function teamDisplayName(questionId, school, collegeNicknames, displayOverrides) {
    if (questionId !== "cfp" && questionId !== "march_madness") return school;
    if (displayOverrides && Object.hasOwn(displayOverrides, school)) return displayOverrides[school];
    const nickname = teamNickname(questionId, school, collegeNicknames);
    return nickname ? `${school} ${nickname}` : school;
  }

  function teamMatchesSearch(option, aliases, query, nickname = "") {
    const tokens = teamSearchWords(query);
    return [option, ...aliases].some((label) => {
      const words = teamSearchWords(`${label} ${nickname}`);
      return tokens.every((token) => words.some((word) => word.startsWith(token)));
    });
  }

  // Format only the visible entry. The ballot continues to validate and save the original value.
  function formatNumericEntry(unit, raw, editing = false) {
    const parsed = parseAndValidateAnswer({ type: "closest", unit }, raw);
    if (parsed.status !== "valid") return String(raw ?? "");
    const number = parsed.answer.value;
    const options = { useGrouping: !editing, maximumSignificantDigits: 21 };
    if (editing) return number.toLocaleString("en-US", options);
    if (unit === "usd") return formatUsd(number);
    const text = number.toLocaleString("en-US", options);
    return unit === "rate" || unit === "pct" ? text + "%" : text;
  }

  function parseAndValidateAnswer(question, rawInput) {
    const qType = question.questionType || question.type;
    const cfg = question.config || question;

    if (qType === "ranking") {
      const items = Array.isArray(cfg.items) ? cfg.items : [];
      if (!items.length) {
        return { status: "invalid", error: "Ranking choices are not configured." };
      }
      const arr = Array.isArray(rawInput) ? rawInput : [];
      const filled = arr.filter((v) => typeof v === "string" && v.trim().length > 0);
      if (filled.length === 0) {
        return { status: "empty" };
      }
      if (arr.length < items.length || filled.length < items.length) {
        return {
          status: "invalid",
          error: `Place all ${items.length} companies (1st through ${items.length}th).`,
        };
      }
      const byLower = new Map();
      for (const item of items) {
        byLower.set(String(item).toLowerCase(), String(item));
      }
      const seen = new Set();
      const order = [];
      for (let i = 0; i < items.length; i += 1) {
        const entry = typeof arr[i] === "string" ? arr[i].trim() : "";
        if (!entry) {
          return {
            status: "invalid",
            error: `Choose a company for slot #${i + 1}.`,
          };
        }
        if (EMBEDDED_EMAIL_PATTERN.test(entry)) {
          return { status: "invalid", error: "Predictions cannot contain email addresses." };
        }
        const canonical = byLower.get(entry.toLowerCase());
        if (!canonical) {
          return { status: "invalid", error: `Unknown ranking item: ${entry}` };
        }
        if (seen.has(canonical)) {
          return {
            status: "invalid",
            error: `Each company can appear only once (duplicate: ${canonical}).`,
          };
        }
        seen.add(canonical);
        order.push(canonical);
      }
      return {
        status: "valid",
        answer: { kind: "ranking", order },
        display: order.join(" › "),
      };
    }

    const strVal = rawInput === null || rawInput === undefined ? "" : String(rawInput).trim();
    if (!strVal) {
      return { status: "empty" };
    }
    if (EMBEDDED_EMAIL_PATTERN.test(strVal)) {
      return { status: "invalid", error: "Predictions cannot contain email addresses." };
    }

    if (qType === "winner_runnerup" || qType === "exact") {
      if (strVal.length > 200) {
        return { status: "invalid", error: "Keep your answer under 200 characters." };
      }
      let finalVal = strVal;
      if (Array.isArray(cfg.choices) && cfg.choices.length > 0) {
        const match = cfg.choices.find((c) => String(c).toLowerCase() === strVal.toLowerCase());
        if (!match) {
          return { status: "invalid", error: "Select one of the listed choices." };
        }
        finalVal = String(match);
      }
      return {
        status: "valid",
        answer: { kind: "text", value: finalVal },
        display: finalVal,
      };
    }

    if (qType === "closest") {
      if (cfg.unit === "date") {
        if (!isValidCalendarDate(strVal)) {
          return { status: "invalid", error: "Enter a valid calendar date (YYYY-MM-DD)." };
        }
        return {
          status: "valid",
          answer: { kind: "date", value: strVal },
          display: formatDateDisplay(strVal),
        };
      }

      const displayUnit = resolveNumericDisplayUnit(question);
      const value = cfg.unit === "usd" || displayUnit === "usd" ? strVal.replace(/^([+-]?)\$/, "$1")
        : cfg.unit === "rate" || cfg.unit === "pct" ? strVal.replace(/%$/, "") : strVal;
      const cleaned = /^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$/.test(value)
        ? value.replace(/,/g, "") : value;
      if (!NUMERIC_INPUT_PATTERN.test(cleaned)) {
        return { status: "invalid", error: "Enter a valid number." };
      }
      const parsed = Number(cleaned);
      if (!Number.isFinite(parsed) || Math.abs(parsed) > MAX_NUMERIC_ABS) {
        return { status: "invalid", error: "Number is out of the allowed range." };
      }
      const normalized = Object.is(parsed, -0) ? 0 : parsed;
      return {
        status: "valid",
        answer: { kind: "number", value: normalized },
        display: formatNumericDisplay(normalized, displayUnit),
      };
    }

    return { status: "invalid", error: `Unsupported question type '${qType}'.` };
  }

  function evaluateSheetState(questions, answersMap, mode) {
    const sorted = [...(questions || [])].sort(
      (a, b) => (a.sortOrder ?? 0) - (b.sortOrder ?? 0),
    );
    const openQuestions = sorted.filter((q) => q.acceptingSubmissions !== false);
    const closedQuestions = sorted.filter((q) => q.acceptingSubmissions === false);

    const perQuestion = {};
    const incompleteIds = [];
    const invalidIds = [];
    const readyEntries = [];

    for (const q of sorted) {
      const closed = q.acceptingSubmissions === false;
      const parsed = parseAndValidateAnswer(q, answersMap ? answersMap[q.questionId] : undefined);
      perQuestion[q.questionId] = { ...parsed, closed };
      if (closed) continue;

      if (parsed.status === "valid") {
        readyEntries.push({
          questionId: q.questionId,
          question: q,
          answer: parsed.answer,
          display: parsed.display,
        });
      } else if (parsed.status === "invalid") {
        invalidIds.push(q.questionId);
      } else {
        incompleteIds.push(q.questionId);
      }
    }

    const isRevise = mode === "revise";
    const omittedCount = isRevise ? incompleteIds.length : 0;
    const canReview = isRevise
      ? readyEntries.length > 0 && invalidIds.length === 0
      : openQuestions.length > 0 && incompleteIds.length === 0 && invalidIds.length === 0;

    return {
      mode: isRevise ? "revise" : "full",
      openCount: openQuestions.length,
      closedCount: closedQuestions.length,
      validCount: readyEntries.length,
      incompleteIds,
      invalidIds,
      readyEntries,
      omittedCount,
      canReview,
      perQuestion,
    };
  }

  function payloadSignature(params) {
    const sortedEntries = [...(params.entries || [])]
      .map((e) => [e.questionId, e.answer])
      .sort(([a], [b]) => String(a).localeCompare(String(b)));
    return JSON.stringify({
      competitionId: params.competitionId,
      participantId: params.participantId,
      mode: params.mode,
      entries: sortedEntries,
    });
  }

  function mintIdempotencyKey(competitionId, participantId) {
    const cleanComp = String(competitionId || "comp")
      .replace(/[^A-Za-z0-9_-]/g, "")
      .slice(0, 24);
    const cleanPart = String(participantId || "user")
      .replace(/[^A-Za-z0-9_-]/g, "")
      .slice(0, 24);
    let rand = "";
    if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
      const bytes = new Uint8Array(6);
      crypto.getRandomValues(bytes);
      rand = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    } else {
      rand = Math.random().toString(16).slice(2, 14).padEnd(12, "0");
    }
    return `web-${cleanComp}-${cleanPart}-${Date.now().toString(36)}-${rand}`.slice(0, 128);
  }

  function buildSubmissionRequest(params) {
    const apiBaseUrl = String(params.apiBaseUrl || "").replace(/\/+$/, "");
    const competitionId = params.competitionId;
    const participantId = params.participantId;
    const mode = params.mode === "revise" ? "revise" : "full";
    const entries = params.entries || [];
    const idempotencyKey = params.idempotencyKey;

    if (!apiBaseUrl) {
      throw new Error("API base URL is required to build a submission request.");
    }
    if (!idempotencyKey) {
      throw new Error("Idempotency key is required.");
    }

    const headers = {
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    };

    if (mode === "revise" && entries.length === 1) {
      return {
        url: `${apiBaseUrl}/api/competitions/${encodeURIComponent(competitionId)}/predictions`,
        method: "POST",
        headers,
        body: {
          participantId,
          questionId: entries[0].questionId,
          answer: entries[0].answer,
          idempotencyKey,
        },
      };
    }

    return {
      url: `${apiBaseUrl}/api/competitions/${encodeURIComponent(competitionId)}/submissions`,
      method: "POST",
      headers,
      body: {
        participantId,
        idempotencyKey,
        submissions: entries.map((e) => ({
          questionId: e.questionId,
          answer: e.answer,
        })),
      },
    };
  }

  function friendlyErrorMessage(status, errorCode, fallbackMessage) {
    switch (errorCode) {
      case "DEADLINE_PASSED":
        return "The submission deadline for this competition or question has passed, so this sheet can no longer be changed.";
      case "COMPETITION_NOT_OPEN":
        return "Submissions are not currently open for this season.";
      case "RAPID_DUPLICATE_SUBMISSION":
        return "You submitted a change a moment ago. Wait about 3 seconds before submitting another update.";
      case "IDEMPOTENCY_CONFLICT":
        return "Your previous confirmation key collided with a different edit. Click Submit again to generate a fresh confirmation key.";
      case "INVALID_INPUT":
        return fallbackMessage || "Please check your entries and fix any highlighted questions.";
      case "UNAUTHORIZED":
        return "That contestant is not active on this competition roster.";
      case "FORBIDDEN_ORIGIN":
        return "Submissions from this page origin are not authorized by the API server.";
      case "INVITATION_REQUIRED":
        return "Picks can only be saved from your private invitation link. Open the link from your invitation email, or contact the commissioner.";
      case "INVITATION_EXPIRED":
      case "INVITATION_INVALID":
      case "INVITATION_MISMATCH":
        return fallbackMessage || "This private invitation cannot be used. Reopen your invitation email or contact the commissioner.";
      case "SUBMISSIONS_PAUSED":
        return "Online picks are paused for maintenance. Your saved picks are safe and nothing was changed. Please try again later.";
      case "PREDICTIONS_HIDDEN":
        return "Predictions remain hidden until the official reveal.";
      case "OFFLINE":
        return "You appear to be offline. Reconnect to Wi-Fi and tap Retry submission — your answers are still here.";
      case "NETWORK_ERROR":
        return "Could not reach the submission service. Your answers are still here — tap Retry submission without changing anything.";
      default:
        if (status >= 500) {
          return "The server hit a temporary error while recording your picks. Click Retry submission safely without losing your entries.";
        }
        return fallbackMessage || "Something went wrong while submitting your predictions.";
    }
  }

  return {
    isPrivateLanIpv4,
    resolveApiBaseUrl,
    isNativeSubmissionSeason,
    formatCutoffDisplayET,
    resolveNumericDisplayUnit,
    formatNumericEntry,
    teamNickname,
    teamDisplayName,
    teamMatchesSearch,
    rankingStarter,
    isValidCalendarDate,
    parseAndValidateAnswer,
    evaluateSheetState,
    payloadSignature,
    mintIdempotencyKey,
    buildSubmissionRequest,
    friendlyErrorMessage,
  };
});
