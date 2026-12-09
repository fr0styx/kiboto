/**
 * The library's words and states (VM redesign, 9 Dec): one plain sentence of free room instead of
 * processor jargon (audit problem 10), the placeholders shown while the first read is on its way and
 * the error with Try again when it fails (11). The numbers for experts stay in "Details for experts".
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';

const SKELETONS = 3;

/**
 * The markup of the window's load state.
 * @param {'loading' | 'error' | 'ready'} state
 * @param {string} [error]
 */
export function loadStateHtml(state, error = '') {
  if (state === 'loading') {
    return String(html`<div class="vmx-grid vmx-skel-grid" aria-busy="true">
      <span class="sr-only">${t('vmpg.loading', 'Loading the virtual machines…')}</span>
      ${Array.from({ length: SKELETONS }, () => html`<div class="vmx-card kb-box vmx-skel" aria-hidden="true"><span class="kb-skeleton vmx-skel-line"></span><span class="kb-skeleton vmx-skel-shot"></span><span class="kb-skeleton vmx-skel-line is-short"></span></div>`)}
    </div>`);
  }
  if (state === 'error') {
    return String(html`<div class="vmx-note is-warn vmx-load-error" role="alert">
      <p>${t('vmpg.load_failed', 'The virtual machines could not be read: {error}', { error: error || '—' })}</p>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-vm-retry>${t('vmpg.try_again', 'Try again')}</button>
    </div>`);
  }
  return '';
}

/** One sentence: how much memory is free for machines (empty when the server sent no figure). */
export function roomWords(mem) {
  const free = typeof mem?.safe_headroom_gb === 'number' ? mem.safe_headroom_gb : null;
  if (free === null) return '';
  if (free <= 0) return t('vmpg.room_none', 'No memory is free for another machine right now.');
  return t('vmpg.room', '{free} GB of memory is free for machines.', { free });
}

/** How the processors are shared, in words, with its tone. */
export function cpuNote(status) {
  if (status === 'nominal')
    return {
      tone: 'ok',
      text: t('vmpg.cpu_ok', 'Each processor given to a machine has a thread of the NAS to itself.'),
    };
  if (status === 'moderate_overcommit')
    return {
      tone: 'warn',
      text: t(
        'vmpg.cpu_shared',
        "Machines share the NAS's processors: when several are busy at once, they wait a little."
      ),
    };
  if (status !== 'heavy_overcommit') return { tone: '', text: '' };
  return {
    tone: 'crit',
    text: t(
      'vmpg.cpu_heavy',
      "Machines share the NAS's processors heavily: run together only machines that are mostly idle."
    ),
  };
}
