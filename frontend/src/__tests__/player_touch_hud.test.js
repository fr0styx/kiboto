// The player's controls on a touch screen: a tap brings them back while a film plays, even though the
// browser follows the tap with a mousemove for older pages; a mouse still shows them by hovering.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { openInViewer, closeFilePreviewModal } = await import('../components/file-preview-modal.js');

const PATH = '/mnt/user/Media/clip.mp4';
const INFO = {
  container: 'mov,mp4,m4a,3gp,3g2,mj2',
  duration: 20,
  video: { codec: 'h264', width: 1280, height: 720 },
  audio: { codec: 'aac', channels: 2 },
  audio_streams: [{ index: 1, codec: 'aac', language: 'eng', channels: 2, default: true, browser_ok: true }],
  subtitle_streams: [],
  sidecar_subtitles: [],
  chapters: [],
  converted: { copy: false, full: false },
};

function pointer(type, el, pointerType, x = 200, y = 300) {
  const e = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperties(e, { pointerType: { value: pointerType }, clientX: { value: x }, clientY: { value: y } });
  el.dispatchEvent(e);
}
const later = () => new Promise((r) => setTimeout(r, 20));

async function openPlaying() {
  vi.spyOn(api, 'put').mockResolvedValue({});
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/fs/preview?')) return { status: 'ok', type: 'media', ext: '.mp4', size: 4096 };
    if (url.startsWith('/api/fs/media/info')) return INFO;
    if (url.startsWith('/api/media/progress')) return { position: 0, duration: 20, finished: false };
    if (url.startsWith('/api/media/next')) return { path: null };
    if (url.startsWith('/api/browse')) return { dirs: [] };
    throw Object.assign(new Error('not here'), { status: 404 });
  });
  await openInViewer(PATH, 'clip.mp4', null, [{ path: PATH, name: 'clip.mp4' }]);
  const root = document.querySelector('#quicklook-video-container');
  const video = /** @type {HTMLVideoElement} */ (root.querySelector('video'));
  Object.defineProperty(video, 'paused', { configurable: true, get: () => false });
  video.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 0, top: 0, width: 400, height: 700, right: 400, bottom: 700 });
  return { root, video };
}

describe('player controls on a touch screen', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => '',
    }));
  });
  afterEach(() => {
    closeFilePreviewModal();
    vi.restoreAllMocks();
  });

  it('a tap shows the hidden controls although the browser follows it with a mousemove', async () => {
    const { root, video } = await openPlaying();
    root.classList.add('hud-hidden');
    pointer('pointerdown', video, 'touch');
    pointer('pointerup', video, 'touch');
    video.dispatchEvent(new MouseEvent('mousemove', { bubbles: true })); // the browser's compatibility event
    await later();
    expect(root.classList.contains('hud-hidden')).toBe(false);
    // a second tap hides them again while the film plays
    pointer('pointerdown', video, 'touch');
    pointer('pointerup', video, 'touch');
    video.dispatchEvent(new MouseEvent('mousemove', { bubbles: true }));
    await later();
    expect(root.classList.contains('hud-hidden')).toBe(true);
  });

  it('after a tap the controls stay up 5 s; after a mouse move 2.8 s', async () => {
    const { root, video } = await openPlaying();
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      root.classList.add('hud-hidden');
      pointer('pointerdown', video, 'touch');
      pointer('pointerup', video, 'touch');
      vi.advanceTimersByTime(10);
      expect(root.classList.contains('hud-hidden')).toBe(false);
      vi.advanceTimersByTime(4000);
      expect(root.classList.contains('hud-hidden')).toBe(false);
      vi.advanceTimersByTime(1100);
      expect(root.classList.contains('hud-hidden')).toBe(true);
      pointer('pointerdown', video, 'mouse');
      pointer('pointermove', video, 'mouse');
      vi.advanceTimersByTime(2900);
      expect(root.classList.contains('hud-hidden')).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('a finger leaving the picture does not hide the controls; a mouse moving shows them and leaving hides them', async () => {
    const { root, video } = await openPlaying();
    root.classList.remove('hud-hidden');
    pointer('pointerleave', root, 'touch');
    expect(root.classList.contains('hud-hidden')).toBe(false);
    root.classList.add('hud-hidden');
    pointer('pointermove', video, 'touch');
    expect(root.classList.contains('hud-hidden')).toBe(true);
    pointer('pointermove', video, 'mouse');
    expect(root.classList.contains('hud-hidden')).toBe(false);
    pointer('pointerleave', root, 'mouse');
    expect(root.classList.contains('hud-hidden')).toBe(true);
  });
});
