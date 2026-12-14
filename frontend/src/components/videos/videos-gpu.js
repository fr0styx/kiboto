/**
 * Video settings → Converting videos (administrators): "Use the graphics chip". Off by default, also
 * where a GPU is passed in. Turning it on first runs a 5-second test clip on the GPU, and it is on
 * only when that passes; the line under it says what the GPU does (decoding, converting or both), or
 * why it stays off. GET and PUT /api/videos/gpu (backend/services/video_gpu.py).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Why the switch can't be used here ('' when it can). */
export function gpuBlocked(g) {
  if (!g || !g.chip || !g.chip.present) return t('vgpu.no_chip', 'No graphics chip is passed to Kiboto.');
  if (g.forced_off) return t('vgpu.forced', 'KIBOTO_VIDEO_HWENC=off keeps videos on the processor.');
  return '';
}

/** What the graphics chip does now, or why it is off, in one line. */
export function gpuLine(g) {
  if (!g) return '';
  if (g.testing) return t('vgpu.testing', 'Testing a 5-second clip on the graphics chip…');
  if (g.on && g.decode && g.encode) return t('vgpu.on_both', 'On: the graphics chip decodes and converts videos.');
  if (g.on && g.decode)
    return t('vgpu.on_decode', 'On: the graphics chip decodes videos; converting stays on the processor.');
  if (g.on) return t('vgpu.on_encode', 'On: the graphics chip converts videos; decoding stays on the processor.');
  const detail = g.detail || '';
  switch (g.reason) {
    case 'failed':
      return t('vgpu.failed', 'The test clip did not pass, so videos stay on the processor. {detail}', { detail });
    case 'too_slow':
      return t('vgpu.too_slow', 'The test clip took over a minute, so videos stay on the processor.');
    case 'crashed':
      return t('vgpu.crashed', 'The last test stopped Kiboto, so videos stay on the processor.');
    case 'stopped':
      return t('vgpu.stopped', 'Turned off after an error while converting. {detail}', { detail });
    default:
      return gpuBlocked(g) || t('vgpu.off', 'Off. Videos are converted on the processor.');
  }
}

/** The section's card: the switch, what it does, and what the last test found. */
export function gpuHtml(g) {
  const busy = Boolean(g && g.testing);
  const why = gpuBlocked(g) || (busy ? gpuLine(g) : '');
  return html`<div class="vonl-card">
    <p class="vapp-note is-top">${t('vgpu.desc', 'Converts videos on the graphics chip passed to Kiboto: faster, and the processor stays free. Turning it on first tests a 5-second clip; it turns on only if the clip passes, and an error later turns it off again.')}</p>
    <label class="vonl-check" title="${why}"><input type="checkbox" data-vgpu-on ${g && g.on ? 'checked' : ''} ${why ? 'disabled' : ''}> ${t('vgpu.use', 'Use the graphics chip')}</label>
    <p class="vonl-status" role="status" aria-live="polite" data-vgpu-said>${gpuLine(g)}</p>
  </div>`;
}

/**
 * The switch inside host.body: turning it on waits for the test (a few seconds), then the card is
 * drawn again from the answer. host: {body, put?(url, body)}; returns {destroy()}.
 */
export function bindGpu(host) {
  const put = host.put || ((url, body) => api.put(url, body));

  async function onChange(e) {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!el.matches?.('[data-vgpu-on]')) return;
    const box = /** @type {HTMLElement | null} */ (host.body.querySelector('[data-vset-body="gpu"]'));
    const said = host.body.querySelector('[data-vgpu-said]');
    const want = el.checked;
    el.disabled = true;
    if (said) said.textContent = want ? t('vgpu.testing', 'Testing a 5-second clip on the graphics chip…') : '';
    try {
      const g = await put('/api/videos/gpu', { on: want });
      if (!box || !host.body.contains(box)) return;
      box.innerHTML = String(gpuHtml(g));
      /** @type {HTMLInputElement | null} */ (box.querySelector('[data-vgpu-on]'))?.focus();
    } catch (err) {
      el.checked = !want;
      el.disabled = false;
      if (said)
        said.textContent = t('vgpu.error', 'Could not change it: {error}', {
          error: /** @type {any} */ (err)?.message || '',
        });
    }
  }

  host.body.addEventListener('change', onChange);
  return {
    destroy() {
      host.body.removeEventListener('change', onChange);
    },
  };
}
