/**
 * Papers › From e-mail (later-papers): a person's own mailboxes whose PDF and picture attachments
 * come into their Inbox. The middle shows the mailboxes, the side sheet adds or changes one (sign in
 * with an app password, list the folders, pick one). Kids and guests get none (the server refuses).
 *
 * Its own words (part pprmail) and sheet: Papers opens it with import() when its From e-mail tab opens.
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatDateTime, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import '../../styles/papers-mail-lazy.css';

await loadTexts('pprmail');

export const URL = '/api/papers/mail/accounts';

const MAIL_SVG = '<rect x="3" y="5" width="18" height="14" rx="2"/><polyline points="3 7 12 13 21 7"/>';
const BACK_SVG = '<polyline points="15 18 9 12 15 6"/>';
const PLUS_SVG = '<path d="M12 5v14M5 12h14"/>';
const svg = (path) => raw(`<svg class="ppr-svg" viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`);

// the mail servers people use most: their IMAP names, guessed from the address (the person can change it)
const KNOWN_SERVERS = {
  'gmail.com': 'imap.gmail.com',
  'googlemail.com': 'imap.gmail.com',
  'outlook.com': 'outlook.office365.com',
  'hotmail.com': 'outlook.office365.com',
  'live.com': 'outlook.office365.com',
  'icloud.com': 'imap.mail.me.com',
  'me.com': 'imap.mail.me.com',
  'yahoo.com': 'imap.mail.yahoo.com',
  'gmx.de': 'imap.gmx.net',
  'gmx.net': 'imap.gmx.net',
  'web.de': 'imap.web.de',
};

/** The IMAP server a mail address most likely uses. */
export function guessServer(address) {
  const domain = String(address || '')
    .split('@')[1]
    ?.trim()
    .toLowerCase();
  if (!domain || !domain.includes('.')) return '';
  return KNOWN_SERVERS[domain] || `imap.${domain}`;
}

const state = {
  loaded: false,
  allowed: true,
  /** @type {any[]} */
  boxes: [],
  limits: { max_mailboxes: 3, every_choices: [5, 15, 30, 60], size_choices: [5, 10, 20, 25], pause_after: 5 },
  selected: '',
  adding: false,
  /** @type {'' | 'try' | 'save' | 'check' | 'remove'} */
  busy: '',
  /** @type {{ folder: string, name: string }[] | null} */
  folders: null,
  error: '',
};

/** @type {{ rerender: () => void, openSheet: () => void, closeSheet: () => void }} */
let host = { rerender: () => {}, openSheet: () => {}, closeSheet: () => {} };

/** Papers hands in how to draw again and how to open or close its side sheet (on a phone, a page). */
export function attach(hooks) {
  host = { ...host, ...hooks };
}

/** Why a request was refused, in the reader's words (the server's code), else its own words. */
export function problemText(code, fallback = '') {
  const words = {
    mail_host: () => t('pml.err_host', 'Type the mail server’s name, such as imap.example.com.'),
    mail_port: () => t('pml.err_port', 'The port must be a number between 1 and 65535.'),
    mail_user: () => t('pml.err_user', 'Type the user name of the mailbox, usually the e-mail address.'),
    mail_password: () => t('pml.err_password', 'Type the app password of the mailbox.'),
    mail_folder: () => t('pml.err_folder', 'That folder could not be opened. Pick another.'),
    mail_connect: () => t('pml.err_connect', 'The mail server did not answer. Check its name and port.'),
    mail_tls: () => t('pml.err_tls', 'A secure link to the mail server could not be made.'),
    mail_signin: () =>
      t('pml.err_signin', 'The mail server refused the sign-in. Check the user name and the app password.'),
    mail_server: () => t('pml.err_server', 'The mail server refused the request.'),
    mail_too_many: () => t('pml.err_too_many', 'You can take in from at most 3 mailboxes.'),
    mail_not_for_you: () => t('pml.err_not_for_you', 'Taking in papers from e-mail is for adults.'),
    mail_not_found: () => t('pml.err_not_found', 'That mailbox is not there any more.'),
  };
  return words[code] ? words[code]() : fallback || t('pml.err_server', 'The mail server refused the request.');
}

/** What went wrong at a mailbox's last look, as its row and sheet say it. */
export function lookProblem(code) {
  const words = {
    host: () => t('pml.look_host', 'The mail server’s name can’t be used'),
    connect: () => t('pml.look_connect', 'The mail server did not answer'),
    tls: () => t('pml.look_tls', 'No secure link to the mail server'),
    signin: () => t('pml.look_signin', 'The sign-in was refused'),
    folder: () => t('pml.look_folder', 'The folder could not be opened'),
    server: () => t('pml.look_server', 'The mail server refused a request'),
    full: () => t('pml.look_full', 'Papers is full'),
  };
  return words[code] ? words[code]() : words.server();
}

function selectedBox() {
  return state.adding ? null : state.boxes.find((b) => b.id === state.selected) || null;
}

/** Reads the mailboxes; the first one is shown in the sheet. */
export async function load() {
  try {
    const res = await api.get(URL);
    state.boxes = Array.isArray(res?.mailboxes) ? res.mailboxes : [];
    state.allowed = res?.allowed !== false;
    state.limits = { ...state.limits, ...(res || {}) };
    if (state.selected && !state.boxes.some((b) => b.id === state.selected)) state.selected = '';
    if (!state.selected && !state.adding && state.boxes.length) state.selected = state.boxes[0].id;
    if (!state.boxes.length && state.allowed) state.adding = true;
    state.error = '';
  } catch (err) {
    const st = /** @type {any} */ (err)?.status;
    if (st === 401 || st === 403) {
      state.boxes = [];
      state.selected = '';
      state.folders = null;
      if (st === 403) state.allowed = false;
    }
    state.error = problemText(err?.body?.error, err?.message);
  }
  state.loaded = true;
}

function badge(b) {
  if (b.paused) return html`<span class="ppr-badge is-warn">${t('pml.status_paused', 'Paused')}</span>`;
  if (b.problem) return html`<span class="ppr-badge is-warn">${t('pml.status_failed', 'Last look failed')}</span>`;
  if (!b.last_check_at) return html`<span class="ppr-badge">${t('pml.status_waiting', 'Not looked at yet')}</span>`;
  return html`<span class="ppr-badge is-ok">${t('pml.status_ok', 'Taking in')}</span>`;
}

function whenText(ts) {
  return ts ? formatDateTime(ts, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }, '') : '';
}

function lastLookLine(b) {
  if (!b.last_check_at) return t('pml.last_none', 'Not looked at yet');
  return t('pml.last_look', '{when} · papers taken: {count}', {
    when: whenText(b.last_check_at),
    count: formatNumber(b.last_taken || 0),
  });
}

/** The middle: Add a mailbox, and the person's mailboxes. */
export function renderCanvas(listEl) {
  if (!state.allowed) {
    listEl.innerHTML = html`<div class="ppr-empty" role="status">
      <span class="ppr-empty-ic" aria-hidden="true">${svg(MAIL_SVG)}</span>
      <p class="ppr-empty-title">${t('pml.heading', 'From e-mail')}</p>
      <p class="ppr-empty-sub">${t('pml.err_not_for_you', 'Taking in papers from e-mail is for adults.')}</p>
    </div>`;
    return;
  }
  const full = state.boxes.length >= Number(state.limits.max_mailboxes || 3);
  const toolbar = html`<div class="ppr-canvas-toolbar">
    <div class="ppr-canvas-actions">
      <button
        type="button"
        class="ppr-btn is-primary is-sm"
        data-pml-act="new"
        title="${full ? t('pml.err_too_many', 'You can take in from at most 3 mailboxes.') : t('pml.add', 'Add a mailbox')}"
        ${full || state.busy ? raw('disabled') : raw('')}
      >
        ${svg(PLUS_SVG)}
        <span>${t('pml.add', 'Add a mailbox')}</span>
      </button>
    </div>
  </div>`;
  if (!state.boxes.length) {
    listEl.innerHTML = html`${toolbar}
      <div class="ppr-empty" role="status">
        <span class="ppr-empty-ic" aria-hidden="true">${svg(MAIL_SVG)}</span>
        <p class="ppr-empty-title">${t('pml.empty_title', 'No mailbox yet')}</p>
        <p class="ppr-empty-sub">
          ${t(
            'pml.empty_body',
            'Add a mailbox, and Kiboto takes the PDF and picture attachments of its unread mail into your Inbox.'
          )}
        </p>
      </div>`;
    return;
  }
  listEl.innerHTML = html`${toolbar}
    <div class="ppr-table-wrap">
      <table class="kb-datatable ppr-table pml-table">
        <thead>
          <tr>
            <th scope="col">${t('pml.col_mailbox', 'Mailbox')}</th>
            <th scope="col" class="ppr-col-date">${t('pml.col_folder', 'Folder')}</th>
            <th scope="col" class="ppr-col-date">${t('pml.col_last', 'Last look')}</th>
            <th scope="col" class="pml-col-status">${t('pml.col_status', 'Status')}</th>
          </tr>
        </thead>
        <tbody>
          ${state.boxes.map((b) => {
            const active = !state.adding && b.id === state.selected;
            return html`<tr class="${active ? 'is-active' : ''}">
              <td>
                <button type="button" class="ppr-row-btn" data-pml-select="${b.id}" aria-pressed="${active ? 'true' : 'false'}">
                  <span class="ppr-doc-icon" aria-hidden="true">${svg(MAIL_SVG)}</span>
                  <span class="ppr-row-text">
                    <span class="ppr-row-title">${b.username}</span>
                    <span class="ppr-row-sub ppr-wide-only">${b.host}</span>
                    <span class="ppr-row-sub ppr-phone-only">${[b.folder_name || b.folder, whenText(b.last_check_at)].filter(Boolean).join(' · ')}</span>
                  </span>
                </button>
              </td>
              <td class="ppr-date-cell ppr-col-date">${b.folder_name || b.folder}</td>
              <td class="ppr-date-cell ppr-col-date">${b.last_check_at ? whenText(b.last_check_at) : '—'}</td>
              <td class="pml-status-cell">${badge(b)}</td>
            </tr>`;
          })}
        </tbody>
      </table>
    </div>`;
}

function options(values, current, label) {
  return values.map(
    (v) =>
      html`<option value="${String(v)}" ${Number(v) === Number(current) ? raw('selected') : raw('')}>${label(v)}</option>`
  );
}

function statusBox(b) {
  const failed = b.paused || b.problem;
  const line = b.paused
    ? t('pml.paused_line', 'Paused after {count} failed looks in a row: {why}. Check now tries again.', {
        count: formatNumber(state.limits.pause_after || 5),
        why: lookProblem(b.problem),
      })
    : b.problem
      ? t('pml.failed_line', 'The last look failed: {why} (failed looks in a row: {count}).', {
          why: lookProblem(b.problem),
          count: formatNumber(b.fails || 0),
        })
      : lastLookLine(b);
  return html`<div class="ppr-dest-box pml-look">
    <div class="ppr-dest-top">
      <span class="ppr-dest-label">${t('pml.col_last', 'Last look')}</span>
      <button
        type="button"
        class="ppr-btn is-sm"
        data-pml-act="check"
        title="${state.busy ? t('pml.checking', 'Looking…') : t('pml.check', 'Check now')}"
        ${state.busy ? raw('disabled') : raw('')}
      >
        ${state.busy === 'check' ? t('pml.checking', 'Looking…') : t('pml.check', 'Check now')}
      </button>
    </div>
    <p class="ppr-path-note pml-status ${failed ? 'is-warn' : ''}" role="${failed ? 'alert' : 'status'}">${line}</p>
    ${
      b.taken
        ? html`<p class="pml-note">${t('pml.taken_all', 'Papers taken from this mailbox: {count}', { count: formatNumber(b.taken) })}</p>`
        : ''
    }
  </div>`;
}

/** The side sheet: the mailbox's look and its settings, or a new one. */
export function renderInspector(el) {
  const b = selectedBox();
  const back = html`<button type="button" class="ppr-sheet-back" data-ppr-act="close-inspector">
    ${svg(BACK_SVG)}
    <span>${t('ppr.back_to_list', 'Back')}</span>
  </button>`;
  if (!state.allowed || (!b && !state.adding)) {
    el.innerHTML = html`${back}
      <div class="ppr-empty" role="status">
        <span class="ppr-empty-ic" aria-hidden="true">${svg(MAIL_SVG)}</span>
        <p class="ppr-empty-title">${t('pml.heading', 'From e-mail')}</p>
        <p class="ppr-empty-sub">${t('pml.pick_prompt', 'Pick a mailbox, or add one.')}</p>
      </div>`;
    return;
  }
  const v = b || {
    host: '',
    port: 993,
    security: 'tls',
    username: '',
    folder: 'INBOX',
    folder_name: 'INBOX',
    after: 'read',
    every_min: 15,
    max_mb: 20,
  };
  const folders = state.folders || [{ folder: v.folder, name: v.folder_name || v.folder }];
  const busyTitle = state.busy ? t('pml.busy', 'Please wait…') : '';
  const every = state.limits.every_choices || [5, 15, 30, 60];
  const sizes = state.limits.size_choices || [5, 10, 20, 25];
  el.innerHTML = html`${back}
    ${b ? statusBox(b) : ''}
    <form class="ppr-card" id="pml-form" novalidate>
      <h2 class="ppr-card-title">${b ? t('pml.edit_title', 'Mailbox') : t('pml.add', 'Add a mailbox')}</h2>
      <p class="pml-note">
        ${t(
          'pml.app_password_hint',
          'Sign in with an app password, made in your mail account’s security settings. Kiboto doesn’t open the Google or Microsoft sign-in pages, so Gmail and Outlook need an app password too.'
        )}
      </p>
      <div class="ppr-form-grid">
        <div class="ppr-field is-full">
          <label class="ppr-label" for="pml-user">${t('pml.user', 'E-mail address or user name')}</label>
          <input id="pml-user" class="ppr-input" type="text" autocomplete="off" maxlength="254" value="${v.username}" />
        </div>
        <div class="ppr-field is-full">
          <label class="ppr-label" for="pml-pass">${t('pml.password', 'App password')}</label>
          <input
            id="pml-pass"
            class="ppr-input"
            type="password"
            autocomplete="new-password"
            maxlength="512"
            placeholder="${b ? t('pml.password_kept', 'Saved. Type a new one to change it.') : ''}"
          />
        </div>
        <div class="ppr-field is-full">
          <label class="ppr-label" for="pml-host">${t('pml.host', 'Mail server (IMAP)')}</label>
          <input id="pml-host" class="ppr-input" type="text" autocomplete="off" maxlength="253" value="${v.host}" placeholder="imap.example.com" />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="pml-security">${t('pml.security', 'Secure link')}</label>
          <select id="pml-security" class="ppr-select">
            <option value="tls" ${v.security === 'tls' ? raw('selected') : raw('')}>${t('pml.sec_tls', 'TLS (port 993)')}</option>
            <option value="starttls" ${v.security === 'starttls' ? raw('selected') : raw('')}>${t('pml.sec_starttls', 'STARTTLS (port 143)')}</option>
          </select>
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="pml-port">${t('pml.port', 'Port')}</label>
          <input id="pml-port" class="ppr-input" type="number" min="1" max="65535" value="${String(v.port)}" />
        </div>
        <div class="ppr-field is-full">
          <label class="ppr-label" for="pml-folder">${t('pml.folder', 'Folder to watch')}</label>
          <div class="pml-folder-row">
            <select id="pml-folder" class="ppr-select">
              ${folders.map(
                (f) =>
                  html`<option value="${f.folder}" ${f.folder === v.folder ? raw('selected') : raw('')}>${f.name}</option>`
              )}
            </select>
            <button
              type="button"
              class="ppr-btn is-sm"
              data-pml-act="folders"
              title="${busyTitle || t('pml.list_folders_title', 'Sign in and list the mailbox’s folders')}"
              ${state.busy ? raw('disabled') : raw('')}
            >
              ${state.busy === 'try' ? t('pml.signing_in', 'Signing in…') : t('pml.list_folders', 'List folders')}
            </button>
          </div>
        </div>
        <fieldset class="ppr-field is-full pml-choice">
          <legend class="ppr-label">${t('pml.after', 'After taking the attachments')}</legend>
          <label class="ppr-rule-check-row" for="pml-after-read">
            <input id="pml-after-read" type="radio" name="pml-after" value="read" ${v.after !== 'move' ? raw('checked') : raw('')} />
            <span>${t('pml.after_read', 'Mark the mail as read')}</span>
          </label>
          <label class="ppr-rule-check-row" for="pml-after-move">
            <input id="pml-after-move" type="radio" name="pml-after" value="move" ${v.after === 'move' ? raw('checked') : raw('')} />
            <span>${t('pml.after_move', 'Move the mail to a folder named Kiboto')}</span>
          </label>
        </fieldset>
        <div class="ppr-field">
          <label class="ppr-label" for="pml-every">${t('pml.every', 'Look every')}</label>
          <select id="pml-every" class="ppr-select">
            ${options(every, v.every_min, (m) => t('pml.minutes', '{value} min', { value: formatNumber(m) }))}
          </select>
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="pml-size">${t('pml.size', 'Largest attachment')}</label>
          <select id="pml-size" class="ppr-select">
            ${options(sizes, v.max_mb, (mb) => t('pml.megabytes', '{value} MB', { value: formatNumber(mb) }))}
          </select>
        </div>
      </div>
      <p class="pml-note">${t('pml.never_deletes', 'Kiboto never deletes mail. Mail without a PDF or picture stays as it is.')}</p>
      ${state.error ? html`<p class="pml-error" role="alert">${state.error}</p>` : ''}
      <div class="ppr-form-footer">
        ${
          b
            ? html`<button
                type="button"
                class="ppr-btn is-danger"
                data-pml-act="remove"
                title="${busyTitle || t('pml.remove', 'Remove mailbox')}"
                ${state.busy ? raw('disabled') : raw('')}
              >
                ${t('pml.remove', 'Remove mailbox')}
              </button>`
            : ''
        }
        <button type="submit" class="ppr-btn is-primary" title="${busyTitle || t('pml.save', 'Save')}" ${state.busy ? raw('disabled') : raw('')}>
          ${state.busy === 'save' ? t('pml.signing_in', 'Signing in…') : b ? t('pml.save', 'Save') : t('pml.add_save', 'Sign in and add')}
        </button>
      </div>
    </form>`;
}

/** What the form says, as the server takes it. */
export function readForm(root) {
  const val = (id) => /** @type {HTMLInputElement | null} */ (root.querySelector(`#${id}`))?.value ?? '';
  const after = /** @type {HTMLInputElement | null} */ (root.querySelector('input[name="pml-after"]:checked'));
  /** @type {Record<string, any>} */
  const out = {
    username: val('pml-user').trim(),
    host: val('pml-host').trim(),
    security: val('pml-security') || 'tls',
    port: Number(val('pml-port')) || undefined,
    folder: val('pml-folder') || 'INBOX',
    after: after?.value === 'move' ? 'move' : 'read',
    every_min: Number(val('pml-every')) || undefined,
    max_mb: Number(val('pml-size')) || undefined,
  };
  const pass = val('pml-pass');
  if (pass) out.password = pass;
  return out;
}

function failed(err) {
  state.error = problemText(err?.body?.error, err?.message);
}

async function listFolders(root) {
  const data = readForm(root);
  state.busy = 'try';
  state.error = '';
  host.rerender();
  try {
    const box = selectedBox();
    const res = await api.post('/api/papers/mail/folders', { ...data, mailbox_id: box ? box.id : '' });
    state.folders = Array.isArray(res?.folders) ? res.folders : [];
  } catch (err) {
    failed(err);
  } finally {
    state.busy = '';
    host.rerender();
    restore(root, data);
  }
}

/** Puts back what the person typed after a redraw (the password too, which the markup never holds). */
function restore(root, data) {
  const set = (id, value) => {
    const el = /** @type {HTMLInputElement | null} */ (root.querySelector(`#${id}`));
    if (el && value !== undefined && value !== null) el.value = String(value);
  };
  set('pml-user', data.username);
  set('pml-host', data.host);
  set('pml-pass', data.password || '');
  set('pml-security', data.security);
  set('pml-port', data.port);
  set('pml-every', data.every_min);
  set('pml-size', data.max_mb);
  if (state.folders?.some((f) => f.folder === data.folder)) set('pml-folder', data.folder);
  const radio = /** @type {HTMLInputElement | null} */ (root.querySelector(`#pml-after-${data.after}`));
  if (radio) radio.checked = true;
}

async function save(root) {
  const data = readForm(root);
  const box = selectedBox();
  state.busy = 'save';
  state.error = '';
  host.rerender();
  try {
    const res = box ? await api.put(`${URL}/${encodeURIComponent(box.id)}`, data) : await api.post(URL, data);
    state.adding = false;
    state.folders = null;
    state.selected = res?.mailbox?.id || state.selected;
    showToast(
      box ? t('pml.saved', 'Mailbox saved') : t('pml.added', 'Mailbox added. Kiboto looks at it from now on.'),
      'success'
    );
    await load();
  } catch (err) {
    failed(err);
    state.busy = '';
    host.rerender();
    restore(root, data);
    return;
  }
  state.busy = '';
  host.rerender();
}

async function checkNow() {
  const box = selectedBox();
  if (!box) return;
  state.busy = 'check';
  state.error = '';
  host.rerender();
  try {
    const res = await api.post(`${URL}/${encodeURIComponent(box.id)}/check`, {});
    if (res?.busy) showToast(t('pml.busy_look', 'Kiboto is already looking at this mailbox.'), 'info');
    await load();
    const now = state.boxes.find((b) => b.id === box.id);
    if (now && !now.problem && !res?.busy)
      showToast(
        t('pml.checked', 'Looked at the mailbox: papers taken: {count}', { count: formatNumber(now.last_taken || 0) }),
        'success'
      );
  } catch (err) {
    failed(err);
  } finally {
    state.busy = '';
    host.rerender();
  }
}

function remove() {
  const box = selectedBox();
  if (!box) return;
  showDangerConfirm(
    t('pml.remove_title', 'Remove this mailbox?'),
    t('pml.remove_msg', 'Kiboto forgets {mailbox} and its app password. The mail and the papers it brought stay.', {
      mailbox: box.username,
    }),
    async () => {
      state.busy = 'remove';
      host.rerender();
      try {
        await api.delete(`${URL}/${encodeURIComponent(box.id)}`);
        state.selected = '';
        await load();
        host.closeSheet();
        showToast(t('pml.removed', 'Mailbox removed'), 'success');
      } catch (err) {
        failed(err);
      } finally {
        state.busy = '';
        host.rerender();
      }
    },
    () => {},
    { confirmText: t('pml.remove', 'Remove mailbox') }
  );
}

/** Papers' click handler hands its clicks here first: true when one was ours. */
export function onClick(target, root) {
  const pick = target.closest('[data-pml-select]')?.getAttribute('data-pml-select');
  if (pick) {
    state.selected = pick;
    state.adding = false;
    state.folders = null;
    state.error = '';
    host.openSheet();
    host.rerender();
    return true;
  }
  const act = target.closest('[data-pml-act]')?.getAttribute('data-pml-act');
  if (!act || state.busy) return Boolean(act);
  if (act === 'new') {
    state.adding = true;
    state.folders = null;
    state.error = '';
    host.openSheet();
    host.rerender();
  } else if (act === 'folders') void listFolders(root);
  else if (act === 'check') void checkNow();
  else if (act === 'remove') remove();
  return true;
}

/** The form sent: true when it was ours. */
export function onSubmit(form, root) {
  if (form?.id !== 'pml-form') return false;
  if (!state.busy) void save(root);
  return true;
}

/** Typing an address fills in its likely mail server while the server field is still empty. */
export function onInput(target, root) {
  if (target?.id === 'pml-host') {
    delete target.dataset.guessed;
    return true;
  }
  if (target?.id !== 'pml-user') return false;
  const server = /** @type {HTMLInputElement | null} */ (root.querySelector('#pml-host'));
  if (server && (!server.value || server.dataset.guessed === '1')) {
    server.value = guessServer(/** @type {HTMLInputElement} */ (target).value);
    server.dataset.guessed = '1';
  }
  return true;
}

/** A new mailbox picks the usual port when the secure link changes. */
export function onChange(target, root) {
  if (target?.id !== 'pml-security') return false;
  const port = /** @type {HTMLInputElement | null} */ (root.querySelector('#pml-port'));
  if (port && (port.value === '993' || port.value === '143' || !port.value))
    port.value = /** @type {HTMLSelectElement} */ (target).value === 'starttls' ? '143' : '993';
  return true;
}

/** How many mailboxes, for the heading's count. */
export function countText() {
  return t('pml.count', 'Mailboxes: {count}', { count: formatNumber(state.boxes.length) });
}

/** Clears cached mailbox state on close or sign-out so another account never sees stale boxes. */
export function reset() {
  Object.assign(state, {
    loaded: false,
    allowed: true,
    boxes: [],
    selected: '',
    adding: false,
    busy: '',
    folders: null,
    error: '',
  });
}

KibotoEventBus.on?.('auth:logout', reset);

/** For tests: the state back to its start. */
export function resetForTests() {
  reset();
}
