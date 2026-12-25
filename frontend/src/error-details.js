/**
 * Lightweight shared error-detail store & explainer hook (keeps the full error-text catalog
 * out of the initial boot bundle until an API error occurs).
 */

const DETAILS = new Map();

/** Keeps the server's own words behind a translated message, for the toast's "Details". */
export function rememberDetails(message, detail) {
  if (!detail || message.includes(detail)) return;
  if (DETAILS.size >= 50) DETAILS.delete(DETAILS.keys().next().value);
  DETAILS.set(message, detail);
}

/** The server's wording behind an error message, when the message is a translation. */
export function detailsFor(message) {
  return DETAILS.get(String(message || '')) || '';
}

/** @type {((detail: string, error: string, body?: any) => string) | null} */
let _explainer = null;

/** Registers the full error-text explainer once error-text.js loads. */
export function registerErrorExplainer(fn) {
  _explainer = typeof fn === 'function' ? fn : null;
}

/** Explains an error synchronously when error-text.js is loaded, else returns the server detail. */
export function explainErrorSync(detail, error, body = null) {
  if (_explainer) return _explainer(detail, error, body);
  return String(detail || '').trim();
}
