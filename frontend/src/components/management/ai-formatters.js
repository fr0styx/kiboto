/**
 * Pure formatting and presentation helpers extracted from management/ai.js.
 * Re-exported by management/ai.js to preserve all existing import paths.
 */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';
import { currentUser } from '../../route-access.js';

export const said = (how, own) => serverSaid({ text: how }, own || '');
const FIT_MARK = { best_match: '★ ', compatible: '✓ ' };

/** The sentences of an answer that the sources do not back up (AI-1), for a closer look. */
export function unsupportedHtml(detail) {
  const rows = (detail && Array.isArray(detail.sentences) ? detail.sentences : []).filter((r) => !r.supported);
  if (!rows.length) return '';
  return `<details class="ai-unsupported"><summary>${escapeHtml(t('ai.unsupported_title', 'Not found in the sources'))} (${rows.length})</summary><ul>${rows
    .map((r) => `<li>${escapeHtml(r.text)}</li>`)
    .join('')}</ul></details>`;
}

/**
 * Where this person's recent searches are kept in this browser (AI 3: each person's own). One key
 * was shared by everyone who signed in here, so the next person saw what the last one looked for.
 */
export function aiHistoryKey(user = currentUser()) {
  const who = String(user?.username || user?.id || '').toLowerCase();
  return who ? `kiboto_ai_search_history:${who}` : '';
}

/** A model's fit badge: the server's words in the reader's language, or ours when it sent none. */
export function fitBadge(m, hasWarn, isRec) {
  if (m.fit_badge_text)
    return `${hasWarn ? '⚠️ ' : FIT_MARK[m.fit_status] || ''}${said(m.fit_badge_text, m.fit_badge)}`;
  if (m.fit_badge) return m.fit_badge;
  if (hasWarn) return `⚠️ ${t('ait.badge_no_fit', "Doesn't fit this Kiboto")}`;
  return isRec ? `★ ${t('ait.badge_recommended', 'Recommended')}` : `✓ ${t('ait.badge_fits', 'Fits this Kiboto')}`;
}

/** The words on the active model's card. */
export const activeWord = (hasWarn) =>
  hasWarn ? `⚠️ ${t('ait.active_over', 'Active (too big for this Kiboto)')}` : `✓ ${t('ait.active', 'Active')}`;

/** Why a model suits (or does not suit) this NAS, and what it is for, in the reader's language. */
export function modelWords(m) {
  return {
    warning:
      said(m.warning_text || m.fit_reason_text, m.warning_message || m.fit_reason) ||
      t('ait.warn_default', 'This model needs more memory than this Kiboto has.'),
    why: said(m.why_recommended_text, m.why_recommended),
    useCase: said(m.use_case_text, m.use_case),
    device: said(m.target_device_text, m.target_device),
  };
}

/**
 * Why a file could not be read, in words (AI finding 20). The server stores "parse_error" for
 * every file it could not read; anything else it sends is shown as it is.
 * @param {string | undefined} reason
 */
export function learnReason(reason) {
  const r = String(reason || '').trim();
  return !r || r === 'parse_error' || r === 'error' ? t('ait.why_error', 'Kib could not open this file.') : r;
}

/**
 * Names the time zone of Kib's reading hours (AI finding 28): the household's zone from General.
 * @param {string | undefined} zone
 */
export function renderScheduleZone(zone) {
  const el = document.getElementById('ai-schedule-zone');
  if (!el) return;
  el.hidden = !zone;
  el.textContent = zone
    ? t('ait.schedule_zone', 'Times are in {zone}, the time zone set under General.', { zone })
    : '';
}

/** "p. 4" for a passage from a PDF page (AI-21); empty otherwise. */
export function citationPage(c) {
  const n = Number(c?.page) || 0;
  return n > 0 ? t('ai.page_n', 'p. {n}', { n }) : '';
}

export function extractCategoryCount(groupObj) {
  if (Array.isArray(groupObj)) return groupObj.length;
  if (groupObj && typeof groupObj === 'object') {
    if (typeof groupObj.count === 'number') return groupObj.count;
    if (Array.isArray(groupObj.items)) return groupObj.items.length;
  }
  return Number(groupObj) || 0;
}
