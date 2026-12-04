/**
 * Follows a VM job (backup, export, import, clone) in the Jobs centre and reports its progress, so a
 * dialog can show a bar and the words of the current step. The job keeps running on the NAS when the
 * dialog is closed.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { keyText } from './words.js';

const ACTIVE = ['running', 'queued', 'pending', 'paused'];

/** The job's detail line in words. */
export function jobDetail(job) {
  if (!job) return '';
  return keyText(job.detail_id, job.detail_params, job.detail || '');
}

/**
 * Polls /api/jobs until the job ends.
 * @param {string} id
 * @param {(job: any) => void} [onProgress]
 * @param {(ms: number) => Promise<unknown>} [wait]
 * @returns {Promise<{ status: string, error: string }>}
 */
export async function followVmJob(
  id,
  onProgress = () => {},
  wait = (ms) => new Promise((r) => setTimeout(r, ms)),
  tries = 3600
) {
  for (let i = 0; i < tries; i += 1) {
    const data = await api.get('/api/jobs').catch(() => null);
    const all = [...(data?.active || []), ...(data?.history || [])];
    const job = all.find((j) => j.id === id);
    if (job) {
      onProgress(job);
      if (!ACTIVE.includes(job.status)) {
        return { status: job.status, error: keyText(job.error_id, job.error_params, job.error || '') };
      }
    }
    await wait(2000);
  }
  return { status: 'unknown', error: '' };
}

/** A progress block: a bar, its words, and the note that it keeps running when closed. */
export function progressHtml(note = '') {
  return html`<div class="vmx-progress" hidden>
    <progress class="vmx-progress-bar" max="100"></progress>
    <p class="vmx-progress-words" role="status" aria-live="polite"></p>
    <p class="vmx-progress-note">${note || t('vmx.job_keeps', 'It keeps running on the NAS if you close this window. The Jobs centre shows it too.')}</p>
  </div>`;
}

/** Updates a progress block from a job. */
export function showProgress(root, job, fallbackWords = '') {
  const box = /** @type {HTMLElement | null} */ (root.querySelector('.vmx-progress'));
  if (!box) return;
  box.hidden = false;
  const bar = /** @type {HTMLProgressElement | null} */ (box.querySelector('.vmx-progress-bar'));
  if (bar) {
    if (typeof job?.percent === 'number') bar.value = Math.max(0, Math.min(100, job.percent));
    else bar.removeAttribute('value');
  }
  const words = box.querySelector('.vmx-progress-words');
  if (words) {
    const pct = typeof job?.percent === 'number' ? ` (${Math.round(job.percent)}%)` : '';
    words.textContent = `${jobDetail(job) || fallbackWords}${pct}`;
  }
}
