/**
 * Encrypting a shared folder that has files, by copying (fconv-1): the Encrypt button on a share
 * card (administrators), and its window, which follows the steps the server keeps
 * (/api/storage/shares/<name>/encrypt-copy): check the folder and the free space, make the encrypted
 * folder with its password (its recovery key shown once), copy, switch over, and say plainly that
 * the old folder, snapshots and backups still hold the files unencrypted. Also the window of an
 * encrypted folder's Open at start (/open-at-start). Its words are a part of their own (locale-parts.mjs
 * "encconv"); the recovery key window is the card's own (encrypted-share.js), handed in.
 */
import { api } from '../api.js';
import { formatBytes } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showToast } from '../toast.js';

await loadTexts('encconv');

const RUNNING = ['measuring', 'copying', 'switching'];
const POLL_MS = 2000;
const base = (name) => `/api/storage/shares/${encodeURIComponent(name)}`;

/** What a card's button says for where its encryption stands. */
export function buttonText(c) {
  const state = c?.state || '';
  if (state === 'measuring') return t('encconv.b_measuring', 'Counting files…');
  if (state === 'copying')
    return c.percent != null
      ? t('encconv.b_copying_pct', 'Copying: {pct}%', { pct: c.percent })
      : t('encconv.b_copying', 'Copying…');
  if (state === 'switching') return t('encconv.b_switching', 'Switching over…');
  if (state === 'copied') return t('encconv.b_copied', 'Copy ready');
  if (state === 'done') return t('encconv.b_done', 'Encrypted: old folder kept');
  if (state === 'stopped' || state === 'failed') return t('encconv.b_stopped', 'Encryption stopped');
  if (state === 'measured' || state === 'no_room') return t('encconv.b_checked', 'Encryption checked');
  return t('encconv.button', 'Encrypt…');
}

/** The Encrypt button on each card the server gives a conversion for (administrators only). */
export function addEncryptButtons(grid, shares, reload, showKey) {
  if (!grid) return 0;
  let n = 0;
  for (const s of shares || []) {
    const c = s?.conversion;
    if (!c || (s.encryption && c.state !== 'done')) continue;
    const card = [...grid.querySelectorAll('[data-share]')].find((el) => el.getAttribute('data-share') === s.name);
    const actions = card?.querySelector('.share-card-actions');
    if (!actions) continue;
    actions.querySelector('[data-encconv-open]')?.remove();
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn-pill-toggle is-small';
    b.setAttribute('data-encconv-open', '');
    b.textContent = buttonText(c);
    b.onclick = (e) => {
      e.stopPropagation();
      openEncryptDialog(s.name, reload, showKey);
    };
    actions.insertBefore(b, actions.querySelector('.share-more')); // before the card's More menu (its end when none)
    n += 1;
  }
  return n;
}

function field(id, label, auto) {
  return html`<div class="cpool-box">
    <label class="cpool-xs-bold-muted" for="${id}">${label}</label>
    <input
      type="password"
      id="${id}"
      class="tz-select-input cpool-xs-strong-box"
      autocomplete="${auto}"
      maxlength="256"
    />
  </div>`;
}

function action(what, label, primary = false) {
  return html`<button type="button" class="btn-pill-toggle${primary ? ' is-primary' : ''}" data-encconv="${what}">
    ${label}
  </button>`;
}

const close = () => action('close', t('diagnostics.close_btn', 'Close'));
// Where nothing was copied yet, Close also puts the check away: one way out, not Put away and Close too
// (the SettingsFolderEncrypt board); the folder's button says Encrypt… again then.
const closeAway = () => action('dismiss', t('diagnostics.close_btn', 'Close'));
/** The safety warning before any copy is made: the old folder and the old copies stay unencrypted. */
const keptWarning = () =>
  html`<div class="encconv-warn" role="note">
    <span class="encconv-warn-ic" aria-hidden="true">⚠</span>
    <p>
      ${t('encconv.kept_note', 'The old folder is kept, shared no more, until you delete it.')}
      ${t('encconv.old_copies', 'Snapshots and backups made before still hold the files unencrypted.')}
    </p>
  </div>`;
const sizes = (st) => ({
  files: st.counted?.files ?? 0,
  dirs: st.counted?.dirs ?? 0,
  size: formatBytes(st.counted?.bytes ?? 0),
  need: formatBytes(st.need ?? 0),
  free: formatBytes(st.free ?? 0),
});

function problemsList(list) {
  return list?.length ? html`<ul class="dr-intro">${list.map((p) => html`<li>${p}</li>`)}</ul>` : '';
}

/** The window's words and buttons for one step. */
export function stepHtml(name, st) {
  const state = st?.state || '';
  if (state === 'measuring')
    return html`<p class="dr-intro">${t('encconv.measuring', 'Counting the files and their size…')}</p>
      <div class="drive-guide-actions">${action('cancel', t('encconv.stop', 'Stop'))} ${close()}</div>`;
  if (state === 'no_room')
    return html`<p class="dr-intro">
        ${t('encconv.no_room', 'The copy needs {need}, but the pool has only {free} free.', sizes(st))}
      </p>
      <div class="drive-guide-actions">${closeAway()} ${action('check', t('encconv.check_again', 'Check again'), true)}</div>`;
  if (state === 'measured')
    return html`<p class="dr-intro encconv-counted">
        ${t('encconv.counted', '{files, plural, one {# file} other {# files}} in {dirs, plural, one {# folder} other {# folders}}, {size}. The copy needs {need}; the pool has {free} free.', sizes(st))}
      </p>
      ${problemsList(st.counted?.problems)}
      <p class="dr-intro">
        ${t('encconv.pw_intro', 'Choose the encrypted folder’s password (12 characters or more). Its recovery key is shown next, only this once.')}
      </p>
      <div class="encconv-pws">
        ${field('encconv-pw', t('encconv.pw', 'Password'), 'new-password')}
        ${field('encconv-again', t('encconv.again', 'Password again'), 'new-password')}
      </div>
      ${keptWarning()}
      <div class="drive-guide-actions">${closeAway()} ${action('start', t('encconv.start', 'Encrypt a copy'), true)}</div>`;
  if (state === 'copying' || state === 'switching')
    return html`<p class="dr-intro">
        ${
          state === 'copying'
            ? t('encconv.copying', 'Copying: {pct}% ({files, plural, one {# file} other {# files}} so far).', {
                pct: st.percent ?? 0,
                files: st.copied_files ?? 0,
              })
            : t('encconv.switching', 'Switching over: the folder is not shared for a moment.')
        }
      </p>
      <div class="drive-guide-actions">${action('cancel', t('encconv.stop', 'Stop'))} ${close()}</div>`;
  if (state === 'copied') return copiedHtml(st);
  if (state === 'stopped' || state === 'failed') return stoppedHtml(st);
  if (state === 'done')
    return html`<p class="dr-intro">
        ${t('encconv.done', '{name} is encrypted now. Its old folder is kept at {path} and shared no more: delete it in Files when you no longer need it.', { name, path: st.old || st.path || '' })}
      </p>
      <p class="dr-intro"><strong>${t('encconv.old_copies', 'Snapshots and backups made before still hold the files unencrypted.')}</strong></p>
      <div class="drive-guide-actions">${action('dismiss', t('encconv.done_btn', 'Done'), true)}</div>`;
  return html`<p class="dr-intro">
      ${t('encconv.intro', 'Kiboto copies the files into a new encrypted folder beside this one, checks the copy, and then shares the encrypted folder under this name. The old folder is kept, shared no more, until you delete it.')}
    </p>
    <p class="dr-intro">${t('encconv.old_copies', 'Snapshots and backups made before still hold the files unencrypted.')}</p>
    <p class="dr-intro">
      ${t('encconv.people', 'The people who can open it now can open the encrypted folder too, once it is unlocked. Apps can’t use it.')}
    </p>
    <div class="drive-guide-actions">${action('check', t('encconv.check', 'Check the folder'), true)} ${close()}</div>`;
}

function copiedHtml(st) {
  const bad = st.copied?.problems_n ?? 0;
  if (bad)
    return html`<p class="dr-intro">${t('encconv.problems', '{n, plural, one {# file or folder was} other {# files or folders were}} not copied:', { n: bad })}</p>
      ${problemsList(st.copied?.problems)}
      <div class="drive-guide-actions">
        ${action('continue', t('encconv.again_copy', 'Copy again'), true)} ${action('keep', t('encconv.keep', 'Keep the copy apart'))}
        ${close()}
      </div>`;
  return html`<p class="dr-intro">
      ${t('encconv.ready', 'The copy is ready. Switching over stops Windows sharing (SMB) and NFS for this folder for a moment, copies what changed, checks the copy and its owners, and then shares the encrypted folder under this name.')}
    </p>
    <div class="drive-guide-actions">
      ${action('switch', t('encconv.switch', 'Switch over'), true)} ${action('keep', t('encconv.keep', 'Keep the copy apart'))}
      ${close()}
    </div>`;
}

function stoppedHtml(st) {
  const why = st.error ? html`<p class="dr-intro">${st.error}</p>` : '';
  if (!st.dest)
    return html`${why}
      <div class="drive-guide-actions">${closeAway()} ${action('check', t('encconv.check_again', 'Check again'), true)}</div>`;
  return html`${why}
    <p class="dr-intro">${t('encconv.stopped', 'The copy stopped. It goes on from where it was.')}</p>
    ${st.dest_open ? '' : field('encconv-secret', t('encconv.secret', 'The copy’s password or recovery key'), 'current-password')}
    <div class="drive-guide-actions">
      ${action('continue', t('encconv.go_on', 'Go on'), true)} ${action('keep', t('encconv.keep', 'Keep the copy apart'))}
      ${close()}
    </div>`;
}

const valueOf = (dlg, id) => /** @type {HTMLInputElement | null} */ (dlg.querySelector(`#${id}`))?.value || '';

/** What a button does: a request to the server; the window then shows the step it answers with. */
async function act(dlg, name, what, showKey) {
  const url = `${base(name)}/encrypt-copy`;
  if (what === 'check') return api.post(`${url}/check`, {});
  if (what === 'cancel') return api.post(`${url}/cancel`, {});
  if (what === 'switch') return api.post(`${url}/switch`, {});
  if (what === 'dismiss') return api.delete(url);
  if (what === 'keep') {
    const kept = await api.post(`${url}/keep`, {});
    showToast(t('encconv.kept', 'The copy is the shared folder {name} now.', { name: kept?.kept_as || '' }), 'success');
    return kept;
  }
  if (what === 'continue') return api.post(`${url}/continue`, { secret: valueOf(dlg, 'encconv-secret') });
  if (what === 'start') {
    const pw = valueOf(dlg, 'encconv-pw');
    if (pw !== valueOf(dlg, 'encconv-again'))
      throw new Error(t('encconv.mismatch', 'The two passwords are not the same.'));
    if (pw.length < 12)
      throw new Error(t('encconv.too_short', 'Use at least 12 characters: a few words make a good one.'));
    const made = await api.post(`${url}/start`, { password: pw });
    if (made?.recovery_key && showKey) await showKey(name, made.recovery_key, made.unlocked !== false);
    return made;
  }
  return null;
}

/** The window for one shared folder; it follows a running step until it ends or is closed. */
export async function openEncryptDialog(name, reload = () => {}, showKey = null) {
  document.getElementById('encconv-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'encconv-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'encconv-title');
  let timer = 0;
  /** @type {string | null} */
  let shown = null;
  const end = () => {
    clearTimeout(timer);
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
    reload();
  };
  const draw = async () => {
    clearTimeout(timer);
    let st;
    try {
      st = await api.get(`${base(name)}/encrypt-copy`);
    } catch (ex) {
      const said = /** @type {HTMLElement | null} */ (dlg.querySelector('.fw-error'));
      if (said) {
        said.textContent = ex?.message || String(ex);
        said.hidden = false;
      }
      return null;
    }
    const body = /** @type {HTMLElement} */ (dlg.querySelector('[data-encconv-body]'));
    if (!dlg.isConnected || !body) return st;
    if (st.state !== shown || RUNNING.includes(st.state)) body.innerHTML = stepHtml(name, st);
    shown = st.state;
    if (RUNNING.includes(st.state)) timer = window.setTimeout(draw, POLL_MS);
    return st;
  };
  dlg.innerHTML = html`<h2 id="encconv-title" class="drive-guide-title">${t('encconv.title', 'Encrypt {name}', { name })}</h2>
    <div data-encconv-body></div>
    <p class="fw-error" role="alert" hidden></p>`;
  const err = /** @type {HTMLElement} */ (dlg.querySelector('.fw-error'));
  dlg.addEventListener('cancel', () => clearTimeout(timer));
  dlg.addEventListener('click', async (e) => {
    const b = /** @type {HTMLElement} */ (e.target).closest('[data-encconv]');
    if (!(b instanceof HTMLButtonElement)) return;
    const what = b.getAttribute('data-encconv') || '';
    if (what === 'close') return end();
    err.hidden = true;
    b.disabled = true;
    try {
      await act(dlg, name, what, showKey);
      if (what === 'dismiss') return end();
      shown = null;
      await draw();
    } catch (ex) {
      err.textContent = ex?.message || String(ex);
      err.hidden = false;
    } finally {
      b.disabled = false;
    }
  });
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  await draw();
  return dlg;
}

/** Open at start on (with the folder's password or recovery key) or off, for an encrypted folder. */
export function openStartDialog(name, on, done = () => {}) {
  document.getElementById('encconv-start')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'encconv-start';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'encconv-start-title');
  dlg.innerHTML = html`<h2 id="encconv-start-title" class="drive-guide-title">
      ${t('encconv.start_title', 'Open {name} at start', { name })}
    </h2>
    <p class="dr-intro">
      ${
        on
          ? t(
              'encconv.start_off_intro',
              'It opens by itself when the server starts. Turn this off and it stays locked after a restart until someone unlocks it.'
            )
          : t(
              'encconv.start_on_intro',
              'The folder is sealed to this server’s security chip (TPM) and unlocks by itself when the server starts. Drives taken out of the server stay unreadable, but the server itself opens the folder without anyone unlocking it.'
            )
      }
    </p>
    ${on ? '' : field('encconv-start-secret', t('encconv.what_opens', 'Password or recovery key'), 'current-password')}
    <p class="fw-error" role="alert" hidden></p>
    <div class="drive-guide-actions">
      ${action('seal', on ? t('encconv.start_turn_off', 'Turn off') : t('encconv.start_turn_on', 'Turn on'), true)}
      ${action('close', t('common.cancel', 'Cancel'))}
    </div>`;
  const err = /** @type {HTMLElement} */ (dlg.querySelector('.fw-error'));
  const finish = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  dlg.addEventListener('click', async (e) => {
    const b = /** @type {HTMLElement} */ (e.target).closest('[data-encconv]');
    if (!(b instanceof HTMLButtonElement)) return;
    if (b.getAttribute('data-encconv') === 'close') return finish();
    b.disabled = true;
    err.hidden = true;
    try {
      await api.post(`${base(name)}/open-at-start`, {
        on: !on,
        secret: on ? '' : valueOf(dlg, 'encconv-start-secret'),
      });
      showToast(
        on
          ? t('encconv.start_now_off', '{name} stays locked after a restart.', { name })
          : t('encconv.start_now_on', '{name} opens by itself at start.', { name }),
        'success'
      );
      finish();
      done();
    } catch (ex) {
      err.textContent = ex?.message || String(ex);
      err.hidden = false;
    } finally {
      b.disabled = false;
    }
  });
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  return dlg;
}
