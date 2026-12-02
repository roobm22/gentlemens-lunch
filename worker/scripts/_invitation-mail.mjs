import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { REPO_ROOT } from "./_db-cli.mjs";

const { formatCutoffDisplayET } = createRequire(import.meta.url)(path.join(REPO_ROOT, "site/submissions.js"));
const SUBJECT = "Gentlemen’s Lunch — Enter Your 2027 Picks";
const MAILBOX = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$/;
const html = (value) => String(value).replace(/[&<>"']/g, (c) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
));

export function createInvitationEmail({ name, link, cutoff }) {
  const deadline = formatCutoffDisplayET(cutoff);
  return {
    subject: SUBJECT,
    text: `Hi ${name},\n\nEnter your 2027 Gentlemen’s Lunch picks by ${deadline}.\n\n${link}\n\nUse this same private link to revise your picks before the deadline. Keep it for yourself.\n`,
    html: `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer"><title>${html(SUBJECT)}</title></head>
<body style="font:16px/1.55 system-ui,sans-serif;color:#202923;padding:16px">
<main style="max-width:540px;margin:auto">
<h1 style="font:700 26px Georgia,serif">Gentlemen’s Lunch</h1>
<p>Hi ${html(name)},</p>
<p>Enter your 2027 picks by <strong>${html(deadline)}</strong>.</p>
<p><a href="${html(link)}" rel="noreferrer" style="display:inline-block;background:#0f4d2e;color:white;padding:12px 20px;border-radius:8px;font-weight:700">Enter Your Picks</a></p>
<p>Use this same private link to revise your picks before the deadline. Keep it for yourself.</p>
<p style="overflow-wrap:anywhere"><a href="${html(link)}" rel="noreferrer">${html(link)}</a></p>
</main></body></html>`,
  };
}

export function privatePreviewTransport(directory) {
  return {
    async send(email, { id }) {
      fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
      const file = path.join(directory, `${id}.html`);
      fs.writeFileSync(file, email.html, { flag: "wx", mode: 0o600 });
      return { previewFile: file };
    },
  };
}

function readPrivateJson(filename, label) {
  try {
    const stat = fs.lstatSync(filename);
    if (!stat.isFile() || (stat.mode & 0o077) || stat.uid !== process.getuid()) throw new Error();
    return JSON.parse(fs.readFileSync(filename, "utf8"));
  } catch {
    throw new Error(`Set up the owner-only ${label} file (mode 600). See docs/local-mobile-testing.md.`);
  }
}

export function getJackTestRecipient() {
  const file = path.join(os.homedir(), ".config/gentlemens-lunch/gl27-roster.private.json");
  const matches = readPrivateJson(file, "GL27 roster").contestants?.filter((r) => r.userId === "jack");
  if (matches?.length !== 1 || !MAILBOX.test(matches[0].email || "")) {
    throw new Error("The protected roster needs a single valid Jack email record.");
  }
  return matches[0].email;
}

const b64 = (content) => Buffer.from(content, "utf8").toString("base64");

function formatInvitationMime(email, from, to) {
  const boundary = "gl-invitation-alternative";
  const lines = [
    `From: ${from}`, `To: ${to}`, `Subject: =?UTF-8?B?${b64(email.subject)}?=`,
    `Date: ${new Date().toUTCString()}`, "MIME-Version: 1.0",
    `Content-Type: multipart/alternative; boundary="${boundary}"`, "",
  ];
  for (const [type, content] of [["plain", email.text], ["html", email.html]]) {
    lines.push(`--${boundary}`, `Content-Type: text/${type}; charset=UTF-8`,
      "Content-Transfer-Encoding: base64", "", ...b64(content).match(/.{1,76}/g));
  }
  return [...lines, `--${boundary}--`, ""].join("\r\n");
}

export function keychainSmtpTransport() {
  const file = path.join(os.homedir(), ".config/gentlemens-lunch/invitation-smtp.json");
  const { smtpUrl, username, from } = readPrivateJson(file, "invitation SMTP settings");
  let url;
  try { url = new URL(smtpUrl); } catch { /* rejected below */ }
  if (!url || !["smtps:", "smtp:"].includes(url.protocol) || !url.hostname || url.username || url.password
    || url.search || url.hash || !["", "/"].includes(url.pathname) || !MAILBOX.test(from || "")
    || typeof username !== "string" || !username || /[:\x00-\x1f\x7f]/.test(username)) {
    throw new Error("Invalid invitation SMTP settings. Supply a TLS SMTP endpoint, username and verified From address.");
  }

  let password;
  try {
    password = execFileSync("/usr/bin/security", [
      "find-generic-password", "-s", "gentlemens-lunch-invitation-smtp", "-a", username, "-w",
    ], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).replace(/\r?\n$/, "");
    if (!password || /[\x00-\x1f\x7f]/.test(password)) throw new Error();
  } catch {
    throw new Error("No usable invitation SMTP password in macOS Keychain. See docs/local-mobile-testing.md.");
  }

  return createSmtpTransport({ url: url.href, username, from, password });
}

export function createSmtpTransport({ url, username, from, password }) {
  return {
    async send(email, { to }) {
      if (!MAILBOX.test(to || "")) throw new Error("Invalid test recipient.");
      const message = formatInvitationMime(email, from, to);
      // Python is already required for local scoring. Pass the envelope, credentials
      // and message through stdin so they stay out of process arguments and disk.
      const script = `
import json, smtplib, ssl, sys
from urllib.parse import urlsplit

data = json.load(sys.stdin)
url = urlsplit(data["url"])
context = ssl.create_default_context()
if url.scheme == "smtps":
    client = smtplib.SMTP_SSL(url.hostname, url.port or 465, timeout=10, context=context)
else:
    client = smtplib.SMTP(url.hostname, url.port or 587, timeout=10)
try:
    if url.scheme == "smtp":
        client.starttls(context=context)
    client.login(data["username"], data["password"])
    client.sendmail(data["sender"], [data["recipient"]], data["message"])
finally:
    client.close()
`;
      await new Promise((resolve, reject) => {
        const child = spawn("python3", ["-c", script], { stdio: ["pipe", "ignore", "ignore"] });
        const failed = () => reject(new Error("SMTP acceptance could not be confirmed. Check the inbox before trying again."));
        const timeout = setTimeout(() => child.kill(), 30000);
        child.on("error", failed);
        child.on("close", (code) => {
          clearTimeout(timeout);
          if (code === 0) resolve();
          else failed();
        });
        child.stdin.on("error", () => {});
        child.stdin.end(JSON.stringify({ url, username, password, sender: from, recipient: to, message }));
      });
      return { accepted: true };
    },
  };
}
