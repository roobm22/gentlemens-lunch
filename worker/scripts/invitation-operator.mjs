#!/usr/bin/env node
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { parseCliArgs, validateScopedId } from "./_db-cli.mjs";
import { readPrivateFile } from "./_invitation-mail.mjs";

const CONFIG = path.join(os.homedir(), ".config", "gentlemens-lunch");
const ENDPOINT = "https://api.molinagentlemen.us/api/operator/invitations";

async function main() {
  const { flags, positionals } = parseCliArgs(process.argv.slice(2));
  const [action] = positionals;
  if (!["preview", "send", "reissue", "revoke"].includes(action) || positionals.length !== 1) {
    throw new Error("Choose preview, send, reissue, or revoke.");
  }
  if (action !== "preview" && flags.get("confirm") !== "true") {
    throw new Error("Send, reissue, and revoke require --confirm after maintainer approval.");
  }
  const competitionId = validateScopedId(flags.get("competition"), "competition ID");
  const participantId = validateScopedId(flags.get("player"), "contestant ID");
  const replaces = action === "reissue" ? validateScopedId(flags.get("replaces"), "replaced invitation ID") : null;
  const reason = flags.get("reason");
  // --reminder previews the reminder wording; the reissue then uses whatever wording was previewed.
  const reminder = flags.get("reminder") === "true";
  if (reminder && action !== "preview") {
    throw new Error("Use --reminder with preview; the reissue uses the wording you previewed.");
  }
  if (action === "reissue" && (typeof reason !== "string" || reason === "true")) {
    throw new Error("Reissue requires --reason with a short description (no addresses).");
  }
  const token = readPrivateFile(path.join(CONFIG, "invitation-operator.key"), "operator key").trim();
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) throw new Error("Invalid invitation operator key.");

  const directory = path.join(CONFIG, "invitation-previews", competitionId, participantId);
  const summaryFile = path.join(directory, "approval.json");
  const body = { action, competitionId, participantId };
  if (action === "preview" && reminder) body.wording = "reminder";
  if (action === "send") {
    const { cutoff, approvedPreview, wording } = JSON.parse(readPrivateFile(summaryFile, "preview approval"));
    if ((wording ?? "invitation") !== "invitation" || !approvedPreview) {
      throw new Error("A first invitation uses the standard wording. Preview again without --reminder.");
    }
    Object.assign(body, { expectedCutoff: cutoff, approvedPreview });
  } else if (action === "reissue") {
    const { cutoff, reissue, wording } = JSON.parse(readPrivateFile(summaryFile, "preview approval"));
    if (reissue?.replaces !== replaces) {
      throw new Error("The approved preview does not name that invitation. Preview again and review it.");
    }
    Object.assign(body, {
      expectedCutoff: cutoff, approvedPreview: reissue.approvedReissue, replacesInvitationId: replaces, reason,
      wording: wording ?? "invitation",
    });
  }
  const response = await fetch(ENDPOINT, {
    method: "POST",
    redirect: "error",
    signal: AbortSignal.timeout(25000),
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    console.error(`Invitation request failed (HTTP ${response.status}). ${result.error || ""}`);
    process.exitCode = 1;
    return;
  }
  if (action === "preview") {
    fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
    const previewFile = path.join(directory, "invitation.html");
    const staging = fs.mkdtempSync(path.join(directory, "preview-"));
    try {
      const stagedHtml = path.join(staging, "invitation.html");
      const stagedSummary = path.join(staging, "approval.json");
      fs.writeFileSync(stagedHtml, result.email.html, { mode: 0o600 });
      fs.writeFileSync(stagedSummary, JSON.stringify({
        cutoff: result.cutoff, wording: result.wording ?? "invitation",
        approvedPreview: result.approvedPreview, reissue: result.reissue ?? null,
      }), { mode: 0o600 });
      fs.renameSync(stagedHtml, previewFile);
      fs.renameSync(stagedSummary, summaryFile);
    } finally {
      fs.rmSync(staging, { recursive: true, force: true });
    }
    console.log(`Invitation preview: ${previewFile}\nExclusive cutoff (UTC): ${result.cutoff}`);
    console.log(`Wording: ${result.wording ?? "invitation"}`);
    console.log(`Current invitation: ${result.currentInvitationId ?? "none issued"}`);
    if (result.reissue) console.log(`A reissue may name: --replaces ${result.reissue.replaces}`);
  } else if (action === "reissue") {
    console.log(`Resend accepted the replacement invitation. Email ID: ${result.id}`);
    console.log(`New invitation: ${result.invitationId} (replaces ${replaces}, now revoked)`);
  } else {
    console.log(action === "send" ? `Resend accepted the invitation. Email ID: ${result.id}`
      : `Invitation revoked: ${result.invitationId ?? "current invitation"}`);
  }
}

main().catch((cause) => {
  const safe = cause.constructor === Error && !cause.code;
  console.error(safe ? cause.message : "Invitation operator request failed.");
  process.exitCode = 1;
});
