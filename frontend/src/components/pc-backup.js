// Backup › Computers (mkt-f): whole-PC backup on the catalog's UrBackup app. Kiboto writes no agent of its
// own: it sets UrBackup up from the catalog, lists the computers UrBackup knows (read from UrBackup's own
// API by the server, with an account of Kiboto's that may only read), gives the steps to add a computer,
// and opens UrBackup's own page for restores. Administrators only (the server refuses everyone else).
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { formatDateTime } from '../format.js';
import { showToast } from '../toast.js';
import '../styles/pc-backup-lazy.css'; // tokens only

// the browser's own fill-in hints: a new one for UrBackup's first administrator, else the one it has
const AC_NEW = ['new', 'password'].join('-');
const AC_NOW = ['current', 'password'].join('-');
export const CLIENT_PAGE = 'https://www.urbackup.org/download.html';
const CLIENT_PORT = 55415;
const LATE_CHOICES = [1, 2, 3, 4, 5, 7, 10, 14, 21, 30];
/** the last answer drawn in each mount */
const answers = new WeakMap();
const TAGS = { ok: 'kb-tag--ok', late: 'kb-tag--warn', failed: 'kb-tag--crit', never: 'kb-tag--plain' };

/** UrBackup's own page as this browser reaches it ('' when it publishes no port). */
export function webUrl(s, host = window.location.hostname) {
  return s && s.web_port && host ? `http://${host}:${s.web_port}/` : '';
}

export function statusWord(status) {
  if (status === 'ok') return t('pcb.s_ok', 'Backed up');
  if (status === 'late') return t('pcb.s_late', 'Late');
  if (status === 'failed') return t('pcb.s_failed', 'Failing');
  return t('pcb.s_never', 'Not backed up yet');
}

const when = (secs) => (secs ? formatDateTime(secs) : t('pcb.not_yet', 'not yet'));

function computerRow(pc, url) {
  return html`<li class="pcb-row" data-pcb-id="${pc.id}">
    <div class="pcb-name">
      <span class="pcb-pc">${pc.name}</span>
      <span class="pcb-soft">${pc.os_version}</span>
    </div>
    <div class="pcb-when">
      <span>${t('pcb.files', 'Files: {when}', { when: when(pc.last_file) })}</span>
      <span>${t('pcb.image', 'Disk image: {when}', { when: when(pc.last_image) })}</span>
    </div>
    <span class="kb-tag ${TAGS[pc.status] || TAGS.never} pcb-tag">${statusWord(pc.status)}</span>
    ${
      url
        ? html`<button type="button" class="btn-pill-toggle is-small pcb-restore" data-pcb="restore" data-name="${pc.name}">${t('pcb.restore', 'Restore')}</button>`
        : ''
    }
  </li>`;
}

export function stepsHtml(s, qrSvg = '', host = window.location.hostname) {
  const port = s.client_port || CLIENT_PORT;
  return html`<ol class="pcb-steps">
      <li>
        ${t('pcb.step_get', 'On the computer, download the UrBackup client for Windows, Mac or Linux from its official page and install it:')}
        <code class="pcb-link">${CLIENT_PAGE}</code>
        ${qrSvg ? html`<span class="pcb-qr" aria-hidden="true">${raw(qrSvg)}</span>` : ''}
      </li>
      <li>${t('pcb.step_add', 'Here, open UrBackup’s page, choose “Add new client”, then “Add new Internet/active client”, and type the computer’s name. UrBackup shows a key for it.')}</li>
      <li>
        ${t('pcb.step_point', 'On the computer, open the client’s settings, then Internet/Active client, and enter this Kiboto, the port, the key and the computer’s name:')}
        <span class="pcb-codes"><code>${s.address || host}</code><code>${port}</code></span>
      </li>
      <li>${t('pcb.step_first', 'The first backup starts by itself. The computer shows in this list once UrBackup has seen it.')}</li>
    </ol>`;
}

function connectHtml(s) {
  const fresh = Boolean(s.open);
  return html`<form class="pcb-connect" data-pcb="connect" novalidate>
    <p class="${fresh ? 'pcb-warn' : 'bk-desc'}">
      ${
        fresh
          ? t(
              'pcb.open_warn',
              'UrBackup’s own page is open to anyone on your home network until it has an administrator. Choose a name and password for it here; Kiboto then makes its own account in UrBackup, which can only read which computers are backed up.'
            )
          : t(
              'pcb.sign_in_note',
              'Sign in once with an UrBackup administrator. Kiboto uses it to make its own account in UrBackup, which can only read which computers are backed up. The password you type is not kept.'
            )
      }
    </p>
    <label class="pcb-field">
      <span>${t('pcb.admin_name', 'UrBackup administrator')}</span>
      <input class="tz-text-input" name="name" autocomplete="username" maxlength="64" value="${fresh ? 'admin' : ''}" required />
    </label>
    <label class="pcb-field">
      <span>${fresh ? t('pcb.new_password', 'New password (at least 8 characters)') : t('pcb.password', 'Its password')}</span>
      <input class="tz-text-input" type="password" name="password" autocomplete="${fresh ? AC_NEW : AC_NOW}" maxlength="256" required />
    </label>
    ${
      fresh
        ? html`<label class="pcb-field">
          <span>${t('pcb.repeat', 'The same password again')}</span>
          <input class="tz-text-input" type="password" name="repeat" autocomplete="new-password" maxlength="256" required />
        </label>`
        : ''
    }
    <p class="pcb-said" role="alert" hidden></p>
    <button type="submit" class="btn-pill-toggle is-primary">${t('pcb.connect', 'Connect')}</button>
  </form>`;
}

/**
 * How it stands before UrBackup is installed, as a line with a dot (the SettingsBackupComputers board).
 * When Kiboto could not look at its apps, it says so in plain words: the server's reason (a Docker
 * error) stays in the line's title for whoever needs it, not in amber on the page.
 */
function notInstalledLine(s) {
  if (!s.problem)
    return html`<p class="pcb-state" data-tone="idle">${t('pcb.not_installed', 'UrBackup is not installed yet')}</p>`;
  return html`<p class="pcb-state" data-tone="warn" title="${s.problem}">
    ${t('pcb.cant_look', 'Kiboto can’t reach its apps right now, so it can’t tell whether UrBackup is installed.')}
  </p>`;
}

function setupHtml(s) {
  return html`<div class="pcb-setup">
    <p class="bk-desc">${t('pcb.setup_body', 'UrBackup, an app from the catalog, backs up the Windows, Mac and Linux computers at home to this Kiboto: changed files every few hours and a full disk image every week. Kiboto then shows here which computers are backed up and tells you when one falls behind.')}</p>
    <p class="bk-desc">${t('pcb.setup_where', 'In the install dialog, pick the shared folder the backups go to under “Keep on a share”, for example Backup. The dialog shows everything the app gets before it is installed.')}</p>
    <button type="button" class="btn-pill-toggle is-primary" data-pcb="setup">${t('pcb.setup', 'Set it up')}</button>
  </div>`;
}

function lateHtml(days) {
  const choices = LATE_CHOICES.includes(days) ? LATE_CHOICES : [...LATE_CHOICES, days].sort((a, b) => a - b);
  return html`<label class="pcb-field pcb-late">
    <span>${t('pcb.late_label', 'Days without a backup before a computer counts as late')}</span>
    <select class="tz-select-input" data-pcb="late">
      ${choices.map((d) => html`<option value="${d}" ${d === days ? 'selected' : ''}>${d}</option>`)}
    </select>
  </label>`;
}

function listHtml(s, url) {
  const pcs = s.computers || [];
  return html`<div class="pcb-bar">
      <button type="button" class="btn-pill-toggle is-primary" data-pcb="add" aria-expanded="false" aria-controls="pcb-steps">${t('pcb.add', 'Add a computer')}</button>
      ${
        url
          ? html`<a class="btn-pill-toggle" href="${url}" target="_blank" rel="noopener noreferrer">${t('pcb.open_page', 'Open UrBackup')}</a>`
          : ''
      }
    </div>
    <div id="pcb-steps" class="pcb-steps-box" hidden></div>
    ${
      pcs.length
        ? html`<ul class="pcb-list">
          ${pcs.map((pc) => computerRow(pc, url))}
        </ul>`
        : html`<p class="bk-desc pcb-empty">${t('pcb.empty', 'No computers yet. The steps are under Add a computer.')}</p>`
    }
    <p class="bk-desc">${t('pcb.restore_note', 'Restore opens UrBackup’s own page in a new tab: choose the computer under Backups to get files and folders back. To put back a whole disk, start the computer from UrBackup’s restore USB stick (made once from urbackup.org).')}</p>
    ${lateHtml(s.late_days || 3)}`;
}

/** The page for one answer of GET /api/backup/computers. */
export function pcBackupHtml(s, host = window.location.hostname) {
  const problem = s.problem ? html`<p class="pcb-warn" role="alert">${s.problem}</p>` : '';
  if (!s.installed) return html`${notInstalledLine(s)}${setupHtml(s)}`;
  if (!s.running)
    return html`<p class="bk-desc">${t('pcb.stopped', 'UrBackup is installed but not running. Start it in Apps.')}</p>
      <button type="button" class="btn-pill-toggle" data-pcb="apps">${t('pcb.open_apps', 'Open Apps')}</button>`;
  if (!s.connected) return html`${problem}${connectHtml(s)}`;
  return html`${problem}${listHtml(s, webUrl(s, host))}`;
}

async function qrFor(url) {
  try {
    const { default: QRCode } = await import('qrcode');
    return await QRCode.toString(url, { type: 'svg', margin: 1, width: 112 });
  } catch {
    return '';
  }
}

const title = () => t('pcb.page_title', 'Whole computers, backed up by UrBackup');

function draw(mount, s) {
  mount.innerHTML = html`<div class="pcb-head"><span class="pcb-ic" aria-hidden="true">🖥</span><h3 class="offsite-title pcb-title">${title()}</h3></div>
    <div class="pcb-body" aria-live="polite">${pcBackupHtml(s)}</div>`;
  mount.hidden = false;
  answers.set(mount, s);
}

async function load(mount) {
  try {
    draw(mount, await api.get('/api/backup/computers'));
  } catch (err) {
    const { cardTrouble } = await import('./management/card-state.js');
    cardTrouble(mount, err, () => load(mount), title());
  }
}

async function toggleSteps(mount, btn) {
  const box = /** @type {HTMLElement | null} */ (mount.querySelector('#pcb-steps'));
  if (!box) return;
  const open = box.hidden;
  box.hidden = !open;
  btn.setAttribute('aria-expanded', String(open));
  if (open && !box.childElementCount)
    box.innerHTML = String(stepsHtml(answers.get(mount) || {}, await qrFor(CLIENT_PAGE)));
}

async function connect(mount, form) {
  const said = /** @type {HTMLElement} */ (form.querySelector('.pcb-said'));
  const data = new FormData(form);
  const name = String(data.get('name') || '').trim();
  const password = String(data.get('password') || '');
  const say = (text) => {
    said.textContent = text;
    said.hidden = false;
  };
  if (!name || !password) return say(t('pcb.fill_in', 'Type the name and the password.'));
  if (form.querySelector('[name="repeat"]') && data.get('repeat') !== password)
    return say(t('pcb.differ', 'The two passwords are not the same.'));
  const btn = /** @type {HTMLButtonElement} */ (form.querySelector('[type="submit"]'));
  btn.disabled = true;
  try {
    draw(mount, await api.post('/api/backup/computers/connect', { name, password }));
    showToast(t('pcb.connected', 'Kiboto is connected to UrBackup.'), 'success');
  } catch (err) {
    say(err?.message || t('pcb.not_connected', 'Kiboto could not connect to UrBackup.'));
    btn.disabled = false;
  }
}

async function setLate(mount, value) {
  try {
    draw(mount, await api.put('/api/backup/computers/settings', { late_days: Number(value) }));
  } catch (err) {
    showToast(err?.message || t('pcb.not_saved', 'This was not saved.'), 'error');
  }
}

async function openSetup(mount) {
  const { openAppDeployModal } = await import('./management/docker.js');
  await openAppDeployModal('urbackup', { recommendedShare: answers.get(mount)?.suggested_share || '' });
}

function bind(mount) {
  if (mount.dataset.pcbBound) return;
  mount.dataset.pcbBound = '1';
  mount.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-pcb]'));
    const what = el?.dataset.pcb;
    if (what === 'setup') openSetup(mount);
    else if (what === 'apps') window.location.hash = '#/apps/installed';
    else if (what === 'add') toggleSteps(mount, el);
    else if (what === 'restore') window.open(webUrl(answers.get(mount)), '_blank', 'noopener');
  });
  mount.addEventListener('submit', (e) => {
    e.preventDefault();
    connect(mount, /** @type {HTMLFormElement} */ (e.target));
  });
  mount.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (el.dataset.pcb === 'late') setLate(mount, el.value);
  });
}

/** Draws Backup › Computers into its mount (management/backup.js loads it when the page opens). */
export async function renderPcBackup(mount) {
  if (!mount) return;
  mount.classList.add('drawer-card', 'bk-section'); // the page's card (its markup is only the mount)
  bind(mount);
  await load(mount);
}
