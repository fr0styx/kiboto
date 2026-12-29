/**
 * Night mode (P3-6): loud scenes quieter, voices clearer. Where the NAS converts the sound (a live
 * stream or HLS) it adds its own filters (backend video_pipeline.night_filters); a file the browser
 * plays as it is, or a converted copy the NAS kept, goes through the browser's Web Audio
 * DynamicsCompressorNode instead, so night mode never forces a conversion.
 *
 * The browser's path is made only the first time it is needed: once a media element feeds Web
 * Audio it always does, so off is a straight line from the element to the speakers.
 */

/** Who evens out the sound for this plan: 'nas' when it converts the sound, else 'browser'. */
export function nightPath(plan) {
  return plan && (plan.kind === 'live' || plan.kind === 'hls') ? 'nas' : 'browser';
}

// a gentle "late night" curve: above -28 dB at 4:1, quick to catch a blast, slow to let go
export const COMPRESSOR = Object.freeze({ threshold: -28, knee: 12, ratio: 4, attack: 0.005, release: 0.25 });
export const MAKEUP = 1.6; // the level the compressor took off loud parts, given back to voices

function audioContextClass() {
  const g = /** @type {any} */ (globalThis);
  return g.AudioContext || g.webkitAudioContext || null;
}

/**
 * The browser's night mode for one media element: set(on) routes it through the compressor or
 * straight on; destroy() closes the audio context. Returns null when this browser has no Web Audio.
 */
export const AUDIO_DELAY_MIN_MS = -500;
export const AUDIO_DELAY_MAX_MS = 1000;

export function clampAudioDelayMs(ms) {
  const n = Math.round(Number(ms) || 0);
  return Math.max(AUDIO_DELAY_MIN_MS, Math.min(AUDIO_DELAY_MAX_MS, n));
}

export function createNight(media, AC = audioContextClass()) {
  if (!AC) return null;
  /** @type {any} */
  let graph = null;
  let on = false;
  let delayMs = 0;

  function build() {
    const ctx = new AC();
    const source = ctx.createMediaElementSource(media);
    const comp = ctx.createDynamicsCompressor();
    for (const [k, v] of Object.entries(COMPRESSOR)) comp[k].value = v;
    const gain = ctx.createGain();
    gain.gain.value = MAKEUP;
    const delay = typeof ctx.createDelay === 'function' ? ctx.createDelay(2.0) : null;
    comp.connect(gain);
    if (delay) {
      delay.connect(ctx.destination);
    }
    return { ctx, source, comp, gain, delay };
  }

  function route() {
    if (!graph) return;
    graph.source.disconnect();
    graph.gain.disconnect();
    const tail = graph.delay && delayMs > 0 ? graph.delay : graph.ctx.destination;
    if (graph.delay) {
      graph.delay.delayTime.value = Math.max(0, delayMs) / 1000;
    }
    if (on) {
      graph.source.connect(graph.comp);
      graph.gain.connect(tail);
    } else {
      graph.source.connect(tail);
    }
    // a context made outside a click starts suspended: the element would play silently
    if (graph.ctx.state === 'suspended') Promise.resolve(graph.ctx.resume()).catch(() => {});
  }

  function ensureGraph() {
    if (graph) return true;
    try {
      graph = build();
      return true;
    } catch {
      return false;
    }
  }

  return {
    get on() {
      return on;
    },
    get delayMs() {
      return delayMs;
    },
    set(want) {
      on = Boolean(want);
      if (!graph && !on && delayMs <= 0) return; // never feed Web Audio just to play the sound as it is
      if (!ensureGraph()) {
        on = false; // this element can't feed Web Audio (another graph has it): played as it is
        return;
      }
      route();
    },
    setDelay(ms) {
      delayMs = clampAudioDelayMs(ms);
      if (!graph && !on && delayMs <= 0) return delayMs;
      if (!ensureGraph()) return delayMs;
      route();
      return delayMs;
    },
    /** After the browser blocked sound until a click: wake the context so the element is heard. */
    wake() {
      if (graph && graph.ctx.state === 'suspended') Promise.resolve(graph.ctx.resume()).catch(() => {});
    },
    destroy() {
      if (graph) Promise.resolve(graph.ctx.close()).catch(() => {});
      graph = null;
    },
  };
}
