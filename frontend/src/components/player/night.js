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
export function createNight(media, AC = audioContextClass()) {
  if (!AC) return null;
  /** @type {any} */
  let graph = null;
  let on = false;

  function build() {
    const ctx = new AC();
    const source = ctx.createMediaElementSource(media);
    const comp = ctx.createDynamicsCompressor();
    for (const [k, v] of Object.entries(COMPRESSOR)) comp[k].value = v;
    const gain = ctx.createGain();
    gain.gain.value = MAKEUP;
    comp.connect(gain);
    gain.connect(ctx.destination);
    return { ctx, source, comp };
  }

  function route() {
    if (!graph) return;
    graph.source.disconnect();
    graph.source.connect(on ? graph.comp : graph.ctx.destination);
    // a context made outside a click starts suspended: the element would play silently
    if (graph.ctx.state === 'suspended') Promise.resolve(graph.ctx.resume()).catch(() => {});
  }

  return {
    get on() {
      return on;
    },
    set(want) {
      on = Boolean(want);
      if (!graph && !on) return; // never feed Web Audio just to play the sound as it is
      if (!graph) {
        try {
          graph = build();
        } catch {
          on = false; // this element can't feed Web Audio (another graph has it): played as it is
          return;
        }
      }
      route();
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
