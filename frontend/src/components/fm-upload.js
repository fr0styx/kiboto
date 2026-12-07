/**
 * Uploads into the File Explorer (SET-05). One path for the Upload button, the phone's "+" and a
 * drop of files or folders: progress and Cancel in the transfer centre, and every failure said.
 * A drop used to take a second, weaker path: one request per file, no progress, no cancel, and a
 * failed file showed nothing.
 *
 * A name that is taken is never replaced without a question. The person is asked each time:
 * Replace, Keep both or Skip, with a tick to use the answer for the rest of this upload (the
 * ). The server answers 409 "name_taken" before it stores a byte.
 */
import { api, ApiError } from '../api.js';
import { escapeHtml } from '../utils.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';
import { isCompact } from '../device.js';
import { transferCenter } from './transfer-center.js';
import {
  ScreenKeeper,
  fingerprint,
  forgetUpload,
  lanes,
  lockedOut,
  pageHidden,
  pieceSha,
  remember,
  retryable,
  timing,
  whenUnlocked,
  whenVisible,
  whileUnlocked,
} from './fm-upload-resume.js';

export const CHUNK_SIZE = 16 * 1024 * 1024;
export const PHONE_CHUNK_SIZE = 4 * 1024 * 1024; // a phone sends smaller pieces: less is lost when it sleeps (ADR 0023)

/** The piece size for this device. */
export function pieceSize() {
  return isCompact() ? PHONE_CHUNK_SIZE : CHUNK_SIZE;
}

/**
 * @typedef {{ file: File, dir: string }} UploadItem
 * @typedef {'ask' | 'keep_both' | 'replace'} OnConflict
 * @typedef {{ choice: 'replace' | 'keep_both' | 'skip', forRest: boolean }} Answer
 */

/**
 * The address of a small upload: the folder and the name in the query, the file as the body.
 * @param {string} dir
 * @param {string} name
 * @param {OnConflict} [onConflict]
 */
export function uploadUrl(dir, name, onConflict) {
  const base = `/api/fs/upload?path=${encodeURIComponent(dir)}&filename=${encodeURIComponent(name)}`;
  return onConflict ? `${base}&on_conflict=${onConflict}` : base;
}

/**
 * True for the server's "a file of that name is already there".
 * @param {any} err
 */
export function isNameTaken(err) {
  return Boolean(err) && err.status === 409 && err.error === 'name_taken';
}

/**
 * Sends a request again after a failure the network or a busy server caused (2, 5, 15, 30 s),
 * never while the page is hidden or the desktop is locked. A refusal because the desktop locked
 * is not a failure: the request waits for the unlock (UI-14). `already` asks the server whether it
 * arrived after all.
 * @param {() => Promise<any>} send resolves with a fetch Response
 * @param {() => boolean} isCancelled
 * @param {() => Promise<boolean>} [already]
 */
export async function withRetries(send, isCancelled, already = async () => false) {
  for (let attempt = 0; ;) {
    await whenUnlocked();
    let err;
    try {
      const res = await send();
      if (res.ok) return res;
      err = await ApiError.from(res);
    } catch (e) {
      err = e;
    }
    if (isCancelled()) throw err;
    if (lockedOut(err)) {
      await whenUnlocked();
      if (await already()) return { ok: true };
      continue;
    }
    if (!retryable(err) || attempt >= timing.waits.length) throw err;
    await timing.sleep(timing.waits[attempt]);
    attempt++;
    await whenVisible();
    await whenUnlocked();
    if (await already()) return { ok: true };
  }
}

/** Whether piece `idx` of upload `id` is on the server (asked from its upload record only). */
async function arrived(id, idx) {
  try {
    const st = await api.get(`/api/fs/upload/${encodeURIComponent(id)}`, { dedupe: false });
    return Array.isArray(st?.received) && st.received.includes(idx);
  } catch {
    return false;
  }
}

/**
 * Sends the pieces the server doesn't have yet, two at a time, each with its SHA-256.
 * @param {File} file
 * @param {string} id
 * @param {number} piece
 * @param {Set<number>} have
 * @param {(sent: number) => void} onProgress
 * @param {() => boolean} isCancelled
 */
async function sendPieces(file, id, piece, have, onProgress, isCancelled) {
  const total = Math.max(1, Math.ceil(file.size / piece));
  const todo = [];
  for (let i = 0; i < total; i++) if (!have.has(i)) todo.push(i);
  const sizeOf = (i) => Math.min(piece, file.size - i * piece);
  let sent = [...have].reduce((n, i) => n + sizeOf(i), 0);
  if (sent) onProgress(sent);
  const lane = async () => {
    while (todo.length) {
      if (isCancelled()) throw new Error('cancelled');
      const i = /** @type {number} */ (todo.shift());
      const blob = file.slice(i * piece, i * piece + sizeOf(i));
      const sha = await pieceSha(blob);
      const url = `/api/fs/upload/chunk?upload_id=${encodeURIComponent(id)}&chunk_index=${i}`;
      const headers = { 'Content-Type': 'application/octet-stream', ...(sha ? { 'X-Chunk-SHA256': sha } : {}) };
      await withRetries(
        () => api.postRaw(url, blob, { headers }),
        isCancelled,
        () => arrived(id, i)
      );
      sent += sizeOf(i);
      onProgress(sent);
    }
  };
  await Promise.all(Array.from({ length: Math.min(lanes(), todo.length) }, lane));
  if (isCancelled()) throw new Error('cancelled');
}

/**
 * The person's own unfinished upload of this file, when they chose it again (ADR 0023).
 * @returns {Promise<{ upload_id: string, received: number[] } | null>}
 */
async function findUnfinished(file, dir, fp, total) {
  if (!fp) return null;
  try {
    const found = await api.post('/api/fs/upload/find', {
      dir,
      filename: file.name,
      size: file.size,
      last_modified: file.lastModified || null,
      fingerprint: fp,
    });
    return found && found.upload_id && found.total_chunks === total ? found : null;
  } catch {
    return null;
  }
}

/**
 * Sends one file. Throws what the server answered; a taken name throws before any byte is sent.
 * A large file goes in pieces that survive a sleeping phone, a closed page and a restart of the
 * server: a file chosen again carries on from its last piece. Resolves with
 * `{ already: true }` when the same file was there already (name, size and fingerprint).
 * @param {File} file
 * @param {string} dir
 * @param {OnConflict} onConflict
 * @param {(sent: number) => void} onProgress
 * @param {() => boolean} isCancelled
 * @param {{ sortByDate?: boolean, piece?: number }} [opts]
 */
export async function sendOne(file, dir, onConflict, onProgress, isCancelled, opts = {}) {
  const piece = opts.piece || pieceSize();
  // only the piece-by-piece way sorts into year and month folders, so a sorted upload takes it
  // whatever the file's size (a phone's 2 MB photos went in unsorted)
  if (file.size <= piece && !opts.sortByDate) {
    await withRetries(() => api.postRaw(uploadUrl(dir, file.name, onConflict), file), isCancelled);
    return { already: false };
  }
  const total = Math.max(1, Math.ceil(file.size / piece));
  const fp = await fingerprint(file);
  const found = await whileUnlocked(() => findUnfinished(file, dir, fp, total));
  let id = found?.upload_id || '';
  if (!id) {
    const init = await whileUnlocked(() =>
      api.post('/api/fs/upload/init', {
        filename: file.name,
        destination_dir: dir,
        total_size: file.size,
        chunk_size: piece,
        total_chunks: total,
        on_conflict: onConflict,
        fingerprint: fp || undefined,
        last_modified: file.lastModified || undefined,
        sort_by_date: opts.sortByDate || undefined,
      })
    );
    if (init && init.status === 'already_there') return { already: true };
    if (!init || !init.upload_id) throw new Error(t('fm.upload_no_start', 'The upload could not be started.'));
    id = init.upload_id;
  }
  remember({ id, name: file.name, size: file.size, lastModified: file.lastModified || 0, dir, fingerprint: fp });
  try {
    await sendPieces(file, id, piece, new Set(found?.received || []), onProgress, isCancelled);
  } catch (err) {
    if (isCancelled()) {
      forgetUpload(id);
      api.delete(`/api/fs/upload/${encodeURIComponent(id)}`).catch(() => {}); // its pieces and quota go
    }
    throw err;
  }
  await whileUnlocked(() => api.post('/api/fs/upload/complete', { upload_id: id }));
  forgetUpload(id);
  return { already: false };
}

/**
 * Asks what to do with a file whose name is taken. Closing the dialog skips that one file.
 * @param {string} name
 * @param {string} dir
 * @returns {Promise<Answer>}
 */
export function askNameTaken(name, dir) {
  return new Promise((resolve) => {
    const folder = dir.replace(/\/+$/, '').split('/').pop() || dir;
    const modal = document.createElement('div');
    modal.className = 'smart-modal-backdrop open fm-upload-taken';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-labelledby', 'fm-upload-taken-title');
    modal.tabIndex = -1;
    modal.innerHTML = `
      <div class="fm-collision-dialog glassmorphic-card fmx-x-3">
        <h3 class="fmx-row-fs16-bold-strong" id="fm-upload-taken-title">${escapeHtml(t('fm.upload_taken_title', '“{name}” is already there', { name }))}</h3>
        <p class="fmx-xs-muted">${escapeHtml(t('fm.upload_taken_msg', 'A file with this name is already in “{folder}”. “Replace” puts the one that is there in the Recycle Bin. “Keep Both” saves the new one under a numbered name.', { folder }))}</p>
        <label class="fmx-row-xs-muted"><input type="checkbox" class="fm-upload-for-rest" /> <span>${escapeHtml(t('fm.upload_for_rest', 'Do the same for the rest of this upload'))}</span></label>
        <div class="fmx-row-9">
          <button type="button" class="btn-pill-toggle fmx-box-2" data-choice="skip">${escapeHtml(t('fm.skip', 'Skip'))}</button>
          <button type="button" class="btn-pill-toggle is-primary" data-choice="keep_both">${escapeHtml(t('fm.keep_both', 'Keep both'))}</button>
          <button type="button" class="btn-pill-toggle is-danger" data-choice="replace">${escapeHtml(t('fm.upload_replace', 'Replace'))}</button>
        </div>
      </div>`;
    const back = /** @type {HTMLElement | null} */ (document.activeElement);
    /** @param {Answer['choice']} choice */
    const done = (choice) => {
      const forRest = Boolean(
        /** @type {HTMLInputElement | null} */ (modal.querySelector('.fm-upload-for-rest'))?.checked
      );
      modal.remove();
      back?.focus?.();
      resolve({ choice, forRest: choice === 'skip' && !forRest ? false : forRest });
    };
    modal.addEventListener('click', (e) => {
      const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-choice]'));
      if (btn) done(/** @type {Answer['choice']} */ (btn.dataset.choice));
    });
    modal.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      modal.remove();
      back?.focus?.();
      resolve({ choice: 'skip', forRest: false }); // Escape skips this one file and decides nothing more
    });
    document.body.appendChild(modal);
    /** @type {HTMLElement | null} */ (modal.querySelector('[data-choice="keep_both"]'))?.focus(); // the answer that loses nothing
  });
}

/**
 * While a job runs on a phone: the screen stays on (with a way to let it turn off), and the
 * transfer centre says the upload is paused while the page is hidden. Returns the cleanup.
 * @param {{ progress: (p: any) => void }} job
 */
function watchPhone(job) {
  const keeper = new ScreenKeeper();
  if (isCompact()) keeper.start();
  const onVis = () => {
    if (pageHidden())
      job.progress({ current: t('fmup.paused', 'Paused: the phone is asleep. It carries on when you come back.') });
  };
  document.addEventListener('visibilitychange', onVis);
  return () => {
    keeper.stop();
    document.removeEventListener('visibilitychange', onVis);
  };
}

/**
 * Uploads every item, one after the other, and reports what happened.
 * @param {UploadItem[]} items
 * @param {{ ask?: (name: string, dir: string) => Promise<Answer>, label?: string, sortByDate?: boolean }} [options]
 * @returns {Promise<{ uploaded: number, skipped: number, failed: number, cancelled: boolean, already: number }>}
 */
export async function uploadAll(items, { ask = askNameTaken, label = '', sortByDate = false } = {}) {
  const totalBytes = items.reduce((sum, i) => sum + (i.file.size || 0), 0);
  let cancelled = false;
  const job = transferCenter.startLocal({
    kind: 'upload',
    label:
      label ||
      t('transfers.uploading', 'Uploading {count} file(s) to {dest}', {
        count: items.length,
        dest: (items[0]?.dir || '').split('/').pop() || '/',
      }),
    totalFiles: items.length,
    totalBytes,
    cancel: () => {
      cancelled = true;
    },
  });
  /** @type {Answer['choice'] | null} */
  let forRest = null;
  let uploaded = 0;
  let skipped = 0;
  let already = 0;
  let doneBytes = 0;
  const unwatch = watchPhone(job);
  /** @type {string[]} */
  const errors = [];

  for (let i = 0; i < items.length && !cancelled; i++) {
    const { file, dir } = items[i];
    job.progress({ current: file.name });
    /** @type {OnConflict} */
    let policy = forRest === 'replace' || forRest === 'keep_both' ? forRest : 'ask';
    for (;;) {
      try {
        const res = await sendOne(
          file,
          dir,
          policy,
          (sent) => job.progress({ bytes: doneBytes + sent, current: file.name }),
          () => cancelled,
          { sortByDate }
        );
        if (res && res.already) already++;
        else uploaded++;
      } catch (err) {
        if (cancelled) break;
        if (isNameTaken(err) && policy === 'ask') {
          const answer =
            forRest === 'skip' ? { choice: /** @type {const} */ ('skip'), forRest: true } : await ask(file.name, dir);
          if (answer.forRest) forRest = answer.choice;
          if (answer.choice !== 'skip') {
            policy = answer.choice;
            continue; // send it again, now with the answer
          }
          skipped++;
        } else {
          errors.push(`${file.name}: ${err instanceof Error ? err.message : String(err)}`);
        }
      }
      break;
    }
    doneBytes += file.size || 0;
    job.progress({ files: i + 1, bytes: doneBytes });
  }

  unwatch();
  const failed = errors.length;
  if (cancelled) job.finish('cancelled');
  else if (failed && !uploaded) job.finish('failed', errors[0]);
  else
    job.finish(
      'completed',
      failed
        ? t(
            'fm.upload_some_failed',
            '{count, plural, one {# file could not be uploaded: {first}} other {# files could not be uploaded. The first: {first}}}',
            { count: failed, first: errors[0] }
          )
        : null
    );
  // a failed upload says so, also when the transfer centre is closed
  if (failed && !cancelled)
    showToast(
      t(
        'fm.upload_some_failed',
        '{count, plural, one {# file could not be uploaded: {first}} other {# files could not be uploaded. The first: {first}}}',
        { count: failed, first: errors[0] }
      ),
      'error'
    );
  else if (skipped && !cancelled)
    showToast(
      t(
        'fm.upload_skipped',
        '{count, plural, one {# file was skipped: its name was taken} other {# files were skipped: their names were taken}}',
        { count: skipped }
      ),
      'info'
    );
  if (already && !cancelled)
    showToast(
      t(
        'fmup.already_there',
        '{count, plural, one {# file was there already and was not sent again} other {# files were there already and were not sent again}}',
        { count: already }
      ),
      'info'
    );
  return { uploaded, skipped, failed, cancelled, already };
}

/**
 * Opens the browser's folder picker (desktops: `webkitdirectory`); `onEntries` gets each file with
 * its path inside the folder, as a drop of that folder gives them.
 * @param {(entries: { file: File, relPath: string }[]) => void} onEntries
 */
export function pickFolder(onEntries) {
  const input = document.createElement('input');
  input.type = 'file';
  input.multiple = true;
  input.setAttribute('webkitdirectory', '');
  input.hidden = true;
  input.addEventListener('change', () => {
    const files = [...(input.files || [])];
    input.remove();
    if (files.length) onEntries(files.map((file) => ({ file, relPath: file.webkitRelativePath || file.name })));
  });
  document.body.appendChild(input);
  input.click();
  return input;
}

/**
 * The folders a dropped folder needs, parents first, then its files as upload items.
 * @param {{ file: File, relPath: string }[]} entries what a drop of folders gives
 * @param {string} baseDir
 * @returns {{ dirs: string[], items: UploadItem[] }}
 */
export function planDrop(entries, baseDir) {
  const base = baseDir.replace(/\/+$/, '');
  /** @type {Set<string>} */
  const dirs = new Set();
  const items = entries.map(({ file, relPath }) => {
    const parts = String(relPath || file.name)
      .split('/')
      .filter(Boolean)
      .slice(0, -1);
    let dir = base;
    for (const part of parts) {
      dir = `${dir}/${part}`;
      dirs.add(dir);
    }
    return { file, dir };
  });
  return { dirs: [...dirs].sort((a, b) => a.split('/').length - b.split('/').length || a.localeCompare(b)), items };
}
