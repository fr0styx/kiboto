/**
 * App Center → Settings, the rest of its board (appcv-d), each a setting the server keeps and each
 * off or as before until changed:
 * - Where apps come from: "Add a source…" (administrators): an app catalog by its https:// address,
 *   looked at first (its title, how many apps, a few names, signed or not and by whom), then added;
 *   the catalogs added are listed, each with Remove.
 * - Clean up: "<size> can be freed now", from Docker's own records of its images and build cache;
 *   while the Apps disk sleeps nothing is asked and the line says so.
 * - Advanced: three rows that open their own card: Docker address range (administrators; networks
 *   Kiboto makes from now on), Grace time on power loss (how long apps run on the UPS's battery) and
 *   Stop apps while backing up (per app, the same switches as the Backup page).
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { iconSvg } from './apps-icons.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { formatBytes } from '../format.js';

export const GRACES = [0, 30, 60, 120, 300, 600];

/** The grace time on its Advanced row: short, "Off" until chosen. */
const graceShort = (secs) => (Number(secs) ? graceWords(secs) : t('acd.off', 'Off'));
const COMMUNITY = 'community_portainer'; // its own switch (catalog-community.js)

/** A grace time in words: "When the battery runs low" (0), "30 s", "2 min". */
export function graceWords(secs) {
  const n = Number(secs) || 0;
  if (!n) return t('acd.grace_low', 'When the battery runs low');
  return n < 60 ? t('acd.secs', '{n} s', { n }) : t('vdet.minutes', '{n} min', { n: n / 60 });
}

/** The button and the hidden form of Add a source…, and the list of catalogs added. */
export function sourcesAddHtml() {
  return html`<div class="aps-set-admin aps-set-addsrc">
    <ul class="aps-set-regs" id="aps-set-srcs"></ul>
    <button type="button" class="aps-pill aps-set-addsrc-btn" data-aps-addsrc aria-expanded="false" aria-controls="aps-set-src-form">${t('acd.add_src', 'Add a source…')}</button>
    <form class="aps-set-reg-form" id="aps-set-src-form" hidden>
      <label class="aps-set-field" for="aps-src-url"><span class="aps-set-note">${t('acd.src_url', 'The catalog’s https:// address')}</span>
        <input id="aps-src-url" type="url" class="aps-set-input" autocomplete="off" inputmode="url" placeholder="https://"></label>
      <div class="aps-set-btns"><button type="submit" class="btn-pill-toggle">${t('acd.look', 'Look at it')}</button></div>
      <div class="aps-set-src-seen" id="aps-set-src-seen" aria-live="polite" hidden></div>
    </form>
  </div>`;
}

/** The line under Clean up: what can be freed now. */
export const freeableHtml = () => html`<p class="aps-set-note aps-set-free" id="aps-set-free" hidden></p>`;

const advRow = (key, words, cls = '') =>
  html`<li class="${cls}"><button type="button" class="aps-set-adv" data-aps-more="${key}" aria-expanded="false" aria-controls="aps-set-${key}-card"><span class="aps-set-adv-t">${words}</span><span class="aps-set-adv-v" id="aps-set-${key}-v"></span>${iconSvg('chevron', 'aps-set-go-ic')}</button></li>`;

/** The rows of Advanced: the address range (first, after the registry sign-ins), or grace time and
 *  stopping apps while backing up (last), as the board orders them. */
export function moreRowsHtml(part) {
  return part === 'range'
    ? advRow('range', t('acd.range', 'Docker address range'), 'aps-set-admin')
    : html`${advRow('grace', t('acd.grace', 'Grace time on power loss'))}${advRow('stop', t('acd.stop', 'Stop apps while backing up'))}`;
}

const card = (key, title, body, cls = '') =>
  html`<section class="aps-set-card ${cls}" id="aps-set-${key}-card" data-aps-sub aria-labelledby="aps-set-${key}-h" hidden>
    <h4 class="aps-set-card-title" id="aps-set-${key}-h">${title}</h4>${body}</section>`;

/** The cards the three rows open. */
export function moreCardsHtml() {
  const opts = GRACES.map((g) => html`<option value="${g}">${graceWords(g)}</option>`);
  return html`${card(
    'range',
    t('acd.range', 'Docker address range'),
    html`<p class="aps-set-note">${t('acd.range_note', 'Networks Kiboto makes from now on take their addresses from this private range; those already there keep theirs. It must not be your home network’s or Tailscale’s. Empty: Docker picks.')}</p>
      <form class="aps-set-reg-form" id="aps-set-range-form"><label class="aps-set-field" for="aps-set-range"><span class="aps-set-note">${t('acd.range_eg', 'For example 10.200.0.0/16')}</span>
        <input id="aps-set-range" class="aps-set-input" autocomplete="off" spellcheck="false" maxlength="18"></label>
        <div class="aps-set-btns"><button type="submit" class="btn-pill-toggle">${t('common.save', 'Save')}</button></div></form>`,
    'aps-set-admin'
  )}${card(
    'grace',
    t('acd.grace', 'Grace time on power loss'),
    html`<label class="aps-set-line aps-set-stack" for="aps-set-grace"><span class="aps-set-note">${t('acd.grace_note', 'With a UPS: how long apps keep running on its battery before Kiboto stops them. They start again when the power is back; a practice run never stops them.')}</span>
      <span class="aps-select"><select id="aps-set-grace" class="aps-set-select" data-aps-pref="power_grace">${opts}</select>${iconSvg('chevron', 'aps-select-ic')}</span></label>`
  )}${card(
    'stop',
    t('acd.stop', 'Stop apps while backing up'),
    html`<p class="aps-set-note">${t('offsite.apps_stop_help', 'Databases are saved with a dump before each copy. Tick an app only if it has no other way to make a clean copy: it stops for the copy, a few seconds to minutes, then starts again.')}</p>
      <div class="aps-set-alerts" id="aps-set-stops"></div>`
  )}`;
}

/** One switch per app: stopped while it is backed up. */
export function stopsHtml(got) {
  const on = new Set(got.stop || []);
  if (!(got.names || []).length) return html`<p class="aps-set-note">${t('apset.regs_none', 'None yet.')}</p>`;
  return got.names.map(
    (n) =>
      html`<div class="aps-set-line"><span class="aps-set-words"><span class="aps-set-name">${n}</span></span>
        <input type="checkbox" role="switch" class="aps-switch" data-aps-stop="${n}" aria-label="${t('offsite.apps_stop_label', 'Stop {app} while backing up', { app: n })}" ${on.has(n) ? 'checked' : ''}></div>`
  );
}

/** The catalogs an administrator added: name, signed or not, Remove. */
export function addedSourcesHtml(sources) {
  return sources
    .filter((s) => s.id !== 'builtin' && s.id !== COMMUNITY)
    .map(
      (s) =>
        html`<li class="aps-set-reg"><span class="aps-set-words"><span class="aps-set-name">${s.name}</span><span class="aps-set-note">${s.signer ? t('acd.signed', 'Signed by {who}', { who: s.signer.identity }) : t('acd.not_signed', 'Not signed')}${s.status === 'error' ? ` · ${s.error || ''}` : ''}</span></span>
          <button type="button" class="btn-pill-toggle is-small" data-aps-rmsrc="${s.id}">${t('snap.remove', 'Remove')}</button></li>`
    );
}

/** What a catalog is, before it is added. */
export function seenHtml(seen) {
  const signed = seen.signed
    ? html`<p class="aps-set-note">${iconSvg('M5 12l5 5 9-11', 'aps-set-warn-ic')} ${t('acd.signed', 'Signed by {who}', { who: seen.signer?.identity || '' })}</p>`
    : html`<p class="aps-set-warnbox">${iconSvg('warn', 'aps-set-warn-ic')}<span>${t('acd.unsigned', 'Not signed: nothing shows who made this catalog or that it is unchanged. Add it only if you trust where it comes from.')}</span></p>`;
  return html`<span class="aps-set-name">${seen.title}</span>
    <span class="aps-set-note">${seen.host} · ${t('acd.src_apps', 'Apps it lists: {n}', { n: seen.app_count })}${seen.skipped ? ` · ${t('acd.src_skipped', 'Left out: {n}', { n: seen.skipped })}` : ''}</span>
    <span class="aps-set-note">${(seen.sample || []).join(', ')}</span>${signed}
    <div class="aps-set-btns"><button type="button" class="btn-pill-toggle" data-aps-src-add>${t('acd.add', 'Add this catalog')}</button></div>`;
}

const $ = (win, sel) => /** @type {HTMLElement | null} */ (win.querySelector(sel));

function setValue(win, key, words) {
  const v = $(win, `#aps-set-${key}-v`);
  if (v) v.textContent = words;
}

/** The household's values of this part (GET /api/docker/app-center/settings). */
export function showMore(win, s) {
  const grace = /** @type {HTMLSelectElement | null} */ (win.querySelector('#aps-set-grace'));
  if (grace && s.power_grace !== undefined) grace.value = grace.dataset.apsWas = String(s.power_grace);
  setValue(win, 'grace', s.power_grace === undefined ? '' : graceShort(s.power_grace));
  const range = /** @type {HTMLInputElement | null} */ (win.querySelector('#aps-set-range'));
  if (range && s.docker_range !== undefined) range.value = s.docker_range;
  setValue(win, 'range', s.docker_range ? s.docker_range : t('acd.auto', 'Automatic'));
}

/** "<size> can be freed now", or that the Apps disk sleeps. */
export function showFreeable(win, got) {
  const line = $(win, '#aps-set-free');
  if (!line) return;
  line.hidden = !got || (!got.asleep && got.freeable_bytes == null);
  if (line.hidden) return;
  line.textContent = got.asleep
    ? t('acd.free_asleep', 'The Apps disk sleeps, so what can be freed is not counted now.')
    : t('acd.free_now', '{size} can be freed now', { size: formatBytes(got.freeable_bytes) });
}

export function showStops(win, got) {
  const box = $(win, '#aps-set-stops');
  if (box) box.innerHTML = String(html`${stopsHtml(got)}`);
  const n = (got.stop || []).filter((x) => (got.names || []).includes(x)).length;
  setValue(win, 'stop', n ? String(n) : t('acd.off', 'Off'));
}

export function showAddedSources(win, sources) {
  const list = $(win, '#aps-set-srcs');
  if (list) list.innerHTML = String(html`${addedSourcesHtml(sources)}`);
}

async function saveRange(win, form) {
  const input = /** @type {HTMLInputElement} */ (form.querySelector('#aps-set-range'));
  try {
    const s = await api.put('/api/docker/app-center/settings', { docker_range: input.value.trim() });
    showMore(win, s);
    showToast(t('apset.saved', 'Saved.'), 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

async function saveStop(win, input) {
  try {
    showStops(
      win,
      await api.put(`/api/docker/app-center/backup-stop/${encodeURIComponent(input.dataset.apsStop)}`, {
        stop: input.checked,
      })
    );
    showToast(t('apset.saved', 'Saved.'), 'success');
  } catch (err) {
    input.checked = !input.checked;
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

async function lookAt(win, form, hooks) {
  const url = /** @type {HTMLInputElement} */ (form.querySelector('#aps-src-url')).value.trim();
  const box = /** @type {HTMLElement} */ (form.querySelector('#aps-set-src-seen'));
  try {
    const seen = await api.post('/api/docker/catalog/sources/preview', { url });
    box.innerHTML = String(seenHtml(seen));
    box.hidden = false;
    box.querySelector('[data-aps-src-add]')?.addEventListener('click', () => addSource(win, form, url, hooks));
  } catch (err) {
    box.hidden = true;
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

async function addSource(win, form, url, hooks) {
  try {
    await api.post('/api/docker/catalog/sources', { url });
    form.reset();
    form.hidden = true;
    /** @type {HTMLElement} */ (form.querySelector('#aps-set-src-seen')).hidden = true;
    showToast(t('acd.added', 'The catalog is added; its apps are in Discover.'), 'success');
    await refreshSources(win);
    hooks.reloadCatalog?.();
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

async function removeSource(win, id, hooks) {
  try {
    await api.delete(`/api/docker/catalog/sources/${encodeURIComponent(id)}`);
    await refreshSources(win);
    hooks.reloadCatalog?.();
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

async function refreshSources(win) {
  const list = await api.get('/api/docker/catalog/sources');
  showAddedSources(win, Array.isArray(list) ? list : []);
}

function toggle(win, btn, id) {
  const el = $(win, `#${id}`);
  if (!el) return;
  el.hidden = !el.hidden;
  btn.setAttribute('aria-expanded', String(!el.hidden));
  if (!el.hidden) el.scrollIntoView?.({ block: 'nearest' });
}

/**
 * Wires this part once (bindAppsSettings calls it).
 * @param {HTMLElement} win
 * @param {HTMLElement} panel
 * @param {{ reloadCatalog?: () => unknown }} hooks
 */
export function bindMore(win, panel, hooks) {
  panel.addEventListener('click', (e) => {
    if (!(e.target instanceof Element)) return;
    const more = /** @type {HTMLElement | null} */ (e.target.closest('[data-aps-more]'));
    if (more) return toggle(win, more, `aps-set-${more.dataset.apsMore}-card`);
    const add = /** @type {HTMLElement | null} */ (e.target.closest('[data-aps-addsrc]'));
    if (add) return toggle(win, add, 'aps-set-src-form');
    const rm = /** @type {HTMLElement | null} */ (e.target.closest('[data-aps-rmsrc]'));
    if (rm) removeSource(win, rm.dataset.apsRmsrc, hooks);
  });
  panel.addEventListener('change', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.dataset?.apsStop) saveStop(win, el);
    if (el.id === 'aps-set-grace') setValue(win, 'grace', graceShort(el.value));
  });
  panel.addEventListener('submit', (e) => {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (form.id === 'aps-set-range-form') saveRange(win, form);
    else if (form.id === 'aps-set-src-form') lookAt(win, form, hooks);
    else return;
    e.preventDefault();
  });
}

/** Reads this part's values: what can be freed now and the per-app switches.
 *  @param {HTMLElement} win */
export function renderMore(win) {
  return [
    api.get('/api/docker/app-center/space').then((got) => showFreeable(win, got)),
    api.get('/api/docker/app-center/backup-stop').then((got) => showStops(win, got)),
  ];
}
