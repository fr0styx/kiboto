/**
 * "Mark the intro…" from an episode's page (vidcv-f): a small dialog in the Videos window where anyone
 * who may watch the episode writes where its intro starts and ends (PUT /api/videos/intro) or removes
 * the mark (DELETE). The mark is the household's: the player shows Skip intro there for everyone who
 * may watch it, and it wins over an intro found by comparing the season's episodes. Loaded only when
 * the menu entry is chosen.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { clock } from './videos-detail.js';

const MAX_S = 600; // as the NAS allows: ten minutes at most

/** Seconds from "1:05", "1:02:05" or "65" (NaN when it is none of these). */
export function parseClock(text) {
  const parts = String(text || '')
    .trim()
    .split(':');
  if (!parts[0] || parts.length > 3 || parts.some((p) => !/^\d+(\.\d+)?$/.test(p))) return NaN;
  return parts.reduce((sum, p) => sum * 60 + Number(p), 0);
}

/** Whether start and end (seconds) make an intro the NAS keeps. */
export function validRange(start, end) {
  return Number.isFinite(start) && Number.isFinite(end) && start >= 0 && end - start >= 1 && end - start <= MAX_S;
}

/** "0:42–1:52". */
export const rangeText = (r) => `${clock(r.start)}–${clock(r.end)}`;

/** The dialog's inside; intro = the episode's {start, end, source} or null. */
export function introHtml(title, intro) {
  const found = intro && intro.source === 'found';
  return html`<div class="vapp-dialog-card">
    <h4 class="vapp-h" id="vintro-title">${t('vintro.title', 'Intro of {title}', { title })}</h4>
    <p class="vapp-note is-top">${t('vintro.hint', 'Everyone who may watch this episode gets Skip intro between these times. Write them as minutes:seconds, like 1:05.')}</p>
    <div class="vapp-tools">
      <label class="vapp-field"><span>${t('vintro.start', 'Starts at')}</span>
        <input class="vapp-select" data-vintro-start size="7" inputmode="decimal" autocomplete="off" value="${intro ? clock(intro.start) : ''}"></label>
      <label class="vapp-field"><span>${t('vintro.end', 'Ends at')}</span>
        <input class="vapp-select" data-vintro-end size="7" inputmode="decimal" autocomplete="off" value="${intro ? clock(intro.end) : ''}"></label>
    </div>
    <p class="vapp-note is-top" data-vintro-said role="status" aria-live="polite">${found ? t('vintro.found', 'Found by comparing the season’s episodes: {range}.', { range: rangeText(intro) }) : ''}</p>
    <div class="vapp-tools">
      <button type="button" class="btn-pill-toggle is-primary" data-vintro-save>${t('common.save', 'Save')}</button>
      ${intro && intro.source === 'marked' ? html`<button type="button" class="btn-pill-toggle" data-vintro-clear>${t('vintro.clear', 'Remove the mark')}</button>` : ''}
      <button type="button" class="btn-pill-toggle is-ghost" data-vintro-close>${t('vmeta.subs_close', 'Close')}</button>
    </div>
  </div>`;
}

/**
 * Opens the dialog over the window's content. opts: {root, path, title, intro, opener?, done?(intro)}:
 * done runs with what the episode's intro is after a save or a removal. Returns {close()}.
 */
export function openIntro(opts, http = api) {
  const box = document.createElement('div');
  box.className = 'vapp-dialog';
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-labelledby', 'vintro-title');
  box.innerHTML = String(introHtml(opts.title, opts.intro || null));
  opts.root.appendChild(box);
  const field = (name) => /** @type {HTMLInputElement} */ (box.querySelector(`[data-vintro-${name}]`));
  const say = (text) => {
    /** @type {HTMLElement} */ (box.querySelector('[data-vintro-said]')).textContent = text;
  };

  function close() {
    box.remove();
    opts.opener?.focus?.();
  }

  async function send(fn) {
    try {
      const r = await fn();
      close();
      opts.done?.((r && r.intro) || null);
    } catch (err) {
      say(t('vintro.failed', 'It could not be saved: {error}', { error: /** @type {any} */ (err)?.message || '' }));
    }
  }

  function save() {
    const start = parseClock(field('start').value);
    const end = parseClock(field('end').value);
    if (!validRange(start, end)) {
      say(
        t(
          'vintro.bad',
          'Write both times as minutes:seconds. The intro ends after it starts and lasts at most 10 minutes.'
        )
      );
      return;
    }
    send(() => http.put('/api/videos/intro', { path: opts.path, start, end }));
  }

  box.addEventListener('keydown', (e) => {
    e.stopPropagation(); // typing here never reaches the window's own keys
    if (e.key === 'Escape') close();
    else if (e.key === 'Enter' && /** @type {HTMLElement} */ (e.target).matches?.('input')) save();
  });
  box.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el === box || el.closest('[data-vintro-close]')) return close();
    if (el.closest('[data-vintro-save]')) return save();
    if (el.closest('[data-vintro-clear]'))
      send(() => http.delete(`/api/videos/intro?path=${encodeURIComponent(opts.path)}`));
  });
  field('start').focus();
  return { close };
}
