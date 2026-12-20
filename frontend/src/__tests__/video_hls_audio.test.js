// All audio tracks in one stream (the person's Videos setting, off unless turned on): the player asks the
// NAS for every audio track as its own HLS rendition, plays it with hls.js's full build and switches the
// sound at once through hls.js's audioTrack (or Safari's own audioTracks), without a new session. With
// the setting off, or a session without renditions, the sound menu restarts the stream as before.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const engine = vi.hoisted(() => ({ made: [], full: null }));
vi.mock('../components/player/hls-engine.js', () => {
  const loadHlsJsFull = vi.fn(async () => 'full build');
  engine.full = loadHlsJsFull;
  return {
    loadHlsJsFull,
    playHls: vi.fn(async (media, src, opts) => {
      media.setAttribute('src', 'blob:http://localhost/ms');
      const made = { media, src, opts, destroy: vi.fn(), recover: vi.fn(() => false), setAudio: vi.fn(() => true) };
      engine.made.push(made);
      return made;
    }),
  };
});
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));

const { api } = await import('../api.js');
const { openInViewer, closeFilePreviewModal } = await import('../components/file-preview-modal.js');
const { closeMenu } = await import('../components/player/menu.js');
const { choosePlan, hlsBody } = await import('../components/player/plan.js');
const { switchAudio } = await import('../components/player/av-menus.js');
const { DEFAULTS, forAccount } = await import('../components/player/prefs.js');
const { playbackHtml, savePref } = await import('../components/videos/videos-settings.js');
const real = await vi.importActual('../components/player/hls-engine.js');

const q = (s) => document.querySelector(s);
const PATH = '/mnt/user/Films/Film (1999).mkv';
const NAME = 'Film (1999).mkv';
const CHROME_UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36';
const MSE = { isTypeSupported: (ty) => /avc1/.test(ty) && /mp4a/.test(ty) };
const CHROME = { canPlayType: (ty) => (/avc1|mp4a/.test(ty) ? 'probably' : '') };

const TRACKS = [
  { index: 1, codec: 'dts', language: 'eng', title: '', channels: 6, default: true },
  { index: 2, codec: 'aac', language: 'ger', title: '', channels: 2, default: false },
];
const INFO = {
  container: 'matroska,webm',
  duration: 5400,
  hls: true,
  video: { codec: 'hevc', width: 3840, height: 2160, bit_depth: 10 },
  audio: { codec: 'dts', channels: 6 },
  audio_streams: TRACKS,
  subtitle_streams: [],
  sidecar_subtitles: [],
  chapters: [],
  details: { title: 'Film', year: 1999 },
  converted: { copy: false, full: false },
};

describe('the setting', () => {
  it('is off unless turned on, follows the person and is a switch in Playback', () => {
    expect(DEFAULTS.allAudio).toBe(false);
    expect(forAccount({ allAudio: 1 }).allAudio).toBe(true);
    expect(forAccount({}).allAudio).toBe(false);
    const box = document.createElement('div');
    box.innerHTML = String(playbackHtml({ ...DEFAULTS }));
    const sw = /** @type {HTMLInputElement} */ (box.querySelector('input[data-vset-pref="allAudio"]'));
    expect(sw.checked).toBe(false);
    expect(box.textContent).toContain('All audio tracks in one stream');
    sw.checked = true;
    const save = vi.fn((x) => x);
    savePref(sw, save);
    expect(save).toHaveBeenCalledWith({ allAudio: true });
    box.innerHTML = String(playbackHtml({ ...DEFAULTS, allAudio: true }));
    expect(box.querySelector('input[data-vset-pref="allAudio"]').checked).toBe(true);
  });

  it('asks the NAS for every track only when it is on; the plan is chosen as before', () => {
    expect(hlsBody(PATH, { audio: 2 })).toEqual({ path: PATH, audio: 2 });
    expect(hlsBody(PATH, { audio: 2, allAudio: true })).toEqual({ path: PATH, audio: 2, all_audio: true });
    const off = choosePlan(INFO, NAME, PATH, {}, CHROME, 'chromium', MSE);
    const on = choosePlan(INFO, NAME, PATH, { allAudio: true }, CHROME, 'chromium', MSE);
    expect(off.opts).not.toHaveProperty('allAudio');
    expect(on).toMatchObject({ kind: off.kind, engine: off.engine, opts: { allAudio: true } });
  });
});

describe('the hls.js engine with audio renditions', () => {
  function fakeHls() {
    const made = [];
    class Hls {
      static isSupported = () => true;
      static Events = { ERROR: 'hlsError' };
      static ErrorTypes = { MEDIA_ERROR: 'mediaError' };
      constructor() {
        this.audioTrack = 0;
        this.audioTracks = [
          { url: 'https://nas.example/api/fs/hls/s1/a1.m3u8?kv=1.ab' },
          { url: 'https://nas.example/api/fs/hls/s1/a2.m3u8?kv=1.cd' },
        ];
        this.loadSource = vi.fn();
        this.attachMedia = vi.fn();
        this.destroy = vi.fn();
        made.push(this);
      }
      on() {}
    }
    return { Hls, made };
  }

  beforeEach(() => real.resetHlsJs());

  it('switches to the file track asked for by its rendition, and to nothing else', async () => {
    const { Hls, made } = fakeHls();
    const e = await real.playHls(document.createElement('video'), '/m.m3u8', { load: async () => Hls });
    expect(e.setAudio(2)).toBe(true);
    expect(made[0].audioTrack).toBe(1);
    expect(e.setAudio(2)).toBe(true); // already playing it
    expect(e.setAudio(7)).toBe(false);
    expect(made[0].audioTrack).toBe(1);
    e.destroy();
    expect(e.setAudio(1)).toBe(false);
  });

  it('reads the track from the NAS addresses only', () => {
    expect(real.renditionTrack({ url: '/api/fs/hls/x/a12.m3u8' })).toBe(12);
    expect(real.renditionTrack({ url: 'a3.m3u8#t' })).toBe(3);
    expect(real.renditionTrack({ url: '/api/fs/hls/x/video.m3u8' })).toBeNull();
    expect(real.renditionTrack({ url: '/x/ba3.m3u8' })).toBeNull();
    expect(real.renditionTrack(null)).toBeNull();
  });

  it('loads the full build once (again after a failed load), apart from the light one', async () => {
    const importer = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ default: 'Full' });
    await expect(real.loadHlsJsFull(importer)).rejects.toThrow('offline');
    expect(await real.loadHlsJsFull(importer)).toBe('Full');
    expect(await real.loadHlsJsFull(importer)).toBe('Full');
    expect(importer).toHaveBeenCalledTimes(2);
    expect(await real.loadHlsJs(async () => ({ default: 'Light' }))).toBe('Light');
  });

  it('the vendored full build is the pinned version and plays audio renditions', async () => {
    const Hls = await real.loadHlsJsFull();
    expect(Hls.version).toBe('1.7.5');
    expect(Hls.DefaultConfig.audioTrackController).toBeTruthy();
    expect(Hls.DefaultConfig.audioStreamController).toBeTruthy();
  });
});

describe('the sound menu', () => {
  const player = (kind, instant) => ({
    info: INFO,
    plan: { kind },
    prefs: {},
    media: document.createElement('video'),
    setAudio: vi.fn(),
    hlsAudio: vi.fn(() => instant),
    replan: vi.fn(),
    announce: vi.fn(),
  });

  beforeEach(() => localStorage.clear());

  it('switches at once when the stream carries the track, else restarts it as before', () => {
    const P = player('hls', true);
    switchAudio(P, TRACKS[1]);
    expect(P.hlsAudio).toHaveBeenCalledWith(TRACKS[1]);
    expect(P.replan).not.toHaveBeenCalled();
    expect(P.announce).toHaveBeenCalledWith(expect.stringContaining('German'));
    const old = player('hls', false);
    switchAudio(old, TRACKS[1]);
    expect(old.replan).toHaveBeenCalledWith({ audio: 2 });
    const live = player('live', true);
    switchAudio(live, TRACKS[1]);
    expect(live.hlsAudio).not.toHaveBeenCalled();
    expect(live.replan).toHaveBeenCalledWith({ audio: 2 });
  });
});

describe('the player with every audio track in the stream', () => {
  let post;
  const answer = (tracks) => async (url) =>
    url === '/api/fs/hls'
      ? { session: 's1', playlist_url: '/api/fs/hls/s1/index.m3u8', duration: 5400, audio_tracks: tracks }
      : {};

  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    engine.made.length = 0;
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
    post = vi.spyOn(api, 'post').mockImplementation(answer([1, 2]));
    vi.spyOn(api, 'delete').mockResolvedValue({ status: 'ok' });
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
  const hlsPosts = () => post.mock.calls.filter((c) => c[0] === '/api/fs/hls').map((c) => c[1]);
  const pick = (i) => {
    q('#kbp-audio-btn').click();
    /** @type {HTMLElement} */ (q('.kbp-menu').querySelectorAll('[role="menuitemradio"]')[i]).click();
  };

  it('asks for every track, loads the full build and changes the sound without a new session', async () => {
    localStorage.setItem('kiboto_player', JSON.stringify({ allAudio: true }));
    await open();
    await vi.waitFor(() => expect(engine.made.length).toBe(1));
    expect(post).toHaveBeenCalledWith('/api/fs/hls', { path: PATH, all_audio: true });
    expect(engine.made[0].opts.load).toBe(engine.full);
    pick(1);
    expect(engine.made[0].setAudio).toHaveBeenCalledWith(2);
    expect(hlsPosts().length).toBe(1);
    expect(engine.made[0].destroy).not.toHaveBeenCalled();
    // another quality is another session: it starts with the track now playing
    q('#kbp-quality-btn').click();
    /** @type {HTMLElement} */ (q('.kbp-menu').querySelectorAll('[role="menuitemradio"]')[3]).click();
    await vi.waitFor(() => expect(hlsPosts().length).toBe(2));
    expect(hlsPosts().at(-1)).toEqual({ path: PATH, audio: 2, q: '720', all_audio: true });
  });

  it('a track the stream does not carry, or hls.js not ready, restarts the stream as before', async () => {
    localStorage.setItem('kiboto_player', JSON.stringify({ allAudio: true }));
    await open();
    await vi.waitFor(() => expect(engine.made.length).toBe(1));
    engine.made[0].setAudio.mockReturnValueOnce(false);
    pick(1);
    await vi.waitFor(() => expect(hlsPosts().length).toBe(2));
    expect(hlsPosts().at(-1)).toEqual({ path: PATH, audio: 2, all_audio: true });
  });

  it('with the setting off the session is the one it always was', async () => {
    post.mockImplementation(answer([]));
    await open();
    await vi.waitFor(() => expect(engine.made.length).toBe(1));
    expect(post).toHaveBeenCalledWith('/api/fs/hls', { path: PATH });
    expect(engine.made[0].opts).not.toHaveProperty('load');
    pick(1);
    expect(engine.made[0].setAudio).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(hlsPosts().length).toBe(2));
  });

  it("Safari plays the master playlist itself and switches with the browser's own audio tracks", async () => {
    localStorage.setItem('kiboto_player', JSON.stringify({ allAudio: true }));
    HTMLMediaElement.prototype.canPlayType.mockImplementation((ty) => (/avc1|mp4a|mpegurl/.test(ty) ? 'probably' : ''));
    const own = [{ enabled: true }, { enabled: false }];
    Object.defineProperty(HTMLMediaElement.prototype, 'audioTracks', { configurable: true, get: () => own });
    try {
      await open();
      await vi.waitFor(() => expect(q('#quicklook-video-player').getAttribute('src')).toContain('index.m3u8'));
      expect(engine.made.length).toBe(0);
      pick(1);
      expect(own.map((x) => x.enabled)).toEqual([false, true]);
      expect(hlsPosts().length).toBe(1);
    } finally {
      delete HTMLMediaElement.prototype.audioTracks;
    }
  });
});
