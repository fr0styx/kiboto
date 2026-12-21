/**
 * Video settings → Converting videos (administrators): "Use the graphics chip". Off by default, also
 * where a GPU is passed in. Turning it on first runs a 5-second test clip on the GPU, and it is on
 * only when that passes; the line under it says what the GPU does (decoding, converting or both), or
 * why it stays off, and "Test again" runs the test once more. GET and PUT /api/videos/gpu (backend/services/video_gpu.py).
 * Under it, "Scale on the graphics chip" (off by default, usable while the chip is on): films made smaller
 * are resized on the GPU too, after the test clip passes resizing there; PUT /api/videos/gpu/scale.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { ago } from './videos-library.js';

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

/** Why "Scale on the graphics chip" can't be used now ('' when it can). */
export function scaleBlocked(g) {
  if (gpuBlocked(g)) return gpuBlocked(g);
  if (g.testing) return gpuLine(g);
  return g.on ? '' : t('vgpu.scale_needs_on', 'Turn on Use the graphics chip first.');
}

/** What resizing does now, or why it stays on the processor, in one line. */
export function scaleLine(g) {
  if (!g) return '';
  const detail = g.scale_detail || '';
  if (g.scale && g.scale10) return t('vgpu.scale_on', 'On: films made smaller are resized on the graphics chip.');
  if (g.scale)
    return t(
      'vgpu.scale_on_8bit',
      'On: films made smaller are resized on the graphics chip; 10-bit films on the processor.'
    );
  if (g.scale_reason === 'failed')
    return t(
      'vgpu.scale_failed',
      'The test clip did not pass resizing, so films are resized on the processor. {detail}',
      {
        detail,
      }
    );
  if (g.scale_reason === 'stopped')
    return t('vgpu.scale_stopped', 'Resizing turned off after an error. {detail}', { detail });
  return t('vgpu.scale_off', 'Off. Films made smaller are resized on the processor.');
}

/** Whether "Test again" makes sense: the chip can be used and a test ran (it passed or failed). */
function canRetest(g) {
  return Boolean(
    g && !gpuBlocked(g) && !g.testing && (g.on || ['failed', 'too_slow', 'crashed', 'stopped'].includes(g.reason))
  );
}

/** The card's body: the switch, what the chip does now (green while on), Test again, Scale on the graphics chip, the HDR line. */
export function gpuHtml(g) {
  const busy = Boolean(g && g.testing);
  const why = gpuBlocked(g) || (busy ? gpuLine(g) : '');
  const on = Boolean(g && g.on);
  const passed =
    on && g.tested_at ? ` ${t('vgpu.passed', 'Test clip passed {when}.', { when: ago(g.tested_at) })}` : '';
  return html`<label class="vset-line" title="${why}"><span class="vset-l"><b>${t('vgpu.use', 'Use the graphics chip')}</b><small>${t('vgpu.short', 'Faster, and the processor stays free.')}</small></span>
      <input type="checkbox" role="switch" class="vset-sw" data-vgpu-on ${on ? 'checked' : ''} ${why ? 'disabled' : ''}></label>
    <p class="vset-state${on ? ' is-ok' : ''}" role="status" aria-live="polite" data-vgpu-said>${on ? html`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12l5 5 9-10"/></svg>` : ''}<span>${gpuLine(g)}${passed}</span></p>
    ${canRetest(g) ? html`<div class="vset-acts"><button type="button" class="vset-btn" data-vgpu-test>${t('vgpu.again', 'Test again')}</button><small class="vset-n">${t('vgpu.error_off', 'An error turns it off by itself.')}</small></div>` : ''}
    ${g && g.scale_offered ? scaleHtml(g) : ''}
    <p class="vset-n">${t('vgpu.hdr', 'HDR films are converted for screens without HDR.')}</p>`;
}

/** "Scale on the graphics chip": its switch and what resizing does now. */
function scaleHtml(g) {
  const why = scaleBlocked(g);
  return html`<label class="vset-line" title="${why}"><span class="vset-l"><b>${t('vgpu.scale', 'Scale on the graphics chip')}</b><small>${t('vgpu.scale_short', 'Films made smaller are resized there, not by the processor.')}</small></span>
      <input type="checkbox" role="switch" class="vset-sw" data-vgpu-scale ${g && g.scale ? 'checked' : ''} ${why ? 'disabled' : ''}></label>
    <p class="vset-n" role="status" aria-live="polite" data-vgpu-scale-said>${scaleLine(g)}</p>`;
}

/** The two switches: where each one's change goes, its own line and what that line says while it waits. */
const SWITCHES = {
  on: {
    url: '/api/videos/gpu',
    input: '[data-vgpu-on]',
    said: '[data-vgpu-said]',
    testing: () => t('vgpu.testing', 'Testing a 5-second clip on the graphics chip…'),
  },
  scale: {
    url: '/api/videos/gpu/scale',
    input: '[data-vgpu-scale]',
    said: '[data-vgpu-scale-said]',
    testing: () => t('vgpu.scale_testing', 'Testing resizing on the graphics chip…'),
  },
};

/**
 * The switches inside host.body: turning it on waits for the test (a few seconds), then the card is
 * drawn again from the answer. host: {body, put?(url, body)}; returns {destroy()}.
 */
export function bindGpu(host) {
  const put = host.put || ((url, body) => api.put(url, body));

  /** Turns the chip (or its resizing) on after its test, or off; Test again is turning the chip on once more. */
  async function run(el, want, which = SWITCHES.on) {
    const box = /** @type {HTMLElement | null} */ (host.body.querySelector('[data-vset-body="gpu"]'));
    const said = host.body.querySelector(which.said);
    const input = /** @type {HTMLInputElement | null} */ (host.body.querySelector(which.input));
    if (input) input.disabled = true;
    el.setAttribute('disabled', '');
    if (said) said.textContent = want ? which.testing() : '';
    try {
      const g = await put(which.url, { on: want });
      if (!box || !host.body.contains(box)) return;
      box.innerHTML = String(gpuHtml(g));
      /** @type {HTMLInputElement | null} */ (box.querySelector(which.input))?.focus();
    } catch (err) {
      if (input) {
        input.checked = el === input ? !want : input.checked;
        input.disabled = false;
      }
      el.removeAttribute('disabled');
      if (said)
        said.textContent = t('vgpu.error', 'Could not change it: {error}', {
          error: /** @type {any} */ (err)?.message || '',
        });
    }
  }

  function onChange(e) {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.matches?.('[data-vgpu-on]')) run(el, el.checked);
    else if (el.matches?.('[data-vgpu-scale]')) run(el, el.checked, SWITCHES.scale);
  }

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-vgpu-test]');
    if (el && host.body.contains(el)) run(el, true);
  }

  host.body.addEventListener('change', onChange);
  host.body.addEventListener('click', onClick);
  return {
    destroy() {
      host.body.removeEventListener('change', onChange);
      host.body.removeEventListener('click', onClick);
    },
  };
}
