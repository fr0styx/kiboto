/**
 * My activity (Settings → My account): every person's own sign-ins, with the device and the
 * address, and the changes they made, newest first. The server reads the account from the
 * session (/api/activity/mine), so nobody sees anyone else's entries. "This wasn't me" leads to
 * what already helps: a new password, and signing out every other device.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { dayLabel } from './events.js';
import { entryRow } from './activity-rows.js';

export const CHIPS = [
  ['', 'actlog.cat.any', 'Everything'],
  ['signins', 'actlog.cat.signins', 'Sign-ins'],
  ['settings', 'actlog.cat.settings', 'Settings'],
  ['files', 'actlog.cat.files', 'Files'],
];

/** Puts the password fields of My account in view and the cursor in the first one. */
export function goToPassword(doc = document) {
  const field = /** @type {HTMLInputElement | null} */ (doc.getElementById('sec-new-pwd'));
  field?.scrollIntoView?.({ block: 'center' });
  field?.focus();
  return Boolean(field);
}

/** The existing "Sign out everywhere else" button (it asks before it signs anything out). */
export function signOutOthers(doc = document) {
  const button = /** @type {HTMLButtonElement | null} */ (doc.getElementById('btn-revoke-all-sessions'));
  button?.scrollIntoView?.({ block: 'center' });
  button?.click();
  return Boolean(button);
}

export function goToDevices(doc = document) {
  const devices = doc.getElementById('users-pane-sessions');
  devices?.scrollIntoView?.({ block: 'start' });
  return Boolean(devices);
}

const GO = { password: goToPassword, signout: signOutOthers, devices: goToDevices };

/** Runs one of the "go" buttons, after `before` (opening My account) when there is one. */
export async function goTo(go, before = null) {
  const run = GO[go];
  if (!run) return false;
  if (before) await before().catch(() => {});
  return run();
}

/**
 * @param {HTMLElement | null} host
 * @param {{ before?: () => Promise<unknown> }} [opts] `before` runs ahead of "This wasn't me" and
 *   "My signed-in devices": the Activity app opens Settings → My account with it, where they live.
 */
export async function renderMyActivity(host = document.getElementById('my-activity-mount'), opts = {}) {
  if (!host) return null;
  let category = '';
  let cursor = null;
  host.classList.add('actlog', 'actlog--mine');
  host.innerHTML = html`
    <p class="kb-sub">${t('actlog.mine_intro', 'Your own sign-ins, with the device and the address, and the changes you made. Only you, the administrators and Viewers see this.')}</p>
    <div class="actlog-chips" role="group" data-i18n-aria-label="actlog.category" aria-label="${t('actlog.category', 'Category')}">
      ${CHIPS.map(
        ([value, key, en]) =>
          html`<button type="button" class="btn-pill-toggle history-chip${value ? '' : ' active'}" data-cat="${value}" aria-pressed="${value ? 'false' : 'true'}">${t(key, en)}</button>`
      )}
      <button type="button" class="btn-pill-toggle is-small" data-go="devices">${t('actlog.my_devices', 'My signed-in devices')}</button>
    </div>
    <p class="kb-sub actlog-msg" role="status"></p>
    <ol class="actlog-list" data-i18n-aria-label="account.my_activity" aria-label="${t('account.my_activity', 'My activity')}"></ol>
    <button type="button" class="btn-pill-toggle actlog-older" hidden>${t('actlog.older', 'Older')}</button>
    <div class="actlog-notme kb-box">
      <div class="actlog-notme-title">${t('actlog.not_me', "This wasn't me")}</div>
      <p class="kb-sub">${t('actlog.not_me_desc', "If you see a sign-in or a change you don't recognise, choose a new password, then sign out every other device.")}</p>
      <div class="actlog-actions">
        <button type="button" class="btn-pill-toggle" data-go="password">${t('actlog.new_password', 'Choose a new password')}</button>
        <button type="button" class="btn-pill-toggle is-danger" data-go="signout">${t('users.sign_out_others', 'Sign out everywhere else')}</button>
      </div>
    </div>`;
  const list = /** @type {HTMLElement} */ (host.querySelector('.actlog-list'));
  const msg = /** @type {HTMLElement} */ (host.querySelector('.actlog-msg'));
  const older = /** @type {HTMLButtonElement} */ (host.querySelector('.actlog-older'));

  async function load(append = false) {
    const p = new URLSearchParams({ limit: '50' });
    if (category) p.set('category', category);
    if (append && cursor) p.set('cursor', cursor);
    msg.textContent = '';
    let res;
    try {
      res = await api.get(`/api/activity/mine?${p}`);
    } catch (err) {
      msg.textContent = t('actlog.load_failed', "Couldn't load the activity: {error}", { error: err?.message || '' });
      return;
    }
    if (!append) {
      list.replaceChildren();
      list.dataset.day = '';
    }
    let day = list.dataset.day || '';
    for (const row of res.items || []) {
      const label = dayLabel(row.ts);
      if (label !== day) {
        day = label;
        const h = document.createElement('li');
        h.className = 'actlog-day';
        h.setAttribute('role', 'presentation');
        h.textContent = label;
        list.append(h);
      }
      list.append(entryRow(row, { mine: true, actions: false }));
    }
    list.dataset.day = day;
    cursor = res.next || null;
    older.hidden = !cursor;
    if (!append && !(res.items || []).length) msg.textContent = t('actlog.mine_none', 'Nothing recorded for you yet.');
  }

  // one listener however often My account opens: the newest render's replaces the last one
  host.onclick = (ev) => {
    const target = /** @type {HTMLElement} */ (ev.target);
    const chip = /** @type {HTMLElement | null} */ (target.closest('[data-cat]'));
    if (chip) {
      category = chip.dataset.cat || '';
      host.querySelectorAll('[data-cat]').forEach((c) => {
        const on = c === chip;
        c.classList.toggle('active', on);
        c.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      load(false);
      return;
    }
    const go = /** @type {HTMLElement | null} */ (target.closest('[data-go]'))?.dataset.go;
    if (go) goTo(go, opts.before);
  };
  older.addEventListener('click', () => load(true));
  await load(false);
  return { load };
}
