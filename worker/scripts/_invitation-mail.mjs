import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const PRIVATE_CONFIG_DIR = path.join(os.homedir(), ".config", "gentlemens-lunch");
const MAILBOX = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$/;

export function readPrivateFile(filename, label) {
  try {
    const stat = fs.lstatSync(filename);
    if (!stat.isFile() || (stat.mode & 0o077) || stat.uid !== process.getuid()) throw new Error();
    return fs.readFileSync(filename, "utf8");
  } catch {
    throw new Error(`The ${label} must be an owner-only file (mode 600).`);
  }
}

export function writeInvitationPreview(directory, id, email) {
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  const previewFile = path.join(directory, `${id}.html`);
  fs.writeFileSync(previewFile, email.html, { flag: "wx", mode: 0o600 });
  return previewFile;
}

export function getJackTestRecipient() {
  const file = path.join(PRIVATE_CONFIG_DIR, "gl27-roster.private.json");
  let matches;
  try {
    matches = JSON.parse(readPrivateFile(file, "GL27 roster")).contestants
      ?.filter((row) => row.userId === "jack");
  } catch {
    throw new Error("Set up the owner-only GL27 roster before sending the local test.");
  }
  if (matches?.length !== 1 || !MAILBOX.test(matches[0].email || "")) {
    throw new Error("The protected roster needs a single valid Jack email record.");
  }
  const { displayName, email } = matches[0];
  return { displayName, email };
}

export function getReviewerTestRecipient() {
  const file = path.join(PRIVATE_CONFIG_DIR, "review-resend-recipient.txt");
  const email = readPrivateFile(file, "reviewer’s own email address").trim();
  if (!MAILBOX.test(email) || /\.(example|test|invalid)$/i.test(email)) {
    throw new Error("The reviewer recipient file must contain one real email address.");
  }
  return email;
}

export function readLocalResendKey({ review = false } = {}) {
  const file = path.join(PRIVATE_CONFIG_DIR, review ? "review-resend-invitations.key" : "resend-invitations.key");
  const apiKey = readPrivateFile(file, "Resend sending key").trim();
  if (!/^re_[A-Za-z0-9_-]+$/.test(apiKey)) throw new Error("Invalid Resend sending key.");
  return apiKey;
}
