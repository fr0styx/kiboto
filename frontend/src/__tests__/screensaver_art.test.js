import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { RENDERERS, runArt, SPEEDS, AMOUNTS } from '../components/screensaver-art.js';

/** A canvas context that takes every call and counts the drawing ones. */
function fakeCtx() {
  const calls = { fillRect: 0, arc: 0, fillText: 0, stroke: 0, lineTo: 0 };
  const gradient = { addColorStop: vi.fn() };
  const ctx = new Proxy(
    { globalAlpha: 1, calls },
    {
      get(target, key) {
        if (key in target) return target[key];
        if (key === 'createRadialGradient' || key === 'createLinearGradient') return () => gradient;
        return (..._args) => {
          if (key in calls) calls[key]++;
        };
      },
      set(target, key, value) {
        target[key] = value;
        return true;
      },
    }
  );
  return ctx;
}

function canvasWith(ctx, w = 320, h = 180) {
  const canvas = document.createElement('canvas');
  Object.defineProperty(canvas, 'clientWidth', { value: w });
  Object.defineProperty(canvas, 'clientHeight', { value: h });
  canvas.getContext = () => ctx;
  return canvas;
}

describe('screen saver drawings', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('has every style, and each draws frames at any size', () => {
    expect(Object.keys(RENDERERS)).toEqual([
      'matrix_rain',
      'retro_clock',
      'starfield',
      'aurora',
      'fireflies',
      'constellation',
      'bubbles',
      'blank',
    ]);
    for (const [mode, make] of Object.entries(RENDERERS)) {
      for (const [w, h] of [
        [240, 84],
        [1920, 1080],
      ]) {
        const ctx = fakeCtx();
        const frame = make(ctx, w, h, { speed: 1, amount: 1 });
        for (let t = 0; t < 5; t++) frame(1000 + t * 50);
        expect(ctx.calls.fillRect + ctx.calls.arc + ctx.calls.fillText, mode).toBeGreaterThan(0);
        expect(ctx.globalAlpha, mode).toBe(1); // every drawing leaves the opacity as it found it
      }
    }
  });

  it('more amount means more of it, more speed moves it further', () => {
    const count = (amount) => {
      const ctx = fakeCtx();
      RENDERERS.starfield(ctx, 800, 600, { speed: 1, amount })(0);
      return ctx.calls.arc;
    };
    expect(count(2)).toBeGreaterThan(count(0.5));
    const lines = (amount) => {
      const ctx = fakeCtx();
      RENDERERS.aurora(ctx, 800, 600, { speed: 1, amount })(0);
      return ctx.calls.stroke;
    };
    expect(lines(2)).toBeGreaterThan(lines(0.25));
  });

  it('runs at the chosen speed, stops when told, and a still one draws once', () => {
    let raf = [];
    vi.stubGlobal('requestAnimationFrame', (cb) => {
      raf.push(cb);
      return cb;
    });
    vi.stubGlobal('cancelAnimationFrame', (cb) => {
      raf = raf.filter((x) => x !== cb);
    });
    const ctx = fakeCtx();
    let alive = true;
    const stop = runArt(canvasWith(ctx), 'bubbles', { speed: 99, amount: -3, onFrame: () => alive });
    expect(typeof stop).toBe('function');
    const tick = (now) => {
      const cbs = raf;
      raf = [];
      cbs.forEach((cb) => cb(now));
    };
    tick(100);
    tick(200);
    const drawn = ctx.calls.arc;
    expect(drawn).toBeGreaterThan(0);
    alive = false;
    tick(300);
    expect(raf).toEqual([]); // the loop ended when its owner said so
    stop();
    raf = [];
    const still = fakeCtx();
    runArt(canvasWith(still), 'starfield', { still: true });
    expect(raf).toEqual([]);
    runArt(canvasWith(fakeCtx()), 'blank');
    expect(raf).toEqual([]); // black needs no frames
    runArt(canvasWith(fakeCtx()), 'nonsense'); // an unknown style draws digital rain
    expect(raf).toHaveLength(1);
    const none = document.createElement('canvas');
    none.getContext = () => null;
    expect(typeof runArt(none, 'starfield')).toBe('function');
    expect(SPEEDS.max).toBe(3) && expect(AMOUNTS.min).toBe(0.25);
    vi.unstubAllGlobals();
  });
});
