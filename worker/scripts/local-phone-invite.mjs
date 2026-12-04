#!/usr/bin/env node
import { createHash, randomBytes, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { executeSqlScript, parseCliArgs, querySqlRows, sqlLiteral, validateScopedId } from "./_db-cli.mjs";
import {
  assertStrictlyLocalOnly, detectMacLanIps, findMiniflareSqlitePath, getLocalPhonePaths,
  isPrivateLanIpv4, isProcessAlive, LOCAL_COMPETITION_ID, readRuntimeState, REVIEW_STATE_DIR,
} from "./_local-phone-lib.mjs";
import {
  getJackTestRecipient, getReviewerTestRecipient, readLocalResendKey, readPrivateFile, writeInvitationPreview,
} from "./_invitation-mail.mjs";
import {
  buildResendPayload, createInvitationEmail, InvitationDeliveryError, sendResendInvitation,
} from "../src/invitation-email.mjs";

const digestToken = (token) => createHash("sha256")
  .update(`gentlemens-lunch.invitation.v1:${token}`).digest("hex");

async function main() {
  const raw = process.argv.slice(2);
  assertStrictlyLocalOnly(raw);
  const { flags, positionals } = parseCliArgs(raw);
  const review = flags.has("review");
  const sendTest = flags.get("send-test") === "true";
  if (!sendTest && flags.has("send-test")) throw new Error("Use --send-test with --id and --confirm to deliver a reviewed test.");
  if (sendTest && flags.get("player") !== (review ? "robert" : "jack")) {
    throw new Error(review ? "Reviewer email delivery is simulated except for an approved test to Robert."
      : "Real test email is restricted to Jack’s protected roster record.");
  }
  if (sendTest && (positionals.length || flags.get("confirm") !== "true")) {
    throw new Error("Approve the exact local preview before sending with --confirm.");
  }
  const paths = getLocalPhonePaths(review ? REVIEW_STATE_DIR : flags.get("state-dir"));
  const invitesDir = paths.invitationsDir;
  const sqlitePath = findMiniflareSqlitePath(paths.d1Dir);
  if (!sqlitePath) throw new Error(`Start ${review ? "npm run review" : "npm run dev:local-phone"} first.`);
  const db = { target: "sqlite", sqlitePath };
  const competition = sqlLiteral(LOCAL_COMPETITION_ID);

  if (positionals[0] === "revoke") {
    const id = validateScopedId(flags.get("id"), "invitation ID");
    const match = querySqlRows(db, `SELECT id FROM participant_invitations WHERE id = ${sqlLiteral(id)} AND competition_id = ${competition};`);
    if (!match.length) throw new Error("Local invitation was not found.");
    executeSqlScript(db, [
      `UPDATE participant_invitations SET revoked_at = ${sqlLiteral(new Date().toISOString())}
        WHERE id = ${sqlLiteral(id)} AND competition_id = ${competition} AND revoked_at IS NULL;`,
    ]);
    fs.rmSync(path.join(invitesDir, `${id}.html`), { force: true });
    console.log("Local invitation revoked.");
    return;
  }

  if (positionals.length) throw new Error("Unknown invitation command.");
  const player = validateScopedId(flags.get("player"), "contestant ID");

  const runtime = readRuntimeState(paths);
  if (!runtime || !isProcessAlive(runtime.pid) || runtime.sqlitePath !== sqlitePath
    || ![runtime.webPort, runtime.apiPort].every((port) => Number.isInteger(port) && port >= 1024 && port <= 65535)) {
    throw new Error("Start the local website and Worker before creating an invitation.");
  }
  const validLan = isPrivateLanIpv4(runtime.lanIp)
    && detectMacLanIps().some(({ address }) => address === runtime.lanIp);
  if (sendTest && !validLan) throw new Error("Real test email requires an active private LAN address.");
  const host = validLan ? runtime.lanIp : "127.0.0.1";
  const web = `http://${host}:${runtime.webPort}`;
  const api = `http://${host}:${runtime.apiPort}`;
  const checks = await Promise.all([
    fetch(web, { redirect: "error", signal: AbortSignal.timeout(4000) }),
    fetch(`${api}/api/competitions/${LOCAL_COMPETITION_ID}`, {
      headers: { Origin: web }, redirect: "error", signal: AbortSignal.timeout(4000),
    }),
  ]).catch(() => []);
  const detail = checks[1]?.ok ? await checks[1].json().catch(() => null) : null;
  if (!checks[0]?.ok || checks[1]?.headers.get("access-control-allow-origin") !== web
    || detail?.competition?.id !== LOCAL_COMPETITION_ID || !detail.competition.acceptingSubmissions) {
    throw new Error("The local website and GL27 API must be reachable and open for submissions.");
  }

  const roster = querySqlRows(db, `SELECT p.display_name, u.email FROM participants p JOIN users u ON u.id = p.user_id
    WHERE p.competition_id = ${competition} AND p.participant_id = ${sqlLiteral(player)} AND u.is_active = 1;`);
  if (!roster[0]?.email?.endsWith("@gl-synth.example")) throw new Error("Invitations require an active synthetic local contestant.");

  const cutoff = detail.competition.exclusiveCutoffAt;
  const makeEmail = (token) => {
    const link = new URL(web);
    link.searchParams.set("api", api);
    link.hash = `invite/${LOCAL_COMPETITION_ID}/${token}`;
    return createInvitationEmail({
      name: roster[0].display_name, link: link.href, cutoff, year: detail.competition.year, localTest: true,
    });
  };
  if (sendTest) {
    const id = validateScopedId(flags.get("id"), "invitation ID");
    const row = querySqlRows(db, `SELECT token_digest FROM participant_invitations
      WHERE id = ${sqlLiteral(id)} AND competition_id = ${competition} AND participant_id = ${sqlLiteral(player)}
      AND expires_at = ${sqlLiteral(cutoff)} AND revoked_at IS NULL;`)[0];
    if (!row) throw new Error("Create and review a current local invitation for the test contestant first.");
    const preview = readPrivateFile(path.join(invitesDir, `${id}.html`), "invitation preview");
    const token = preview.match(/#invite\/GL27\/([A-Za-z0-9_-]{43})"/)?.[1];
    if (!token || digestToken(token) !== row.token_digest) throw new Error("The preview does not match the invitation.");
    const email = makeEmail(token);
    if (email.html !== preview) throw new Error("The preview changed. Create and review a new preview.");
    const apiKey = readLocalResendKey({ review });
    const recipient = review
      ? { displayName: roster[0].display_name, email: getReviewerTestRecipient() }
      : getJackTestRecipient();
    const payload = buildResendPayload(email, recipient);
    const marker = review ? path.join(paths.stateDir, "review-resend-attempt")
      : path.join(invitesDir, `${id}.resend-attempt`);
    try {
      fs.writeFileSync(marker, new Date().toISOString() + "\n", { flag: "wx", mode: 0o600 });
    } catch (error) {
      if (error.code === "EEXIST") throw new Error("Test already attempted. Check Resend before taking further action.");
      throw error;
    }
    const providerId = await sendResendInvitation({
      apiKey, payload, idempotencyKey: `local-test/${id}`,
    });
    fs.appendFileSync(marker, providerId + "\n");
    console.log(`Resend accepted the single local test invitation. Email ID: ${providerId}`);
    return;
  }

  const id = `invite-${randomUUID()}`;
  const token = randomBytes(32).toString("base64url");
  const digest = digestToken(token);
  const now = new Date().toISOString();
  const email = makeEmail(token);

  executeSqlScript(db, [
    `INSERT INTO participant_invitations (id, competition_id, participant_id, token_digest, created_at, expires_at)
     VALUES (${[id, LOCAL_COMPETITION_ID, player, digest, now, cutoff].map(sqlLiteral).join(", ")});`,
  ]);
  console.log(`Local invitation ID: ${id}`);
  console.log(`Private email preview: ${writeInvitationPreview(invitesDir, id, email)}`);
}

main().catch((error) => {
  // SQLite/stdout errors can contain SQL details. Report only our explicit errors.
  const safe = error instanceof InvitationDeliveryError
    || (error?.constructor === Error && !error.code && !error.stderr && !error.stdout);
  console.error(safe ? error.message : "Local invitation operation failed. Check the local server and mail settings.");
  process.exitCode = 1;
});
