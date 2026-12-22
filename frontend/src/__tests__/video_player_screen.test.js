// The player on screen: resume prompt, subtitle and sound menus, details with art, keys, an audio
// file with its folder as a playlist, and Continue watching in the File Explorer.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
// the player as the viewer shows it (videos from File Explorer open in the Videos app: videos_app.test.js)
const { openInViewer: openFilePreviewModal, closeFilePreviewModal } =
  await import('../components/file-preview-modal.js');
const { closeMenu } = await import('../components/player/menu.js');
const fmContinue = await import('../components/fm-continue.js');
const { KibotoEventBus } = await import('../event-bus.js');

const q = (s) => document.querySelector(s);
const PATH = '/mnt/user/Films/Film (1999).mkv';

const INFO = {
  container: 'matroska,webm',
  duration: 5400,
  video: { codec: 'hevc', width: 3840, height: 2160, bit_depth: 10, hdr: true },
  audio: { codec: 'dts', channels: 6 },
  hdr: true,
  audio_streams: [
    {
      index: 1,
      codec: 'dts',
      language: 'eng',
      title: 'Director',
      channels: 6,
      layout: '5.1',
      default: true,
      browser_ok: false,
    },
    {
      index: 2,
      codec: 'aac',
      language: 'ger',
      title: '',
      channels: 2,
      layout: 'stereo',
      default: false,
      browser_ok: true,
    },
  ],
  subtitle_streams: [
    { index: 3, codec: 'subrip', language: 'eng', title: '', forced: false, default: false, kind: 'text' },
    { index: 4, codec: 'hdmv_pgs_subtitle', language: 'fre', title: '', forced: false, default: false, kind: 'image' },
  ],
  sidecar_subtitles: [{ path: '/mnt/user/Films/Film (1999).de.srt', language: 'de', label: 'Deutsch', format: 'srt' }],
  chapters: [
    { start: 0, end: 95, title: 'Opening' },
    { start: 95, end: 5400, title: 'Film' },
  ],
  poster_url: '/api/fs/art?path=poster',
  backdrop_url: '/api/fs/art?path=backdrop',
  details: { title: 'Film', year: 1999, plot: 'A plot in one line.' },
  converted: { copy: false, full: false },
};

function mockApi({ info = INFO, progress = { position: 1353, duration: 5400, finished: false } } = {}) {
  const put = vi.spyOn(api, 'put').mockResolvedValue({});
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/fs/preview?'))
      return { status: 'ok', type: 'media', ext: '.' + url.split('.').pop(), size: 4096 };
    if (url.startsWith('/api/fs/media/info')) return info;
    if (url.startsWith('/api/media/progress')) return progress;
    if (url.startsWith('/api/media/next')) return { path: null };
    if (url.startsWith('/api/fs/video/converted')) return { status: 'preparing' };
    if (url.startsWith('/api/browse')) return { dirs: [] };
    throw Object.assign(new Error('not here'), { status: 404 });
  });
  return { put };
}

describe('video player screen', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    globalThis.fetch = vi.fn(async (url, o) => ({
      ok: true,
      status: o && o.method === 'HEAD' ? 405 : 200,
      headers: { get: () => null },
      text: async () => 'WEBVTT\n\n00:25:00.000 --> 00:25:02.000\nHello\n',
    }));
  });
  afterEach(() => {
    closeMenu();
    closeFilePreviewModal();
    vi.restoreAllMocks();
  });

  it('asks "Resume from 22:33" before a converted stream starts, and starts there', async () => {
    mockApi();
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const video = /** @type {HTMLVideoElement} */ (q('#quicklook-video-player'));
    const card = q('.kbp-resume');
    expect(card.hidden).toBe(false);
    expect(card.textContent).toContain('Resume from 22:33');
    expect(card.textContent).toContain('Start over');
    expect(video.getAttribute('src')).toBeNull(); // nothing converts until the person chose
    card.querySelector('[data-act="resume"]').click();
    // the player's own stream id (sid): a seek replaces this player's stream, not another tab's
    expect(video.getAttribute('src')).toMatch(
      /^\/api\/fs\/stream\/compat\?path=%2Fmnt%2Fuser%2FFilms%2FFilm%20\(1999\)\.mkv&start=1353\.00&mode=full&sid=[a-z0-9]+$/
    );
    expect(q('.kbp-sr').getAttribute('aria-live')).toBe('polite');
  });

  it('the Videos app already chose: Resume starts at the place, Play from the start at zero; the speed is kept', async () => {
    mockApi();
    const { renderMediaPlayer } = await import('../components/player/player.js');
    const ctx = (from) => ({
      path: PATH,
      name: 'Film (1999).mkv',
      kind: 'video',
      res: { status: 'ok', type: 'media', ext: '.mkv', size: 4096 },
      metaEl: document.createElement('span'),
      gallery: [{ path: PATH, name: 'Film (1999).mkv' }],
      index: 0,
      sizeText: String,
      stale: () => false,
      navigate: vi.fn(),
      openIndex: vi.fn(),
      openPath: vi.fn(),
      download: vi.fn(),
      addGalleryNav: vi.fn(),
      from,
    });
    for (const [from, start] of [
      ['resume', 'start=1353.00'],
      ['start', 'start=0.00'],
    ]) {
      const stage = document.createElement('div');
      document.body.append(stage);
      const c = await renderMediaPlayer(stage, ctx(from));
      expect(/** @type {HTMLElement} */ (stage.querySelector('.kbp-resume')).hidden).toBe(true);
      expect(stage.querySelector('video')?.getAttribute('src')).toContain(start);
      if (from === 'start') {
        /** @type {HTMLElement} */ (stage.querySelector('#ql-video-speed-btn')).click();
        expect(JSON.parse(localStorage.getItem('kiboto_player') || '{}').speed).toBe(1.25);
      }
      c?.destroy();
      stage.remove();
    }
    // the next film starts at the speed kept
    const stage = document.createElement('div');
    document.body.append(stage);
    const c = await renderMediaPlayer(stage, ctx(undefined));
    expect(/** @type {HTMLVideoElement} */ (stage.querySelector('video')).playbackRate).toBe(1.25);
    expect(stage.querySelector('#ql-video-speed-btn')?.textContent).toBe('1.25x');
    c?.destroy();
  });

  it('"Skip intros by themselves": off, the button shows; on, the intro is skipped once; never while watching together', async () => {
    mockApi({ progress: { position: 0, duration: 5400, finished: false } });
    const { renderMediaPlayer } = await import('../components/player/player.js');
    const ctx = {
      path: PATH,
      name: 'Film (1999).mkv',
      kind: 'video',
      res: { status: 'ok', type: 'media', ext: '.mkv', size: 4096 },
      metaEl: document.createElement('span'),
      gallery: [{ path: PATH, name: 'Film (1999).mkv' }],
      index: 0,
      sizeText: String,
      stale: () => false,
      navigate: vi.fn(),
      openIndex: vi.fn(),
      openPath: vi.fn(),
      download: vi.fn(),
      addGalleryNav: vi.fn(),
      from: 'start',
    };
    const play = async ({ autoSkip = false, together = false } = {}) => {
      localStorage.setItem('kiboto_player', JSON.stringify({ autoSkip }));
      const stage = document.createElement('div');
      document.body.append(stage);
      const c = await renderMediaPlayer(stage, ctx);
      const video = /** @type {HTMLVideoElement} */ (stage.querySelector('video'));
      await vi.waitFor(() => expect(video.getAttribute('src')).toContain('start=0.00'));
      const root = /** @type {HTMLElement} */ (stage.querySelector('.kbp') || stage.firstElementChild);
      if (together) root.dataset.together = 'on';
      video.dispatchEvent(new Event('playing'));
      video.dispatchEvent(new Event('timeupdate')); // at 0:00, inside "Opening"
      return { stage, c, video, skip: /** @type {HTMLElement} */ (stage.querySelector('.kbp-skip')) };
    };
    const off = await play();
    expect(off.skip.hidden).toBe(false);
    expect(off.video.getAttribute('src')).toContain('start=0.00'); // nothing moved
    off.c?.destroy();
    off.stage.remove();

    const on = await play({ autoSkip: true });
    expect(on.skip.hidden).toBe(true);
    // the converted stream restarts past it
    await vi.waitFor(() => expect(on.video.getAttribute('src')).toContain('start=95.00'));
    expect(on.stage.querySelector('.kbp-sr')?.textContent).toBe('Intro skipped.');
    on.c?.destroy();
    on.stage.remove();

    const watching = await play({ autoSkip: true, together: true });
    expect(watching.skip.hidden).toBe(false);
    expect(watching.video.getAttribute('src')).toContain('start=0.00');
    watching.c?.destroy();
  });

  it('poster, blurred backdrop and the details panel with why it converts', async () => {
    mockApi({ progress: {} });
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const video = /** @type {HTMLVideoElement} */ (q('#quicklook-video-player'));
    expect(video.getAttribute('poster')).toBe('/api/fs/art?path=poster');
    expect(q('.kbp-player').classList.contains('has-backdrop')).toBe(true);
    q('#kbp-info-btn').click();
    const panel = q('.kbp-info');
    expect(panel.hidden).toBe(false);
    expect(panel.textContent).toContain('Film');
    expect(panel.textContent).toContain('1999');
    expect(panel.textContent).toContain('A plot in one line.');
    expect(panel.textContent).toContain("This browser can't play DTS sound, so this Kiboto converts the sound.");
    expect(panel.textContent).toContain('HDR');
    expect(q('#kbp-info-btn').getAttribute('aria-expanded')).toBe('true');
  });

  it('the subtitles menu lists every track, is keyboard-driven and draws picture tracks in on request', async () => {
    mockApi({ progress: {} });
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const cc = q('#kbp-cc-btn');
    await vi.waitFor(() => expect(cc.hidden).toBe(false));
    cc.click();
    const menu = q('.kbp-menu');
    expect(menu.getAttribute('role')).toBe('menu');
    expect(cc.getAttribute('aria-expanded')).toBe('true');
    const radios = [...menu.querySelectorAll('[role="menuitemradio"]')];
    const label = (b) => b.querySelector('.kbp-menu-label').textContent.trim();
    expect(radios.slice(0, 4).map(label)).toEqual(['Off', 'German · Deutsch · file', 'English', 'French']);
    // each track says what it is made of: words only, or pictures this Kiboto draws in
    expect(radios.slice(0, 4).map((b) => b.querySelector('.kbp-menu-hint')?.textContent || '')).toEqual([
      '',
      'Plain text',
      'Plain text',
      'Picture',
    ]);
    // the file next to the video shows on its own (as before); focus starts on the chosen one
    expect(label(document.activeElement)).toBe('German · Deutsch · file');
    expect(document.activeElement.getAttribute('aria-checked')).toBe('true');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(label(document.activeElement)).toBe('English');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(q('.kbp-menu')).toBeNull();
    expect(document.activeElement).toBe(cc);
    cc.click();
    [...q('.kbp-menu').querySelectorAll('[role="menuitemradio"]')]
      .find((b) => b.textContent.includes('French'))
      .click();
    const video = q('#quicklook-video-player');
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('&burn=4'));
    expect(video.getAttribute('src')).toContain('mode=full');
  });

  it('the sound menu restarts the stream at the same second with the chosen track', async () => {
    mockApi({ progress: {} });
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const btn = q('#kbp-audio-btn');
    expect(btn.hidden).toBe(false);
    btn.click();
    const labels = [...q('.kbp-menu').querySelectorAll('[role="menuitemradio"]')].map((b) => b.textContent);
    expect(labels[0]).toContain('English · Director · 5.1 · DTS');
    expect(labels[1]).toContain('German · Stereo · AAC');
    q('.kbp-menu').querySelectorAll('[role="menuitemradio"]')[1].click();
    expect(q('#quicklook-video-player').getAttribute('src')).toContain('&audio=2');
    expect(JSON.parse(localStorage.getItem('kiboto_player') || '{}').audioLang).toBe('de');
  });

  it('keys: C toggles subtitles, Z/X move them, and the badge words are translated text', async () => {
    mockApi({ progress: {} });
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    await vi.waitFor(() => expect(q('#kbp-cc-btn').classList.contains('active')).toBe(true));
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'c' }));
    await vi.waitFor(() => expect(q('#kbp-cc-btn').classList.contains('active')).toBe(false));
    expect(JSON.parse(localStorage.getItem('kiboto_player')).subsByAudio).toEqual({ en: 'off' });
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'c' }));
    await vi.waitFor(() => expect(q('#kbp-cc-btn').classList.contains('active')).toBe(true));
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'x' }));
    expect(q('#ql-video-badge').textContent).toBe('Subtitle delay +0.25 s');
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'm' }));
    expect(q('#ql-video-badge').textContent).toBe('Muted');
    expect(JSON.parse(localStorage.getItem('kiboto_player')).sync[PATH]).toBe(0.25);
  });

  it('saves the place on close', async () => {
    const { put } = mockApi({ info: { container: 'mov,mp4', duration: 600 }, progress: {} });
    await openFilePreviewModal('/mnt/user/clip.mp4', 'clip.mp4', null, [
      { path: '/mnt/user/clip.mp4', name: 'clip.mp4' },
    ]);
    const video = q('#quicklook-video-player');
    Object.defineProperty(video, 'currentTime', { value: 33, writable: true });
    Object.defineProperty(video, 'duration', { value: 600 });
    closeFilePreviewModal();
    expect(put).toHaveBeenCalledWith(
      '/api/media/progress?path=%2Fmnt%2Fuser%2Fclip.mp4',
      { position: 33, duration: 600, finished: false },
      { keepalive: true }
    );
  });

  it('a song shows its title, the folder as a playlist and plays the next one at the end', async () => {
    mockApi({
      info: { duration: 200, audio: { codec: 'mp3' }, details: { title: 'Song A', artist: 'Band', album: 'Album' } },
      progress: {},
    });
    const folder = [
      { path: '/m/a.mp3', name: 'a.mp3' },
      { path: '/m/cover.jpg', name: 'cover.jpg' },
      { path: '/m/b.mp3', name: 'b.mp3' },
    ];
    await openFilePreviewModal('/m/a.mp3', 'a.mp3', null, folder);
    expect(q('.quicklook-audio')).toBeTruthy();
    expect(q('.kbp-audio-title').textContent).toBe('Song A');
    expect(q('.kbp-audio-sub').textContent).toBe('Band · Album');
    const items = [...document.querySelectorAll('.kbp-pl-item')].map((b) => b.textContent);
    expect(items).toEqual(['a', 'b']);
    expect(q('.kbp-pl-item.is-current').getAttribute('aria-current')).toBe('true');
    q('#quicklook-audio-player').dispatchEvent(new Event('ended'));
    await vi.waitFor(() => expect(q('#quicklook-title-text').textContent).toBe('b.mp3'));
  });

  it('a busy NAS is "busy, trying again", not "can\'t play"', async () => {
    mockApi({ progress: {} });
    globalThis.fetch = vi.fn(async () => ({
      ok: false,
      status: 503,
      headers: { get: () => null },
      text: async () => '',
    }));
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const video = q('#quicklook-video-player');
    video.dispatchEvent(new Event('error'));
    await vi.waitFor(() => expect(q('.kbp-status').hidden).toBe(false));
    expect(q('.kbp-status').textContent).toMatch(/This Kiboto is busy with other videos\. Trying again in 1 s/);
    expect(q('.quicklook-unplayable')).toBeNull();
  });
});

describe('video player: conversion paths and online subtitles', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
  });
  afterEach(() => {
    closeMenu();
    closeFilePreviewModal();
    vi.restoreAllMocks();
  });

  it('the quality menu restarts the conversion smaller; a live seek closes the stream first', async () => {
    mockApi({ progress: {} });
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 405,
      headers: { get: () => null },
      text: async () => '',
    }));
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const btn = q('#kbp-quality-btn');
    expect(btn.hidden).toBe(false);
    btn.click();
    const items = [...q('.kbp-menu').querySelectorAll('[role="menuitemradio"]')];
    expect(items.map((b) => b.textContent.trim())).toEqual(['Automatic', 'Original', '1080p', '720p', 'Phone (small)']);
    items[3].click();
    const video = q('#quicklook-video-player');
    expect(video.getAttribute('src')).toContain('&q=720');
    expect(JSON.parse(localStorage.getItem('kiboto_player')).quality).toBe('720');
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    expect(video.getAttribute('src')).toBeNull(); // the old conversion's slot is freed before the next one
    expect(q('#ql-video-badge').textContent).toBe('+10 s');
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('start=10.00'));
  });

  it('a file this Kiboto cannot convert says why and offers the download', async () => {
    mockApi({ progress: {} });
    globalThis.fetch = vi.fn(async () => ({
      ok: false,
      status: 415,
      headers: { get: () => null },
      text: async () => '',
    }));
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    q('#quicklook-video-player').dispatchEvent(new Event('error'));
    await vi.waitFor(() => expect(q('.quicklook-unplayable')).toBeTruthy());
    const text = q('.quicklook-unplayable').textContent;
    expect(text).toContain("This Kiboto couldn't convert this HEVC (H.265) video.");
    expect(text).toContain('This Kiboto answered with error 415.');
    expect(text).toContain('Download it and open it in a player such as VLC.');
  });

  it('direct play that fails switches to the converted copy from the same second', async () => {
    vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockReturnValue('probably');
    mockApi({
      info: { container: 'mov,mp4', duration: 60, video: { codec: 'h264', bit_depth: 8 }, audio: { codec: 'aac' } },
      progress: {},
    });
    await openFilePreviewModal('/mnt/user/a.mp4', 'a.mp4', null, [{ path: '/mnt/user/a.mp4', name: 'a.mp4' }]);
    const video = q('#quicklook-video-player');
    expect(video.getAttribute('src')).toBe('/api/fs/stream?path=%2Fmnt%2Fuser%2Fa.mp4');
    video.dispatchEvent(new Event('error'));
    expect(video.getAttribute('src')).toBe('/api/fs/video/converted?path=%2Fmnt%2Fuser%2Fa.mp4&mode=copy');
    expect(q('#ql-video-badge').textContent).toBe('Converted for this browser');
  });

  it('finds subtitles online when this Kiboto has search turned on, and shows the downloaded file', async () => {
    mockApi({ info: { ...INFO, subtitle_search: true, sidecar_subtitles: [] }, progress: {} });
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHi\n',
    }));
    const post = vi
      .spyOn(api, 'post')
      .mockImplementation(async (url) =>
        url.endsWith('/search')
          ? { results: [{ file_id: 'f77', name: 'Film.1999.1080p', language: 'en', downloads: 1200 }] }
          : { path: '/mnt/user/Films/Film (1999).en.srt', language: 'en', label: 'English', format: 'srt' }
      );
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    q('#kbp-cc-btn').click();
    [...q('.kbp-menu').querySelectorAll('.kbp-menu-item')]
      .find((b) => b.textContent.includes('Find subtitles online'))
      .click();
    const card = q('.kbp-search');
    expect(card.getAttribute('role')).toBe('dialog');
    card.querySelector('[data-act="search"]').click();
    await vi.waitFor(() => expect(card.querySelector('[data-file="f77"]')).toBeTruthy());
    expect(card.textContent).toMatch(/Film\.1999\.1080p\s+1,?200 downloads/);
    expect(post).toHaveBeenCalledWith('/api/fs/subtitles/search', { path: PATH, language: 'en' });
    card.querySelector('[data-file="f77"]').click();
    await vi.waitFor(() => expect(q('.kbp-search')).toBeNull());
    expect(post).toHaveBeenLastCalledWith('/api/fs/subtitles/download', { path: PATH, file_id: 'f77', language: 'en' });
    await vi.waitFor(() => expect(q('#kbp-cc-btn').classList.contains('active')).toBe(true));
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/fs/subtitles?path=%2Fmnt%2Fuser%2FFilms%2FFilm%20(1999).en.srt',
      { credentials: 'same-origin', headers: {} }
    );
  });

  it('Safari plays an HLS session this Kiboto makes with the chosen settings, and ends it on close', async () => {
    vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockImplementation((ty) =>
      /mpegurl|avc1/.test(ty) ? 'maybe' : ''
    );
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(
      'Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15'
    );
    mockApi({ info: { ...INFO, hls: true }, progress: {} });
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      session: 'abc123',
      playlist_url: '/api/fs/hls/abc123/index.m3u8',
      duration: 5400,
    });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ status: 'ok' });
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const video = q('#quicklook-video-player');
    await vi.waitFor(() => expect(video.getAttribute('src')).toBe('/api/fs/hls/abc123/index.m3u8'));
    expect(post).toHaveBeenCalledWith('/api/fs/hls', { path: PATH });
    // another sound track is another session; the old one is ended
    post.mockResolvedValueOnce({ session: 'def456', playlist_url: '/api/fs/hls/def456/index.m3u8' });
    q('#kbp-audio-btn').click();
    [...q('.kbp-menu').querySelectorAll('.kbp-menu-item')].find((b) => b.textContent.includes('German')).click();
    await vi.waitFor(() => expect(video.getAttribute('src')).toBe('/api/fs/hls/def456/index.m3u8'));
    expect(post).toHaveBeenLastCalledWith('/api/fs/hls', { path: PATH, audio: 2 });
    expect(del).toHaveBeenCalledWith('/api/fs/hls/abc123', {});
    closeFilePreviewModal();
    expect(del).toHaveBeenLastCalledWith('/api/fs/hls/def456', { keepalive: true });
  });

  it('a busy NAS refusing an HLS session falls back to the live stream', async () => {
    vi.spyOn(HTMLMediaElement.prototype, 'canPlayType').mockImplementation((ty) =>
      /mpegurl|avc1/.test(ty) ? 'maybe' : ''
    );
    mockApi({ info: { ...INFO, hls: true }, progress: {} });
    vi.spyOn(api, 'post').mockRejectedValue(Object.assign(new Error('busy'), { status: 503 }));
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => '',
    }));
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const video = q('#quicklook-video-player');
    await vi.waitFor(() => expect(video.getAttribute('src')).toContain('/api/fs/stream/compat?'));
  });

  it('a subtitle saved in the data folder (the video folder is read-only) plays from its own address', async () => {
    mockApi({ info: { ...INFO, subtitle_search: true, sidecar_subtitles: [] }, progress: {} });
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHi\n',
    }));
    const savedUrl = '/api/fs/subtitles?path=%2Fmnt%2Fuser%2FFilms%2FFilm+%281999%29.mkv&saved=Film+%281999%29.en.srt';
    vi.spyOn(api, 'post').mockImplementation(async (url) =>
      url.endsWith('/search')
        ? { results: [{ file_id: 77, name: 'Film.1999', language: 'en' }] }
        : { status: 'ok', path: PATH, saved: 'Film (1999).en.srt', next_to_video: false, url: savedUrl }
    );
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    q('#kbp-cc-btn').click();
    [...q('.kbp-menu').querySelectorAll('.kbp-menu-item')]
      .find((b) => b.textContent.includes('Find subtitles online'))
      .click();
    q('.kbp-search [data-act="search"]').click();
    await vi.waitFor(() => expect(q('.kbp-search [data-file="77"]')).toBeTruthy());
    q('.kbp-search [data-file="77"]').click();
    await vi.waitFor(() =>
      expect(globalThis.fetch).toHaveBeenCalledWith(savedUrl, { credentials: 'same-origin', headers: {} })
    );
  });

  it('subtitle look and timing from the menu; loop, speed and the details key', async () => {
    mockApi({ progress: {} });
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => 'WEBVTT\n',
    }));
    await openFilePreviewModal(PATH, 'Film (1999).mkv', null, [{ path: PATH, name: 'Film (1999).mkv' }]);
    const cc = q('#kbp-cc-btn');
    await vi.waitFor(() => expect(cc.hidden).toBe(false));
    cc.click();
    const find = (label) =>
      [...q('.kbp-menu').querySelectorAll('.kbp-menu-item')].find((b) => b.textContent.includes(label));
    find('Size: Medium').click();
    expect(q('.kbp-player').dataset.subSize).toBe('l');
    expect(document.activeElement.textContent).toContain('Size: Large'); // focus stays on the changed item
    find('Background: Shadow').click();
    expect(q('.kbp-player').dataset.subBg).toBe('box');
    find('Earlier').click();
    expect(q('.kbp-menu').textContent).toContain('Timing (−0.25 s)');
    find('Reset timing').click();
    expect(q('.kbp-menu').textContent).toContain('Timing (0 s)');
    closeMenu();
    q('#ql-video-loop-btn').click();
    expect(q('#ql-video-loop-btn').getAttribute('aria-pressed')).toBe('true');
    window.dispatchEvent(new KeyboardEvent('keydown', { key: ']' }));
    expect(q('#ql-video-badge').textContent).toBe('Speed 1.25×');
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'i' }));
    expect(q('.kbp-info').hidden).toBe(false);
  });
});

describe('watched marks on Files thumbnails', () => {
  beforeEach(() => fmContinue._test.reset());
  afterEach(() => vi.restoreAllMocks());

  it('marks a video part-way or watched as the player saves, and redraws the thumbnails', () => {
    const seen = vi.fn();
    KibotoEventBus.on('media:continue', seen);
    KibotoEventBus.emit('media:progress', { path: '/v/a.mkv', position: 600, duration: 3000 });
    KibotoEventBus.emit('media:progress', { path: '/v/b.mkv', position: 95, duration: 100, finished: true });
    KibotoEventBus.off('media:continue', seen);
    expect(seen).toHaveBeenCalledTimes(2);
    expect(String(fmContinue.watchMark('/v/a.mkv'))).toContain('data-pct="20"');
    expect(String(fmContinue.watchMark('/v/b.mkv'))).toContain('fm-watch-done');
    expect(fmContinue.watchMark('/v/none.mkv')).toBe('');
  });

  it('marks the videos of an opened folder from this Kiboto, only when the folder shows a video', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({
      items: [{ path: '/v/d.mkv', position: 900, duration: 1000, finished: true }],
    });
    expect(await fmContinue.marksAfterListing({ current: '/v', dirs: [{ name: 'notes.txt' }] })).toBe(false);
    expect(get).not.toHaveBeenCalled();
    expect(await fmContinue.marksAfterListing({ current: '/v', dirs: [{ name: 'd.mkv' }] })).toBe(true);
    expect(get.mock.calls[0][0]).toBe('/api/media/progress/folder?path=%2Fv');
    expect(String(fmContinue.watchMark('/v/d.mkv'))).toContain('fm-watch-done');
  });

  it('asks a server without the folder progress route once, then never again', async () => {
    const get = vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('x'), { status: 404 }));
    const listing = { current: '/v', dirs: [{ name: 'c.mkv' }] };
    expect(await fmContinue.marksAfterListing(listing)).toBe(false);
    expect(await fmContinue.marksAfterListing(listing)).toBe(false);
    expect(get).toHaveBeenCalledTimes(1);
    expect(fmContinue.watchMark('/v/c.mkv')).toBe('');
  });
});
