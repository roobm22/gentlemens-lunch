export const INVITATION_SENDER = "Gentlemen’s Lunch <commissioner@molinagentlemen.us>";
const RESEND_ENDPOINT = "https://api.resend.com/emails";
const DOT_ATOM = /^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*$/i;
const MAIL_DOMAIN = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])$/i;

export function formatRecipientMailbox({ displayName, email }) {
  if (typeof displayName !== "string" || !displayName.trim() || displayName.length > 120
    || /[\p{Cc}\p{Cs}\p{Zl}\p{Zp}]/u.test(displayName)) {
    throw new Error("Invalid recipient display name.");
  }
  if (typeof email !== "string" || email.length > 254 || /\s/.test(email)) {
    throw new Error("Invalid recipient email address.");
  }
  const [local, domain, extra] = email.split("@");
  if (extra !== undefined || !domain || local.length > 64 || !DOT_ATOM.test(local) || !MAIL_DOMAIN.test(domain)) {
    throw new Error("Invalid recipient email address.");
  }
  // Quote the display name and escape quoted-pairs. Resend handles header encoding.
  return `"${displayName.replace(/["\\]/g, "\\$&")}" <${email}>`;
}
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (character) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[character]
));

export function createInvitationEmail({ name, link, cutoff, year, localTest = false }) {
  const date = new Date(cutoff);
  const clock = new Intl.DateTimeFormat("en-GB", {
    timeZone: "America/New_York", timeStyle: "medium", hourCycle: "h23",
  });
  const day = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York", weekday: "long", month: "long",
    day: "numeric", year: "numeric",
  });
  const eastern = "Eastern time (ET)";
  const deadline = clock.format(date) === "00:00:00" && date.getUTCMilliseconds() === 0
    ? `midnight ${eastern} at the end of ${day.format(new Date(date.getTime() - 1))}`
    : `${day.format(date)} at ${new Intl.DateTimeFormat("en-US", {
      timeZone: "America/New_York", hour: "numeric", minute: "2-digit",
    }).format(date)} ${eastern}`;
  const subject = `${localTest ? "[Local test] " : ""}Gentlemen’s Lunch — Your ${year} invitation`;
  const invitation = localTest
    ? "Try the Gentlemen’s Lunch ballot with sample data. This test uses a simulated deadline."
    : `You’re invited to make your picks for the ${year} Gentlemen’s Lunch.`;
  const revision = "You can return to this link to review and revise your predictions before the deadline.";
  const privacy = "This link is personal to you. Please don’t forward it.";
  const replies = "This sending address is unmonitored.";
  return {
    subject,
    text: `Gentlemen’s Lunch\n\nDear ${name},\n\n${invitation}\n\nPlease submit before ${deadline}.\n\nMake Your Picks\n${link}\n\n${revision}\n${privacy}\n\nThe Commissioner\n\n${replies}\n`,
    html: `<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>${escapeHtml(subject)}</title></head>
<body style="margin:0;background:#f7f4ec;color:#1f2420;font:16px/1.55 Georgia,serif">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="#f7f4ec">
<tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:560px;border:1px solid #e2dccb">
<tr><td bgcolor="#0f4d2e" style="padding:26px 24px;color:#f7f4ec;border-bottom:4px solid #7b1e30">
<h1 style="margin:0;font:700 30px/1.15 Georgia,serif">Gentlemen’s Lunch</h1>
<p style="margin:6px 0 0;color:#f7f4ec;font:14px/1.4 Arial,sans-serif">${escapeHtml(year)} prediction pool</p>
</td></tr>
<tr><td bgcolor="#ffffff" style="padding:22px 24px 26px">
<p style="margin:0 0 12px">Dear ${escapeHtml(name)},</p>
<p style="margin:0 0 14px">${escapeHtml(invitation)}</p>
<p style="margin:0 0 20px;color:#7b1e30"><strong>Submit before ${escapeHtml(deadline)}.</strong></p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>
<td bgcolor="#0f4d2e" style="border-radius:4px">
<a href="${escapeHtml(link)}" rel="noreferrer" style="display:inline-block;border:1px solid #0f4d2e;padding:12px 20px;color:#ffffff;text-decoration:none;font:700 16px/1.4 Arial,sans-serif">Make Your Picks</a>
</td></tr></table>
<p style="margin:20px 0 10px">${revision}</p>
<p style="margin:0 0 18px"><strong>${privacy}</strong></p>
<p style="margin:0">The Commissioner</p>
<p style="margin:14px 0 0;color:#5d645d;font:13px/1.4 Arial,sans-serif">${replies}</p>
</td></tr>
</table></td></tr></table></body></html>`,
  };
}

export function buildResendPayload(email, recipient) {
  return buildAnnouncementPayload(email, [recipient]);
}

export function buildAnnouncementPayload({ subject, text, html }, recipients) {
  if (!recipients.length) throw new Error("An announcement requires at least one recipient.");
  const to = recipients.map(formatRecipientMailbox);
  return JSON.stringify({ from: INVITATION_SENDER, to, subject, text, html });
}

export class InvitationDeliveryError extends Error {
  constructor(message, retryable = false) {
    super(message);
    this.retryable = retryable;
  }
}

export async function sendResendInvitation({ apiKey, payload, idempotencyKey, fetchEmail = fetch }) {
  for (let attempt = 0; attempt < 3; attempt++) {
    let failure;
    let delay = 500 * (2 ** attempt);
    try {
      const response = await fetchEmail(RESEND_ENDPOINT, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${apiKey}`,
          "Content-Type": "application/json",
          "Idempotency-Key": idempotencyKey,
        },
        body: payload,
        redirect: "manual",
        signal: AbortSignal.timeout(4000),
      });
      if (response.ok) {
        const data = await response.json();
        if (typeof data.id === "string" && /^[0-9a-f-]{36}$/i.test(data.id)) return data.id;
        throw new Error("Missing provider receipt");
      }
      const concurrent = response.status === 409
        && (await response.json().catch(() => null))?.name === "concurrent_idempotent_requests";
      const retryable = response.status === 429 || response.status >= 500 || concurrent;
      failure = new InvitationDeliveryError(`Resend returned HTTP ${response.status}.`, retryable);
      const retryAfter = response.headers.get("retry-after");
      if (retryAfter && /^\d+$/.test(retryAfter)) delay = Math.max(delay, Number(retryAfter) * 1000);
    } catch {
      failure = new InvitationDeliveryError("Resend acceptance could not be confirmed.", true);
    }
    if (!failure.retryable || attempt === 2 || delay > 3000) throw failure;
    await new Promise((resolve) => setTimeout(resolve, delay));
  }
  throw new InvitationDeliveryError("Resend acceptance could not be confirmed.", true);
}
