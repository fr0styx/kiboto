/**
 * Drive Health, "What changed": a drive's events (verdict changes, the first error, self-tests,
 * firmware, a move to another bay, heat, notes), newest first and grouped by day, from
 * GET /api/drives/{serial}/timeline. An older server has no such address: the section stays hidden.
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { formatDate, formatTime } from '../format.js';
import { reasonText } from './drive-health-summary.js';

const KINDS = {
  verdict: () => t('dhp.tl_verdict', 'Verdict'),
  first_error: () => t('dhp.tl_error', 'First error'),
  test: () => t('dhp.tl_test', 'Self-test'),
  firmware: () => t('dhp.tl_firmware', 'Firmware'),
  bay: () => t('dhp.tl_bay', 'Bay'),
  temperature: () => t('dhp.tl_temp', 'Heat'),
  note: () => t('dhp.tl_note', 'Note'),
};

const DAYS_SHOWN = 3; // the newest days with events; "Show all" opens the rest

/** The events grouped by local day, newest day first: [{day: 'YYYY-MM-DD', ts, events}]. */
export function groupByDay(events) {
  const groups = new Map();
  for (const e of [...(events || [])].filter((x) => x && x.ts).sort((a, b) => b.ts - a.ts)) {
    const d = new Date(e.ts * 1000);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    if (!groups.has(key)) groups.set(key, { day: key, ts: e.ts, events: [] });
    groups.get(key).events.push(e);
  }
  return [...groups.values()];
}

function eventHtml(e) {
  const kind = (KINDS[e.kind] || KINDS.note)();
  return `<li class="dh-tl-event is-${escapeHtml(String(e.kind || 'note'))}">
    <span class="dh-tl-time">${escapeHtml(formatTime(e.ts, undefined, ''))}</span>
    <span class="dh-tl-kind">${escapeHtml(kind)}</span>
    <span class="dh-tl-text">${escapeHtml(reasonText(e))}</span>
  </li>`;
}

/** The list, as HTML: the newest days, then the older ones behind "Show all". */
export function timelineHtml(events, showAll = false) {
  const groups = groupByDay(events);
  if (!groups.length)
    return `<p class="dh-hint">${escapeHtml(t('dhp.tl_none', 'Nothing has changed in the last 90 days.'))}</p>`;
  const shown = showAll ? groups : groups.slice(0, DAYS_SHOWN);
  const days = shown
    .map(
      (
        g
      ) => `<li class="dh-tl-day"><h5 tabindex="-1">${escapeHtml(formatDate(g.ts, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }, g.day))}</h5>
        <ul class="dh-tl-events">${g.events.map(eventHtml).join('')}</ul></li>`
    )
    .join('');
  const more =
    !showAll && groups.length > DAYS_SHOWN
      ? `<button type="button" class="btn-pill-toggle is-small" data-dh-tl-all>${escapeHtml(t('dhp.show_all', 'Show all'))}</button>`
      : '';
  return `<ol class="dh-timeline">${days}</ol>${more}`;
}

/** Reads the timeline of the drive `serial` into `host` and returns its events; hides the section
 *  (and returns null) when there is none. */
export async function mountTimeline(host, serial, isCurrent = () => true) {
  if (!host) return null;
  if (!serial) {
    host.hidden = true;
    return null;
  }
  let events;
  try {
    const data = await api.get(`/api/drives/${encodeURIComponent(serial)}/timeline?days=90`);
    events = data && Array.isArray(data.events) ? data.events : null;
  } catch (e) {
    events = null; // an older server: no timeline
  }
  if (!isCurrent()) return null;
  const body = host.querySelector('.dh-tl-body');
  if (!events || !body) {
    host.hidden = true;
    return null;
  }
  host.hidden = false;
  body.innerHTML = timelineHtml(events);
  body.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement} */ (e.target).closest('[data-dh-tl-all]');
    if (!btn) return;
    body.innerHTML = timelineHtml(events, true);
    /** @type {HTMLElement | null} */ (body.querySelector(`.dh-tl-day:nth-child(${DAYS_SHOWN + 1}) h5`))?.focus?.();
  });
  return events;
}

/** The section's frame, filled by mountTimeline. */
export const timelineSectionHtml = () =>
  `<section class="dh-section" id="dh-timeline" hidden><h4>${escapeHtml(t('dhp.tl_title', 'What changed'))}</h4><div class="dh-tl-body"><p class="dh-hint">${escapeHtml(t('dh.loading', 'Loading…'))}</p></div></section>`;
