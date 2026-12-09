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

export type InvitationWording = "invitation" | "reminder";

export const INVITATION_WORDINGS: readonly InvitationWording[];

export function createInvitationEmail(params: {
  name: string;
  link: string;
  cutoff: string;
  year: number;
  localTest?: boolean;
  wording?: InvitationWording;
}): InvitationEmail;

export function formatRecipientMailbox(recipient: EmailRecipient): string;

export function buildResendPayload(email: InvitationEmail, recipient: EmailRecipient): string;

export interface ProtectedRosterContestant {
  readonly displayName?: unknown;
  readonly email?: unknown;
  readonly isActive?: unknown;
  readonly emailOptIn?: unknown;
}

export interface ProtectedRoster {
  readonly competitionId?: unknown;
  readonly contestants?: readonly ProtectedRosterContestant[];
}

export function listApprovedAnnouncementRecipients(
  roster: ProtectedRoster,
  competitionId: string,
): EmailRecipient[];

export function buildAnnouncementPayload(
  email: InvitationEmail,
  recipients: readonly EmailRecipient[],
  approval: { roster: ProtectedRoster; competitionId: string },
): string;

export class InvitationDeliveryError extends Error {
  readonly retryable: boolean;
}

export function sendResendInvitation(params: {
  apiKey: string;
  payload: string;
  idempotencyKey: string;
  fetchEmail?: typeof fetch;
}): Promise<string>;
