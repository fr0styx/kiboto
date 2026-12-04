/**
 * Known weaknesses in an app's image, in its details window (ADR 0009): the serious ones that have a
 * fix first, then the rest folded, and one plain sentence on what it means. Shown only while the
 * scan is on (Settings → Security).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { formatDateTime } from '../format.js';

/** @type {Record<string, () => string>} */
const SEV = {
  CRITICAL: () => t('ascan.sev_critical', 'Critical'),
  HIGH: () => t('ascan.sev_high', 'High'),
  MEDIUM: () => t('ascan.sev_medium', 'Medium'),
  LOW: () => t('ascan.sev_low', 'Low'),
  UNKNOWN: () => t('ascan.sev_unknown', 'Unknown'),
};
const SERIOUS = ['CRITICAL', 'HIGH'];

const sevWord = (s) => (SEV[s] || SEV.UNKNOWN)();
const isSerious = (f) => SERIOUS.includes(f.severity) && Boolean(f.fixed);

function findingHtml(f) {
  const version = f.fixed
    ? t('ascan.fixed_in', '{pkg} {installed}, fixed in {fixed}', f)
    : t('ascan.no_fix', '{pkg} {installed}, no fix yet', f);
  return html`<li class="ci-weak-item">
    <span class="ci-weak-sev is-${String(f.severity || '').toLowerCase()}">${sevWord(f.severity)}</span>
    <strong>${f.id}</strong> · ${version}
    ${f.kev ? html`<span class="ci-weak-kev">${t('ascan.kev', 'Being exploited')}</span>` : ''}
  </li>`;
}

/** Sum of a {SEVERITY: n} map over some severities. */
const total = (counts, keys) => keys.reduce((n, k) => n + (Number(counts?.[k]) || 0), 0);

/**
 * The block for one image's record (GET /api/docker/scan/{image_id}); a short line when it was not
 * read yet or could not be read.
 * @param {any} rec
 */
export function weaknessHtml(rec) {
  const head = html`<div class="ci-xs-bold-strong">${t('ascan.ci_title', 'Known weaknesses in its image')}</div>`;
  if (!rec || !rec.sbom_at) {
    const why = rec?.error
      ? t('ascan.ci_error', 'Its image could not be read: {error}', { error: rec.error })
      : t('ascan.ci_not_yet', 'Its image has not been read yet.');
    return String(html`${head}<p class="nsv-xs-muted">${why}</p>`);
  }
  const findings = rec.findings || [];
  const serious = findings.filter(isSerious);
  const rest = findings.filter((f) => !isSerious(f));
  const noFix = total(rec.counts, SERIOUS) - total(rec.fixable, SERIOUS);
  const lower = total(rec.counts, ['MEDIUM', 'LOW', 'UNKNOWN']);
  const lead = rec.serious
    ? t(
        'ascan.ci_lead',
        '{count, plural, one {# serious weakness has} other {# serious weaknesses have}} a fix in a newer image.',
        { count: rec.serious }
      )
    : t('ascan.ci_lead_none', 'No serious weakness with a fix.');
  return String(html`${head}
    <p class="ci-weak-lead">${lead}</p>
    ${serious.length ? html`<ul class="ci-weak-list">${serious.map(findingHtml)}</ul>` : ''}
    ${
      rest.length
        ? html`<details class="ci-weak-more"><summary>${t('ascan.ci_more', '{nofix} serious without a fix yet, {lower} lower', { nofix: noFix, lower })}</summary>
          <ul class="ci-weak-list">${rest.map(findingHtml)}</ul></details>`
        : ''
    }
    <p class="nsv-xs-muted">${t('ascan.ci_note', "Kiboto can't tell whether the app uses the weak part. The fix is a newer image: update the app when one is offered.")}</p>
    ${rec.matched_at ? html`<p class="nsv-xs-muted-2">${t('ascan.ci_checked', 'Checked {when}', { when: formatDateTime(rec.matched_at * 1000) })}</p>` : ''}`);
}

/**
 * Fills the block for the app `name` (hidden while the scan is off or the app is not listed).
 * @param {HTMLElement | null} el
 * @param {string} name the container's name
 */
export async function renderWeakness(el, name) {
  if (!el) return;
  el.hidden = true;
  try {
    const st = await api.get('/api/docker/scan', { ttlMs: 10000 });
    const row = st?.on ? (st.apps || []).find((/** @type {any} */ r) => r.name === name) : null;
    if (!row) return;
    const rec = row.sbom_at ? await api.get(`/api/docker/scan/${encodeURIComponent(row.image_id)}`) : row;
    el.innerHTML = weaknessHtml(rec);
    el.hidden = false;
  } catch {
    el.hidden = true;
  }
}
