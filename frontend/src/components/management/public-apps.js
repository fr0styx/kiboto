/**
 * Apps from anywhere (RES-6): the card in Network → File Sharing Services that puts a chosen app on
 * the internet through Tailscale Funnel, on a port of its own, always behind Kiboto's sign-in (per-app
 * access: Funnel publishes the sign-in, never the app itself). Kiboto's own page never goes there.
 * "Who can open it" opens the app's access dialog (window.openAppAccess).
 */
import { api } from '../../api.js';
import { installNeedsTailscale, needsTailscaleHtml } from './needs-tailscale.js';
import '../../styles/80-public-apps.css'; // loads with the card, not on every page
import { t } from '../../i18n.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { escapeHtml } from '../../utils.js';
import { funnelStepsHtml, recheckWhileOpen } from './funnel-steps.js';

const $ = (id) => document.getElementById(id);

/** One published app: its address, and whether Funnel serves it yet. */
export function publishedHtml(p) {
  const state = p.approval_url
    ? `<a href="${escapeHtml(p.approval_url)}" target="_blank" rel="noopener">${escapeHtml(t('pa.approve', 'Allow Funnel in Tailscale first'))}</a>`
    : p.live
      ? `<a href="${escapeHtml(p.url)}" target="_blank" rel="noopener">${escapeHtml(p.url)}</a>`
      : escapeHtml(t('pa.starting', 'Starting…'));
  const gate = p.sign_in
    ? ` <span class="nsv-xs-muted">${escapeHtml(t('pa.signin', "behind Kiboto's sign-in"))}</span>`
    : ` <span class="pa-warn">${escapeHtml(t('pa.no_signin', "without Kiboto's sign-in: it moves behind it within a minute"))}</span>`;
  const who = p.sign_in
    ? `<button type="button" class="btn-pill-toggle is-small" data-pa-who="${escapeHtml(p.name)}">${escapeHtml(t('pa.who', 'Who can open it'))}</button>`
    : '';
  return `<li class="pa-item"><span><strong>${escapeHtml(p.name)}</strong> · ${state}${gate}${
    p.controls_server
      ? ` <span class="pa-warn">${escapeHtml(t('pa.controls_short', 'controls the server'))}</span>`
      : ''
  }</span>
    ${who}<button type="button" class="btn-pill-toggle is-small is-danger" data-pa-stop="${escapeHtml(String(p.funnel_port))}" data-pa-name="${escapeHtml(p.name)}">${escapeHtml(t('pa.stop', 'Take off the internet'))}</button></li>`;
}

/** The card's body: what is published, and the form to publish another. */
export function publicAppsHtml(st) {
  if (!st.tailscale) {
    return (installNeedsTailscale(), needsTailscaleHtml(escapeHtml));
  }
  const list = st.published.length
    ? `<ul class="pa-list">${st.published.map(publishedHtml).join('')}</ul>`
    : `<div class="nsv-xs-muted">${escapeHtml(t('pa.none_published', 'No app is on the internet.'))}</div>`;
  let form;
  if (!st.free_ports.length) {
    form = `<div class="nsv-xs-muted-2">${escapeHtml(t('pa.full', 'Every port Funnel can use for apps is taken; take one off to publish another.'))}</div>`;
  } else if (!st.apps.length) {
    form = `<div class="nsv-xs-muted-2">${escapeHtml(t('pa.no_apps', 'No running app publishes a port to put on the internet.'))}</div>`;
  } else {
    const options = st.apps
      .flatMap((a) =>
        a.ports.map(
          (port) =>
            `<option value="${escapeHtml(`${a.name}|${port}`)}" data-controls="${a.controls_server ? '1' : ''}">${escapeHtml(t('pa.app_port', '{name} (port {port})', { name: a.name, port }))}</option>`
        )
      )
      .join('');
    const ports = st.free_ports.map((p) => `<option value="${p}">${p}</option>`).join('');
    form = `<form class="pa-form" data-pa-form>
      <label>${escapeHtml(t('pa.app_l', 'App'))} <select name="app">${options}</select></label>
      <label>${escapeHtml(t('pa.port_l', 'Internet port'))} <select name="port">${ports}</select></label>
      <button type="submit" class="btn-pill-toggle is-primary">${escapeHtml(t('pa.publish', 'Put on the internet'))}</button>
      <div class="pa-warn" data-pa-warn hidden>${escapeHtml(t('pa.controls_warn', 'This app controls the server: anyone you let past the sign-in can change or erase everything. Keep "Who can open it" to administrators, and use two-step sign-in.'))}</div>
    </form>`;
  }
  const waiting = st.pending
    ? t('funnel.waiting_app', 'Kiboto puts {name} on the internet as soon as both are done.', { name: st.pending.name })
    : '';
  return `${funnelStepsHtml(st.funnel, waiting)}${list}${form}<div class="nsv-xs-muted-2">${escapeHtml(t('pa.help', "Anyone with the address sees Kiboto's sign-in first; only administrators get in until you choose who can open it. Kiboto's own page never goes on the internet."))}</div>`;
}

function cardShell() {
  let card = $('pa-card');
  if (card) return card;
  const grid = $('away-cards-grid') || $('network-services-grid'); // Away from home since SET-24
  if (!grid) return null;
  card = document.createElement('div');
  card.className = 'nsv-col-box';
  card.id = 'pa-card';
  card.innerHTML = `<div class="nsv-row-4"><span class="nsv-fs18" aria-hidden="true">🚪</span>
    <div class="nsv-fs13-bold-strong">${escapeHtml(t('pa.title', 'Apps from anywhere'))}</div></div>
    <div id="pa-body" aria-live="polite">…</div>`;
  const after = $('pl-card');
  if (after && after.parentNode === grid) after.after(card);
  else grid.appendChild(card);
  return card;
}

export function renderPublicApps(st) {
  const body = $('pa-body');
  if (!body || !st) return;
  body.innerHTML = publicAppsHtml(st);
  const form = /** @type {HTMLFormElement | null} */ (body.querySelector('[data-pa-form]'));
  const warn = /** @type {HTMLElement | null} */ (body.querySelector('[data-pa-warn]'));
  const select = /** @type {HTMLSelectElement | null} */ (form ? form.elements.namedItem('app') : null);
  const syncWarn = () => {
    if (warn && select) warn.hidden = select.selectedOptions[0]?.getAttribute('data-controls') !== '1';
  };
  select?.addEventListener('change', syncWarn);
  syncWarn();
}

async function act(fn) {
  try {
    renderPublicApps(await fn());
  } catch (err) {
    if (/** @type {any} */ (err).status !== 428) showToast(/** @type {Error} */ (err).message, 'error');
  }
}

/** Loads the card and wires its controls once. */
export async function loadPublicAppsCard() {
  const card = cardShell();
  if (!card) return;
  if (!card.dataset.bound) {
    card.dataset.bound = '1';
    card.addEventListener('submit', (e) => {
      e.preventDefault();
      const f = new FormData(/** @type {HTMLFormElement} */ (e.target));
      const [name, port] = String(f.get('app') || '').split('|');
      act(() =>
        api.post('/api/network/public-apps', { name, host_port: Number(port), funnel_port: Number(f.get('port')) })
      );
    });
    card.addEventListener('click', (e) => {
      const who = /** @type {Element} */ (e.target).closest('[data-pa-who]');
      if (who && typeof (/** @type {any} */ (window).openAppAccess) === 'function')
        /** @type {any} */ (window).openAppAccess(who.getAttribute('data-pa-who') || '');
      const stop = /** @type {Element} */ (e.target).closest('[data-pa-stop]');
      if (stop)
        showDangerConfirm(
          t('pa.stop_title', 'Take this app off the internet?'),
          t(
            'pa.stop_msg',
            '{app} can no longer be opened from outside your home through its internet address; anyone using it there loses it at once. At home it works as before.',
            { app: stop.getAttribute('data-pa-name') || '' }
          ),
          () =>
            act(() =>
              api.delete(`/api/network/public-apps/${encodeURIComponent(stop.getAttribute('data-pa-stop') || '')}`)
            ),
          null,
          { okText: t('pa.stop_ok', 'Take it off') }
        );
    });
  }
  await refreshPublicApps();
}

/** Reads the card again, and again every few seconds while the owner's steps are open. */
export async function refreshPublicApps(started = Date.now()) {
  try {
    const st = await api.get('/api/network/public-apps');
    renderPublicApps(st);
    if ($('pa-card')) recheckWhileOpen(st.funnel, refreshPublicApps, undefined, started, $('pa-card'));
  } catch (err) {
    const body = $('pa-body');
    if (body) body.textContent = /** @type {Error} */ (err).message || '';
  }
}
