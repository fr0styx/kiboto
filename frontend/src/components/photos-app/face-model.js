// The face model for People in photos: not in Kiboto's image, downloaded once when an
// administrator agrees (backend/services/face_fetch.py). This part explains the download (size,
// sources, licences), shows its progress with Cancel, says plainly what failed, and offers to
// delete the files. Turning People off keeps them.
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { showToast, showConfirmToast, showDangerConfirm } from '../../toast.js';
import { photosApi, errorText } from './api.js';

export const POLL_MS = 1500;
const MB = (/** @type {number} */ n) => formatBytes(n || 0, { decimals: 0, si: true });

/** One line per file: what it is, its licence, its size and where it comes from. */
export function sourcesText(/** @type {any} */ fetch) {
  return (fetch?.sources || [])
    .map(
      (/** @type {any} */ s) =>
        `${s.title} (${s.licence}, ${formatBytes(s.bytes || 0, { decimals: 1, si: true })}, ${s.host})`
    )
    .join('; ');
}

/** What a failed download or load says, in the reader's language. */
export function fetchErrorText(/** @type {any} */ err) {
  const p = err?.params || {};
  const known = {
    face_model_mismatch: () =>
      t('photos.fmodel_err_mismatch', '{name} was not the file Kiboto expects, so it was deleted. Try again later.', {
        name: p.name || '',
      }),
    face_model_network: () =>
      t(
        'photos.fmodel_err_network',
        'The download stopped ({reason}). Nothing half-done was kept; you can try again.',
        {
          reason: p.reason || '',
        }
      ),
    face_model_space: () =>
      t('photos.fmodel_err_space', "Kiboto's data folder needs about {mb} MB free for the face model.", {
        mb: p.mb || 0,
      }),
    face_model_platform: () =>
      t(
        'photos.fmodel_err_platform',
        'The face model runs on Linux on x86-64 or ARM64 with Python 3.13, so it is not offered on this Kiboto.'
      ),
    face_model_package: () =>
      t('photos.fmodel_err_package', 'A downloaded package could not be unpacked safely, so it was deleted.'),
    face_model_load: () =>
      t('photos.fmodel_err_load', 'The face model could not start on this Kiboto ({reason}).', {
        reason: p.reason || '',
      }),
    face_model_disk: () => t('photos.fmodel_err_disk', 'Kiboto could not write the face model to its data folder.'),
  };
  const own = /** @type {Record<string, () => string>} */ (known)[err?.code];
  return own ? own() : String(err?.message || t('photos.err_unknown', 'Something went wrong.'));
}

/** The face model's part of the administrators' settings. */
export function modelHtml(/** @type {any} */ st) {
  const f = st?.fetch;
  if (!f) return '';
  const btn = (/** @type {string} */ attr, /** @type {string} */ label, cls = 'is-ghost') =>
    html`<button type="button" class="btn-pill-toggle ${cls} is-small" ${raw(attr)}>${label}</button>`;
  let body;
  if (f.state === 'unsupported') body = html`<p class="pa-note">${fetchErrorText(f.error)}</p>`;
  else if (f.state === 'downloading')
    body = html`<progress class="pa-fm-bar" max="100" value="${Math.floor(f.percent || 0)}"
        data-i18n-aria-label="photos.fmodel_progress_label" aria-label="${t('photos.fmodel_progress_label', 'Face model download')}"></progress>
      <p class="pa-note" role="status">${t(
        'photos.fmodel_downloading',
        'Downloading the face model: {done} of {total}.',
        {
          done: MB(f.done_bytes),
          total: MB(f.total_bytes),
        }
      )}</p>
      ${btn('data-fm-cancel', t('photos.fmodel_cancel', 'Cancel the download'))}`;
  else if (f.state === 'ready')
    body = html`${f.error ? html`<p class="pa-note" role="alert">${fetchErrorText(f.error)}</p>` : ''}
      <p class="pa-note">${t('photos.fmodel_ready', 'The face model is on this Kiboto. Turning People off keeps it.')}</p>
      ${btn('data-fm-delete', t('photos.fmodel_delete', 'Delete the face model files'), 'is-danger')}`;
  else
    body = html`${f.state === 'failed' ? html`<p class="pa-note" role="alert">${fetchErrorText(f.error)}</p>` : ''}
      <p class="pa-note">${t('photos.fmodel_absent', 'People in photos needs a face model, downloaded once: about {size}.', { size: MB(f.download_bytes) })}</p>
      ${btn('data-fm-fetch', f.state === 'failed' ? t('photos.fmodel_retry', 'Try the download again') : t('photos.fmodel_fetch', 'Download the face model'), 'is-primary')}`;
  return html`<div class="pa-fm" data-fm-state="${f.state}">${body}</div>`;
}

/** Asks before the one-time download and runs `then` when the administrator agrees. */
export function askToDownload(
  /** @type {any} */ fetch,
  /** @type {() => any} */ then,
  /** @type {() => any} */ declined
) {
  showConfirmToast(
    t('photos.fmodel_ask_title', 'Download the face model?'),
    t(
      'photos.fmodel_ask_text',
      'People in photos needs a face model that does not come with Kiboto. Kiboto downloads it once (about {size}) into its data folder and checks every file against a fixed fingerprint; your photos are never sent. Files: {files}.',
      { size: MB(fetch?.download_bytes), files: sourcesText(fetch) }
    ),
    then,
    declined,
    { okText: t('photos.fmodel_ask_ok', 'Download and turn on') }
  );
}

/** Starts the download; says plainly when the server refuses. */
export async function startDownload() {
  try {
    await photosApi.fetchModel();
    return true;
  } catch (err) {
    const code = err?.body?.error || '';
    showToast(code ? fetchErrorText({ code, params: err?.body?.params || {} }) : errorText(err), 'error');
    return false;
  }
}

/** Wires the buttons of the face model's part; `redraw` draws People again. */
export function bindModel(/** @type {HTMLElement} */ box, /** @type {() => any} */ redraw) {
  box.querySelector('[data-fm-fetch]')?.addEventListener('click', async () => {
    await startDownload();
    redraw();
  });
  box.querySelector('[data-fm-cancel]')?.addEventListener('click', async () => {
    await photosApi.cancelModel().catch((/** @type {any} */ err) => showToast(errorText(err), 'error'));
    redraw();
  });
  box.querySelector('[data-fm-delete]')?.addEventListener('click', () =>
    showDangerConfirm(
      t('photos.fmodel_delete_title', 'Delete the face model?'),
      t(
        'photos.fmodel_delete_text',
        'The downloaded face model is deleted from this Kiboto. Faces already found stay until you forget them; reading more needs the download again.'
      ),
      async () => {
        await photosApi.deleteModel().catch((/** @type {any} */ err) => showToast(errorText(err), 'error'));
        redraw();
      }
    )
  );
}

let timer = 0;

/** While a download runs, asks how far it got and draws People again when it ends. */
export function followDownload(/** @type {HTMLElement} */ box, /** @type {any} */ st, /** @type {() => any} */ redraw) {
  clearTimeout(timer);
  if (st?.fetch?.state !== 'downloading') return;
  timer = window.setTimeout(() => pollOnce(box, redraw), POLL_MS);
}

export async function pollOnce(/** @type {HTMLElement} */ box, /** @type {() => any} */ redraw) {
  const part = box.querySelector('.pa-fm');
  if (!box.isConnected || !part) return;
  const st = await photosApi.faces().catch(() => null);
  if (!st || st.fetch?.state !== 'downloading') {
    redraw();
    return;
  }
  part.outerHTML = modelHtml(st);
  bindModel(box, redraw);
  followDownload(box, st, redraw);
}
