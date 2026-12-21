// Kiboto's own music server, music-4: converted songs. Drawn into the spots music-own.js leaves
// ([data-mconv]), once its words (their own part, musconv) have loaded:
// - My account › Music ("mine"): the person's own format for converted songs, used when a player asks
//   for a lower bit rate but names no format. MP3 plays everywhere; Opus is smaller.
// - Settings › Apps › Music ("admin", administrators): what kept conversions use on the system disk, how
//   much is kept (an administrator may only lower it), how many run at once, and formats this NAS's
//   ffmpeg libraries can't make.
// PUT /api/music/own/format and /api/music/own/conversions (backend/api/music_own.py).
import { api } from '../api.js';
import { formatBytes } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';

await loadTexts('musconv');

const NAMES = () => ({
  mp3: t('mconv.f_mp3', 'MP3: plays in every player'),
  opus: t('mconv.f_opus', 'Opus: smaller, for Android and computer players'),
  aac: t('mconv.f_aac', 'AAC'),
  m4a: t('mconv.f_m4a', 'M4A: AAC for iPhone players'),
});

/** The person's choice. o = GET /api/music/own. */
export function mineHtml(o) {
  const names = NAMES();
  const now = o.format || 'mp3';
  const formats = (o.formats || []).length ? o.formats : ['mp3'];
  return html`<label class="jtv-field"><span>${t('mconv.format', 'Format for converted songs')}</span>
      <select class="tz-select-input" data-mconv-format>
        ${formats.map((f) => html`<option value="${f}" ${f === now ? 'selected' : ''}>${names[f] || f}</option>`)}
      </select></label>
    <p class="kb-sub">${t('mconv.format_note', 'Used when a player asks for smaller songs but names no format.')}</p>
    <p class="jtv-said" role="status" aria-live="polite" data-mconv-said></p>`;
}

/** The administrators' row: how much is kept, the choice at its end, the rest as its lines. */
export function adminHtml(o) {
  const caps = o.conv_caps_mb || [];
  const size = (mb) => formatBytes(mb * 1024 * 1024, { decimals: 0 });
  const missing = (o.missing_formats || []).map((f) => f.toUpperCase()).join(', ');
  return html`<div class="mus-row"><span class="mus-row-text">
      <label class="mus-row-l" for="mconv-cap">${t('mconv.cap', 'Keep converted songs up to')}</label>
      <span class="mus-row-n">${t('mconv.kept', 'Converted songs kept: {used} of {cap}', {
        used: formatBytes(o.conv_bytes || 0),
        cap: size(o.conv_cap_mb || 0),
      })}</span>
      <span class="mus-row-n">${t('mconv.slots', 'Songs converted at once: {n}. A player that finds them all busy waits a few seconds.', { n: o.conv_slots || 0 })}</span>
      ${missing ? html`<span class="mus-row-n">${t('mconv.missing', 'This NAS can’t convert to: {formats}', { formats: missing })}</span>` : ''}
      <span class="mus-row-n jtv-said" role="status" aria-live="polite" data-mconv-said></span>
    </span>
    <select id="mconv-cap" class="vapp-select vset-select" data-mconv-cap>
      ${caps.map((mb) => html`<option value="${mb}" ${mb === o.conv_cap_mb ? 'selected' : ''}>${size(mb)}</option>`)}
    </select></div>`;
}

function draw(spot, o) {
  spot.innerHTML = String(spot.dataset.mconv === 'admin' ? adminHtml(o) : mineHtml(o));
}

/**
 * Draws every spot inside root and wires its choice: a change is saved at once and the spot drawn again.
 * onState(o) hears the new state. http: the API (tests pass their own).
 * @param {ParentNode} root
 * @param {any} o
 * @param {any} [http]
 * @param {(o: any) => void} [onState]
 */
export function fill(root, o, http = api, onState = () => {}) {
  for (const spot of /** @type {NodeListOf<HTMLElement>} */ (root.querySelectorAll('[data-mconv]'))) {
    if (spot.dataset.mconv === 'admin' && !o.admin) continue;
    draw(spot, o);
    spot.onchange = async (e) => {
      const el = /** @type {HTMLSelectElement} */ (e.target);
      const admin = el.matches('[data-mconv-cap]');
      if (!admin && !el.matches('[data-mconv-format]')) return;
      el.disabled = true;
      try {
        const next = admin
          ? await http.put('/api/music/own/conversions', { cap_mb: Number(el.value) })
          : await http.put('/api/music/own/format', { format: el.value === 'mp3' ? '' : el.value });
        onState(next);
        draw(spot, next);
        const said = spot.querySelector('[data-mconv-said]');
        if (said) said.textContent = t('mconv.saved', 'Saved.');
        /** @type {HTMLElement | null} */ (spot.querySelector('select'))?.focus();
      } catch (err) {
        el.disabled = false;
        const said = spot.querySelector('[data-mconv-said]');
        if (said) said.textContent = t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' });
      }
    };
  }
}
