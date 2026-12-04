/* Gentlemen's Lunch runtime submission configuration.
 * Native GL27 submissions use api.molinagentlemen.us (maintainer-authorized).
 * Urgent stop: pause the Worker first (SUBMISSIONS_PAUSED), which also stops stale cached
 * pages. Setting apiBaseUrl to null only hides the ballot in newly loaded pages.
 * See docs/operations-runbook.md#pause-or-roll-back-submissions.
 */
window.GL_CONFIG = {
  apiBaseUrl: "https://api.molinagentlemen.us",
  nativeSubmissionSeasons: ["GL27"],
};
