// Night mode (P3-6): this Kiboto's filters for a conversion, the browser's compressor for a file it
// plays as it is, one remembered switch in the sound menu and Video settings.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { createNight, nightPath, COMPRESSOR } = await import('../components/player/night.js');
const { choosePlan, hlsBody, liveUrl, whyLines } = await import('../components/player/plan.js');
const { forAccount, loadPrefs, savePrefs } = await import('../components/player/prefs.js');
const { openInViewer, closeFilePreviewModal } = await import('../components/file-preview-modal.js');
const { closeMenu } = await import('../components/player/menu.js');

/** A Web Audio stand-in that records how the element is wired. */
function fakeAudio({ state = 'running', refuse = false } = {}) {
  const made = [];
  class Node {
    constructor(name) {
      this.name = name;
      this.to = [];
    }
    connect(n) {
      this.to.push(n.name);
    }
    disconnect() {
      this.to = [];
    }
  }
  class AC {
    constructor() {
      this.state = state;
      this.destination = new Node('speakers');
      this.resume = vi.fn(async () => {
        this.state = 'running';
      });
      this.close = vi.fn(async () => {});
      this.sources = [];
      made.push(this);
    }
    createMediaElementSource(el) {
      if (refuse) throw new Error('InvalidStateError');
      const n = new Node('source');
      n.element = el;
      this.sources.push(n);
      return n;
    }
    createDynamicsCompressor() {
      const n = new Node('compressor');
      for (const k of Object.keys(COMPRESSOR)) n[k] = { value: 0 };
      this.comp = n;
      return n;
    }
    createGain() {
      const n = new Node('gain');
      n.gain = { value: 1 };
      this.gain = n;
      return n;
    }
  }
  return { AC, made };
}

describe('night mode: who does it', () => {
  it('this Kiboto for a conversion, the browser for a file played as it is or a kept copy', () => {
    expect(nightPath({ kind: 'live' })).toBe('nas');
    expect(nightPath({ kind: 'hls' })).toBe('nas');
    expect(nightPath({ kind: 'direct' })).toBe('browser');
    expect(nightPath({ kind: 'file' })).toBe('browser');
    expect(whyLines([{ kind: 'night_nas' }, { kind: 'night_browser' }])).toEqual([
      'Night mode: this Kiboto evens out the sound as it converts it.',
      'Night mode: this browser evens out the sound.',
    ]);
  });

  it('never makes a file convert, and a conversion carries it to this Kiboto', () => {
    const mp4 = { video: { codec: 'h264', width: 640, height: 360 }, audio: { codec: 'aac' }, container: 'mov,mp4' };
    const probe = { canPlayType: (ty) => (/mp4|avc1|mp4a/.test(ty) ? 'probably' : '') };
    expect(choosePlan(mp4, 'a.mp4', '/a.mp4', { night: true }, probe, 'chrome').kind).toBe('direct');
    const dts = { ...mp4, audio: { codec: 'dts' }, duration: 5400, converted: {} };
    const live = choosePlan(dts, 'a.mkv', '/a.mkv', { night: true }, probe, 'chrome');
    expect(live.kind).toBe('live');
    expect(live.opts.night).toBe(true);
    expect(liveUrl('/a.mkv', live.opts)).toContain('&night=1');
    expect(liveUrl('/a.mkv', { ...live.opts, night: false })).not.toContain('night');
    expect(hlsBody('/a.mkv', { night: true })).toEqual({ path: '/a.mkv', night: true });
    expect(hlsBody('/a.mkv', {})).toEqual({ path: '/a.mkv' });
  });
});

describe("night mode: the browser's compressor", () => {
  it('feeds Web Audio only once night mode is on, and off is a straight line to the speakers', () => {
    const { AC, made } = fakeAudio({ state: 'suspended' });
    const media = document.createElement('video');
    const n = createNight(media, AC);
    n.set(false);
    expect(made).toHaveLength(0); // the sound as it is: no Web Audio at all
    n.set(true);
    expect(made).toHaveLength(1);
    const ctx = made[0];
    expect(ctx.sources[0].element).toBe(media);
    expect(ctx.sources[0].to).toEqual(['compressor']);
    expect(ctx.comp.to).toEqual(['gain']);
    expect(ctx.gain.to).toEqual(['speakers']);
    expect(ctx.comp.threshold.value).toBe(COMPRESSOR.threshold);
    expect(ctx.comp.ratio.value).toBe(COMPRESSOR.ratio);
    expect(ctx.resume).toHaveBeenCalled(); // a suspended context would play the film silently
    expect(n.on).toBe(true);
    n.set(false);
    expect(ctx.sources[0].to).toEqual(['speakers']);
    expect(made).toHaveLength(1); // the same graph: an element feeds Web Audio for good
    n.destroy();
    expect(ctx.close).toHaveBeenCalled();
  });

  it('without Web Audio, or when the element is taken, the sound plays as it is', () => {
    expect(createNight(document.createElement('video'), null)).toBeNull();
    const { AC } = fakeAudio({ refuse: true });
    const n = createNight(document.createElement('video'), AC);
    n.set(true);
    expect(n.on).toBe(false);
    n.wake();
    n.destroy();
  });
});

describe('night mode: remembered', () => {
  beforeEach(() => localStorage.clear());

  it('is off until chosen, kept in this browser and sent with the account', () => {
    expect(loadPrefs(localStorage, null).night).toBe(false);
    expect(savePrefs({ night: true }, localStorage, null).night).toBe(true);
    expect(loadPrefs(localStorage, null).night).toBe(true);
    expect(forAccount({ night: 1 }).night).toBe(true);
    expect(forAccount({}).night).toBe(false);
  });

  it('Video settings has the same switch', async () => {
    const set = await import('../components/videos/videos-settings.js');
    const save = vi.fn((p) => p);
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.dataset.vsetPref = 'night';
    box.checked = true;
    expect(set.savePref(box, save)).toEqual({ night: true });
    const page = document.createElement('div');
    page.innerHTML = String(set.playbackHtml({ ...loadPrefs(localStorage, null), night: true }));
    expect(/** @type {HTMLInputElement} */ (page.querySelector('[data-vset-pref="night"]')).checked).toBe(true);
  });
});

const q = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const FILM = '/mnt/user/Films/Film (1999).mkv';
const CONVERTED = {
  container: 'matroska,webm',
  duration: 5400,
  video: { codec: 'h264', width: 1280, height: 720 },
  audio: { codec: 'dts', channels: 6 },
  audio_streams: [{ index: 1, codec: 'dts', language: 'eng', channels: 6, default: true, browser_ok: false }],
  converted: { copy: false, full: false },
};

function mockApi(info) {
  vi.spyOn(api, 'put').mockResolvedValue({});
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/fs/preview?')) return { status: 'ok', type: 'media', ext: '.mkv', size: 4096 };
    if (url.startsWith('/api/fs/media/info')) return info;
    if (url.startsWith('/api/media/progress')) return {};
    if (url.startsWith('/api/media/next')) return { path: null };
    if (url.startsWith('/api/fs/video/converted')) return { status: 'preparing' };
    if (url.startsWith('/api/browse')) return { dirs: [] };
    throw Object.assign(new Error('not here'), { status: 404 });
  });
}

function nightItem() {
  q('#kbp-audio-btn').click();
  return /** @type {HTMLElement} */ (
    [...document.querySelectorAll('.kbp-menu .kbp-menu-item')].find((b) =>
      b.textContent.includes('Quieter loud scenes')
    )
  );
}

describe('night mode in the player', () => {
  /** @type {ReturnType<typeof fakeAudio>} */
  let audio;
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    audio = fakeAudio();
    vi.stubGlobal('AudioContext', audio.AC);
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => '',
    }));
  });
  afterEach(() => {
    closeMenu();
    closeFilePreviewModal();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('a converted film restarts at the same second with this Kiboto doing it, and says so', async () => {
    mockApi(CONVERTED);
    await openInViewer(FILM, 'Film (1999).mkv', null, [{ path: FILM, name: 'Film (1999).mkv' }]);
    const video = q('#quicklook-video-player');
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('/api/fs/stream/compat?'));
    expect(video.getAttribute('src')).not.toContain('night');
    expect(q('#kbp-audio-btn').hidden).toBe(false); // one track, but the menu holds night mode
    const item = nightItem();
    expect(item.getAttribute('aria-checked')).toBe('false');
    item.click();
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('&night=1'));
    expect(JSON.parse(localStorage.getItem('kiboto_player') || '{}').night).toBe(true);
    expect(audio.made).toHaveLength(0); // this Kiboto compresses: the browser leaves the sound alone
    q('#kbp-info-btn').click();
    expect(q('.kbp-info').textContent).toContain('Night mode: this Kiboto evens out the sound as it converts it.');
  });

  it('a file played as it is goes through the browser, without a restart, and the choice is remembered', async () => {
    mockApi({ container: 'mov,mp4', duration: 600, audio: { codec: 'aac', channels: 2 } });
    const PATH = '/mnt/user/Films/Clip.mp4';
    await openInViewer(PATH, 'Clip.mp4', null, [{ path: PATH, name: 'Clip.mp4' }]);
    const video = q('#quicklook-video-player');
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('/api/fs/stream?'));
    const src = video.getAttribute('src');
    nightItem().click();
    expect(video.getAttribute('src')).toBe(src);
    expect(audio.made).toHaveLength(1);
    expect(audio.made[0].sources[0].to).toEqual(['compressor']);
    q('#kbp-info-btn').click();
    expect(q('.kbp-info').textContent).toContain('Night mode: this browser evens out the sound.');
    nightItem().click(); // off again: straight to the speakers
    expect(audio.made[0].sources[0].to).toEqual(['speakers']);
    expect(JSON.parse(localStorage.getItem('kiboto_player') || '{}').night).toBe(false);
    closeMenu();
    closeFilePreviewModal();
    expect(audio.made[0].close).toHaveBeenCalled();
  });

  it('turned on before, a converted film asks this Kiboto for it from the start', async () => {
    savePrefs({ night: true }, localStorage, null);
    mockApi(CONVERTED);
    await openInViewer(FILM, 'Film (1999).mkv', null, [{ path: FILM, name: 'Film (1999).mkv' }]);
    const video = q('#quicklook-video-player');
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('&night=1'));
  });
});
