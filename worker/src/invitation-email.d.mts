export const INVITATION_SENDER: string;

export interface InvitationEmail {
  subject: string;
  text: string;
  html: string;
}

export function createInvitationEmail(params: {
  name: string;
  link: string;
  cutoff: string;
  year: number;
  localTest?: boolean;
}): InvitationEmail;

export function buildResendPayload(email: InvitationEmail, recipient: string): string;

export class InvitationDeliveryError extends Error {
  readonly retryable: boolean;
}

export function sendResendInvitation(params: {
  apiKey: string;
  payload: string;
  idempotencyKey: string;
  fetchEmail?: typeof fetch;
}): Promise<string>;
