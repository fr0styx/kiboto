// vidcv-e: HDR films are converted (tone mapped by the NAS) for screens that don't report HDR, and
// Video settings' "Use the graphics chip" (videos-gpu.js): off by default, a test clip before it turns
// on, a line that says what the chip does or why it stays off.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { canPlayHere, compatMode, convertedPlan, playReasons, screenShowsHdr } from '../components/media-support.js';
import { choosePlan, whyLines } from '../components/player/plan.js';
import { bindGpu, gpuBlocked, gpuHtml, gpuLine } from '../components/videos/videos-gpu.js';
import { loadSettings, sectionsFor } from '../components/videos/videos-settings.js';

const browser = (types) => ({ canPlayType: (ty) => (types.some((x) => ty.includes(x)) ? 'probably' : '') });
const SAFARI = browser(['avc1', 'hvc1.1', 'hvc1.2.4.L153.B0', 'mp4a']);
const HDR_FILM = {
  container: 'mov,mp4',
  duration: 5400,
  video: { codec: 'hevc', bit_depth: 10, hdr: true, width: 3840, height: 2160 },
  audio: { codec: 'aac' },
};
const SDR_FILM = { ...HDR_FILM, video: { ...HDR_FILM.video, hdr: false } };
const screen = (high) => ({ matchMedia: (q) => ({ matches: high && q === '(dynamic-range: high)' }) });

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

describe('HDR films on screens without HDR', () => {
  it('reads the screen from CSS dynamic-range, and a browser that cannot say counts as no HDR', () => {
    expect(screenShowsHdr(screen(true))).toBe(true);
    expect(screenShowsHdr(screen(false))).toBe(false);
    expect(screenShowsHdr({})).toBe(false);
    expect(screenShowsHdr(null)).toBe(false);
    expect(
      screenShowsHdr({
        matchMedia: () => {
          throw new Error('no');
        },
      })
    ).toBe(false);
  });

  it('an HDR film the browser plays is converted (picture and all) for a screen without HDR only', () => {
    expect(playReasons(HDR_FILM, 'a.mp4', SAFARI, 'safari', false)).toEqual([{ kind: 'hdr' }]);
    expect(compatMode(HDR_FILM, SAFARI, false)).toBe('full');
    expect(canPlayHere(HDR_FILM, 'a.mp4', SAFARI, 'safari', false)).toBe(false);
    expect(playReasons(HDR_FILM, 'a.mp4', SAFARI, 'safari', true)).toEqual([]);
    expect(compatMode(HDR_FILM, SAFARI, true)).toBe('copy');
    expect(playReasons(SDR_FILM, 'a.mp4', SAFARI, 'safari', false)).toEqual([]);
    // a browser that can't play the picture at all says so instead: the conversion tone maps either way
    expect(playReasons(HDR_FILM, 'a.mp4', browser(['avc1', 'mp4a']), 'chromium', false)).toEqual([
      { kind: 'video', codec: 'hevc' },
    ]);
  });

  it('the player plans a full conversion and says why, from the screen it runs on', () => {
    vi.stubGlobal('matchMedia', screen(false).matchMedia);
    const plan = choosePlan(HDR_FILM, 'a.mp4', '/a.mp4', {}, SAFARI, 'safari');
    expect(plan.kind).not.toBe('direct');
    expect(plan.mode).toBe('full');
    expect(whyLines(plan.reasons)).toEqual([
      'This is an HDR video. The NAS converts its colours for screens without HDR.',
    ]);
    expect(convertedPlan(HDR_FILM, '/a.mp4', SAFARI).mode).toBe('full');
    vi.stubGlobal('matchMedia', screen(true).matchMedia);
    expect(choosePlan(HDR_FILM, 'a.mp4', '/a.mp4', {}, SAFARI, 'safari').kind).toBe('direct');
  });
});

const CHIP = { present: true, drivers: ['iHD'] };
const state = (over = {}) => ({
  on: false,
  decode: false,
  encode: false,
  reason: '',
  detail: '',
  tested_at: null,
  testing: false,
  chip: CHIP,
  forced_off: false,
  ...over,
});

describe('Use the graphics chip', () => {
  it('says what the chip does, or why it stays off', () => {
    expect(gpuLine(null)).toBe('');
    expect(gpuLine(state())).toBe('Off. Videos are converted on the processor.');
    expect(gpuLine(state({ testing: true }))).toBe('Testing a 5-second clip on the graphics chip…');
    expect(gpuLine(state({ on: true, decode: true, encode: true }))).toBe(
      'On: the graphics chip decodes and converts videos.'
    );
    expect(gpuLine(state({ on: true, decode: true }))).toContain('converting stays on the processor');
    expect(gpuLine(state({ on: true, encode: true }))).toContain('decoding stays on the processor');
    expect(gpuLine(state({ reason: 'failed', detail: 'decoding: 0 of 125 frames came out' }))).toBe(
      'The test clip did not pass, so videos stay on the processor. decoding: 0 of 125 frames came out'
    );
    expect(gpuLine(state({ reason: 'too_slow' }))).toContain('over a minute');
    expect(gpuLine(state({ reason: 'crashed' }))).toContain('stopped Kiboto');
    expect(gpuLine(state({ reason: 'stopped', detail: 'device lost' }))).toBe(
      'Turned off after an error while converting. device lost'
    );
    expect(gpuLine(state({ chip: { present: false, drivers: [] }, reason: 'no_chip' }))).toBe(
      'No graphics chip is passed to Kiboto.'
    );
  });

  it('the switch is off by default and can only be used with a chip, saying why not', () => {
    document.body.innerHTML = String(gpuHtml(state()));
    const box = /** @type {HTMLInputElement} */ (document.querySelector('[data-vgpu-on]'));
    expect(box.checked).toBe(false);
    expect(box.disabled).toBe(false);
    for (const g of [state({ chip: { present: false, drivers: [] } }), state({ forced_off: true })]) {
      document.body.innerHTML = String(gpuHtml(g));
      const el = /** @type {HTMLInputElement} */ (document.querySelector('[data-vgpu-on]'));
      expect(el.disabled).toBe(true);
      expect(el.closest('label')?.getAttribute('title')).toBe(gpuBlocked(g));
    }
    document.body.innerHTML = String(gpuHtml(state({ testing: true })));
    expect(/** @type {HTMLInputElement} */ (document.querySelector('[data-vgpu-on]')).disabled).toBe(true);
    expect(gpuBlocked(null)).toBe('No graphics chip is passed to Kiboto.');
  });

  /** The section as Video settings draws it, bound to a stand-in for PUT /api/videos/gpu. */
  function mount(g, put) {
    document.body.innerHTML = `<div data-vset-body="gpu">${gpuHtml(g)}</div>`;
    return bindGpu({ body: document.body, put });
  }
  const toggle = (on) => {
    const el = /** @type {HTMLInputElement} */ (document.querySelector('[data-vgpu-on]'));
    el.checked = on;
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return el;
  };

  it('turning it on tests the clip first, then shows what passed', async () => {
    let answer = (_v) => {};
    const put = vi.fn(() => new Promise((r) => (answer = r)));
    const bound = mount(state(), put);
    const el = toggle(true);
    expect(put).toHaveBeenCalledWith('/api/videos/gpu', { on: true });
    expect(el.disabled).toBe(true);
    expect(document.querySelector('[data-vgpu-said]')?.textContent).toBe(
      'Testing a 5-second clip on the graphics chip…'
    );
    answer(state({ on: true, decode: true, encode: true }));
    await vi.waitFor(() =>
      expect(document.querySelector('[data-vgpu-said]')?.textContent).toBe(
        'On: the graphics chip decodes and converts videos.'
      )
    );
    const now = /** @type {HTMLInputElement} */ (document.querySelector('[data-vgpu-on]'));
    expect(now.checked).toBe(true);
    expect(document.activeElement).toBe(now);
    bound.destroy();
    toggle(false);
    expect(put).toHaveBeenCalledTimes(1);
  });

  it('a failed test leaves it off with the reason; a refused change puts the switch back', async () => {
    const put = vi.fn(async () => state({ reason: 'failed', detail: 'converting: no encoder' }));
    const first = mount(state(), put);
    toggle(true);
    await vi.waitFor(() => expect(document.querySelector('[data-vgpu-said]')?.textContent).toContain('no encoder'));
    expect(/** @type {HTMLInputElement} */ (document.querySelector('[data-vgpu-on]')).checked).toBe(false);
    const refused = vi.fn(async () => {
      throw new Error('A test of the graphics chip is running already.');
    });
    first.destroy();
    const second = mount(state({ on: true, decode: true }), refused);
    const el = toggle(false);
    await vi.waitFor(() =>
      expect(document.querySelector('[data-vgpu-said]')?.textContent).toBe(
        'Could not change it: A test of the graphics chip is running already.'
      )
    );
    expect(el.checked).toBe(true);
    expect(el.disabled).toBe(false);
    second.destroy();
  });

  it('Test again runs the clip once more while on, or after a failed test; never before a test or while one runs', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-14T16:00:00Z'));
    const at = Math.floor(Date.parse('2026-12-14T14:00:00Z') / 1000);
    const passed = state({ on: true, decode: true, encode: true, tested_at: at });
    const put = vi.fn(async () => passed);
    const bound = mount(passed, put);
    expect(document.querySelector('[data-vgpu-said]')?.textContent).toContain('Test clip passed 2 hours ago.');
    expect(document.querySelector('.vset-state.is-ok')).not.toBeNull();
    const again = /** @type {HTMLElement} */ (document.querySelector('[data-vgpu-test]'));
    expect(again.textContent).toBe('Test again');
    again.click();
    expect(put).toHaveBeenCalledWith('/api/videos/gpu', { on: true });
    expect(again.hasAttribute('disabled')).toBe(true);
    await vi.waitFor(() => expect(document.querySelector('[data-vgpu-test]')).not.toBe(again)); // drawn again
    bound.destroy();
    const has = (g) =>
      (document.body.innerHTML = String(gpuHtml(g))) && Boolean(document.querySelector('[data-vgpu-test]'));
    expect(has(state())).toBe(false);
    expect(has(state({ reason: 'failed' }))).toBe(true);
    expect(has(state({ on: true, testing: true }))).toBe(false);
    expect(has(state({ on: true, forced_off: true }))).toBe(false);
    vi.useRealTimers();
  });

  it('Video settings shows it to administrators in the household group, read without waking a drive', async () => {
    const asked = [];
    const answers = {
      '/api/videos/library': { can_set_online: true, folders: [] },
      '/api/videos/gpu': state(),
    };
    const d = await loadSettings(async (u) => (asked.push(u), answers[u] || null));
    expect(asked).toContain('/api/videos/gpu');
    expect(d.gpu).toEqual(state());
    expect(sectionsFor(d).house.map((s) => s.id)).toContain('gpu');
    asked.length = 0;
    const kid = await loadSettings(async (u) => (asked.push(u), u === '/api/videos/library' ? { folders: [] } : null));
    expect(asked).not.toContain('/api/videos/gpu');
    expect(kid.gpu).toBeNull();
    expect(sectionsFor(kid).house.map((s) => s.id)).not.toContain('gpu');
    const failing = await loadSettings(async (u) => {
      if (u === '/api/videos/gpu') throw new Error('older server');
      return answers[u] || null;
    });
    expect(failing.gpu).toBeNull();
  });
});
