/**
 * Known weaknesses in app images (ADR 0009): the Security card that turns the Trivy scan on, sets the
 * hour of the daily database update and the Java database, starts "Scan now", and lists the apps
 * that have a serious weakness with a fix.
 */
import { api } from '../../api.js';
import { formatDateTime } from '../../format.js';
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { cardTrouble } from './card-state.js';

const hourWord = (h) => `${String(h).padStart(2, '0')}:00`;
const when = (ts) => (ts ? formatDateTime(ts * 1000) : '');
const badgeWord = (count) =>
  t('ascan.badge', '{count, plural, one {# serious, fix available} other {# serious, fix available}}', { count });

function offHtml(st) {
  return html`<p class="nsv-xs-muted">${t('ascan.intro', "Lists the software in each app's image with Trivy and compares it with a public list of known weaknesses. An app gets a badge only when a Critical or High weakness has a fix in a newer image.")}</p>
    <div class="nsv-xs-muted">${t('ascan.cost', "Downloads Trivy and its weakness database (about 160 MB, 2 GB on disk), then reads every app's image once, which can take a while. The database is downloaded again once a day; your apps are compared on this Kiboto, with no network.")}</div>
    ${st.pinned ? '' : html`<div class="pa-warn">${t('ascan.no_pin', 'This Kiboto version has no tested Trivy image recorded, so the scan cannot be turned on.')}</div>`}
    <button type="button" class="btn-pill-toggle is-primary is-small" data-ascan="on"${st.pinned ? '' : ' disabled'}>${t('ascan.turn_on', 'Turn on the scan')}</button>`;
}

function stateHtml(st) {
  if (st.job)
    return html`<div class="nsv-xs-muted">${t('ascan.running', 'Checking the apps… (Tasks shows how far it is)')}</div>`;
  if (st.waiting)
    return html`<div class="nsv-xs-muted">${t('ascan.waiting', "Waiting for the drive with Kiboto's data to wake up.")}</div>`;
  const db = st.db_updated_at
    ? html`<div class="nsv-xs-muted">${t('ascan.db', 'Database from {built}, downloaded {updated}', { built: when(st.db_built_at) || '?', updated: when(st.db_updated_at) })}</div>`
    : '';
  // in the reader's language where the server has words for it
  const why = st.last_error_id ? t(st.last_error_id, st.last_error, st.last_error_params || {}) : st.last_error;
  const err = st.last_error
    ? html`<div class="pa-warn">${t('ascan.db_failed', 'The last database download failed: {error}', { error: why })}</div>`
    : '';
  return html`${db}${err}`;
}

function appsHtml(rows) {
  const serious = rows.filter((r) => r.serious);
  const unread = rows.filter((r) => !r.sbom_at).length;
  const lead = serious.length
    ? t('ascan.some', '{count, plural, one {# app has} other {# apps have}} serious weaknesses with a fix.', {
        count: serious.length,
      })
    : t('ascan.none', 'No app has a serious weakness with a fix.');
  return html`<div class="${serious.length ? 'pa-warn' : 'nsv-xs-muted'}">${lead}</div>
    ${serious.length ? html`<ul class="ascan-list">${serious.map((r) => html`<li><strong>${r.name}</strong> · ${badgeWord(r.serious)}</li>`)}</ul>` : ''}
    ${unread ? html`<div class="nsv-xs-muted-2">${t('ascan.unread', '{count, plural, one {# app is} other {# apps are}} not read yet. Scan now reads them.', { count: unread })}</div>` : ''}`;
}

/** The card's body. */
export function appScanHtml(st) {
  if (!st.on) return String(offHtml(st));
  const hours = Array.from(
    { length: 24 },
    (_, h) => html`<option value="${h}"${h === st.hour ? ' selected' : ''}>${hourWord(h)}</option>`
  );
  return String(html`${stateHtml(st)}${appsHtml(st.apps || [])}
    <label class="nsv-xs-muted ascan-row">${t('ascan.hour', 'Download the database daily at')}
      <select data-ascan-hour>${hours}</select></label>
    <label class="nsv-xs-muted ascan-row"><input type="checkbox" data-ascan-java${st.java ? ' checked' : ''}>
      ${t('ascan.java', 'Also download the Java database (about 1 GB more, 1.6 GB on disk, for apps written in Java)')}</label>
    <div class="ascan-row">
      <button type="button" class="btn-pill-toggle is-small" data-ascan="now"${st.job ? ' disabled' : ''}>${t('ascan.now', 'Scan now')}</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-ascan="off">${t('ascan.turn_off', 'Turn off')}</button>
    </div>`);
}

async function load(box) {
  box.innerHTML = appScanHtml(await api.get('/api/docker/scan'));
}

async function act(box, fn) {
  try {
    await fn();
    await load(box);
  } catch (err) {
    if (/** @type {any} */ (err).status !== 428) showToast(/** @type {Error} */ (err).message, 'error');
  }
}

const settings = (body) => api.put('/api/docker/scan/settings', body);

function wire(box) {
  box.addEventListener('click', (e) => {
    const action = /** @type {Element} */ (e.target).closest('[data-ascan]')?.getAttribute('data-ascan');
    if (action === 'on') act(box, () => settings({ on: true }));
    if (action === 'off')
      showDangerConfirm(
        t('setc.ascan_off_title', 'Turn off the app check?'),
        t('setc.ascan_off_q', 'App images are no longer checked for known weaknesses each day.'),
        () => act(box, () => settings({ on: false }))
      );
    if (action === 'now')
      act(box, async () => {
        await api.post('/api/docker/scan/now', {});
        showToast(t('ascan.started', 'The check runs in the background; Tasks shows how far it is.'), 'success');
      });
  });
  box.addEventListener('change', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.hasAttribute('data-ascan-hour')) act(box, () => settings({ hour: Number(el.value) }));
    if (el.hasAttribute('data-ascan-java')) act(box, () => settings({ java: el.checked }));
  });
}

/** Adds the card below the malware scan (or the Security Advisor) and fills it. */
export async function renderAppScan() {
  const anchor = document.getElementById('sec-advisor-card');
  if (!anchor) return;
  let card = document.getElementById('sec-app-scan');
  if (!card) {
    card = document.createElement('section');
    card.id = 'sec-app-scan';
    card.className = 'sec-advisor-card';
    card.innerHTML = html`<div class="sec-row"><span class="sec-row-sm-bold-strong">${t('ascan.title', 'Known weaknesses in app images')}</span></div><div data-ascan-body aria-live="polite">…</div>`;
    (document.getElementById('sec-malware-scan') || document.getElementById('sec-outside-checks') || anchor).after(
      card
    );
  }
  const box = /** @type {HTMLElement} */ (card.querySelector('[data-ascan-body]'));
  if (!box.dataset.bound) {
    box.dataset.bound = '1';
    wire(box);
  }
  try {
    await load(box);
  } catch (err) {
    cardTrouble(box, err, renderAppScan);
  }
}
