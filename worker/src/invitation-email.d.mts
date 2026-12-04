export const INVITATION_SENDER: string;

export interface InvitationEmail {
  subject: string;
  text: string;
  html: string;
}

export interface EmailRecipient {
  readonly displayName: string;
  readonly email: string;
}

export function createInvitationEmail(params: {
  name: string;
  link: string;
  cutoff: string;
  year: number;
  localTest?: boolean;
}): InvitationEmail;

export function formatRecipientMailbox(recipient: EmailRecipient): string;

export function buildResendPayload(email: InvitationEmail, recipient: EmailRecipient): string;

export function buildAnnouncementPayload(email: InvitationEmail, recipients: readonly EmailRecipient[]): string;

export class InvitationDeliveryError extends Error {
  readonly retryable: boolean;
}

export function sendResendInvitation(params: {
  apiKey: string;
  payload: string;
  idempotencyKey: string;
  fetchEmail?: typeof fetch;
}): Promise<string>;
