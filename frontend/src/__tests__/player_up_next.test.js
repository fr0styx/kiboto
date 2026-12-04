// The "Up next" countdown at a film's end: a rewind or a play cancels it, a second end does not leave
// the first timer running, and during Watch together it is skipped (the next film would end the
// session). Also: the player tells Watch together when the system paused the film or refused to play it.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { openInViewer, closeFilePreviewModal } = await import('../components/file-preview-modal.js');
const { registerPlayerSlot } = await import('../components/player/slots.js');

const q = (s) => /** @type {any} */ (document.querySelector(s));
const A = '/mnt/user/Films/a.mp4';
const B = '/mnt/user/Films/b.mp4';
const INFO = { container: 'mov,mp4', duration: 60, video: { codec: 'h264', bit_depth: 8 }, audio: { codec: 'aac' } };

let slotPlayer = null;

function mockApi() {
  vi.spyOn(api, 'put').mockResolvedValue({});
  vi.spyOn(api, 'post').mockResolvedValue({});
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/fs/preview?')) return { status: 'ok', type: 'media', ext: '.mp4', size: 4096 };
    if (url.startsWith('/api/fs/media/info')) return INFO;
    if (url.startsWith('/api/media/progress')) return {};
    if (url.startsWith('/api/media/next')) return { path: B, name: 'b.mp4' };
    if (url.startsWith('/api/browse')) return { dirs: [] };
    throw Object.assign(new Error('not here'), { status: 404 });
  });
}

async function open() {
  await openInViewer(A, 'a.mp4', null, [
    { path: A, name: 'a.mp4' },
    { path: B, name: 'b.mp4' },
  ]);
  return q('#quicklook-video-player');
}

async function end(video) {
  video.dispatchEvent(new Event('ended'));
  await vi.waitFor(() => expect(q('.kbp-next').hidden).toBe(false));
}

describe('Up next at the end of a film', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    slotPlayer = null;
    vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockReturnValue('probably');
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => '',
    }));
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    mockApi();
  });
  afterEach(() => {
    vi.useRealTimers();
    closeFilePreviewModal();
    vi.restoreAllMocks();
  });

  it('dragging back to watch again cancels it', async () => {
    const video = await open();
    await end(video);
    expect(q('.kbp-next').textContent).toContain('Plays in 10 s');
    video.dispatchEvent(new Event('seeking'));
    expect(q('.kbp-next').hidden).toBe(true);
    await vi.waitFor(() => expect(q('.kbp-sr').textContent).toBe('Autoplay cancelled'));
    vi.advanceTimersByTime(11000);
    expect(q('#quicklook-title-text').textContent).toBe('a.mp4');
  });

  it('pressing play cancels it too', async () => {
    const video = await open();
    await end(video);
    video.dispatchEvent(new Event('play'));
    expect(q('.kbp-next').hidden).toBe(true);
    vi.advanceTimersByTime(11000);
    expect(q('#quicklook-title-text').textContent).toBe('a.mp4');
  });

  it('a second end restarts the count with one timer only', async () => {
    const video = await open();
    await end(video);
    vi.advanceTimersByTime(5000);
    await end(video);
    vi.advanceTimersByTime(6000); // the first count would have reached 0 here
    expect(q('#quicklook-title-text').textContent).toBe('a.mp4');
    expect(q('.kbp-next .kbp-card-count').textContent).toBe('Plays in 4 s');
    vi.advanceTimersByTime(4000);
    await vi.waitFor(() => expect(q('#quicklook-title-text').textContent).toBe('b.mp4'));
  });

  it('a seek while the next film is still being looked up starts no count', async () => {
    let answer;
    const video = await open();
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/media/next')) return new Promise((r) => (answer = r));
      return {};
    });
    video.dispatchEvent(new Event('ended'));
    await vi.waitFor(() => expect(answer).toBeTypeOf('function'));
    video.dispatchEvent(new Event('seeking'));
    answer({ path: B, name: 'b.mp4' });
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    expect(q('.kbp-next').hidden).toBe(true);
  });

  it('is skipped during Watch together', async () => {
    const video = await open();
    q('#quicklook-video-container').dataset.together = 'on';
    video.dispatchEvent(new Event('ended'));
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).not.toHaveBeenCalledWith(expect.stringContaining('/api/media/next'));
    expect(q('.kbp-next').hidden).toBe(true);
  });
});

describe('the player tells Watch together what really plays', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockReturnValue('probably');
    mockApi();
  });
  afterEach(() => {
    closeFilePreviewModal();
    vi.restoreAllMocks();
  });

  it('a system pause (a call, a locked phone) reads as not playing; a play from the lock screen as playing', async () => {
    await open(); // the player's modules are loaded now, their own slot fillers with them
    closeFilePreviewModal();
    const undo = registerPlayerSlot('together', (_slot, player) => {
      slotPlayer = player;
    });
    const video = await open();
    undo();
    expect(slotPlayer.playing()).toBe(true);
    video.dispatchEvent(new Event('pause'));
    expect(slotPlayer.playing()).toBe(false);
    expect(q('#quicklook-video-container').classList.contains('is-playing')).toBe(false);
    video.dispatchEvent(new Event('play'));
    expect(slotPlayer.playing()).toBe(true);
  });

  it('a play the browser refuses reads as not playing; a play cut short by a new source still plays', async () => {
    await open();
    closeFilePreviewModal();
    const undo = registerPlayerSlot('together', (_slot, player) => {
      slotPlayer = player;
    });
    const video = await open();
    undo();
    video.dispatchEvent(new Event('pause'));
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play');
    play.mockImplementation(() => Promise.reject(Object.assign(new Error('cut'), { name: 'AbortError' })));
    slotPlayer.play();
    await new Promise((r) => setTimeout(r, 0));
    expect(slotPlayer.playing()).toBe(true);
    play.mockImplementation(() => Promise.reject(Object.assign(new Error('no'), { name: 'NotAllowedError' })));
    slotPlayer.play();
    await vi.waitFor(() => expect(slotPlayer.playing()).toBe(false));
    expect(q('#quicklook-video-container').classList.contains('is-playing')).toBe(false);
  });
});
