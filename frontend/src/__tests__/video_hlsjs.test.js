// HLS in browsers without HLS of their own (Chromium, Firefox): the plan picks hls.js only when the
// NAS converts the picture anyway, the player loads it then, starts it at the right second, makes an
// ended session again once and otherwise falls back to the live stream; the vendored library is the
// pinned one and loads without anything from outside.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const engine = vi.hoisted(() => ({ calls: [], made: [], fail: null }));
vi.mock('../components/player/hls-engine.js', () => ({
  playHls: vi.fn(async (media, src, opts) => {
    if (engine.fail) throw engine.fail;
    media.setAttribute('src', 'blob:http://localhost/ms'); // hls.js plays a MediaSource of its own
    const made = { media, src, opts, destroy: vi.fn(), recover: vi.fn(() => false) };
    engine.made.push(made);
    return made;
  }),
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));

const { api } = await import('../api.js');
const { openInViewer, closeFilePreviewModal } = await import('../components/file-preview-modal.js');
const { closeMenu } = await import('../components/player/menu.js');
const { choosePlan, hlsEngine, mseHls } = await import('../components/player/plan.js');
const real = await vi.importActual('../components/player/hls-engine.js');

const q = (s) => document.querySelector(s);
const PATH = '/mnt/user/Films/Film (1999).mkv';
const NAME = 'Film (1999).mkv';
const CHROME_UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36';

const browser = (types) => ({ canPlayType: (ty) => (types.some((x) => ty.includes(x)) ? 'probably' : '') });
const CHROME = browser(['avc1', 'mp4a', 'opus']);
const SAFARI = browser(['avc1', 'mp4a', 'mpegurl']);
const MSE = { isTypeSupported: (ty) => /avc1/.test(ty) && /mp4a/.test(ty) };

const INFO = {
  container: 'matroska,webm',
  duration: 5400,
  hls: true,
  video: { codec: 'hevc', width: 3840, height: 2160, bit_depth: 10 },
  audio: { codec: 'dts', channels: 6 },
  audio_streams: [],
  subtitle_streams: [],
  sidecar_subtitles: [],
  chapters: [],
  details: { title: 'Film', year: 1999 },
  converted: { copy: false, full: false },
};

describe('which browsers play HLS through hls.js', () => {
  it('hls.js only where the browser has no HLS of its own but Media Source Extensions with H.264', () => {
    expect(hlsEngine(SAFARI, MSE)).toBe('native');
    expect(hlsEngine(CHROME, MSE)).toBe('hlsjs');
    expect(hlsEngine(CHROME, null)).toBeNull();
    expect(mseHls({ isTypeSupported: () => false })).toBe(false);
    expect(
      mseHls({
        isTypeSupported: () => {
          throw new Error('no');
        },
      })
    ).toBe(false);
  });

  it('a film whose picture is converted plays as HLS through hls.js; a sound-only conversion stays live', () => {
    const p = choosePlan(INFO, NAME, PATH, {}, CHROME, 'chromium', MSE);
    expect(p).toMatchObject({ kind: 'hls', engine: 'hlsjs', mode: 'full' });
    expect(choosePlan(INFO, NAME, PATH, {}, CHROME, 'firefox', MSE).engine).toBe('hlsjs');
    expect(choosePlan(INFO, NAME, PATH, {}, SAFARI, 'safari', MSE).engine).toBe('native');
    // no Media Source Extensions, a person who chose live, or a NAS that offers no HLS: today's live stream
    expect(choosePlan(INFO, NAME, PATH, {}, CHROME, 'chromium', null).kind).toBe('live');
    expect(choosePlan(INFO, NAME, PATH, { live: true }, CHROME, 'chromium', MSE).kind).toBe('live');
    expect(choosePlan({ ...INFO, hls: false }, NAME, PATH, {}, CHROME, 'chromium', MSE).kind).toBe('live');
    // H.264 with DTS sound: only the sound is converted, the picture stays as it is (no HLS)
    const dts = { ...INFO, video: { codec: 'h264', width: 1920, height: 1080, bit_depth: 8 } };
    expect(choosePlan(dts, NAME, PATH, {}, CHROME, 'chromium', MSE)).toMatchObject({ kind: 'live', mode: 'copy' });
    // a file the browser plays as it is never goes near HLS
    const plain = { ...dts, container: 'mov,mp4', audio: { codec: 'aac', channels: 2 } };
    expect(choosePlan(plain, 'a.mp4', '/a.mp4', {}, CHROME, 'chromium', MSE).kind).toBe('direct');
  });
});

describe('the hls.js engine', () => {
  /** A stand-in for hls.js that records what the engine does with it. */
  function fakeHls({ supported = true } = {}) {
    const made = [];
    class Hls {
      static isSupported = () => supported;
      static Events = { ERROR: 'hlsError' };
      static ErrorTypes = { MEDIA_ERROR: 'mediaError', NETWORK_ERROR: 'networkError' };
      constructor(config) {
        this.config = config;
        this.handlers = {};
        this.recoverMediaError = vi.fn();
        this.destroy = vi.fn();
        this.loadSource = vi.fn();
        this.attachMedia = vi.fn();
        made.push(this);
      }
      on(ev, fn) {
        this.handlers[ev] = fn;
      }
      fire(data) {
        this.handlers.hlsError('hlsError', data);
      }
    }
    return { Hls, made };
  }

  beforeEach(() => real.resetHlsJs());

  it('starts at the second asked for, asks only half a minute ahead and needs no worker', async () => {
    const { Hls, made } = fakeHls();
    const media = document.createElement('video');
    const e = await real.playHls(media, '/api/fs/hls/s1/index.m3u8?kv=1.a', { at: 1353, load: async () => Hls });
    const h = made[0];
    expect(h.loadSource).toHaveBeenCalledWith('/api/fs/hls/s1/index.m3u8?kv=1.a');
    expect(h.attachMedia).toHaveBeenCalledWith(media);
    expect(h.config).toMatchObject({ startPosition: 1353, enableWorker: false, maxMaxBufferLength: 60 });
    // the NAS can take 45 s to make a piece on a busy day: hls.js waits longer than that before giving up
    expect(h.config.fragLoadPolicy.default.maxTimeToFirstByteMs).toBeGreaterThan(45_000);
    expect(real.hlsConfig(0).startPosition).toBe(-1);
    e.destroy();
    expect(h.destroy).toHaveBeenCalled();
  });

  it('retries a picture it could not decode once, then reports; a refused piece is reported with its status', async () => {
    const { Hls, made } = fakeHls();
    const onFatal = vi.fn();
    const e = await real.playHls(document.createElement('video'), '/p.m3u8', { onFatal, load: async () => Hls });
    const h = made[0];
    h.fire({ fatal: false, type: 'networkError' });
    h.fire({ fatal: true, type: 'mediaError' });
    expect(h.recoverMediaError).toHaveBeenCalledTimes(1);
    expect(onFatal).not.toHaveBeenCalled();
    expect(e.recover()).toBe(false); // used up
    h.fire({ fatal: true, type: 'mediaError' });
    expect(onFatal).toHaveBeenCalledWith({ status: 0, type: 'mediaError' });
    h.fire({ fatal: true, type: 'networkError', response: { code: 404 } });
    expect(onFatal).toHaveBeenCalledTimes(1); // once only

    const second = fakeHls();
    const onFatal2 = vi.fn();
    await real.playHls(document.createElement('video'), '/p.m3u8', {
      onFatal: onFatal2,
      load: async () => second.Hls,
    });
    // hls.js would keep asking for a piece the NAS no longer has (not fatal to it): the engine stops at once
    second.made[0].fire({ fatal: false, type: 'networkError', response: { code: 404 } });
    expect(onFatal2).toHaveBeenCalledWith({ status: 404, type: 'networkError' });
  });

  it('refuses a browser hls.js cannot play in, and loads the library once (again after a failed load)', async () => {
    const { Hls } = fakeHls({ supported: false });
    await expect(real.playHls(document.createElement('video'), '/p.m3u8', { load: async () => Hls })).rejects.toThrow(
      /cannot play/
    );
    const importer = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ default: Hls });
    await expect(real.loadHlsJs(importer)).rejects.toThrow('offline');
    expect(await real.loadHlsJs(importer)).toBe(Hls);
    expect(await real.loadHlsJs(importer)).toBe(Hls);
    expect(importer).toHaveBeenCalledTimes(2);
  });

  it('the vendored hls.js is the pinned light build and loads with nothing from outside', async () => {
    const Hls = await real.loadHlsJs();
    expect(typeof Hls).toBe('function');
    expect(Hls.version).toBe('1.7.5');
    expect(typeof Hls.isSupported).toBe('function');
    expect(Hls.Events.ERROR).toBe('hlsError');
    expect(Hls.ErrorTypes.MEDIA_ERROR).toBe('mediaError');
  });
});

describe('the player with hls.js', () => {
  let post;
  let del;
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    engine.made.length = 0;
    engine.fail = null;
    vi.stubGlobal('MediaSource', MSE);
    vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockImplementation((ty) =>
      /avc1|mp4a/.test(ty) ? 'probably' : ''
    );
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(CHROME_UA);
    vi.spyOn(api, 'put').mockResolvedValue({});
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/preview?')) return { status: 'ok', type: 'media', ext: '.mkv', size: 4096 };
      if (url.startsWith('/api/fs/media/info')) return INFO;
      if (url.startsWith('/api/media/progress')) return {};
      if (url.startsWith('/api/media/next')) return { path: null };
      if (url.startsWith('/api/browse')) return { dirs: [] };
      throw Object.assign(new Error('not here'), { status: 404 });
    });
    let n = 0;
    post = vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (url !== '/api/fs/hls') return {};
      n += 1;
      return { session: `s${n}`, playlist_url: `/api/fs/hls/s${n}/index.m3u8`, duration: 5400 };
    });
    del = vi.spyOn(api, 'delete').mockResolvedValue({ status: 'ok' });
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

  const open = () => openInViewer(PATH, NAME, null, [{ path: PATH, name: NAME }]);

  it('plays the session through hls.js, makes an ended one again once, then streams live', async () => {
    await open();
    await vi.waitFor(() => expect(engine.made.length).toBe(1));
    const video = q('#quicklook-video-player');
    expect(post).toHaveBeenCalledWith('/api/fs/hls', { path: PATH });
    expect(engine.made[0]).toMatchObject({ media: video, src: '/api/fs/hls/s1/index.m3u8', opts: { at: 0 } });
    // the NAS dropped the session while the film stood: a new one from the same place
    engine.made[0].opts.onFatal({ status: 404, type: 'networkError' });
    await vi.waitFor(() => expect(engine.made.length).toBe(2));
    expect(engine.made[0].destroy).toHaveBeenCalled();
    expect(del).toHaveBeenCalledWith('/api/fs/hls/s1', {});
    expect(engine.made[1].src).toBe('/api/fs/hls/s2/index.m3u8');
    // the new one fails too: today's live stream
    engine.made[1].opts.onFatal({ status: 404, type: 'networkError' });
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('/api/fs/stream/compat?'));
    expect(engine.made[1].destroy).toHaveBeenCalled();
    expect(del).toHaveBeenLastCalledWith('/api/fs/hls/s2', {});
    expect(engine.made.length).toBe(2);
  });

  it('a picture the browser cannot decode is retried by hls.js before anything else; closing ends it all', async () => {
    await open();
    await vi.waitFor(() => expect(engine.made.length).toBe(1));
    const video = q('#quicklook-video-player');
    engine.made[0].recover.mockReturnValueOnce(true);
    video.dispatchEvent(new Event('error'));
    expect(engine.made[0].recover).toHaveBeenCalledTimes(1);
    expect(engine.made[0].destroy).not.toHaveBeenCalled();
    closeFilePreviewModal();
    expect(engine.made[0].destroy).toHaveBeenCalled();
    expect(del).toHaveBeenLastCalledWith('/api/fs/hls/s1', { keepalive: true });
  });

  it('asks "Resume?" before any session is made, then starts the session at the place', async () => {
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/preview?')) return { status: 'ok', type: 'media', ext: '.mkv', size: 4096 };
      if (url.startsWith('/api/fs/media/info')) return INFO;
      if (url.startsWith('/api/media/progress')) return { position: 1353, duration: 5400, finished: false };
      if (url.startsWith('/api/media/next')) return { path: null };
      throw Object.assign(new Error('not here'), { status: 404 });
    });
    await open();
    await vi.waitFor(() => expect(q('.kbp-resume').hidden).toBe(false));
    expect(post).not.toHaveBeenCalledWith('/api/fs/hls', expect.anything());
    q('.kbp-resume [data-act="resume"]').click();
    await vi.waitFor(() => expect(engine.made.length).toBe(1));
    expect(engine.made[0].opts.at).toBe(1353);
  });

  it('when hls.js cannot load, the film streams live from the start and the session is ended', async () => {
    engine.fail = new Error('chunk failed');
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    await open();
    const video = q('#quicklook-video-player');
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('/api/fs/stream/compat?'));
    expect(video.getAttribute('src')).toContain('start=0.00');
    expect(del).toHaveBeenCalledWith('/api/fs/hls/s1', {});
  });
});
