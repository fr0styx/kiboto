/**
 * An installed app's own Settings (appui-b): a page in Installed that its name opens, every time,
 * for a single container and for an app of several parts alike. As the Installed board's side panel
 * (appcv-b): its switches (Start with the NAS, Restart if it stops, "Update automatically" — off:
 * the household's default — and Show on desktop), the rows Who can open it, Its data and Backups
 * with their buttons, Advanced (Logs, Terminal, Compose, Remove…), then what the row's menu used to
 * carry: Git, start order, pin, folder, notes, its parts' details and, for experts, its configuration.
 */
import { api } from '../api.js';
import { html, raw } from '../html.js';
import { iconSvg } from './apps-icons.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { policyWords } from './apps-settings.js';

/** The app's parts' own choices ({name: policy}) and the household's default, from the server. */
async function readPolicies() {
  const all = (await api.get('/api/docker/updates/policies').catch(() => null)) || {};
  return { own: all, household: all.default || 'notify' };
}

/** Whether every part of the app installs new versions by itself, by its own choice. */
export function updatesItself(parts, own) {
  return parts.length > 0 && parts.every((p) => own[p.name] === 'auto');
}

/** The line under "Update automatically": what happens now. */
export function updateNote(on, parts, own, household) {
  if (on) return t('apset.auto_on', 'It is backed up first and can go back to the version before.');
  const mine = parts.map((p) => own[p.name]).find((x) => x && x !== 'auto');
  if (mine === 'off') return t('apset.auto_own_off', 'It does not look for new versions (its own choice).');
  return t('apset.auto_follow', 'Follows the household: {choice}.', { choice: policyWords(household)[0] });
}

/** One switch of the panel: its name, the line under it, and why it can't be changed when it can't. */
const switchHtml = (sw, i) =>
  html`<div class="aps-set-line"><span class="aps-set-words"><span class="aps-set-name" id="aps-appset-sw-${i}-l">${sw.name}</span><span class="aps-set-note">${sw.note}</span></span>
    <input type="checkbox" role="switch" class="aps-switch" data-appset-sw="${i}" aria-labelledby="aps-appset-sw-${i}-l" ${sw.checked ? 'checked' : ''} ${sw.disabled ? 'disabled' : ''} title="${sw.disabled ? sw.why || '' : ''}"></div>`;

/** A row with its value and one button: Change, Open, Restore. */
const rowHtml = (r, i) =>
  html`<div class="aps-appset-row"><dt>${r.label}</dt><dd class="aps-appset-val" data-appset-val="${i}" title="${r.title || ''}">${r.value || ''}</dd>
    <dd><button type="button" class="aps-appset-act" data-appset-row="${i}" aria-label="${r.act}: ${r.label}">${r.act}</button></dd></div>`;

const advHtml = (a, i) =>
  html`<button type="button" class="aps-pill aps-appset-adv${a.danger ? ' is-danger' : ''}" data-appset-adv="${i}">${a.label}</button>`;

const itemHtml = (item, i) =>
  html`<li><button type="button" class="aps-appset-item${item.destructive ? ' is-danger' : ''}" data-appset-item="${i}"><span class="aps-appset-icon" aria-hidden="true">${item.icon || ''}</span><span class="aps-appset-label">${item.label}</span><span class="aps-appset-go" aria-hidden="true">›</span></button></li>`;

/**
 * The page's markup. Beside the list on a wide window it is the Installed board's side panel: the
 * app's logo, name and state with a close button, then `top` (its buttons and an update waiting),
 * its switches (`switches` before "Update automatically", `after` behind it), its rows and Advanced.
 * @param {{ name: string, state: string, why?: string, look?: string, logo?: string, top?: string, canManage: boolean, items: Array<any>, switches?: Array<any>, after?: Array<any>, rows?: Array<any>, advanced?: Array<any>, inPage?: boolean }} view
 */
export function appSettingsHtml(view) {
  const before = view.switches || [];
  const after = view.after || [];
  const auto = view.canManage
    ? html`<div class="aps-set-line"><span class="aps-set-words"><span class="aps-set-name" id="aps-appset-auto-l">${t('apset.auto', 'Update automatically')}</span><span class="aps-set-note" id="aps-appset-auto-note"></span></span>
          <input type="checkbox" role="switch" id="aps-appset-auto" class="aps-switch" aria-labelledby="aps-appset-auto-l" aria-describedby="aps-appset-auto-note" disabled></div>`
    : '';
  const toggle =
    auto || before.length || after.length
      ? html`<div class="aps-set-card aps-appset-sws">
        ${before.map(switchHtml)}${auto}${after.map((sw, i) => switchHtml(sw, before.length + i))}
      </div>`
      : '';
  const rows = view.rows?.length ? html`<dl class="aps-appset-rows">${view.rows.map(rowHtml)}</dl>` : '';
  const adv = view.advanced?.length
    ? html`<section class="aps-appset-advs" aria-labelledby="aps-appset-adv-h">
        <h3 class="aps-appset-sub" id="aps-appset-adv-h">${t('acv.advanced', 'Advanced')}</h3>
        <div class="aps-appset-adv-btns">${view.advanced.map(advHtml)}</div>
      </section>`
    : '';
  // as the Overview tab of the app's page (appcv-e) the page itself has the name and the buttons
  const head = view.inPage
    ? ''
    : html`<button type="button" class="aps-back aps-appset-back" data-appset-back><span aria-hidden="true">‹</span> ${t('aps.tab_installed', 'Installed')}</button>
    <header class="aps-appset-head">
      ${view.logo ? raw(view.logo) : ''}
      <div class="aps-appset-words">
        <h2 class="aps-appset-name" id="aps-appset-title">${view.name}</h2>
        <p class="aps-set-note aps-appset-state" data-look="${view.look || ''}">${[view.state, view.why].filter(Boolean).join(' · ')}</p>
      </div>
      <button type="button" class="aps-appset-close" data-appset-back aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">${iconSvg('close', 'aps-ic')}</button>
    </header>`;
  return html`<div class="aps-appset-body${view.inPage ? ' is-in-page' : ''}" data-scrollable="true">
    ${head}
    ${view.top ? raw(view.top) : ''}
    ${toggle}
    ${rows}
    ${adv}
    <section class="aps-set-card" aria-labelledby="aps-appset-more">
      <h3 class="aps-set-card-title" id="aps-appset-more">${t('aps.tab_settings', 'Settings')}</h3>
      <ul class="aps-appset-items">${view.items.map(itemHtml)}</ul>
    </section>
  </div>`;
}

let _open = null; // {win, row, items, switches, rows, advanced, onBack, box?}

/** Whether the side panel is open (not the Overview tab of an app's page). */
export const appSettingsOpen = () => Boolean(_open) && !_open.box;

/** The Overview tab it fills, when it is one; null for the side panel or nothing. */
export const appSettingsBox = () => (_open && _open.box) || null;

/** Closes the page; Installed's list shows again. As an app page's Overview it only forgets it
 *  (the page closes itself) and answers false. */
export function closeAppSettings() {
  if (!_open) return false;
  if (_open.box) {
    _open = null;
    return false;
  }
  const { win, onBack } = _open;
  _open = null;
  const box = win.querySelector('#aps-appset');
  if (box) {
    box.hidden = true;
    box.textContent = '';
  }
  win.querySelector('#aps-installed')?.classList.remove('aps-appset-on');
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(win.id || 'containers-manager-window');
  onBack?.();
  return true;
}

/** The rows whose value the server tells later (who can open it, the last backup). */
function fillRows(box, rows) {
  const mine = _open;
  rows.forEach((r, i) => {
    if (typeof r.fill !== 'function') return;
    Promise.resolve(r.fill())
      .then((got) => {
        const cell = box.querySelector(`[data-appset-val="${i}"]`);
        if (!cell || !got || _open !== mine) return; // the panel shows another app now
        cell.textContent = got.value || '';
        if (got.title) cell.setAttribute('title', got.title);
      })
      .catch(() => {});
  });
}

async function fillToggle(win, parts) {
  const box = /** @type {HTMLInputElement | null} */ (win.querySelector('#aps-appset-auto'));
  if (!box) return;
  const { own, household } = await readPolicies();
  box.checked = updatesItself(parts, own);
  box.disabled = false;
  const note = win.querySelector('#aps-appset-auto-note');
  if (note) note.textContent = updateNote(box.checked, parts, own, household);
  box.onchange = async () => {
    const policy = box.checked ? 'auto' : 'follow';
    box.disabled = true;
    try {
      await api.post('/api/docker/updates/policies', {
        policies: Object.fromEntries(parts.map((p) => [p.name, policy])),
      });
      const after = await readPolicies();
      if (note) note.textContent = updateNote(box.checked, parts, after.own, after.household);
    } catch (err) {
      box.checked = !box.checked;
      showToast(err instanceof Error ? err.message : String(err), 'error');
    } finally {
      box.disabled = false;
    }
  };
}

/**
 * Opens an app's Settings in Installed.
 * @param {HTMLElement} win the App Center window
 * @param {any} row the app (an app row with parts, or one container)
 * Switches are {name, note, checked, disabled?, why?, onChange(on, input)}; rows {label, value,
 * title?, act, onClick, fill?(): a promise of {value, title?} filled in when it answers}; Advanced
 * {label, danger?, onClick}.
 * `box`: the Overview tab of the app's page (appcv-e) to fill instead of the side panel.
 * @param {{ state: string, why?: string, look?: string, logo?: string, top?: string, canManage: boolean, items: Array<any>, switches?: Array<any>, after?: Array<any>, rows?: Array<any>, advanced?: Array<any>, onBack?: () => unknown, box?: HTMLElement | null }} opts
 */
export function openAppSettings(win, row, opts) {
  const box = /** @type {HTMLElement | null} */ (opts.box || win.querySelector('#aps-appset'));
  if (!box) return false;
  const switches = [...(opts.switches || []), ...(opts.after || [])];
  _open = {
    win,
    row,
    items: opts.items,
    switches,
    rows: opts.rows || [],
    advanced: opts.advanced || [],
    onBack: opts.onBack,
    box: opts.box || null,
  };
  box.innerHTML = String(
    appSettingsHtml({
      name: row.name,
      state: opts.state,
      why: opts.why,
      look: opts.look,
      logo: opts.logo,
      top: opts.top,
      canManage: opts.canManage,
      items: opts.items,
      switches: opts.switches,
      after: opts.after,
      rows: opts.rows,
      advanced: opts.advanced,
      inPage: Boolean(opts.box),
    })
  );
  box.hidden = false;
  if (!opts.box) {
    win.querySelector('#aps-installed')?.classList.add('aps-appset-on');
    if (document.body.classList.contains('phone-shell')) {
      /** @type {any} */ (globalThis).kibotoPhoneShell?.setHeader?.({
        pageId: win.id || 'containers-manager-window',
        title: row?.name || t('aps.tab_settings', 'Settings'),
        onBack: () => closeAppSettings(),
      });
    }
  }
  if (!box.dataset.bound) {
    box.dataset.bound = '1';
    box.addEventListener('click', (e) => {
      const hit =
        e.target instanceof Element
          ? e.target.closest('[data-appset-item], [data-appset-back], [data-appset-row], [data-appset-adv]')
          : null;
      if (!hit || !_open) return;
      if (hit.hasAttribute('data-appset-back')) return closeAppSettings();
      const d = /** @type {HTMLElement} */ (hit).dataset;
      if (d.appsetRow) return _open.rows[Number(d.appsetRow)]?.onClick?.();
      if (d.appsetAdv) return _open.advanced[Number(d.appsetAdv)]?.onClick?.();
      _open.items[Number(d.appsetItem)]?.onClick?.();
    });
    box.addEventListener('change', (e) => {
      const input = /** @type {HTMLInputElement} */ (e.target);
      if (!_open || !input?.dataset?.appsetSw) return;
      _open.switches[Number(input.dataset.appsetSw)]?.onChange?.(input.checked, input);
    });
  }
  fillRows(box, _open.rows);
  switches.forEach((sw, i) => {
    const input = box.querySelector(`[data-appset-sw="${i}"]`);
    if (input && typeof sw.ready === 'function') Promise.resolve(sw.ready(input)).catch(() => {});
  });
  const parts = row.__app ? row.parts || [] : [row];
  if (opts.canManage) fillToggle(win, parts);
  /** @type {HTMLElement | null} */ (box.querySelector('#aps-appset-title'))?.setAttribute('tabindex', '-1');
  if (!opts.box) /** @type {HTMLElement | null} */ (box.querySelector('#aps-appset-title'))?.focus();
  return true;
}
