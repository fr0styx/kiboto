/**
 * My activity (Settings → My account): every person's own sign-ins, with the device and the
 * address, and the changes they made, newest first. The server reads the account from the
 * session (/api/activity/mine), so nobody sees anyone else's entries. "This wasn't me" leads to
 * what already helps: a new password, and signing out every other device; and it lists what else
 * signs in as the person (passkeys, access tokens, the shared folders password), each with a link
 * to where it is removed or changed.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { dayLabel } from './events.js';
import { entryRow, isAdmin } from './activity-rows.js';

export const CHIPS = [
  ['', 'actlog.cat.any', 'Everything'],
  ['signins', 'actlog.cat.signins', 'Sign-ins'],
  ['settings', 'actlog.cat.settings', 'Settings'],
  ['files', 'actlog.cat.files', 'Files'],
];

// Kiboto's own roles by their names in the role list; a household's own role keeps the name it was given
const ROLE_NAMES = {
  superadmin: ['role.superadmin', 'Administrator'],
  storage_admin: ['role.storage_admin', 'Storage admin'],
  auditor: ['role.auditor', 'Viewer'],
  backup_operator: ['role.backup_operator', 'Backup manager'],
  app_operator: ['role.app_operator', 'App manager'],
  share_user: ['role.share_user', 'Family member'],
  kid: ['role.kid', 'Kid'],
  guest: ['role.guest', 'Guest'],
};

/**
 * Who else sees a person's entries: every role that holds audit:read today, as the server lists
 * them (GET /api/activity/mine `readers`). The words named administrators and Viewers only, and
 * left out Storage admins and any role the household made (Activity audit).
 * @param {{ id: string, name: string }[] | undefined} readers
 */
export function readersText(readers) {
  if (!readers?.length) return '';
  const names = readers.map((r) => (ROLE_NAMES[r.id] ? t(ROLE_NAMES[r.id][0], ROLE_NAMES[r.id][1]) : r.name));
  return t('actlog.mine_who', 'Besides you, people with these roles see them: {roles}.', { roles: names.join(', ') });
}

/** Puts the password fields of My account in view and the cursor in the first one. */
export function goToPassword(doc = document) {
  const form = doc.getElementById('acc-pwd-form'); // the form opens in place (My account)
  if (form) form.hidden = false;
  // the form starts with the current password (trial 41: the cursor went to the second field)
  const field = /** @type {HTMLInputElement | null} */ (doc.getElementById('sec-cur-pwd'));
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

/** Puts an element of My account (or another pane) in view, focusing it when it takes focus. */
function bringIntoView(id, doc = document) {
  const found = /** @type {HTMLElement | null} */ (doc.getElementById(id));
  found?.scrollIntoView?.({ block: 'center' });
  found?.focus?.();
  return Boolean(found);
}

export const goToPasskeys = (doc = document) => bringIntoView('passkeys-card', doc);
export const goToSmbPassword = (doc = document) => bringIntoView('btn-smb-password', doc);

/** Access tokens live under Connections: that pane opens first. */
export async function goToTokens(doc = document) {
  await Promise.resolve(/** @type {any} */ (globalThis).openManagementSection?.('mgmt-pane-connections')).catch(
    () => {}
  );
  return bringIntoView('api-tokens-list', doc);
}

const GO = {
  password: goToPassword,
  signout: signOutOthers,
  devices: goToDevices,
  passkeys: goToPasskeys,
  tokens: goToTokens,
  smb: goToSmbPassword,
};

const lastUsed = (when) =>
  when
    ? t('actlog.ways_used', 'last used {when}', { when: formatDateTime(when) })
    : t('actlog.ways_unused', 'never used');

/** The rows of "Also signs in as you": passkeys, tokens, the shared folders password. */
export function waysInHtml(ways) {
  const row = (what, go, label) =>
    html`<li class="actlog-way"><span>${what}</span> <button type="button" class="btn-pill-toggle is-small" data-go="${go}">${label}</button></li>`;
  const out = [];
  for (const k of ways?.passkeys || [])
    out.push(
      row(
        t('actlog.way_passkey', 'Passkey "{name}", {used}', { name: k.name || '—', used: lastUsed(k.last_used_at) }),
        'passkeys',
        t('actlog.way_remove', 'Remove')
      )
    );
  for (const k of ways?.tokens || [])
    out.push(
      row(
        t('actlog.way_bearer', 'Access token "{name}", {used}', {
          name: k.name || '—',
          used: lastUsed(k.last_used_at),
        }),
        'tokens',
        t('actlog.way_remove', 'Remove')
      )
    );
  if (ways?.smb === 'own')
    out.push(
      row(
        t('actlog.way_smb_own', 'Your shared folders password (SMB)'),
        'smb',
        t('actlog.way_smb_new', 'Make a new one')
      )
    );
  else if (ways?.smb)
    out.push(
      row(
        t('actlog.way_smb_account', 'Your account password also opens the shared folders (SMB)'),
        'password',
        t('actlog.new_password', 'Choose a new password')
      )
    );
  return out.join('');
}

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
    <p class="kb-sub">${t('actlog.mine_what', 'Your own sign-ins, with the device and the address, and the changes you made.')} <span data-actlog-readers></span></p>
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
      <details class="actlog-ways-box">
        <summary>${t('actlog.ways_title', 'What else signs in as you')}</summary>
        <p class="kb-sub actlog-ways-msg">${t('actlog.ways_intro', 'These also sign in as you. Remove or change any you did not set up:')}</p>
        <ul class="actlog-ways"></ul>
      </details>
    </div>`;
  const list = /** @type {HTMLElement} */ (host.querySelector('.actlog-list'));
  const msg = /** @type {HTMLElement} */ (host.querySelector('.actlog-msg'));
  const older = /** @type {HTMLButtonElement} */ (host.querySelector('.actlog-older'));
  const admin = isAdmin();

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
    const who = readersText(res.readers);
    if (who) /** @type {HTMLElement} */ (host.querySelector('[data-actlog-readers]')).textContent = who;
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
      list.append(entryRow(row, { mine: true, actions: false, admin }));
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
  const ways = /** @type {HTMLDetailsElement} */ (host.querySelector('.actlog-ways-box'));
  ways.addEventListener('toggle', () => {
    if (ways.open && !ways.dataset.loaded) loadWaysIn(ways);
  });
  await load(false);
  return { load };
}

/** Fills "What else signs in as you" once, when it is first opened. */
export async function loadWaysIn(box) {
  box.dataset.loaded = '1';
  const ul = /** @type {HTMLElement} */ (box.querySelector('.actlog-ways'));
  const msg = /** @type {HTMLElement} */ (box.querySelector('.actlog-ways-msg'));
  try {
    const rows = waysInHtml(await api.get('/api/auth/me/ways-in'));
    ul.innerHTML = rows;
    if (!rows) msg.textContent = t('actlog.ways_none', 'Nothing else: only your password signs in as you.');
  } catch (err) {
    delete box.dataset.loaded; // the next opening tries again
    msg.textContent = t('actlog.ways_failed', "Couldn't load the list: {error}", { error: err?.message || '' });
  }
}
