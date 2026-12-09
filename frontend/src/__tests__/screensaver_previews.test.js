import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../management-dom.js', () => ({ onManagementDom: vi.fn() }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn((_t, _m, yes) => yes()) }));
const runArt = vi.fn(() => vi.fn());
vi.mock('../components/screensaver-art.js', () => ({
  RENDERERS: { matrix_rain: 1, aurora: 1, blank: 1 },
  SPEEDS: { min: 0.25, max: 3, normal: 1 },
  AMOUNTS: { min: 0.25, max: 2, normal: 1 },
  runArt,
}));

async function fresh() {
  vi.resetModules();
  return import('../components/screensaver.js');
}

function pane() {
  document.body.innerHTML = `
    <div class="screensaver-style-card" data-mode="matrix_rain"></div>
    <div class="screensaver-style-card" data-mode="aurora"></div>
    <div class="screensaver-style-card" data-mode="gone"></div>
    <input type="range" id="screensaver-speed"><input type="range" id="screensaver-amount">
    <button id="screensaver-reset-btn"></button>`;
}

describe('screen saver previews and controls', () => {
  beforeEach(() => {
    runArt.mockClear();
    localStorage.clear();
  });

  it('draws a preview on each card it knows, while the cards are on screen', async () => {
    let watch = null;
    const seen = [];
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(cb) {
          watch = cb;
        }
        observe(el) {
          seen.push(el);
        }
      }
    );
    pane();
    const m = await fresh();
    m.initScreensaverSettingsControls();
    const cards = [...document.querySelectorAll('.screensaver-style-card')];
    expect(seen).toEqual(cards);
    watch(cards.map((target) => ({ target, isIntersecting: true })));
    expect(runArt.mock.calls.map((c) => c[1])).toEqual(['matrix_rain', 'aurora']); // "gone" has no drawing
    expect(cards[0].querySelector('canvas.ss-preview')).not.toBeNull();
    const stop = runArt.mock.results[0].value;
    watch([{ target: cards[0], isIntersecting: false }]);
    expect(stop).toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it('the sliders set speed and amount, kept, and the previews follow; reset puts them back', async () => {
    vi.stubGlobal('IntersectionObserver', undefined);
    pane();
    const m = await fresh();
    m.initScreensaverSettingsControls();
    const calls = runArt.mock.calls.length;
    const speed = /** @type {HTMLInputElement} */ (document.getElementById('screensaver-speed'));
    speed.value = '2.5';
    speed.dispatchEvent(new Event('input'));
    expect(m.getScreensaverSettings().speed).toBe(2.5);
    expect(localStorage.getItem('kiboto_screensaver_speed')).toBe('2.5');
    expect(runArt.mock.calls.length).toBeGreaterThan(calls);
    expect(runArt.mock.calls.at(-1)[2]).toMatchObject({ speed: 2.5, amount: 1 });
    const amount = /** @type {HTMLInputElement} */ (document.getElementById('screensaver-amount'));
    amount.value = '9';
    amount.dispatchEvent(new Event('input'));
    expect(m.getScreensaverSettings().amount).toBe(2); // held to its range
    m.applyScreensaverMotion('abc', undefined, false);
    expect(m.getScreensaverSettings().speed).toBe(2.5); // nonsense is ignored
    document.getElementById('screensaver-reset-btn').click();
    expect(m.getScreensaverSettings()).toMatchObject({ speed: 1, amount: 1 });
    expect(speed.value).toBe('1');
    vi.unstubAllGlobals();
  });

  it('a kept speed and amount come back at the next start', async () => {
    localStorage.setItem('kiboto_screensaver_speed', '0.5');
    localStorage.setItem('kiboto_screensaver_amount', '1.5');
    localStorage.setItem('kiboto_screensaver_mode', 'aurora');
    const m = await fresh();
    m.initScreensaverSystem();
    expect(m.getScreensaverSettings()).toMatchObject({ speed: 0.5, amount: 1.5, mode: 'aurora' });
  });
});
