#!/usr/bin/env node
/**
 * Validated competition lifecycle transitions (GL-08, GL-13).
 *
 *   node scripts/lifecycle.mjs --competition GL27 --to locked --approved-by Robert --reason "Deadline passed"
 *     [--reveals-at <ISO>] [--apply] [--sqlite <path> | --target local|staging|production]
 *     [--confirm-production --time-travel-bookmark <bookmark>]
 *
 * Dry run by default. Allowed transitions:
 *   draft -> open
 *   open -> locked            deadline lock or incident stop (any time)
 *   locked -> open            reopen after an incident, only before the cutoff
 *   locked -> revealed        after the cutoff, with --reveals-at (>= cutoff) and the commissioner's approval
 *   revealed -> settling | final, settling -> final
 * The update is conditional on the current state, so a concurrent change is refused.
 * Prints a JSON record (no private data) to add to docs/operations-log.md.
 */
import {
  assertProductionWriteAuthorized,
  executeSqlScript,
  nowIsoUtcMillis,
  parseCliArgs,
  querySqlRows,
  resolveTargetConfig,
  sqlLiteral,
  validateScopedId,
} from "./_db-cli.mjs";

const ALLOWED = {
  draft: ["open"],
  open: ["locked"],
  locked: ["open", "revealed"],
  revealed: ["settling", "final"],
  settling: ["final"],
  final: [],
};
const ISO_MS = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;

export function planTransition(comp, to, { now, revealsAt, approvedBy, reason }) {
  const from = comp.lifecycle_state;
  if (comp.is_historical === 1) throw new Error("Historical competitions are not transitioned.");
  if (!(ALLOWED[from] ?? []).includes(to)) {
    throw new Error(`Transition ${from} -> ${to} is not allowed.`);
  }
  if (!approvedBy || !String(approvedBy).trim()) throw new Error("--approved-by is required.");
  if (!reason || !String(reason).trim()) throw new Error("--reason is required.");
  if (from === "locked" && to === "open" && now >= comp.exclusive_cutoff_at) {
    throw new Error("Cannot reopen after the cutoff; deadlines are not changed by this tool.");
  }
  let nextRevealsAt = comp.reveals_at;
  if (to === "revealed") {
    if (now < comp.exclusive_cutoff_at) throw new Error("Cannot reveal before the cutoff.");
    if (!revealsAt || !ISO_MS.test(revealsAt) || new Date(revealsAt).toISOString() !== revealsAt) {
      throw new Error("--reveals-at must be a UTC millisecond timestamp such as 2026-12-09T15:00:00.000Z.");
    }
    if (revealsAt < comp.exclusive_cutoff_at) throw new Error("--reveals-at precedes the cutoff.");
    nextRevealsAt = revealsAt;
  } else if (revealsAt) {
    throw new Error("--reveals-at applies only to the reveal transition.");
  }
  return {
    from,
    to,
    revealsAt: nextRevealsAt,
    sql: [
      // Guard every field the plan relied on, so a concurrent change makes this a no-op.
      `UPDATE competitions SET lifecycle_state = ${sqlLiteral(to)}, reveals_at = ${sqlLiteral(nextRevealsAt)},
         updated_at = ${sqlLiteral(now)}
       WHERE id = ${sqlLiteral(comp.id)} AND lifecycle_state = ${sqlLiteral(from)}
         AND exclusive_cutoff_at = ${sqlLiteral(comp.exclusive_cutoff_at)}
         AND reveals_at IS ${sqlLiteral(comp.reveals_at)};`,
    ],
  };
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const competitionId = validateScopedId(flags.get("competition"), "competition");
  const to = flags.get("to");
  if (!ALLOWED[to] && to !== "open") throw new Error("--to must be open, locked, revealed, settling or final.");
  const apply = flags.get("apply") === "true";
  const targetConfig = resolveTargetConfig(flags);
  if (apply) assertProductionWriteAuthorized(flags, targetConfig);

  const read = () => querySqlRows(
    targetConfig,
    `SELECT id, lifecycle_state, opens_at, exclusive_cutoff_at, reveals_at, is_historical, updated_at
     FROM competitions WHERE id = ${sqlLiteral(competitionId)};`,
  )[0];
  const comp = read();
  if (!comp) throw new Error(`Competition '${competitionId}' not found.`);
  const now = nowIsoUtcMillis();
  const plan = planTransition(comp, to, {
    now,
    revealsAt: flags.get("reveals-at"),
    approvedBy: flags.get("approved-by"),
    reason: flags.get("reason"),
  });
  const record = {
    competitionId,
    transition: `${plan.from} -> ${plan.to}`,
    at: now,
    approvedBy: flags.get("approved-by"),
    reason: flags.get("reason"),
    target: targetConfig.target,
    cutoff: comp.exclusive_cutoff_at,
    revealsAt: plan.revealsAt,
    recoveryBookmark: flags.get("time-travel-bookmark") ?? null,
  };
  if (!apply) {
    process.stdout.write(`${JSON.stringify({ ok: true, mode: "dry-run", record }, null, 2)}\n`);
    return;
  }
  executeSqlScript(targetConfig, plan.sql);
  const after = read();
  // Our write is the one that landed only if its unique updated_at and planned values are there.
  if (after.lifecycle_state !== plan.to || after.updated_at !== now || after.reveals_at !== plan.revealsAt) {
    throw new Error(`Transition not applied (state is '${after.lifecycle_state}'); another change won the race.`);
  }
  process.stdout.write(`${JSON.stringify({ ok: true, mode: "applied", record, verified: {
    lifecycleState: after.lifecycle_state, revealsAt: after.reveals_at, cutoff: after.exclusive_cutoff_at,
  } }, null, 2)}\n`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  try {
    main();
  } catch (err) {
    process.stderr.write(`lifecycle error: ${err instanceof Error ? err.message : String(err)}\n`);
    process.exit(1);
  }
}
