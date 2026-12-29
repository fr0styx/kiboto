/**
 * Locked notebooks in Notes (later-notes): a person locks one of their own notebooks under Mine with a
 * passphrase. Its notes are sealed on the server; the passphrase opens the notebook for 15 minutes in this
 * sign-in only, then it locks again. Search, links, Kib and the plain exports never see a locked note.
 * The Notes window keeps its own state; this module holds the lock's: which notebooks are open here and
 * until when, the lock / remove form in the drawer, and the addresses a locked note is read and saved at.
 * Its words are a locale part of their own (ntlock).
 */
import { api } from '../../api.js';
import { formatTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('ntlock');

const LOCK_PATH = 'M7 11V7a5 5 0 0 1 10 0v4M5 11h14a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1z';
const OPEN_PATH = 'M7 11V7a5 5 0 0 1 9.9-1M5 11h14a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1z';
const MIN_PASSPHRASE = 8;
const EARLY_MS = 5000;

/**
 * What the lock may do in the Notes window.
 * @typedef {{ notebook: () => any, rerender: () => void, reload: () => Promise<void>,
 *   toast: (msg: string, kind?: string) => void, beforeLeave: () => Promise<boolean | void>,
 *   onRelock?: (nbId: string) => void,
 *   isDirty?: () => boolean }} LockCtx
 */

/** @type {Map<string, number>} notebook id -> when it locks again here (ms) */
const openUntil = new Map();
/** @type {Map<string, ReturnType<typeof setTimeout>>} */
const relockTimers = new Map();

/**
 * The drawer's form: lock a notebook, or take its lock off. Never keeps the passphrase: it is read
 * from the field when the form is sent.
 * @type {{ notebookId: string, mode: 'lock' | 'remove', understood: boolean, error: string, busy: boolean } | null}
 */
let form = null;
/** @type {Record<string, string>} notebook id -> the error under its unlock field */
const openErrors = {};

/** Words the Notes window shows about locked notes, kept here with the lock's other words. */
export const say = {
  stays: () => t('ntl.stays', 'Notes in a locked notebook stay there'),
  deleteNote: () => t('ntl.delete_note', 'Delete this note for good'),
  deleteTitle: () => t('ntl.delete_title', 'Delete this note for good?'),
  deleteMsg: () =>
    t('ntl.delete_msg', 'Notes in a locked notebook do not go to Recently Deleted. This one can’t be brought back.'),
  deleted: () => t('ntl.deleted', 'Note deleted'),
  /** @param {string} name */
  deleteNotebookMsg: (name) =>
    t('ntl.delete_nb_msg', 'The notes in the locked notebook “{name}” are deleted for good with it.', { name }),
};

/** @param {'lock' | 'open'} which */
export function lockIcon(which = 'lock', cls = 'nt-svg-s') {
  return raw(
    `<svg class="nt-svg ${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="${which === 'open' ? OPEN_PATH : LOCK_PATH}"/></svg>`
  );
}

const base = (nbId) => `/api/notes/locked/${encodeURIComponent(nbId)}`;

/** @param {any} nb */
export function isLocked(nb) {
  return Boolean(nb && nb.locked);
}

/** @param {string} nbId */
export function isOpenHere(nbId) {
  const until = openUntil.get(nbId) || 0;
  if (until && until <= Date.now()) openUntil.delete(nbId);
  return Boolean(openUntil.get(nbId));
}

/** A notebook new notes may go into from this window: not one that is locked and closed here. */
export function canWriteInto(nb) {
  return Boolean(nb && nb.can_edit && (!nb.locked || isOpenHere(nb.id)));
}

/** Where a note is read and saved: a locked note at its notebook's own address. @param {any} note */
export function noteUrl(note) {
  if (note && note.locked) return `${base(note.notebook_id)}/notes/${encodeURIComponent(note.id)}`;
  return `/api/notes/${encodeURIComponent(note.id)}`;
}

/** Where a new note goes. @param {any} nb */
export function createUrl(nb) {
  return isLocked(nb) ? `${base(nb.id)}/notes` : '/api/notes';
}

export function exportNotebookUrl(nbId) {
  return `${base(nbId)}/export.zip`;
}

/** Where a note's inline images are uploaded or listed. @param {any} note */
export function imageListUrl(note) {
  if (note && note.locked) return `${base(note.notebook_id)}/notes/${encodeURIComponent(note.id)}/images`;
  return `/api/notes/${encodeURIComponent(note.id)}/images`;
}

/** Where a note's inline image is uploaded. @param {any} note */
export function imageUploadUrl(note) {
  return imageListUrl(note);
}

/** Where a note's inline image is deleted. @param {any} note @param {string} assetId */
export function imageDeleteUrl(note, assetId) {
  return `${imageListUrl(note)}/${encodeURIComponent(assetId)}`;
}

function remember(nbId, untilSecs, onRelock) {
  const until = Number(untilSecs || 0) * 1000;
  clearTimeout(relockTimers.get(nbId));
  relockTimers.delete(nbId);
  if (!until || until <= Date.now()) {
    openUntil.delete(nbId);
    return;
  }
  openUntil.set(nbId, until);
  if (onRelock) {
    relockTimers.set(
      nbId,
      setTimeout(
        () => {
          openUntil.delete(nbId);
          relockTimers.delete(nbId);
          onRelock();
        },
        // a little early, so an unsaved change is still saved while the notebook is open
        Math.max(0, Math.min(until - Date.now() - EARLY_MS, 2 ** 31 - 1))
      )
    );
  }
}

/**
 * Fills the overview's notes for a locked notebook from its own address when it is open here. A
 * search never lists locked notes. Returns false when the notebook is locked here (the list then
 * shows the passphrase field instead).
 * @param {any} overview
 * @param {any} nb
 * @param {string} search
 * @param {LockCtx} ctx
 */
export async function fillLocked(overview, nb, search, ctx) {
  if (!overview || !isLocked(nb)) return true;
  overview.notes = [];
  try {
    const res = await api.get(`${base(nb.id)}/notes`);
    remember(nb.id, res?.open_until, () => void lockNow(nb.id, ctx));
    const notes = Array.isArray(res?.notes) ? res.notes : [];
    const q = String(search || '')
      .trim()
      .toLowerCase();
    if (!q) {
      overview.notes = notes;
    } else {
      overview.notes = notes.filter((n) => {
        const tagStr = Array.isArray(n?.tags) ? n.tags.join(' ') : '';
        return `${n?.title || ''}
${n?.body || ''}
${tagStr}`
          .toLowerCase()
          .includes(q);
      });
    }
    return true;
  } catch (err) {
    if (err && err.status === 423) {
      remember(nb.id, 0, null);
      return false;
    }
    throw err;
  }
}

/** The bar's lock buttons for a notebook (they sit before Delete). @param {any} nb @param {boolean} busy */
export function barButtons(nb, busy) {
  if (!nb || nb.scope !== 'personal' || !nb.can_edit) return '';
  if (!isLocked(nb)) {
    return html`<button
      type="button"
      class="nt-ghost-btn"
      data-nt-act="ntl-start-lock"
      ${busy ? raw('disabled') : raw('')}
      title="${t('ntl.lock_title', 'Lock this notebook with a passphrase')}"
    >
      ${lockIcon('lock', 'nt-svg-xs')}
      <span>${t('ntl.lock', 'Lock')}</span>
    </button>`;
  }
  if (!isOpenHere(nb.id)) return '';
  return html`<button
      type="button"
      class="nt-ghost-btn"
      data-nt-act="ntl-lock-now"
      ${busy ? raw('disabled') : raw('')}
      title="${t('ntl.lock_now_title', 'Lock this notebook again now')}"
    >
      ${lockIcon('lock', 'nt-svg-xs')}
      <span>${t('ntl.lock_now', 'Lock now')}</span>
    </button>
    <button
      type="button"
      class="nt-ghost-btn"
      data-nt-act="ntl-start-remove"
      ${busy ? raw('disabled') : raw('')}
      title="${t('ntl.remove_title', 'Take the lock off: the notes become plain notes again')}"
    >${t('ntl.remove', 'Remove lock')}</button>`;
}

/** The line under the bar's title while the notebook is open here. @param {any} nb */
export function openLine(nb) {
  if (!isLocked(nb)) return '';
  if (!isOpenHere(nb.id)) {
    return html`<span class="nt-lock-state">${lockIcon('lock', 'nt-svg-xs')}${t('ntl.state_locked', 'Locked')}</span>`;
  }
  const at = formatTime(new Date(openUntil.get(nb.id) || Date.now()));
  return html`<span class="nt-lock-state is-open"
    >${lockIcon('open', 'nt-svg-xs')}${t('ntl.state_open', 'Open in this browser · locks again at {time}', { time: at })}</span
  >`;
}

/** What the list shows for a locked notebook that is locked here: its passphrase field. @param {any} nb */
export function unlockPanel(nb) {
  const err = openErrors[nb.id] || '';
  return html`<form class="nt-lock-panel" data-ntl-open-form="${nb.id}">
    <span class="nt-lock-badge">${lockIcon('lock', 'nt-svg-l')}</span>
    <h3 class="nt-empty-title">${t('ntl.locked_title', '“{name}” is locked', { name: nb.name })}</h3>
    <p class="nt-empty-sub">
      ${t(
        'ntl.locked_sub',
        'Enter its passphrase to open it in this browser for 15 minutes. Search and Kib never see these notes.'
      )}
    </p>
    <label class="nt-field nt-lock-field">
      <span class="nt-field-label">${t('ntl.passphrase', 'Passphrase')}</span>
      <input
        type="password"
        class="nt-input"
        id="ntl-open-pass"
        autocomplete="current-password"
        maxlength="1024"
        aria-invalid="${err ? 'true' : 'false'}"
        aria-describedby="${err ? 'ntl-open-err' : ''}"
      />
    </label>
    ${err ? html`<p class="nt-lock-error" id="ntl-open-err" role="alert">${err}</p>` : ''}
    <button type="submit" class="nt-btn nt-btn-primary nt-lock-submit">
      ${lockIcon('open', 'nt-svg-xs')}
      <span>${t('ntl.open', 'Open notebook')}</span>
    </button>
  </form>`;
}

/** Is the drawer showing the lock form? */
export function drawerOpen() {
  return Boolean(form);
}

export function closeDrawer() {
  form = null;
}

/** The drawer: lock a notebook, or take its lock off. @param {any} nb */
export function drawerHtml(nb) {
  if (!form || !nb || form.notebookId !== nb.id) return '';
  const removing = form.mode === 'remove';
  const title = removing ? t('ntl.remove_drawer', 'Remove the lock') : t('ntl.lock_drawer', 'Lock this notebook');
  return html`<aside class="nt-drawer" aria-label="${title}">
    <div class="nt-drawer-head">
      <div class="nt-drawer-head-text">
        <h2 class="nt-drawer-title">${title}</h2>
      </div>
      <button type="button" class="nt-icon-btn" data-nt-act="ntl-cancel" aria-label="${t('nt.close', 'Close')}">
        <svg class="nt-svg nt-svg-s" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M18 6L6 18M6 6l12 12"/></svg>
      </button>
    </div>
    <form class="nt-lock-form" data-ntl-form="${nb.id}">
      <div class="nt-drawer-body">
        ${removing ? removeBody(nb) : lockBody(nb)}
        ${form.error ? html`<p class="nt-lock-error" role="alert">${form.error}</p>` : ''}
      </div>
      <div class="nt-drawer-acts nt-lock-foot">
        <button type="button" class="nt-btn" data-nt-act="ntl-cancel">${t('nt.cancel', 'Cancel')}</button>
        <button
          type="submit"
          class="nt-btn nt-btn-primary"
          ${form.busy || (!removing && !form.understood) ? raw('disabled') : raw('')}
          title="${removing ? t('ntl.remove_go', 'Remove lock') : form.understood ? t('ntl.lock_go', 'Lock notebook') : t('ntl.tick_first', 'Tick that you understand first')}"
        >${removing ? t('ntl.remove_go', 'Remove lock') : t('ntl.lock_go', 'Lock notebook')}</button>
      </div>
    </form>
  </aside>`;
}

function lockBody(nb) {
  return html`<p class="nt-help">
      ${t(
        'ntl.lock_help',
        'The notes in “{name}” are encrypted with a passphrase only you know. They stay out of search, links, Kib and exports, and nobody else can open them, not even an administrator.',
        { name: nb.name }
      )}
    </p>
    <div class="nt-lock-warn" role="note">
      <strong>${t('ntl.warn_title', 'A lost passphrase means lost notes')}</strong>
      <span
        >${t(
          'ntl.warn_body',
          'Kiboto keeps no copy of the passphrase and has no way to recover it. Earlier versions of these notes are not kept, and notes already in Recently Deleted stay unlocked.'
        )}</span
      >
      <button type="button" class="nt-btn nt-btn-sm" data-nt-act="ntl-export-first">
        <svg class="nt-svg nt-svg-xs" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 3v12M7 10l5 5 5-5M5 21h14"/></svg>
        <span>${t('ntl.export_first', 'Download a copy first')}</span>
      </button>
    </div>
    <label class="nt-field">
      <span class="nt-field-label">${t('ntl.new_pass', 'Passphrase (at least 8 characters)')}</span>
      <input type="password" class="nt-input" id="ntl-pass" autocomplete="new-password" maxlength="1024" />
    </label>
    <label class="nt-field">
      <span class="nt-field-label">${t('ntl.again', 'The same passphrase again')}</span>
      <input type="password" class="nt-input" id="ntl-pass2" autocomplete="new-password" maxlength="1024" />
    </label>
    <label class="nt-check-toggle nt-lock-understood">
      <input type="checkbox" id="ntl-understood" ${form?.understood ? raw('checked') : raw('')} />
      <span>${t('ntl.understood', 'I understand that without this passphrase these notes are gone for good')}</span>
    </label>`;
}

function removeBody(nb) {
  return html`<p class="nt-help">
      ${t(
        'ntl.remove_help',
        'The notes in “{name}” become plain notes again: search, links and exports see them, and they keep no passphrase.',
        { name: nb.name }
      )}
    </p>
    <label class="nt-field">
      <span class="nt-field-label">${t('ntl.passphrase', 'Passphrase')}</span>
      <input type="password" class="nt-input" id="ntl-pass" autocomplete="current-password" maxlength="1024" />
    </label>`;
}

/** @param {any} err */
function said(err, fallback) {
  if (err && err.status === 429)
    return t('ntl.too_many', 'Too many wrong passphrases. Wait a few minutes and try again.');
  if (err && err.status === 403) return t('ntl.wrong', 'That passphrase is wrong.');
  return (err && err.message) || fallback;
}

/**
 * Handles a click on one of this module's buttons. Returns true when it was one.
 * @param {string} act
 * @param {LockCtx} ctx
 */
export async function handleAction(act, ctx) {
  const nb = ctx.notebook();
  if (!act.startsWith('ntl-') || !nb) return false;
  if (act === 'ntl-start-lock' || act === 'ntl-start-remove') {
    form = {
      notebookId: nb.id,
      mode: act === 'ntl-start-lock' ? 'lock' : 'remove',
      understood: false,
      error: '',
      busy: false,
    };
    ctx.rerender();
    /** @type {HTMLInputElement | null} */ (document.getElementById('ntl-pass'))?.focus();
  } else if (act === 'ntl-cancel') {
    form = null;
    ctx.rerender();
  } else if (act === 'ntl-export-first') {
    if (ctx.isDirty?.()) {
      const ok = await ctx.beforeLeave();
      if (ok === false) return true;
    }
    await api
      .downloadBlob(`/api/notes/notebooks/${encodeURIComponent(nb.id)}/export.zip`, 'kiboto-notes.zip')
      .catch((err) => ctx.toast(said(err, t('ntl.export_failed', 'Could not download the copy.'))));
  } else if (act === 'ntl-lock-now') {
    await lockNow(nb.id, ctx);
  }
  return true;
}

/**
 * Locks a notebook here again: what is being written is saved first, then the server forgets its key
 * for this sign-in. Runs from Lock now and, a few seconds before the 15 minutes are up, by itself.
 * @param {string} nbId
 * @param {LockCtx} ctx
 */
export async function lockNow(nbId, ctx) {
  if (ctx.notebook()?.id === nbId) await ctx.beforeLeave();
  await api.post(`${base(nbId)}/close`, {}).catch(() => {});
  remember(nbId, 0, null);
  ctx.onRelock?.(nbId);
  if (form?.notebookId === nbId) form = null;
  await ctx.reload();
}

/** @param {Event} e */
export function handleChange(e) {
  const el = /** @type {HTMLInputElement} */ (e.target);
  if (!form || !el || el.id !== 'ntl-understood') return false;
  form.understood = el.checked;
  const submit = /** @type {HTMLButtonElement | null} */ (el.closest('form')?.querySelector('button[type="submit"]'));
  if (submit) submit.disabled = !el.checked || form.busy;
  return true;
}

/**
 * Handles this module's forms (open, lock, remove). Returns true when the form was one of them.
 * @param {HTMLFormElement} formEl
 * @param {LockCtx} ctx
 */
export async function handleSubmit(formEl, ctx) {
  const openId = formEl.getAttribute('data-ntl-open-form');
  if (openId) {
    const input = /** @type {HTMLInputElement | null} */ (formEl.querySelector('#ntl-open-pass'));
    const passphrase = input?.value || '';
    if (input) input.value = '';
    if (!passphrase) return true;
    try {
      const res = await api.post(`${base(openId)}/open`, { passphrase });
      delete openErrors[openId];
      remember(openId, res?.open_until, () => void lockNow(openId, ctx));
      await ctx.reload();
    } catch (err) {
      openErrors[openId] = said(err, t('ntl.open_failed', 'Could not open the notebook.'));
      ctx.rerender();
      /** @type {HTMLInputElement | null} */ (document.getElementById('ntl-open-pass'))?.focus();
    }
    return true;
  }
  const nbId = formEl.getAttribute('data-ntl-form');
  if (!nbId || !form || form.notebookId !== nbId) return false;
  const pass = /** @type {HTMLInputElement | null} */ (formEl.querySelector('#ntl-pass'));
  const pass2 = /** @type {HTMLInputElement | null} */ (formEl.querySelector('#ntl-pass2'));
  const passphrase = pass?.value || '';
  if (form.mode === 'lock') {
    if (passphrase.length < MIN_PASSPHRASE) {
      form.error = t('ntl.too_short', 'Choose a passphrase of at least 8 characters.');
      ctx.rerender();
      return true;
    }
    if (passphrase !== (pass2?.value || '')) {
      form.error = t('ntl.no_match', 'The two passphrases are not the same.');
      ctx.rerender();
      return true;
    }
  }
  form.busy = true;
  form.error = '';
  ctx.rerender();
  try {
    if (form.mode === 'lock') {
      const res = await api.post(`${base(nbId)}/lock`, { passphrase });
      remember(nbId, res?.open_until, () => void lockNow(nbId, ctx));
      ctx.onRelock?.(nbId);
      ctx.toast(t('ntl.locked_toast', 'Notebook locked'), 'success');
    } else {
      await api.post(`${base(nbId)}/remove`, { passphrase });
      remember(nbId, 0, null);
      ctx.onRelock?.(nbId);
      ctx.toast(t('ntl.removed_toast', 'Lock removed'), 'success');
    }
    form = null;
    await ctx.reload();
  } catch (err) {
    if (form) {
      form.busy = false;
      form.error = said(err, t('ntl.lock_failed', 'Could not change the lock.'));
    }
    ctx.rerender();
  }
  return true;
}

/** Forgets what is open here (the window closed). */
export function reset() {
  for (const timer of relockTimers.values()) clearTimeout(timer);
  relockTimers.clear();
  openUntil.clear();
  form = null;
  for (const k of Object.keys(openErrors)) delete openErrors[k];
}
