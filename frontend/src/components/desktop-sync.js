// Sync with your computer (mkt-k): folders on this NAS kept the same on a person's computer by the catalog's
// Syncthing app. Kiboto writes no sync program of its own: an administrator installs Syncthing and connects
// Kiboto to it (the server reads Syncthing's key itself; it never reaches the page), and each person adds
// their own computers with folders they may change. Loaded when Settings › Shared folders › Ways to connect
// opens (management.js), and in My account › Connected services for every adult (mkt-r: their own
// computers only, without the administrator's tools).
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { showToast } from '../toast.js';
import '../styles/desktop-sync-lazy.css'; // tokens only

export const GET_PAGE = 'https://syncthing.net/downloads/';
/** the last answer drawn in each mount */
const answers = new WeakMap();
const TAGS = {
  up_to_date: 'kb-tag--ok',
  syncing: 'kb-tag--warn',
  error: 'kb-tag--crit',
  offline: 'kb-tag--plain',
  not_shared: 'kb-tag--plain',
};

export function stateWord(state) {
  if (state === 'up_to_date') return t('dsync.s_ok', 'Up to date');
  if (state === 'syncing') return t('dsync.s_syncing', 'Syncing');
  if (state === 'error') return t('dsync.s_error', 'Needs a look');
  if (state === 'offline') return t('dsync.s_offline', 'Not connected');
  return t('dsync.s_none', 'On no computer yet');
}

const tag = (state) => html`<span class="kb-tag ${TAGS[state] || 'kb-tag--plain'} dsy-tag">${stateWord(state)}</span>`;

/** Syncthing's own page as this browser reaches it ('' when it publishes no port). */
export function webUrl(s, host = window.location.hostname) {
  return s && s.web_port && host ? `http://${host}:${s.web_port}/` : '';
}

function computerRow(pc, admin) {
  const folders = pc.folders.length ? pc.folders.join(', ') : t('dsync.no_folders', 'No folders of yours');
  return html`<li class="dsy-row">
    <div class="dsy-name">
      <span class="dsy-strong">${pc.name}</span>
      <span class="dsy-soft">${folders}${admin && pc.owner ? ` · ${pc.owner}` : ''}</span>
    </div>
    ${tag(pc.state)}
    <button type="button" class="btn-pill-toggle is-small dsy-remove" data-dsy="remove" data-id="${pc.id}" aria-label="${t('dsync.remove_named', 'Stop syncing with {name}', { name: pc.name })}">${t('dsync.remove', 'Stop syncing')}</button>
  </li>`;
}

function folderRow(f) {
  return html`<li class="dsy-row dsy-folder">
    <div class="dsy-name">
      <span class="dsy-strong">${f.label}</span>
      <span class="dsy-soft">${f.path}</span>
    </div>
    ${tag(f.state)}
  </li>`;
}

/** The steps to add a computer, with this NAS's ID as text and QR, and the form for the computer's ID.
 *  pre: the ids' prefix, one per card (Settings and My account may both be drawn). */
export function stepsHtml(s, qrSvg = '', pre = 'dsy') {
  return html`<ol class="dsy-steps">
      <li>
        ${t('dsync.step_get', 'On the computer, download Syncthing for Windows, Mac or Linux from its official page and start it:')}
        <code class="dsy-code">${GET_PAGE}</code>
      </li>
      <li>
        ${t('dsync.step_nas', 'In Syncthing on the computer, choose Add Remote Device and enter this NAS’s ID:')}
        <code class="dsy-code dsy-id">${s.device_id}</code>
        ${qrSvg ? html`<span class="dsy-qr" aria-hidden="true">${raw(qrSvg)}</span>` : ''}
      </li>
      <li>${t('dsync.step_id', 'Then choose Actions, then Show ID, and copy the computer’s own ID into the box below. Tick the folders it should have.')}</li>
    </ol>
    <form class="dsy-form" data-dsy="add" novalidate>
      <label class="dsy-field">
        <span>${t('dsync.computer_id', 'The computer’s ID')}</span>
        <input class="tz-text-input" name="device_id" autocomplete="off" spellcheck="false" maxlength="80" required />
      </label>
      <label class="dsy-field">
        <span>${t('dsync.computer_name', 'A name for it')}</span>
        <input class="tz-text-input" name="name" autocomplete="off" maxlength="64" />
      </label>
      <fieldset class="dsy-picks">
        <legend class="dsy-soft">${t('dsync.pick', 'Folders to sync')}</legend>
        ${s.folders.map(
          (f, i) => html`<label class="dsy-pick" for="${pre}-f-${i}">
            <input type="checkbox" id="${pre}-f-${i}" name="folders" value="${f.path}" />
            <span>${f.label}</span>
          </label>`
        )}
      </fieldset>
      <p class="dsy-said" role="alert" hidden></p>
      <button type="submit" class="btn-pill-toggle is-primary">${t('dsync.add_it', 'Add this computer')}</button>
      <p class="bk-desc">${t('dsync.step_accept', 'On the computer, Syncthing then asks about each folder: accept it and choose where it goes.')}</p>
    </form>`;
}

function listHtml(s, host, pre) {
  const url = s.admin ? webUrl(s, host) : '';
  const pcs = s.computers || [];
  if (!s.folders.length)
    return html`<p class="bk-desc">${t('dsync.no_offer', 'Syncthing can’t reach a folder you may change. An administrator picks the Home folders and shared folders it gets when installing it.')}</p>`;
  return html`<div class="dsy-bar">
      <button type="button" class="btn-pill-toggle is-primary" data-dsy="steps" aria-expanded="false" aria-controls="${pre}-steps">${t('dsync.add', 'Add a computer')}</button>
      ${url ? html`<a class="btn-pill-toggle" href="${url}" target="_blank" rel="noopener noreferrer">${t('dsync.open_page', 'Open Syncthing')}</a>` : ''}
      ${s.admin ? html`<button type="button" class="btn-pill-toggle" data-dsy="disconnect">${t('dsync.disconnect', 'Disconnect')}</button>` : ''}
    </div>
    <div id="${pre}-steps" class="dsy-box" hidden></div>
    <h4 class="dsy-head">${t('dsync.computers', 'Your computers')}</h4>
    ${
      pcs.length
        ? html`<ul class="dsy-list">${pcs.map((pc) => computerRow(pc, s.admin))}</ul>`
        : html`<p class="bk-desc">${t('dsync.empty', 'No computers yet. The steps are under Add a computer.')}</p>`
    }
    <h4 class="dsy-head">${t('dsync.folders', 'Folders you can sync')}</h4>
    <ul class="dsy-list">${s.folders.map(folderRow)}</ul>`;
}

/** The card for one answer of GET /api/desktop-sync. */
export function desktopSyncHtml(s, host = window.location.hostname, pre = 'dsy') {
  const problem = s.problem ? html`<p class="dsy-warn" role="alert">${s.problem}</p>` : '';
  const intro = html`<p class="bk-desc">${t('dsync.intro', 'Keep folders on this NAS the same on your Windows, Mac or Linux computer with Syncthing, an app from the catalog. Changes on either side reach the other, at home or away.')}</p>`;
  if (!s.installed)
    return html`${problem}${intro}${
      s.admin
        ? html`<p class="bk-desc">${t('dsync.setup_where', 'In the install dialog, pick the homes folder under Home folders, so each person can sync their own, and tick the shared folders it gets.')}</p>
          <button type="button" class="btn-pill-toggle is-primary dsy-solo" data-dsy="setup">${t('dsync.setup', 'Set it up')}</button>`
        : html`<p class="bk-desc">${t('dsync.ask_admin', 'An administrator sets this up first.')}</p>`
    }`;
  if (!s.running)
    return html`${problem}<p class="bk-desc">${t('dsync.stopped', 'Syncthing is installed but not running. Start it in App Center.')}</p>`;
  if (!s.connected)
    return html`${problem}${intro}${
      s.admin
        ? html`<p class="bk-desc">${t('dsync.connect_note', 'Kiboto reads Syncthing’s own key from its settings and keeps it locked away. Nothing is shown or sent elsewhere.')}</p>
          <button type="button" class="btn-pill-toggle is-primary dsy-solo" data-dsy="connect">${t('dsync.connect', 'Connect')}</button>`
        : html`<p class="bk-desc">${t('dsync.ask_admin', 'An administrator sets this up first.')}</p>`
    }`;
  return html`${problem}${listHtml(s, host, pre)}`;
}

async function qrFor(text) {
  try {
    const { default: QRCode } = await import('qrcode');
    return await QRCode.toString(text, { type: 'svg', margin: 1, width: 112 });
  } catch {
    return '';
  }
}

const title = () => t('dsync.title', 'Sync with your computer');

/** My account's view of an answer: the reader's own computers, no administrator's tools; an administrator
 *  is told where the household's setup is. me: the reader's account name. */
export function mineHtml(s, me) {
  const own = { ...s, admin: false, computers: (s.computers || []).filter((pc) => pc.owner === me) };
  const where =
    s.admin && (!s.installed || !s.running || !s.connected)
      ? html`<p class="bk-desc">${t('dsync.where', 'Set it up in Settings › Shared folders › Ways to connect.')}</p>`
      : '';
  return html`${desktopSyncHtml(own, window.location.hostname, 'dsym')}${where}`;
}

const me = () => String(/** @type {any} */ (globalThis).kibotoUser?.username || '').toLowerCase();

function draw(mount, s) {
  if (mount.dataset.dsyMine) mount.innerHTML = String(mineHtml(s, me()));
  else
    mount.innerHTML = html`<h3 class="offsite-title">${title()}</h3>
      <div class="dsy-body" aria-live="polite">${desktopSyncHtml(s)}</div>`;
  mount.hidden = false;
  answers.set(mount, s);
}

async function load(mount) {
  try {
    draw(mount, await api.get('/api/desktop-sync'));
  } catch (err) {
    const { cardTrouble } = await import('./management/card-state.js');
    cardTrouble(mount, err, () => load(mount), title());
  }
}

async function act(mount, call, done) {
  try {
    draw(mount, await call());
    if (done) showToast(done, 'success');
  } catch (err) {
    showToast(err?.message || t('dsync.not_done', 'This did not work. Try again.'), 'error');
  }
}

async function toggleSteps(mount, btn) {
  const box = /** @type {HTMLElement | null} */ (mount.querySelector('.dsy-box'));
  if (!box) return;
  const open = box.hidden;
  box.hidden = !open;
  btn.setAttribute('aria-expanded', String(open));
  const s = answers.get(mount) || {};
  const pre = mount.dataset.dsyMine ? 'dsym' : 'dsy';
  if (open && !box.childElementCount) box.innerHTML = String(stepsHtml(s, await qrFor(s.device_id || ''), pre));
}

async function addComputer(mount, form) {
  const said = /** @type {HTMLElement} */ (form.querySelector('.dsy-said'));
  const data = new FormData(form);
  const body = {
    device_id: String(data.get('device_id') || '').trim(),
    name: String(data.get('name') || '').trim(),
    folders: data.getAll('folders').map(String),
  };
  const say = (text) => {
    said.textContent = text;
    said.hidden = false;
  };
  if (!body.device_id) return say(t('dsync.need_id', 'Paste the computer’s ID.'));
  if (!body.folders.length) return say(t('dsync.need_folder', 'Tick at least one folder.'));
  const btn = /** @type {HTMLButtonElement} */ (form.querySelector('[type="submit"]'));
  btn.disabled = true;
  try {
    draw(mount, await api.post('/api/desktop-sync/computers', body));
    showToast(t('dsync.added', 'The computer is added. Accept the folders on it.'), 'success');
  } catch (err) {
    say(err?.message || t('dsync.not_done', 'This did not work. Try again.'));
    btn.disabled = false;
  }
}

async function openSetup() {
  const { openAppDeployModal } = await import('./management/docker.js');
  await openAppDeployModal('syncthing', {});
}

function bind(mount) {
  if (mount.dataset.dsyBound) return;
  mount.dataset.dsyBound = '1';
  mount.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-dsy]'));
    const what = el?.dataset.dsy;
    if (what === 'setup') openSetup();
    else if (what === 'steps') toggleSteps(mount, el);
    else if (what === 'connect')
      act(
        mount,
        () => api.post('/api/desktop-sync/connect', {}),
        t('dsync.connected', 'Kiboto is connected to Syncthing.')
      );
    else if (what === 'disconnect') act(mount, () => api.post('/api/desktop-sync/disconnect', {}));
    else if (what === 'remove')
      act(mount, () => api.delete(`/api/desktop-sync/computers/${encodeURIComponent(el?.dataset.id || '')}`));
  });
  mount.addEventListener('submit', (e) => {
    e.preventDefault();
    addComputer(mount, /** @type {HTMLFormElement} */ (e.target));
  });
}

/** Draws the card into its mount (management.js loads it when Ways to connect opens). */
export async function renderDesktopSync(mount) {
  if (!mount) return;
  mount.classList.add('drawer-card', 'bk-section'); // the page's card (its markup is only the mount)
  bind(mount);
  await load(mount);
}

/** The section in My account › Connected services, made here (the window's markup stays as small as it is). */
function mineSection(root) {
  const found = /** @type {HTMLElement | null} */ (root.getElementById('account-dsync-mount'));
  const group = root.getElementById('acc-g-services');
  if (found || !group) return found;
  const section = root.createElement('section');
  section.className = 'account-section';
  section.setAttribute('aria-labelledby', 'acc-dsync-title');
  section.innerHTML = html`<h4 id="acc-dsync-title" class="account-h" data-i18n="dsync.title">${title()}</h4><div id="account-dsync-mount" aria-live="polite"></div>`;
  group.insertBefore(section, group.querySelector('[data-admin-only]'));
  return /** @type {HTMLElement | null} */ (section.querySelector('#account-dsync-mount'));
}

/**
 * My account › Sync with your computer, for every adult (kids and guests never see it): the same API, the
 * reader's own computers and the folders they may change. The household's card stays in Settings.
 * @param {Document} [root]
 */
export async function installMyDesktopSync(root = document) {
  const role = String(/** @type {any} */ (globalThis).kibotoUser?.role_id || '');
  if (!role || role === 'kid' || role === 'guest') {
    root.getElementById('account-dsync-mount')?.closest('section')?.remove();
    return null;
  }
  const mount = mineSection(root);
  if (!mount) return null;
  mount.dataset.dsyMine = '1';
  bind(mount);
  await load(mount);
  return mount;
}
