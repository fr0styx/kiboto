/**
 * Settings pages drawn to their boards (setcv-c): You › Look (SettingsLook), Away from home
 * (SettingsAway) and System › About and name (SettingsSystem). The settings stay where they were,
 * with their ids and loaders; this adds what the boards show around them (a head, a summary, the
 * glance at Language and time, the identity card with Rename…, the tiles) and the page's links.
 * settings-nav.js loads it when one of these pages opens and names the page on the window.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { getLanguage, t } from '../../i18n.js';
import { clockPrefs, currentLocale, formatPercent } from '../../format.js';
import { browserZone } from '../../time-zone-prefs.js';
import { currentUser, hasScope } from '../../route-access.js';
import { state } from '../../state.js';
import { fitAbout } from './about-phone.js';

const $ = (root, id) => /** @type {HTMLElement | null} */ (root.getElementById(id));

/** The links on these pages ("Settings", "Change…", "Updates ›"): one listener for the window. */
function wireLinks(root) {
  const win = $(root, 'management-window');
  if (!win || win.dataset.pageLinks) return;
  win.dataset.pageLinks = '1';
  win.addEventListener('click', (e) => {
    const link = e.target instanceof Element ? e.target.closest('[data-open-page]') : null;
    if (link) /** @type {any} */ (window).openManagementSection?.(link.getAttribute('data-open-page'));
  });
}

// --- You › Look ------------------------------------------------------------------------------------

/** "12-hour" or "24-hour": the person's choice, else what their language uses. */
export function clockWords(prefs = clockPrefs(), locale = currentLocale()) {
  let h12 = prefs.hour12;
  if (h12 === undefined) h12 = new Intl.DateTimeFormat(locale, { hour: 'numeric' }).resolvedOptions().hour12;
  return h12 ? t('tz.h12', '12-hour') : t('tz.h24', '24-hour');
}

/** "Dark · Lagoon · Glass · Rounded": the look in one line, under the preview. */
export function lookSummary(root = document) {
  const caption = $(root, 'desktop-theme-active-badge')?.textContent?.trim() || '';
  const style = root.querySelector('.effects-style.active .effects-style-name')?.textContent?.trim() || '';
  const corners = root.querySelector('.window-radius-btn.active')?.textContent?.trim() || '';
  return [caption, style, corners].filter((p) => p && p !== '—').join(' · ');
}

/** @type {any} kib-look-card.js (and its styles) once in: Kib's styles are drawn with the page */
let kibCard = null;

/** Loads Kib's card of Look; settings-nav.js has it in before Look shows, so nothing moves under it. */
export function loadLookCard() {
  return import('../kib-look-card.js').then((m) => (kibCard = m));
}

function drawLook(root) {
  const lang = /** @type {HTMLSelectElement | null} */ ($(root, 'mgmt-lang-select'));
  const code = getLanguage();
  const option = lang ? Array.from(lang.options).find((o) => o.value === code) : null;
  const set = (id, text) => {
    const el = $(root, id);
    if (el) el.textContent = text;
  };
  set('look-next-lang', option?.textContent?.trim() || code);
  set('look-next-clock', clockWords());
  set('look-next-zone', clockPrefs().timeZone || browserZone());
  const sum = () => set('look-sum', lookSummary(root));
  sum();
  if (kibCard) kibCard.initKibLookCard(root);
  else
    loadLookCard()
      .then((m) => m.initKibLookCard(root))
      .catch(() => {});
  const sec = $(root, 'mgmt-sec-wallpaper');
  if (sec && !sec.dataset.lookSum) {
    sec.dataset.lookSum = '1';
    // the theme, window style and corners save at once: the line follows after their own handlers
    sec.addEventListener('click', () => setTimeout(sum, 0));
    sec.addEventListener('change', () => setTimeout(sum, 0));
  }
}

// --- System › About and name --------------------------------------------------------------------------

/** "kiboto.local · Kiboto OS v2.1.4": how the NAS is reached, and what it runs. */
export function idLine(nas, about) {
  const parts = [];
  if (nas?.address) parts.push(nas.address);
  if (about) {
    const where = about.edition === 'os' ? t('sysu.kiboto_os', 'Kiboto OS') : 'Kiboto';
    parts.push(`${where} ${about.tag || `v${about.version || ''}`}`);
  }
  return parts.join(' · ');
}

/** The update line: "Version 2.1.5 is ready", else "Kiboto is up to date". */
export function updateWords(st) {
  return st?.available
    ? t('updates.mark_title', 'Version {version} is ready', { version: st.latest || '' })
    : t('sysu.uptodate', 'Kiboto is up to date');
}

/** "16 GB · 41 % in use" from the live readings. */
export function memoryWords(mem) {
  if (!mem || !mem.total_gb) return '—';
  const pct = Number(mem.pct ?? (100 * (mem.used_gb || 0)) / mem.total_gb);
  return t('setcv.mem_use', '{total} GB · {pct} in use', {
    total: Math.round(mem.total_gb),
    pct: formatPercent(pct),
  });
}

/** Moves the tile's item (the box around a value) out of Technical details into the tiles. */
function tile(root, tiles, valueId) {
  const value = $(root, valueId);
  const item = valueId === 'about-secure-boot' ? $(root, 'about-secure-boot-box') : value?.parentElement;
  if (item && item.parentElement !== tiles) tiles.append(item);
}

function aboutFrame(root, pane) {
  if (pane.dataset.drawn) return;
  pane.dataset.drawn = '1';
  pane.insertAdjacentHTML(
    'afterbegin',
    html`<header class="sth-head about-head">
      <div class="sth-head-text">
        <button type="button" class="sth-crumb" data-open-page="settings/overview">${t('mgmt.title', 'Settings')}</button>
        <h2 class="sth-title">${t('mgmt.subtab_about', 'About and name')}</h2>
        <p class="sth-line">${t('setcv.about_line', 'This Kiboto, what it runs on, and help when something goes wrong.')}</p>
      </div>
      <span class="sth-saves">${t('setc.saves_now', 'Changes save at once.')}</span>
    </header>`
  );
  const card = pane.querySelector('.ab-box');
  const body = pane.querySelector('.mgmt-detail-body');
  if (!card || !body) return;
  card.classList.add('about-id');
  $(root, 'about-server-name')?.insertAdjacentHTML('afterend', html`<p class="sth-muted" id="about-id-line"></p>`);
  const head = card.querySelector('.ab-row');
  head?.insertAdjacentHTML(
    'beforeend',
    html`<button type="button" class="btn-pill-toggle" id="about-rename" hidden><span class="about-ren-wide">${t('setcv.rename', 'Rename…')}</span><span class="about-ren-narrow">${t('aboutph.rename', 'Change the name…')}</span></button>`
  );
  head?.insertAdjacentHTML(
    'afterend',
    html`<button type="button" class="about-upd" id="about-upd" data-open-page="settings/system/updates" hidden>
      <span class="about-upd-status"><span class="about-upd-dot" aria-hidden="true"></span><span id="about-upd-text"></span></span><span class="about-upd-go">${t('updates.title', 'Updates')} ›</span></button>
      <div class="about-tiles" id="about-tiles"></div>`
  );
  const tiles = /** @type {HTMLElement} */ ($(root, 'about-tiles'));
  // a phone's list has the address too (about-phone.js); the desktop has it under the name
  tiles.insertAdjacentHTML(
    'beforeend',
    html`<div class="about-at" hidden><div class="ab-xs-bold-muted">${t('aboutph.at', 'Open it at')}</div><div class="ab-xs-semi-soft" id="about-at"></div></div>`
  );
  tile(root, tiles, 'mgmt-generic-cpu');
  tiles.insertAdjacentHTML(
    'beforeend',
    html`<div><div class="ab-xs-bold-muted">${t('now.mem', 'Memory')}</div><div class="ab-xs-semi-soft" id="about-mem">—</div></div>`
  );
  for (const id of ['about-chassis-model', 'about-system-uptime', 'mgmt-gpu-line', 'about-secure-boot'])
    tile(root, tiles, id);
  const tech = card.querySelector('details.ab-tech');
  tech?.removeAttribute('open');
  tech
    ?.querySelector('summary')
    ?.insertAdjacentHTML(
      'beforeend',
      html` <span class="sth-muted">${t('setcv.tech_line', 'Mainboard, BIOS, system image, how Kiboto runs')}</span>`
    );
  // the other column: where restarting and the widgets live, this machine, and the weekly report
  const side = document.createElement('aside');
  side.id = 'about-side';
  side.className = 'about-side';
  side.innerHTML = html`<nav class="about-links" aria-label="${t('setcv.more_here', 'More on this page')}" data-i18n-aria-label="setcv.more_here">
    <button type="button" class="sth-link" data-open-page="settings/system/restart"><span class="sth-link-text">${t('setb.page_restart', 'Restart, shut down, start over')}</span><span class="sth-chev" aria-hidden="true"></span></button>
    <button type="button" class="sth-link" data-open-page="settings/you/desktop"><span class="sth-link-text">${t('mgmt.widgets_sec_title', 'Desktop widgets')}</span><span class="sth-chev" aria-hidden="true"></span></button>
  </nav>`;
  body.append(side);
  for (const id of ['machine-card', 'health-signal-card']) {
    const el = $(root, id);
    if (el) side.append(el);
  }
}

async function fillAbout(root) {
  const user = currentUser();
  const admin = Boolean(user) && hasScope(user.scopes, 'system:config');
  const [nas, about, watch] = await Promise.all(
    ['/api/network/nas-name', '/api/system/about', '/api/system/update-watch'].map((u) => api.get(u).catch(() => null))
  );
  const line = $(root, 'about-id-line');
  if (line) {
    line.textContent = '';
    if (nas?.address) line.insertAdjacentHTML('beforeend', html`<span class="about-id-at">${nas.address} · </span>`);
    line.append(idLine(null, about));
  }
  const at = $(root, 'about-at');
  if (at) at.textContent = nas?.address || '';
  if (at?.parentElement) at.parentElement.hidden = !nas?.address;
  const mem = $(root, 'about-mem');
  if (mem) mem.textContent = memoryWords(state.latestStats?.mem);
  const upd = $(root, 'about-upd');
  if (upd) {
    upd.hidden = !watch || !admin;
    upd.classList.toggle('is-ready', Boolean(watch?.available));
    const text = $(root, 'about-upd-text');
    if (text) text.textContent = updateWords(watch);
  }
  const rename = /** @type {HTMLButtonElement | null} */ ($(root, 'about-rename'));
  if (!rename) return;
  rename.hidden = !admin || !nas; // the server refuses everyone else (system:config)
  rename.onclick = () =>
    import('./rename-nas.js')
      .then((m) => m.openRenameNas(nas?.name || '', { done: () => fillAbout(root) }))
      .catch(() => {});
}

function drawAbout(root) {
  const pane = $(root, 'mgmt-pane-about');
  if (!pane) return null;
  aboutFrame(root, pane);
  fitAbout(root).catch(() => {});
  return fillAbout(root);
}

/**
 * Draws what the page's board adds around its settings.
 * @param {string} page e.g. "you/look"
 * @param {Document} [root]
 */
export function drawPage(page, root = document) {
  wireLinks(root);
  if (page === 'you/look') drawLook(root);
  if (page === 'system/about') return drawAbout(root);
  return null;
}
