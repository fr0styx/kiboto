/**
 * Cloud folders and other computers in the File Explorer (ADR 0021).
 *
 * The sidebar lists every cloud folder this person may open, with its state: connected, connects
 * when opened, or can't reach it. Opening one mounts it on the NAS first (it is let go again after
 * 15 idle minutes). Admins choose who may open a shared cloud folder (people and groups, view or
 * change), add another computer's NFS folder on Kiboto OS, look for computers on the home network
 * and allow kids to connect accounts; everyone else may connect an account of their own, which
 * nobody else sees. Deletes in a cloud folder say where they go, and a copy out of an encrypted
 * folder into a cloud that doesn't encrypt asks first.
 */
import { t } from '../i18n.js';
import { escapeHtml, trapFocus } from '../utils.js';
import { html, raw } from '../html.js';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { currentUser, hasScope } from '../route-access.js';

const ICONS = {
  drive: '📁',
  onedrive: '☁️',
  dropbox: '📦',
  box: '📦',
  s3: '🪣',
  b2: '🪣',
  webdav: '🌐',
  sftp: '🔒',
  smb: '🖥️',
  nfs: '🖥️',
  crypt: '🔐',
};
const OAUTH = ['drive', 'onedrive', 'dropbox', 'box'];
const SERVICES = [
  ['drive', 'Google Drive'],
  ['onedrive', 'OneDrive'],
  ['dropbox', 'Dropbox'],
  ['box', 'Box'],
  ['webdav', 'WebDAV'],
  ['sftp', 'SFTP'],
  ['smb', 'SMB'],
];

/** Whether this person manages files (shares cloud folders, adds computers). */
export function isFilesAdmin(user = currentUser()) {
  const scopes = user?.scopes || [];
  return ['shares:manage', 'storage:admin'].some((need) => hasScope(scopes, need));
}

function stateWord(state) {
  if (state === 'unreachable') return t('cloudf.state_unreachable', "Can't reach it");
  if (state === 'on_open') return t('cloudf.state_on_open', 'Connects when opened');
  return t('cloudf.state_connected', 'Connected');
}

/** One sidebar row for a cloud folder or server the person may open. */
export function cloudItemHtml(r, here, isAdmin = false) {
  const active = here === r.path || String(here).startsWith(`${r.path}/`);
  const bits = [stateWord(r.state)];
  if (r.owner) bits.push(t('cloudf.mine', 'Your own account'));
  if (r.crypt) bits.push(t('cloudf.encrypted', 'encrypted'));
  const title = `${r.name} · ${bits.join(' · ')}${r.error ? ` · ${r.error}` : ''}`;
  const share =
    isAdmin && !r.owner && r.kind !== 'mount'
      ? `<button type="button" class="fm-fav-remove" data-cloud-share="${escapeHtml(r.name)}" title="${escapeHtml(t('cloudf.share', 'Who can open {name}', { name: r.name }))}" aria-label="${escapeHtml(t('cloudf.share', 'Who can open {name}', { name: r.name }))}">👥</button>`
      : '';
  // the row is not itself a button, so the share button beside the name is not inside one
  return `
    <div class="fm-tree-item fm-tree-sub-item fm-fav-item fmh-x-2 ${active ? 'active' : ''}${r.state === 'unreachable' ? ' is-missing' : ''}" data-path="${escapeHtml(r.path)}" data-cloud-name="${escapeHtml(r.name)}" data-cloud-owner="${escapeHtml(r.owner || '')}" data-cloud-state="${escapeHtml(r.state || 'connected')}" title="${escapeHtml(title)}">
      <span class="fm-tree-icon" aria-hidden="true">${ICONS[r.type] || '☁️'}</span>
      <span class="fm-tree-label" role="button" tabindex="0"${active ? ' aria-current="true"' : ''}>${escapeHtml(r.name)}</span>
      ${share}
    </div>`;
}

/** Every cloud folder row, then "Add a cloud account or computer". */
export function cloudItemsHtml(remotes, here, isAdmin = false) {
  const rows = (remotes || []).map((r) => cloudItemHtml(r, here, isAdmin)).join('');
  return `${rows}
    <div class="fm-tree-item fm-tree-sub-item fmh-x-2" data-cloud-connect role="button" tabindex="0">
      <span class="fm-tree-icon" aria-hidden="true">➕</span>
      <span class="fm-tree-label">${escapeHtml(t('cloudf.connect', 'Add a cloud account or computer'))}</span>
    </div>`;
}

/** A click on a cloud folder: connected ones open at once, the others are connected first. */
export async function openCloudItem(fm, el) {
  const name = el.dataset.cloudName;
  const path = el.dataset.path;
  if (el.dataset.cloudState === 'connected') return fm.loadPath(path);
  showToast(t('cloudf.opening', 'Connecting to {name}…', { name }), 'info');
  try {
    const res = await api.post('/api/cloud/folders/open', { name, owner: el.dataset.cloudOwner || '' });
    el.dataset.cloudState = 'connected';
    api.invalidateCache?.('/api/fs/roots');
    return fm.loadPath(res?.path || path);
  } catch (err) {
    showToast(
      err?.message || t('cloudf.unreachable', "Can't reach {name} right now. Try again in a moment.", { name }),
      'error'
    );
    return null;
  }
}

/** What the delete question says in a cloud folder: the provider's bin, or gone for good. */
export function cloudDeleteText(remote, count) {
  if (remote?.bin === 'provider') {
    return t(
      'cloudf.delete_bin',
      "{count, plural, one {# item goes} other {# items go}} to {provider}'s own bin, not Kiboto's Recycle Bin.",
      { count, provider: remote.provider }
    );
  }
  return t(
    'cloudf.delete_gone',
    '{count, plural, one {# item is} other {# items are}} deleted for good: {name} has no bin.',
    {
      count,
      name: remote?.name || '',
    }
  );
}

// ---------- dialogs ----------

const CLOSED = 'cloud-dialog-closed';

function dialog(id, title, body) {
  document.getElementById(id)?.remove();
  const backdrop = document.createElement('div');
  backdrop.id = id;
  backdrop.className = 'smart-modal-backdrop open';
  const closeWord = t('common.close', 'Close');
  backdrop.innerHTML = html`
    <div class="smart-modal-window" role="dialog" aria-modal="true" aria-labelledby="${id}-title">
      <div class="smart-modal-header">
        <span class="smart-modal-title" id="${id}-title">${title}</span>
        <div class="os-window-controls">
          <button type="button" class="win-btn close-btn" data-cloud-close title="${closeWord}" aria-label="${closeWord}"></button>
        </div>
      </div>
      <div class="smart-modal-body">${raw(body)}</div>
    </div>`;
  const opener = /** @type {HTMLElement | null} */ (document.activeElement);
  document.body.appendChild(backdrop);
  const close = () => {
    backdrop.remove();
    backdrop.dispatchEvent(new Event(CLOSED)); // a sign-in waiting in it stops at once
    if (opener?.isConnected) opener.focus(); // back where the dialog was opened from
  };
  backdrop.querySelectorAll('[data-cloud-close]').forEach((b) => b.addEventListener('click', close));
  backdrop.addEventListener('click', (e) => {
    if (e.target === backdrop) close();
  });
  // Tab stays in the dialog; Esc closes it (in a text field, the first Esc leaves the field)
  trapFocus(backdrop, close);
  /** @type {HTMLElement | null} */ (backdrop.querySelector('select, input, button'))?.focus();
  return { el: backdrop, close };
}

function levelSelect(attrs, value) {
  const words = {
    none: t('share.level_none', 'No access'),
    read: t('share.level_read', 'Can view'),
    write: t('share.level_write', 'Can view and change'),
  };
  return `<select ${attrs}>${['none', 'read', 'write']
    .map((l) => `<option value="${l}"${l === value ? ' selected' : ''}>${escapeHtml(words[l])}</option>`)
    .join('')}</select>`;
}

function row(label, control) {
  return `<label class="add-user-share-row"><span class="add-user-share-name">${escapeHtml(label)}</span>${control}</label>`;
}

/** The access list as the dialog shows it now: people and groups at view or change. */
export function collectAccess(root) {
  const access = { users: {}, groups: {}, default: 'none' };
  root.querySelectorAll('select[data-cloud-user]').forEach((s) => {
    if (s.value !== 'none') access.users[s.dataset.cloudUser] = s.value;
  });
  root.querySelectorAll('select[data-cloud-group]').forEach((s) => {
    if (s.value !== 'none') access.groups[s.dataset.cloudGroup] = s.value;
  });
  const def = root.querySelector('select[data-cloud-default]');
  if (def) access.default = def.value;
  return access;
}

/** Admins: who may open a shared cloud folder or server (F9). */
export async function openCloudAccess(name) {
  let data;
  try {
    data = await api.get(`/api/cloud/folders/${encodeURIComponent(name)}/access`);
  } catch (err) {
    showToast(err.message, 'error');
    return null;
  }
  const people = (data.people || []).filter((p) => !['superadmin', 'storage_admin'].includes(p.role_id));
  const users = data.access?.users || {};
  const groups = data.access?.groups || {};
  const body = `
    <p class="fm-clash-desc">${escapeHtml(t('cloudf.access_hint', 'Admins can always open it. Others see it in their File Explorer once you give them access.'))}</p>
    <h4>${escapeHtml(t('cloudf.people', 'People'))}</h4>
    ${people.map((p) => row(p.username, levelSelect(`data-cloud-user="${escapeHtml(p.username)}"`, users[p.username] || 'none'))).join('')}
    ${(data.groups || []).length ? `<h4>${escapeHtml(t('cloudf.groups', 'Groups'))}</h4>` : ''}
    ${(data.groups || []).map((g) => row(g, levelSelect(`data-cloud-group="${escapeHtml(g)}"`, groups[g] || 'none'))).join('')}
    ${row(t('cloudf.everyone_else', 'Everyone else'), levelSelect('data-cloud-default', data.access?.default || 'none'))}
    <label class="add-user-share-row"><input type="checkbox" data-cloud-auto${data.auto_mount !== false ? ' checked' : ''} /> <span>${escapeHtml(t('cloudf.auto_mount', 'Connect again after a restart'))}</span></label>
    <div class="sha-row">
      <button type="button" class="btn-pill-toggle" data-cloud-close>${escapeHtml(t('common.cancel', 'Cancel'))}</button>
      <button type="button" class="btn-save-preset" data-cloud-save>${escapeHtml(t('common.save', 'Save'))}</button>
    </div>`;
  const d = dialog('cloud-access-modal', t('cloudf.share', 'Who can open {name}', { name }), body);
  d.el.querySelector('[data-cloud-save]').addEventListener('click', async () => {
    const auto = /** @type {HTMLInputElement} */ (d.el.querySelector('[data-cloud-auto]'));
    try {
      await api.put(`/api/cloud/folders/${encodeURIComponent(name)}/access`, {
        access: collectAccess(d.el),
        auto_mount: Boolean(auto?.checked),
        read_only: Boolean(data.read_only),
      });
      showToast(t('cloudf.saved', 'Saved.'), 'success');
      d.close();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
  return d;
}

function mineHtml(info) {
  if (!info.can_connect_own) {
    return `<p class="fm-clash-desc">${escapeHtml(t('cloudf.not_allowed', "An admin hasn't allowed you to connect a cloud account."))}</p>`;
  }
  return `
    <h4>${escapeHtml(t('cloudf.mine_title', 'Your own cloud account'))}</h4>
    <p class="fm-clash-desc">${escapeHtml(t('cloudf.mine_hint', "Only you see it in your File Explorer. Admins don't see it there, but whoever runs the NAS can still reach it on the machine itself."))}</p>
    ${row(t('cloudf.provider', 'Service'), `<select data-cloud-type>${SERVICES.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select>`)}
    ${row(t('cloudf.name', 'Name'), '<input type="text" data-cloud-name-input maxlength="64" value="my-cloud" />')}
    <div data-cloud-fields hidden>
      ${row(t('cloudf.address', 'Address'), '<input type="text" data-cloud-host />')}
      ${row(t('cloudf.user', 'User name'), '<input type="text" data-cloud-user-input autocomplete="off" />')}
      ${row(t('cloudf.password', 'Password'), '<input type="password" data-cloud-pass autocomplete="new-password" />')}
    </div>
    <div data-cloud-paste hidden>
      <p class="fm-clash-desc"><a href="#" target="_blank" rel="noopener" data-cloud-auth>${escapeHtml(t('cloudf.signin_open', 'Open the sign-in page'))}</a></p>
      <p class="fm-clash-desc">${escapeHtml(t('cloudf.signin_paste', 'Finish signing in in the new tab. If it ends on a page that does not load, paste that page’s address here:'))}</p>
      <input type="text" data-cloud-redirect />
    </div>
    <div class="sha-row"><button type="button" class="btn-save-preset" data-cloud-mine>${escapeHtml(t('cloudf.connect_btn', 'Connect'))}</button></div>`;
}

function serverHtml(info) {
  if (!info.is_admin) return '';
  const nfs = info.nfs_available
    ? `
    <h4>${escapeHtml(t('cloudf.server_title', "Another computer's shared folder (NFS)"))}</h4>
    <p class="fm-clash-desc">${escapeHtml(t('cloudf.look_hint', 'Asks the computers on your home network only; nothing leaves it.'))}</p>
    <div class="sha-row"><button type="button" class="btn-pill-toggle" data-cloud-look>${escapeHtml(t('cloudf.look', 'Look for computers on the network'))}</button></div>
    <ul class="fm-clash-list" data-cloud-found></ul>
    ${row(t('cloudf.server_addr', "Computer's name or address"), '<input type="text" data-cloud-server />')}
    ${row(t('cloudf.export', 'Shared folder on it'), '<input type="text" data-cloud-export list="cloud-exports" placeholder="/srv/share" /><datalist id="cloud-exports"></datalist>')}
    ${row(t('cloudf.name', 'Name'), '<input type="text" data-cloud-server-name maxlength="64" />')}
    <label class="add-user-share-row"><input type="checkbox" data-cloud-ro /> <span>${escapeHtml(t('cloudf.read_only', 'Read only'))}</span></label>
    <div class="sha-row"><button type="button" class="btn-save-preset" data-cloud-add-server>${escapeHtml(t('cloudf.add_server', 'Add'))}</button></div>`
    : '';
  return `${nfs}
    <h4>${escapeHtml(t('cloudf.kids_title', 'Kids and cloud accounts'))}</h4>
    <p class="fm-clash-desc">${escapeHtml(t('cloudf.kids_hint', "Kids can't connect their own cloud account unless you allow it here."))}</p>
    <div data-cloud-kids></div>`;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** The dialog was closed while it waited for a sign-in: nothing is said, nothing is connected. */
export const SIGNIN_CANCELLED = 'cancelled';

/**
 * Signs in with the provider in a new tab and waits for the token (or a pasted address). The sign-in
 * page is also a link in the dialog: a browser that blocks the tab (it opens after the NAS answered)
 * still gets there. Closing the dialog stops the wait and ends the sign-in on the NAS.
 */
async function oauthToken(el, type, { wait = sleep, tries = 240 } = {}) {
  const start = await api.post('/api/cloud/mine/oauth/start', { provider_type: type });
  const link = /** @type {HTMLAnchorElement | null} */ (el.querySelector('[data-cloud-auth]'));
  if (link && start?.auth_url) link.href = start.auth_url;
  if (start?.auth_url && typeof window !== 'undefined' && window.open) window.open(start.auth_url, '_blank');
  const paste = /** @type {HTMLElement} */ (el.querySelector('[data-cloud-paste]'));
  if (paste) paste.hidden = false;
  const sid = encodeURIComponent(start.session_id);
  const giveUp = (why) => {
    api.delete(`/api/cloud/mine/oauth/${sid}`).catch(() => {});
    return Object.assign(new Error(why), { code: why === SIGNIN_CANCELLED ? SIGNIN_CANCELLED : '' });
  };
  const closed = new Promise((r) => el.addEventListener(CLOSED, r, { once: true }));
  for (let i = 0; i < tries; i += 1) {
    if (!el.isConnected) throw giveUp(SIGNIN_CANCELLED);
    const pasted = /** @type {HTMLInputElement} */ (el.querySelector('[data-cloud-redirect]'))?.value?.trim();
    const st = pasted
      ? await api.post('/api/cloud/mine/oauth/exchange', { session_id: start.session_id, redirect_url: pasted })
      : await api.get(`/api/cloud/mine/oauth/status/${sid}`);
    if (st?.token) return { token: st.token, drive_id: st.drive_id || '', drive_type: st.drive_type || '' };
    if (st?.error) throw new Error(st.error);
    await Promise.race([wait(2500), closed]);
  }
  throw giveUp(t('cloudf.signin_timeout', 'The sign-in took too long. Try again.'));
}

/** The settings of a person's own account from the dialog's fields. */
export async function mineParameters(el, type, opts) {
  if (OAUTH.includes(type)) {
    const got = await oauthToken(el, type, opts);
    const params = { token: got.token };
    if (type === 'onedrive' && got.drive_id)
      Object.assign(params, { drive_id: got.drive_id, drive_type: got.drive_type });
    return params;
  }
  const v = (sel) => /** @type {HTMLInputElement} */ (el.querySelector(sel))?.value?.trim() || '';
  const host = v('[data-cloud-host]');
  const params = { user: v('[data-cloud-user-input]'), pass: v('[data-cloud-pass]') };
  return type === 'webdav' ? { url: host, vendor: 'other', ...params } : { host, ...params };
}

function wireMine(el, close) {
  const typeSel = /** @type {HTMLSelectElement} */ (el.querySelector('[data-cloud-type]'));
  const fields = /** @type {HTMLElement} */ (el.querySelector('[data-cloud-fields]'));
  if (!typeSel) return;
  const show = () => {
    fields.hidden = OAUTH.includes(typeSel.value);
  };
  typeSel.addEventListener('change', show);
  show();
  const go = /** @type {HTMLButtonElement} */ (el.querySelector('[data-cloud-mine]'));
  go.addEventListener('click', async () => {
    if (go.disabled) return;
    const name = /** @type {HTMLInputElement} */ (el.querySelector('[data-cloud-name-input]')).value.trim();
    go.disabled = true; // one sign-in at a time
    try {
      const parameters = await mineParameters(el, typeSel.value);
      if (!el.isConnected) return; // closed meanwhile: nothing is connected
      await api.post('/api/cloud/mine', { name, type: typeSel.value, parameters });
      showToast(t('cloudf.connected', '{name} is connected. Find it under Storage and remotes.', { name }), 'success');
      KibotoEventBus.emit('storage:mount_changed', { name, action: 'create' });
      close();
    } catch (err) {
      if (err?.code !== SIGNIN_CANCELLED) showToast(err.message, 'error');
    } finally {
      go.disabled = false;
    }
  });
}

function foundHtml(machines) {
  if (!machines.length)
    return `<li>${escapeHtml(t('cloudf.none_found', 'No computers answered. Type the address instead.'))}</li>`;
  return machines
    .map(
      (m) =>
        `<li><button type="button" class="btn-pill-toggle" data-cloud-pick="${escapeHtml(m.host || m.address)}">${escapeHtml(m.name || m.address)} · ${escapeHtml(m.address)} · ${escapeHtml((m.services || []).join(', ').toUpperCase())}</button></li>`
    )
    .join('');
}

async function fillExports(el, server) {
  const list = el.querySelector('#cloud-exports');
  if (!list || !server) return;
  try {
    const res = await api.get(`/api/cloud/servers/exports?server=${encodeURIComponent(server)}`);
    list.innerHTML = (res?.exports || []).map((p) => `<option value="${escapeHtml(p)}"></option>`).join('');
  } catch (_) {
    list.innerHTML = '';
  }
}

function wireServer(el, close) {
  const found = el.querySelector('[data-cloud-found]');
  const server = /** @type {HTMLInputElement} */ (el.querySelector('[data-cloud-server]'));
  el.querySelector('[data-cloud-look]')?.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement} */ (e.currentTarget);
    btn.disabled = true;
    found.innerHTML = html`<li>${t('cloudf.looking', 'Looking…')}</li>`;
    try {
      const res = await api.post('/api/cloud/discover', {});
      found.innerHTML = foundHtml(res?.machines || []);
    } catch (err) {
      found.innerHTML = html`<li>${err.message}</li>`;
    }
    btn.disabled = false;
  });
  found?.addEventListener('click', (e) => {
    const pick = /** @type {HTMLElement} */ (e.target).closest?.('[data-cloud-pick]');
    if (!pick || !server) return;
    server.value = pick.getAttribute('data-cloud-pick');
    fillExports(el, server.value);
  });
  server?.addEventListener('change', () => fillExports(el, server.value));
  el.querySelector('[data-cloud-add-server]')?.addEventListener('click', async () => {
    const v = (sel) => /** @type {HTMLInputElement} */ (el.querySelector(sel))?.value?.trim() || '';
    const name = v('[data-cloud-server-name]');
    try {
      await api.post('/api/cloud/servers', {
        name,
        server: v('[data-cloud-server]'),
        export: v('[data-cloud-export]'),
        read_only: Boolean(/** @type {HTMLInputElement} */ (el.querySelector('[data-cloud-ro]'))?.checked),
      });
      showToast(t('cloudf.server_added', '{name} was added. It connects when opened.', { name }), 'success');
      KibotoEventBus.emit('storage:mount_changed', { name, action: 'create' });
      close();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
}

async function wireKids(el) {
  const box = el.querySelector('[data-cloud-kids]');
  if (!box) return;
  const kids = await api
    .get('/api/cloud/kids')
    .then((res) => res?.kids || [])
    .catch(() => []);
  if (!kids.length) {
    box.innerHTML = html`<p class="fm-clash-desc">${t('cloudf.no_kids', 'There are no kids’ accounts.')}</p>`;
    return;
  }
  box.innerHTML = kids
    .map(
      (k) =>
        `<label class="add-user-share-row"><input type="checkbox" data-cloud-kid="${escapeHtml(k.username)}"${k.allowed ? ' checked' : ''} /> <span>${escapeHtml(k.username)}</span></label>`
    )
    .join('');
  box.addEventListener('change', async () => {
    const allowed = [...box.querySelectorAll('[data-cloud-kid]')]
      .filter((c) => /** @type {HTMLInputElement} */ (c).checked)
      .map((c) => c.getAttribute('data-cloud-kid'));
    try {
      await api.put('/api/cloud/kids', { allowed });
      showToast(t('cloudf.saved', 'Saved.'), 'success');
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
}

/** "Add a cloud account or computer": a person's own account; for admins also NFS and kids. */
export async function openCloudConnect() {
  let info;
  try {
    info = await api.get('/api/cloud/folders');
  } catch (err) {
    showToast(err.message, 'error');
    return null;
  }
  const d = dialog(
    'cloud-connect-modal',
    t('cloudf.connect', 'Add a cloud account or computer'),
    mineHtml(info) + serverHtml(info)
  );
  wireMine(d.el, d.close);
  wireServer(d.el, d.close);
  await wireKids(d.el);
  return d;
}

export const _test = { oauthToken, foundHtml, stateWord, wireMine, dialog };
