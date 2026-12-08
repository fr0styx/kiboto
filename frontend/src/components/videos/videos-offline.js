/**
 * Copies to watch offline (Videos P3-5): "Save for offline" on a film's page makes a smaller copy
 * (720p) on the NAS as a background job, then a Download button gives it to the phone, which keeps
 * it in its own Files or gallery app. Off until an administrator gives these copies room in Video
 * settings (then the page shows nothing of it); the person's copies are listed there too.
 *
 * GET /api/videos/offline (and /item), POST and DELETE /api/videos/offline, the copy at
 * /api/videos/offline/file, the household's room at PUT /api/videos/offline/settings.
 */
import { api } from '../../api.js';
import { formatBytes } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';

export const POLL_MS = 3000;
const enc = encodeURIComponent;
const size = (b) => formatBytes(b || 0, { decimals: 0 });

/** Whether the film's copy is waiting or being made (the page asks again until it is done). */
export function offlineActive(o) {
  return Boolean(o && o.job && (o.job.status === 'queued' || o.job.status === 'running'));
}

/** Why the NAS refused or a job ended, in the reader's language (by the answer's error slug). */
export function errorText(key, fallback = '') {
  const words = {
    offline_full: t('voff.err_full', 'The space for offline copies is full. Delete a copy first.'),
    offline_too_big: t('voff.err_too_big', 'This copy would not fit in the space left for offline copies.'),
    offline_failed: t('voff.err_failed', 'The copy could not be made.'),
    offline_encrypted: t('voff.err_encrypted', 'Videos in an encrypted folder can’t be copied.'),
    offline_busy: t('voff.err_busy', 'You have three copies waiting. Try again when one is done.'),
    offline_off: t('voff.err_off', 'Offline copies are turned off.'),
  };
  return words[key] || t('voff.err_other', 'Could not do that: {error}', { error: fallback });
}

function jobLine(job) {
  if (job.status === 'running') return t('voff.making', 'Making a phone-sized copy…');
  if (job.status === 'queued')
    return job.waiting === 'disk'
      ? t('voff.waiting_disk', 'Waiting for the disk to wake up. The copy starts then.')
      : t('voff.waiting', 'Waiting for its turn…');
  if (job.status === 'error') return errorText(job.error_key, job.error || '');
  if (job.status === 'cancelled') return t('voff.cancelled', 'The copy was cancelled.');
  return '';
}

/** The film page's part: o = {copy, job} from the NAS, or null while the feature is off. */
export function offlineHtml(o) {
  if (!o) return '';
  const job = o.job || null;
  let buttons;
  if (o.copy) {
    buttons = html`<button type="button" class="btn-pill-toggle" data-vapp-offline="download">${t('voff.download', 'Download the phone copy ({size})', { size: size(o.copy.bytes) })}</button>
      <button type="button" class="btn-pill-toggle is-ghost" data-vapp-offline="delete">${t('voff.delete', 'Delete the phone copy')}</button>`;
  } else if (offlineActive(o)) {
    buttons = html`<button type="button" class="btn-pill-toggle is-ghost" data-vapp-offline="cancel">${t('voff.cancel', 'Cancel')}</button>`;
  } else {
    buttons = html`<button type="button" class="btn-pill-toggle" data-vapp-offline="save" data-i18n-title="voff.save_hint" title="${t('voff.save_hint', 'Makes a smaller copy (720p) on the NAS that you can download to your phone.')}">${t('voff.save', 'Save for offline')}</button>`;
  }
  const line = job && !o.copy ? jobLine(job) : '';
  return html`<div data-vapp-offline-slot>
    <div class="vapp-actions">${buttons}</div>
    ${line ? html`<p class="vapp-note" role="status" aria-live="polite">${line}</p>` : ''}
  </div>`;
}

/** Saves, stops or deletes the film's copy; resolves to the new {copy, job}. */
export async function offlineAct(act, path, http = api) {
  if (act === 'save') return http.post('/api/videos/offline', { path });
  return http.delete(`/api/videos/offline?path=${enc(path)}`);
}

/** Hands the copy to the browser as a download, named after the film. */
export function downloadCopy(path) {
  const a = document.createElement('a');
  a.href = signedUrl(`/api/videos/offline/file?path=${enc(path)}`, SHORT_URL_SECS);
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

// ---- Video settings ---------------------------------------------------------------------------

/** For administrators: the room everyone's copies may take (Off hides the feature). */
export function capHtml(ov) {
  const mb = Math.round((ov.cap_bytes || 0) / 1048576);
  return html`<div class="vonl-card">
    <p class="vapp-note is-top">${t('voff.cap_desc', 'People can save a smaller copy (720p) of a film from its page and download it to their phone. Copies are kept in Kiboto’s data folder, not in your video folders, and go when the film changes or is deleted. Turning this off deletes every copy.')}</p>
    <label class="vonl-field is-inline"><span>${t('voff.cap_label', 'Room for everyone’s copies')}</span>
      <select class="vapp-select" data-voff-cap>
        ${(ov.choices_mb || []).map((c) => html`<option value="${c}" ${c === mb ? 'selected' : ''}>${c ? size(c * 1048576) : t('voff.cap_off', 'Off')}</option>`)}
      </select></label>
    ${ov.enabled ? html`<p class="vonl-status">${t('voff.used', 'Used: {used} of {cap}.', { used: size(ov.used_bytes), cap: size(ov.cap_bytes) })}</p>` : ''}
  </div>`;
}

/** For the person: their copies, each with Download and Delete. */
export function copiesHtml(ov) {
  const list = ov.copies || [];
  if (!list.length)
    return html`<p class="vapp-note is-top">${t('voff.none', 'None yet. Use “Save for offline” on a film’s page.')}</p>`;
  return html`<ul class="vset-rows" role="list">${list.map(
    (
      c
    ) => html`<li class="vset-row"><div class="vset-row-text"><h5 class="vapp-h">${c.name}</h5><p class="vapp-note is-top">${size(c.bytes)}</p></div>
      <div class="vset-row-act"><button type="button" class="btn-pill-toggle is-small" data-voff-dl="${c.path}">${t('voff.dl_short', 'Download')}</button>
      <button type="button" class="btn-pill-toggle is-small is-ghost" data-voff-del="${c.path}">${t('voff.del_short', 'Delete')}</button></div></li>`
  )}</ul>`;
}

/**
 * The settings page's part inside host.body: the room select and the copies' buttons; host.reload()
 * reads the page again, host.say(text, kind) shows a toast. Returns {destroy()}.
 */
export function bindOfflineSettings(host) {
  async function run(fn, ok) {
    try {
      await fn();
      if (ok) host.say(ok, 'success');
      host.reload();
    } catch (err) {
      host.say(errorText(/** @type {any} */ (err)?.error, /** @type {any} */ (err)?.message || ''), 'error');
    }
  }
  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-voff-dl],[data-voff-del]');
    if (!el || !host.body.contains(el)) return;
    const d = /** @type {HTMLElement} */ (el).dataset;
    if (d.voffDl) downloadCopy(d.voffDl);
    else if (d.voffDel)
      run(() => api.delete(`/api/videos/offline?path=${enc(d.voffDel)}`), t('voff.deleted', 'Copy deleted.'));
  }
  function onChange(e) {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (!el.matches?.('[data-voff-cap]')) return;
    run(() => api.put('/api/videos/offline/settings', { cap_mb: Number(el.value) }), t('vonl.saved', 'Saved.'));
  }
  host.body.addEventListener('click', onClick);
  host.body.addEventListener('change', onChange);
  return {
    destroy() {
      host.body.removeEventListener('click', onClick);
      host.body.removeEventListener('change', onChange);
    },
  };
}
