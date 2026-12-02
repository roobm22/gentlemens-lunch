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
  if (!["preview", "send", "revoke"].includes(action) || positionals.length !== 1) {
    throw new Error("Choose preview, send, or revoke.");
  }
  if (action !== "preview" && flags.get("confirm") !== "true") {
    throw new Error("Send and revoke require --confirm after maintainer approval.");
  }
  const competitionId = validateScopedId(flags.get("competition"), "competition ID");
  const participantId = validateScopedId(flags.get("player"), "contestant ID");
  const token = readPrivateFile(path.join(CONFIG, "invitation-operator.key"), "operator key").trim();
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) throw new Error("Invalid invitation operator key.");

  const directory = path.join(CONFIG, "invitation-previews", competitionId, participantId);
  const summaryFile = path.join(directory, "approval.json");
  const body = { action, competitionId, participantId };
  if (action === "send") {
    const { cutoff, approvedPreview } = JSON.parse(readPrivateFile(summaryFile, "preview approval"));
    Object.assign(body, { expectedCutoff: cutoff, approvedPreview });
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
        cutoff: result.cutoff, approvedPreview: result.approvedPreview,
      }), { mode: 0o600 });
      fs.renameSync(stagedHtml, previewFile);
      fs.renameSync(stagedSummary, summaryFile);
    } finally {
      fs.rmSync(staging, { recursive: true, force: true });
    }
    console.log(`Invitation preview: ${previewFile}\nExclusive cutoff (UTC): ${result.cutoff}`);
  } else {
    console.log(action === "send" ? `Resend accepted the invitation. Email ID: ${result.id}` : "Invitation revoked.");
  }
}

main().catch((cause) => {
  const safe = cause.constructor === Error && !cause.code;
  console.error(safe ? cause.message : "Invitation operator request failed.");
  process.exitCode = 1;
});
