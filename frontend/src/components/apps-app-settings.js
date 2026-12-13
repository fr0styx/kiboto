/**
 * An installed app's own Settings (appui-b): a page in Installed that its name opens, every time,
 * for a single container and for an app of several parts alike. "Update automatically" (off: the
 * household's default), then what the row's menu used to carry: who can open it, Git, start order,
 * pin, folder, notes, its parts' details and, for experts, its configuration.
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
  if (on) return t('apset.auto_on', 'It is backed up first and can go back for 7 days.');
  const mine = parts.map((p) => own[p.name]).find((x) => x && x !== 'auto');
  if (mine === 'off') return t('apset.auto_own_off', 'It does not look for new versions (its own choice).');
  return t('apset.auto_follow', 'Follows the household: {choice}.', { choice: policyWords(household)[0] });
}

const itemHtml = (item, i) =>
  html`<li><button type="button" class="aps-appset-item${item.destructive ? ' is-danger' : ''}" data-appset-item="${i}"><span class="aps-appset-icon" aria-hidden="true">${item.icon || ''}</span><span class="aps-appset-label">${item.label}</span><span class="aps-appset-go" aria-hidden="true">›</span></button></li>`;

/**
 * The page's markup. Beside the list on a wide window it is the Installed board's side panel: the
 * app's logo, name and state with a close button, then `top` (its buttons and an update waiting).
 * @param {{ name: string, state: string, why?: string, look?: string, logo?: string, top?: string, canManage: boolean, items: Array<any> }} view
 */
export function appSettingsHtml(view) {
  const toggle = view.canManage
    ? html`<section class="aps-set-card" aria-labelledby="aps-appset-upd">
        <h3 class="aps-set-card-title" id="aps-appset-upd">${t('apset.updates', 'New versions')}</h3>
        <div class="aps-set-line"><span class="aps-set-words"><span class="aps-set-name" id="aps-appset-auto-l">${t('apset.auto', 'Update automatically')}</span><span class="aps-set-note" id="aps-appset-auto-note"></span></span>
          <input type="checkbox" role="switch" id="aps-appset-auto" class="aps-switch" aria-labelledby="aps-appset-auto-l" aria-describedby="aps-appset-auto-note" disabled></div>
      </section>`
    : '';
  return html`<div class="aps-appset-body" data-scrollable="true">
    <button type="button" class="aps-back aps-appset-back" data-appset-back><span aria-hidden="true">‹</span> ${t('aps.tab_installed', 'Installed')}</button>
    <header class="aps-appset-head">
      ${view.logo ? raw(view.logo) : ''}
      <div class="aps-appset-words">
        <h2 class="aps-appset-name" id="aps-appset-title">${view.name}</h2>
        <p class="aps-set-note aps-appset-state" data-look="${view.look || ''}">${[view.state, view.why].filter(Boolean).join(' · ')}</p>
      </div>
      <button type="button" class="aps-appset-close" data-appset-back aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">${iconSvg('close', 'aps-ic')}</button>
    </header>
    ${view.top ? raw(view.top) : ''}
    ${toggle}
    <section class="aps-set-card" aria-labelledby="aps-appset-more">
      <h3 class="aps-set-card-title" id="aps-appset-more">${t('aps.tab_settings', 'Settings')}</h3>
      <ul class="aps-appset-items">${view.items.map(itemHtml)}</ul>
    </section>
  </div>`;
}

let _open = null; // {win, row, items, onBack}

export const appSettingsOpen = () => Boolean(_open);

/** Closes the page; Installed's list shows again. */
export function closeAppSettings() {
  if (!_open) return false;
  const { win, onBack } = _open;
  _open = null;
  const box = win.querySelector('#aps-appset');
  if (box) {
    box.hidden = true;
    box.textContent = '';
  }
  win.querySelector('#aps-installed')?.classList.remove('aps-appset-on');
  onBack?.();
  return true;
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
 * @param {{ state: string, why?: string, look?: string, logo?: string, top?: string, canManage: boolean, items: Array<any>, onBack?: () => unknown }} opts
 */
export function openAppSettings(win, row, opts) {
  const box = /** @type {HTMLElement | null} */ (win.querySelector('#aps-appset'));
  if (!box) return false;
  _open = { win, row, items: opts.items, onBack: opts.onBack };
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
    })
  );
  box.hidden = false;
  win.querySelector('#aps-installed')?.classList.add('aps-appset-on');
  if (!box.dataset.bound) {
    box.dataset.bound = '1';
    box.addEventListener('click', (e) => {
      const hit = e.target instanceof Element ? e.target.closest('[data-appset-item], [data-appset-back]') : null;
      if (!hit || !_open) return;
      if (hit.hasAttribute('data-appset-back')) return closeAppSettings();
      _open.items[Number(/** @type {HTMLElement} */ (hit).dataset.appsetItem)]?.onClick?.();
    });
  }
  const parts = row.__app ? row.parts || [] : [row];
  if (opts.canManage) fillToggle(win, parts);
  /** @type {HTMLElement | null} */ (box.querySelector('#aps-appset-title'))?.setAttribute('tabindex', '-1');
  /** @type {HTMLElement | null} */ (box.querySelector('#aps-appset-title'))?.focus();
  return true;
}
