/** Wave 1 tests: Cinema player (chapters, aspect Fit/Fill, touch double-tap seek pill, audio sync DelayNode)
 *  and Quick Look (mixed-folder stepping, OCR copy, CSV table, JSON tree, zero-extract archive list). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const { api } = await import('../api.js');
const { renderMediaPlayer } = await import('../components/player/player.js');
const { createNight, clampAudioDelayMs } = await import('../components/player/night.js');
const { openFilePreviewModal, closeFilePreviewModal } = await import('../components/file-preview-modal.js');

const tick = () => new Promise((r) => setTimeout(r, 0));

describe('Cinema / Player Wave 1 controls', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="host"></div>';
    localStorage.clear();
    vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockReturnValue('probably');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('clamps audio delay and wires WebAudio DelayNode alongside Night mode', () => {
    expect(clampAudioDelayMs(1500)).toBe(1000);
    expect(clampAudioDelayMs(-900)).toBe(0);
    expect(clampAudioDelayMs(150)).toBe(150);

    const delayNode = { delayTime: { value: 0 }, connect: vi.fn() };
    const comp = {
      threshold: { value: 0 },
      knee: { value: 0 },
      ratio: { value: 0 },
      attack: { value: 0 },
      release: { value: 0 },
      connect: vi.fn(),
    };
    const gain = { gain: { value: 1 }, connect: vi.fn(), disconnect: vi.fn() };
    const source = { connect: vi.fn(), disconnect: vi.fn() };
    class FakeAC {
      state = 'running';
      destination = { kind: 'dest' };
      createMediaElementSource = () => source;
      createDynamicsCompressor = () => comp;
      createGain = () => gain;
      createDelay = () => delayNode;
      close = vi.fn();
    }
    const video = document.createElement('video');
    const chain = createNight(video, FakeAC);
    expect(chain).not.toBeNull();
    expect(chain?.setDelay(250)).toBe(250);
    expect(delayNode.delayTime.value).toBeCloseTo(0.25);
    expect(source.connect).toHaveBeenCalledWith(delayNode);
    chain?.set(true);
    expect(gain.connect).toHaveBeenCalledWith(delayNode);
    chain?.setDelay(0);
    expect(delayNode.delayTime.value).toBe(0);
    chain?.destroy();
  });

  it('shows Chapters popover, Fit/Fill aspect toggle, Audio sync menu, and directional double-tap seek pill', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.includes('/api/fs/media/info')) {
        return {
          container: 'mov,mp4,m4a,3gp,3g2,mj2',
          duration: 300,
          video: { codec: 'h264', width: 1920, height: 1080 },
          audio: { codec: 'aac', channels: 2 },
          audio_streams: [{ index: 1, codec: 'aac', channels: 2, language: 'eng', default: true, browser_ok: true }],
          chapters: [
            { title: 'Opening', start: 0, end: 60 },
            { title: 'Act Two', start: 60, end: 200 },
          ],
        };
      }
      return {};
    });
    vi.spyOn(api, 'put').mockResolvedValue({});

    const host = /** @type {HTMLElement} */ (document.getElementById('host'));
    const ctrl = await renderMediaPlayer(host, {
      path: '/mnt/user/Videos/movie.mp4',
      name: 'movie.mp4',
      kind: 'video',
      res: { size: 1024 },
      metaEl: null,
      gallery: [],
      index: 0,
      sizeText: (b) => `${b} B`,
      stale: () => false,
      navigate: vi.fn(),
      openIndex: vi.fn(),
      openPath: vi.fn(),
      download: vi.fn(),
      addGalleryNav: vi.fn(),
    });
    expect(ctrl).not.toBeNull();
    const root = /** @type {HTMLElement} */ (host.querySelector('#quicklook-video-container'));
    const video = /** @type {HTMLVideoElement} */ (host.querySelector('video'));

    // Chapters button visible -> click opens chapter list -> click chapter jumps
    const chBtn = /** @type {HTMLButtonElement} */ (root.querySelector('#kbp-chapters-btn'));
    expect(chBtn.hidden).toBe(false);
    chBtn.click();
    const items = [...root.querySelectorAll('.kbp-menu-item')];
    expect(items.length).toBe(2);
    expect(items[1].textContent).toContain('Act Two');
    /** @type {HTMLElement} */ (items[1]).click();
    expect(video.currentTime).toBe(60);

    // Aspect Fit/Fill toggle
    const aspectBtn = /** @type {HTMLButtonElement} */ (root.querySelector('#kbp-aspect-btn'));
    expect(root.classList.contains('is-fill')).toBe(false);
    aspectBtn.click();
    expect(root.classList.contains('is-fill')).toBe(true);
    expect(aspectBtn.getAttribute('aria-pressed')).toBe('true');
    aspectBtn.click();
    expect(root.classList.contains('is-fill')).toBe(false);

    // Audio sync inside audio menu (honest non-negative 0..1000 ms; earlier disabled with title at 0 ms)
    const audioBtn = /** @type {HTMLButtonElement} */ (root.querySelector('#kbp-audio-btn'));
    audioBtn.click();
    const earlier0 = /** @type {HTMLButtonElement | null} */ (root.querySelector('[data-key="async-earlier"]'));
    expect(earlier0?.disabled).toBe(true);
    expect(earlier0?.getAttribute('title')).toContain('0 ms');
    const later = /** @type {HTMLElement | null} */ (root.querySelector('[data-key="async-later"]'));
    expect(later).not.toBeNull();
    later?.click();
    const earlier50 = /** @type {HTMLButtonElement | null} */ (root.querySelector('[data-key="async-earlier"]'));
    expect(earlier50?.disabled).toBe(false);
    expect(root.querySelector('[data-key="async-zero"]')).not.toBeNull();
    /** @type {HTMLElement | null} */ (root.querySelector('[data-key="async-zero"]'))?.click();
    expect(root.querySelector('[data-key="async-zero"]')).toBeNull();
    expect(/** @type {HTMLButtonElement | null} */ (root.querySelector('[data-key="async-earlier"]'))?.disabled).toBe(
      true
    );

    // Touch double-tap right third seeks +10s with right-side pill, left third seeks -10s with left-side pill
    video.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({
        left: 0,
        top: 0,
        width: 300,
        height: 200,
        right: 300,
        bottom: 200,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      });
    const tap = (x) => {
      const pd = new Event('pointerdown', { bubbles: true });
      Object.assign(pd, { pointerType: 'touch', clientX: x, clientY: 100 });
      video.dispatchEvent(pd);
      const pu = new Event('pointerup', { bubbles: true });
      Object.assign(pu, { pointerType: 'touch', clientX: x, clientY: 100 });
      video.dispatchEvent(pu);
    };
    tap(270);
    tap(270);
    expect(video.currentTime).toBe(70);
    const pill = /** @type {HTMLElement} */ (root.querySelector('#kbp-seek-pill'));
    expect(pill.hidden).toBe(false);
    expect(pill.dataset.side).toBe('right');
    expect(pill.textContent).toBe('+10s');

    tap(30);
    tap(30);
    expect(video.currentTime).toBe(60);
    expect(pill.dataset.side).toBe('left');
    expect(pill.textContent).toBe('−10s');

    ctrl?.destroy();
  });
});

describe('Quick Look Wave 1: mixed-folder stepping, OCR copy, CSV/JSON/archive previews', () => {
  beforeEach(() => {
    Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
  });

  afterEach(() => {
    closeFilePreviewModal({ immediate: true });
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('steps across mixed folder types, renders CSV table, JSON tree, Archive list, and copies OCR text', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({});
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.startsWith('/api/preview/archive-list')) {
        return {
          status: 'ok',
          format: 'zip',
          total_entries: 2,
          truncated: false,
          entries: [
            { name: 'docs/', size: 0, is_dir: true },
            { name: 'docs/plan.txt', size: 2048, is_dir: false },
          ],
        };
      }
      if (url.includes('data.csv')) {
        return {
          status: 'ok',
          type: 'text',
          content: 'a,b\n1,2',
          lines_count: 2,
          size: 10,
          ocr_text: 'Detected invoice #42',
        };
      }
      if (url.includes('cfg.json')) {
        return { status: 'ok', type: 'text', content: '{"hello":"world","n":5}', lines_count: 1, size: 22 };
      }
      if (url.includes('pack.zip')) {
        return { status: 'ok', type: 'hex', hex_dump: ['50 4b'], size: 512 };
      }
      return { status: 'ok', type: 'text', content: 'hi', lines_count: 1, size: 2 };
    });

    const mixed = [
      { path: '/mnt/user/Docs/data.csv', name: 'data.csv' },
      { path: '/mnt/user/Docs/cfg.json', name: 'cfg.json' },
      { path: '/mnt/user/Docs/pack.zip', name: 'pack.zip' },
    ];
    await openFilePreviewModal(mixed[0].path, mixed[0].name, null, mixed);

    // CSV rendered as table + OCR copy button shown
    expect(document.querySelector('table.ql-data-table')).not.toBeNull();
    const ocrBtn = /** @type {HTMLButtonElement} */ (document.querySelector('#ql-copy-ocr-btn'));
    expect(ocrBtn.hidden).toBe(false);
    ocrBtn.click();
    await tick();
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Detected invoice #42');

    // Step right -> JSON collapsible tree (and OCR button hidden again)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    await tick();
    expect(document.querySelector('.ql-json-tree')).not.toBeNull();
    expect(ocrBtn.hidden).toBe(true);

    // Step right -> Archive listing table without extracting
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    await tick();
    await tick();
    expect(document.querySelector('.ql-arch-name')?.textContent).toContain('docs/');
    expect(document.querySelector('#quicklook-body')?.textContent).toContain('docs/plan.txt');
  });
});
