/**
 * Copies to watch offline (Videos P3-5): "Save for offline" in a film's ⋯ menu makes a smaller copy
 * (720p) on the NAS as a background job, then "Download the phone copy" gives it to the phone, which keeps
 * it in its own Files or gallery app. Off until an administrator gives these copies room in Video
 * settings (then the page shows nothing of it; turning it off again deletes every copy, asked first);
 * the person's copies are listed there too.
 *
 * GET /api/videos/offline (and /item), POST and DELETE /api/videos/offline, the copy at
 * /api/videos/offline/file, the household's room at PUT /api/videos/offline/settings.
 */
import { api } from '../../api.js';
import { formatBytes } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';
import { showDangerConfirm } from '../../toast.js';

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

/**
 * The film page's "⋯" entries for its copy (vidui-b): o = {copy, job} from the NAS, or null while
 * the feature is off (then there are none).
 */
export function offlineEntries(o) {
  if (!o) return [];
  if (o.copy)
    return [
      {
        act: 'off-download',
        label: t('voff.download', 'Download the phone copy ({size})', { size: size(o.copy.bytes) }),
      },
      { act: 'off-delete', label: t('voff.delete', 'Delete the phone copy') },
    ];
  if (offlineActive(o)) return [{ act: 'off-cancel', label: t('voff.stop', 'Stop making the phone copy') }];
  return [{ act: 'off-save', label: t('voff.save', 'Save for offline') }];
}

/** Under the page's buttons: what the copy's job is doing, or that the copy is ready ('' while off). */
export function offlineLine(o) {
  if (!o) return '';
  const job = o.job || null;
  const line = o.copy
    ? t('voff.ready', 'The phone copy is ready ({size}). Download it from the ⋯ menu.', { size: size(o.copy.bytes) })
    : job
      ? jobLine(job)
      : '';
  return html`<div data-vapp-offline-slot>${line ? html`<p class="vapp-note" role="status" aria-live="polite">${line}</p>` : ''}</div>`;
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

/** For administrators: the room everyone's copies may take (Off hides the feature), as a line of the
 *  Sharing at home card. */
export function roomHtml(ov) {
  const mb = Math.round((ov.cap_bytes || 0) / 1048576);
  return html`<label class="vset-line"><span class="vset-l"><b>${t('vsg.room', 'Room for offline copies')}</b>${ov.enabled ? html`<small>${t('vsg.used', '{size} used', { size: size(ov.used_bytes) })}</small>` : ''}</span>
      <select class="vapp-select vset-select" data-voff-cap data-voff-used="${ov.used_bytes || 0}" data-voff-on="${ov.enabled ? '1' : ''}">
        ${(ov.choices_mb || []).map((c) => html`<option value="${c}" ${c === mb ? 'selected' : ''}>${c ? size(c * 1048576) : t('voff.cap_off', 'Off')}</option>`)}
      </select></label>`;
}

/** For the person: their copies, each with Download and Delete (behind Manage in Video settings). */
export function copiesHtml(ov) {
  const list = ov.copies || [];
  if (!list.length)
    return html`<p class="vset-n">${t('voff.none', 'None yet. Use “Save for offline” on a film’s page.')}</p>`;
  return html`<ul class="vset-copies" role="list">${list.map(
    (c) => html`<li class="vset-copy"><span class="vset-l"><b>${c.name}</b><small>${size(c.bytes)}</small></span>
      <button type="button" class="vset-link" data-voff-dl="${c.path}">${t('voff.dl_short', 'Download')}</button>
      <button type="button" class="vset-link" data-voff-del="${c.path}">${t('voff.del_short', 'Delete')}</button></li>`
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
    const save = () =>
      run(() => api.put('/api/videos/offline/settings', { cap_mb: Number(el.value) }), t('vonl.saved', 'Saved.'));
    // Off deletes every copy and stops those being made: asked first while copies are on, also when
    // none is finished yet (A11-QA-24; the choice goes back on No)
    if (Number(el.value) === 0 && (Number(el.dataset.voffUsed) > 0 || el.dataset.voffOn === '1'))
      showDangerConfirm(
        t('vsg.off_title', 'Turn offline copies off?'),
        t('vsg.off_text', 'Every saved copy is deleted.'),
        save,
        () => host.reload(),
        {
          okText: t('voff.cap_off', 'Off'),
        }
      );
    else save();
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
