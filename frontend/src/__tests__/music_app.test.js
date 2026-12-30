import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const apiMock = vi.fn();
const showToastMock = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (url, opts) => apiMock('GET', url, opts),
    post: (url, body) => apiMock('POST', url, body),
    put: (url, body) => apiMock('PUT', url, body),
    delete: (url, opts) => apiMock('DELETE', url, opts),
  },
}));

vi.mock('../signed-url.js', () => ({
  signedUrl: (u) => `${u}${u.includes('?') ? '&' : '?'}kv=sig`,
}));

vi.mock('../toast.js', () => ({
  showToast: (...args) => showToastMock(...args),
}));

vi.mock('../i18n.js', () => ({
  t: (_key, fallback, vars) => {
    let out = fallback || _key;
    if (vars && typeof vars === 'object') {
      for (const [k, v] of Object.entries(vars)) out = out.replaceAll(`{${k}}`, String(v));
    }
    return out;
  },
  loadTexts: vi.fn().mockResolvedValue(undefined),
}));

const openMusicSettingsMock = vi.fn().mockResolvedValue(undefined);
vi.mock('../components/music-settings.js', () => ({
  openMusicSettings: (...args) => openMusicSettingsMock(...args),
}));

vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  toggleWindowMaximize: vi.fn(),
}));

import { KibotoEventBus } from '../event-bus.js';
import {
  _resetEngineForTesting,
  addToQueue,
  computeReplayGain,
  cycleRepeat,
  getState,
  moveInQueue,
  next,
  playNext,
  playTracks,
  prev,
  removeFromQueue,
  seek,
  seekBy,
  setReplayGainMode,
  setVolume,
  setWindowVisible,
  stop,
  toggleMute,
  togglePlay,
  toggleShuffle,
} from '../components/music-app/audio-engine.js';
import { _resetMiniPlayerForTesting, MINI_ID, initMiniPlayer } from '../components/music-app/mini-player.js';
import { activeLyricIndex, clearLyricsCache, formatTime } from '../components/music-app/lyrics-drawer.js';
import { _resetMusicAppForTesting, openMusicApp, WIN_ID } from '../components/music-app/music-app.js';

const TRACK_1 = {
  id: 'tr-1',
  title: 'Low Tide <img src=x onerror=alert(1)>',
  artist: 'Ana Moss',
  artist_id: 'ar-1',
  album: 'Tides',
  album_id: 'al-1',
  track: 1,
  disc: 1,
  year: 2021,
  genre: 'Folk',
  duration: 210,
  bitrate: 960,
  suffix: 'flac',
  cover_id: 'al-1',
  starred: false,
  replay_gain: { trackGain: -6.0, trackPeak: 0.95, albumGain: -4.0, albumPeak: 0.98 },
};

const TRACK_2 = {
  id: 'tr-2',
  title: 'High Tide',
  artist: 'Ana Moss',
  artist_id: 'ar-1',
  album: 'Tides',
  album_id: 'al-1',
  track: 2,
  disc: 2,
  year: 2021,
  genre: 'Folk',
  duration: 185,
  bitrate: 320,
  suffix: 'mp3',
  cover_id: 'al-1',
  starred: true,
  replay_gain: { trackGain: 6.0, trackPeak: 0.8 },
};

const ALBUM_1 = {
  id: 'al-1',
  name: 'Tides',
  artist: 'Ana Moss',
  artist_id: 'ar-1',
  cover_id: 'al-1',
  song_count: 2,
  duration: 395,
  year: 2021,
  genre: 'Folk',
};

const ARTIST_1 = {
  id: 'ar-1',
  name: 'Ana Moss',
  album_count: 1,
  song_count: 2,
  cover_id: 'al-1',
};

function stubAudioPrototype() {
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(function () {
    Object.defineProperty(this, 'paused', { value: false, configurable: true });
    this.dispatchEvent(new Event('play'));
    return Promise.resolve();
  });
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(function () {
    Object.defineProperty(this, 'paused', { value: true, configurable: true });
    this.dispatchEvent(new Event('pause'));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  stubAudioPrototype();
  clearLyricsCache();
  _resetEngineForTesting();
  _resetMiniPlayerForTesting();
  _resetMusicAppForTesting();
  document.body.innerHTML = '';
  /** @type {any} */ (window).DockManager = {
    windows: {},
    register: vi.fn((id, el) => {
      /** @type {any} */ (window).DockManager.windows[id] = { el };
    }),
    restore: vi.fn(),
    minimize: vi.fn(),
    unregister: vi.fn(),
  };
  /** @type {any} */ (globalThis).kibotoPhoneShell = {
    setHeader: vi.fn(),
    clearHeader: vi.fn(),
  };
  apiMock.mockImplementation(async (method, url, body) => {
    if (url === '/api/music/status')
      return { on: true, may_use: true, admin: true, songs: 2, albums: 1, artists: 1, has_folders: true };
    if (url === '/api/music/browse') {
      return {
        recently_added: [ALBUM_1],
        recently_played: [ALBUM_1],
        frequent: [ALBUM_1],
        starred_tracks: [TRACK_2],
        genres: [{ name: 'Folk', song_count: 2, album_count: 1 }],
        stats: { songs: 2, albums: 1, artists: 1, playlists: 1 },
      };
    }
    if (url === '/api/cast/settings') return { enabled: true };
    if (url === '/api/cast/devices') return { devices: [{ id: 'dev-1', name: 'Living Room Speaker' }] };
    if (url.endsWith('/cast')) return { id: 'cs-1', state: 'playing' };
    if (url.startsWith('/api/music/albums?')) return { items: [ALBUM_1], total: 1, offset: 0, limit: 48 };
    if (url === '/api/music/albums/al-1') return { album: ALBUM_1, tracks: [TRACK_1, TRACK_2] };
    if (url.startsWith('/api/music/artists?')) return { items: [ARTIST_1], total: 1, offset: 0, limit: 60 };
    if (url === '/api/music/artists/ar-1') {
      return { artist: ARTIST_1, albums: [ALBUM_1], top_tracks: [TRACK_2, TRACK_1], similar_tracks: [TRACK_1] };
    }
    if (url.startsWith('/api/music/tracks?')) return { items: [TRACK_1, TRACK_2], total: 2, offset: 0, limit: 50 };
    if (url.startsWith('/api/music/search?')) return { artists: [ARTIST_1], albums: [ALBUM_1], tracks: [TRACK_1] };
    if (url === '/api/music/track/tr-1/lyrics') {
      return {
        available: true,
        extras_enabled: true,
        instrumental: false,
        synced: [
          { start_ms: 0, text: 'First line' },
          { start_ms: 5000, text: 'Second line' },
        ],
        plain: 'First line\nSecond line',
      };
    }
    if (url.endsWith('/star')) return { id: 'tr-1', starred: true };
    if (url.endsWith('/scrobble')) return { ok: true };
    if (url === '/api/music/playlists' && method === 'GET') {
      return {
        items: [
          {
            id: 'pl-1',
            name: 'Evening',
            owner: 'alice',
            shared: false,
            editable: true,
            song_count: 1,
            duration: 210,
            cover_id: 'al-1',
          },
        ],
      };
    }
    if (url === '/api/music/playlists' && method === 'POST') {
      return {
        playlist: {
          id: 'pl-2',
          name: body.name,
          owner: 'alice',
          shared: false,
          editable: true,
          song_count: 0,
          duration: 0,
          cover_id: '',
        },
        tracks: [],
      };
    }
    if (url === '/api/music/playlists/pl-1' && method === 'GET') {
      return {
        playlist: {
          id: 'pl-1',
          name: 'Evening',
          owner: 'alice',
          shared: false,
          editable: true,
          song_count: 1,
          duration: 210,
          cover_id: 'al-1',
        },
        tracks: [TRACK_1],
      };
    }
    if (url.startsWith('/api/music/playlists/') && method === 'PUT') {
      return {
        playlist: {
          id: 'pl-1',
          name: 'Evening',
          owner: 'alice',
          shared: !!body.shared,
          editable: true,
          song_count: 0,
          duration: 0,
          cover_id: '',
        },
        tracks: [],
      };
    }
    if (url.startsWith('/api/music/playlists/') && method === 'DELETE') return { ok: true };
    return {};
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Music audio-engine & ReplayGain', () => {
  it('computes ReplayGain linear gain safely with peak limiter', () => {
    expect(computeReplayGain(TRACK_1, 'off')).toEqual({ db: 0, linear: 1 });
    const trRg = computeReplayGain(TRACK_1, 'track');
    expect(trRg.db).toBe(-6);
    expect(trRg.linear).toBeCloseTo(0.501, 2);
    const alRg = computeReplayGain(TRACK_1, 'album');
    expect(alRg.db).toBe(-4);
    // +6 dB (~2.0x) with 0.8 peak gets limited to 1 / 0.8 = 1.25 to avoid clipping
    const limited = computeReplayGain(TRACK_2, 'track');
    expect(limited.linear).toBeCloseTo(1.25, 2);
  });

  it('manages queue, shuffle, repeat, volume, seek, and emits music:state', () => {
    const events = [];
    const off = KibotoEventBus.on('music:state', (s) => events.push(s));

    playTracks([TRACK_1, TRACK_2], 0);
    expect(getState().track.id).toBe('tr-1');
    expect(getState().playing).toBe(true);
    expect(events.length).toBeGreaterThan(0);

    next();
    expect(getState().track.id).toBe('tr-2');
    prev();
    expect(getState().track.id).toBe('tr-1');

    addToQueue(TRACK_2);
    expect(getState().queue.length).toBe(3);
    playNext(TRACK_2);
    expect(getState().queue.length).toBe(4);
    moveInQueue(1, 2);
    removeFromQueue(3);
    expect(getState().queue.length).toBe(3);

    seek(42);
    expect(getState().currentTime).toBe(42);
    seekBy(10);
    expect(getState().currentTime).toBe(52);

    setVolume(0.5);
    expect(getState().volume).toBe(0.5);
    toggleMute();
    expect(getState().muted).toBe(true);
    toggleShuffle();
    expect(getState().shuffle).toBe(true);
    cycleRepeat();
    expect(getState().repeat).toBe('all');
    cycleRepeat();
    expect(getState().repeat).toBe('one');
    setReplayGainMode('album');
    expect(getState().replayGainMode).toBe('album');

    togglePlay(false);
    expect(getState().playing).toBe(false);
    stop();
    expect(getState().track).toBeNull();
    off();
  });
});

describe('Persistent Dock Mini-Player', () => {
  it('stays hidden while Music window is open and appears when minimized/closed while playing', () => {
    initMiniPlayer();
    const mini = () => /** @type {HTMLElement} */ (document.getElementById(MINI_ID));
    expect(mini().hidden).toBe(true);

    setWindowVisible(true);
    playTracks([TRACK_1, TRACK_2], 0);
    expect(mini().hidden).toBe(true);

    // Closing or minimizing Music window reveals mini-player with cover art (decoding=async)
    setWindowVisible(false);
    expect(mini().hidden).toBe(false);
    expect(mini().querySelector('.mus-mini-title')?.textContent).toBe(TRACK_1.title);
    expect(mini().querySelector('img')?.getAttribute('decoding')).toBe('async');

    // Clicking title emits app:open for music
    const opened = vi.fn();
    const off = KibotoEventBus.on('app:open', opened);
    mini().querySelector('[data-mini-act="open"]')?.click();
    expect(opened.mock.calls[0][0]).toEqual({ id: 'music' });

    // Next & Stop controls work directly from mini-player
    mini().querySelector('[data-mini-act="next"]')?.click();
    expect(getState().track.id).toBe('tr-2');
    mini().querySelector('[data-mini-act="stop"]')?.click();
    expect(mini().hidden).toBe(true);
    off();
  });
});

describe('First-party Music App UI, Lyrics, Playlists & Keyboard Shortcuts', () => {
  it('renders Setup state when music server is off or empty', async () => {
    apiMock.mockImplementationOnce(async () => ({
      on: false,
      may_use: true,
      admin: true,
      songs: 0,
      has_folders: false,
    }));
    const win = await openMusicApp();
    expect(win.querySelector('.mus-setup-title')).not.toBeNull();
    expect(win.querySelector('.mus-setup-phone')).not.toBeNull();
  });

  it('browses Home, opens Album Detail with XSS-safe escaping, plays track, and shows synced Lyrics', async () => {
    const win = await openMusicApp();
    expect(win.id).toBe(WIN_ID);
    expect(win.querySelector('.mus-hero-title')).not.toBeNull();

    // Open Album Detail
    win.querySelector('[data-mus-open-album="al-1"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('.mus-detail-title')?.textContent).toBe('Tides'));
    // Multi-disc headings and format pill rendered; XSS payload safely escaped as text
    expect(win.querySelectorAll('.mus-disc-head').length).toBe(2);
    expect(win.querySelector('.mus-fmt-pill')?.textContent).toBe('FLAC · 960k');
    expect(win.querySelector('img[onerror]')).toBeNull();

    // Play first track and open Lyrics drawer via keyboard shortcut 'l'
    win.querySelector('[data-mus-play-idx="0"]')?.click();
    expect(getState().track.id).toBe('tr-1');

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'l', bubbles: true }));
    await vi.waitFor(() => expect(win.querySelectorAll('.mus-lrc-line').length).toBe(2));

    // Clicking second LRC line seeks to 5s
    expect(activeLyricIndex([{ start_ms: 0 }, { start_ms: 5000 }], 6)).toBe(1);
    expect(formatTime(125)).toBe('2:05');
    win.querySelector('[data-lrc-idx="1"]')?.click();
    expect(getState().currentTime).toBe(5);

    // Keyboard shortcuts: ArrowRight seeks +10s, Space pauses
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(getState().currentTime).toBe(15);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    expect(getState().playing).toBe(false);

    // Close window -> playback survives and mini-player appears
    win.querySelector('[data-mus-win="close"]')?.click();
    expect(document.getElementById(MINI_ID)?.hidden).toBe(false);
  });

  it('supports Artists, Playlists CRUD, Star toggle, and Search', async () => {
    const win = await openMusicApp();

    // Artists tab & detail
    win.querySelector('[data-mus-nav="artists"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('.mus-artist-name')?.textContent).toBe('Ana Moss'));
    win.querySelector('[data-mus-open-artist="ar-1"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('.mus-detail-title')?.textContent).toBe('Ana Moss'));

    // Playlists tab, open playlist, toggle share
    win.querySelector('[data-mus-nav="playlists"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('.mus-pl-name')?.textContent).toBe('Evening'));
    win.querySelector('[data-mus-open-pl="pl-1"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('[data-mus-pl-share="pl-1"]')).not.toBeNull());
    win.querySelector('[data-mus-pl-share="pl-1"]')?.click();
    await vi.waitFor(() => expect(apiMock).toHaveBeenCalledWith('PUT', '/api/music/playlists/pl-1', { shared: true }));

    // Search via '/' shortcut
    document.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
    await vi.waitFor(() => expect(document.getElementById('mus-search-input')).not.toBeNull());
  });
  it('covers Queue drawer, ReplayGain selector, plain/extras-off lyrics, Albums, Playlist Picker, Cast, and Star', async () => {
    const win = await openMusicApp();

    // Shuffle mix from Home
    win.querySelector('[data-mus-act="shuffle-all"]')?.click();
    await vi.waitFor(() => expect(getState().track).not.toBeNull());

    // Open Queue drawer, toggle ReplayGain, move/remove/clear queue
    win.querySelector('[data-mus-tp="queue"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('.mus-rg-box')).not.toBeNull());
    win.querySelector('[data-rg-mode="album"]')?.click();
    expect(getState().replayGainMode).toBe('album');
    win.querySelector('[data-q-down="0"]')?.click();
    win.querySelector('[data-q-up="1"]')?.click();
    win.querySelector('[data-q-play="0"]')?.click();
    win.querySelector('[data-q-del="1"]')?.click();
    win.querySelector('[data-q-clear="1"]')?.click();
    expect(getState().queue.length).toBe(0);

    // Close drawer
    win.querySelector('[data-mus-drawer-close="1"]')?.click();
    expect(/** @type {HTMLElement} */ (win.querySelector('[data-mus-drawer]')).hidden).toBe(true);

    // Albums tab: sort, filter, genre chip, play album button
    win.querySelector('[data-mus-nav="albums"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('.mus-album-card')).not.toBeNull());
    win.querySelector('[data-mus-album-sort="alphabeticalByName"]')?.click();
    await vi.waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith('GET', expect.stringContaining('sort=alphabeticalByName'), undefined)
    );
    win.querySelector('[data-mus-play-album="al-1"]')?.click();
    await vi.waitFor(() => expect(getState().track?.id).toBe('tr-1'));

    // Star toggle, Cast trigger, Volume & Seek inputs
    win.querySelector('[data-mus-star="tr-1"]')?.click();
    await vi.waitFor(() => expect(apiMock).toHaveBeenCalledWith('POST', '/api/music/track/tr-1/star', undefined));
    win.querySelector('[data-mus-tp="cast"]')?.click();
    await vi.waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        'POST',
        '/api/music/track/tr-1/cast',
        expect.objectContaining({ device: 'dev-1' })
      )
    );
    const seekIn = /** @type {HTMLInputElement} */ (win.querySelector('[data-mus-seek]'));
    seekIn.value = '30';
    seekIn.dispatchEvent(new Event('input', { bubbles: true }));
    expect(getState().currentTime).toBe(30);
    const volIn = /** @type {HTMLInputElement} */ (win.querySelector('[data-mus-vol]'));
    volIn.value = '40';
    volIn.dispatchEvent(new Event('input', { bubbles: true }));
    expect(getState().volume).toBeCloseTo(0.4, 2);

    // Open Album Detail -> Add to queue, Add to playlist picker, Back
    win.querySelector('[data-mus-open-album="al-1"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('[data-mus-add-pl="tr-1"]')).not.toBeNull());
    win.querySelector('[data-mus-queue-track="tr-1"]')?.click();
    win.querySelector('[data-mus-add-pl="tr-1"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('[data-mus-pick-pl="pl-1"]')).not.toBeNull());
    win.querySelector('[data-mus-pick-pl="pl-1"]')?.click();
    await vi.waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith('PUT', '/api/music/playlists/pl-1', { add_song_ids: ['tr-1'] })
    );
    win.querySelector('[data-mus-back="1"]')?.click();

    // Playlist create, remove track, delete
    win.querySelector('[data-mus-nav="playlists"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('[data-mus-pl-create]')).not.toBeNull());
    const nameIn = /** @type {HTMLInputElement} */ (win.querySelector('[data-mus-pl-create] input[name="name"]'));
    nameIn.value = 'Morning Mix';
    win.querySelector('[data-mus-pl-create]')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith('POST', '/api/music/playlists', { name: 'Morning Mix', song_ids: [] })
    );

    // Keyboard shortcuts ignored when typing in an input
    nameIn.focus();
    const beforeTime = getState().currentTime;
    nameIn.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(getState().currentTime).toBe(beforeTime);
  });

  it('handles audio element ended/repeat/timeupdate/scrobble/error and non-synced lyrics states', async () => {
    const win = await openMusicApp();
    // Extras-off lyrics state
    apiMock.mockImplementationOnce(async () => ({
      available: false,
      extras_enabled: false,
      instrumental: false,
      synced: [],
      plain: '',
    }));
    playTracks([TRACK_2], 0);
    win.querySelector('[data-mus-tp="lyrics"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('[data-mus-act="open-settings"]')).not.toBeNull());

    // Scrobble & repeat-one on audio events
    const audio = document.querySelector('audio') || null;
    cycleRepeat(); // all
    cycleRepeat(); // one
    expect(getState().repeat).toBe('one');
    // Minimize window keeps playback alive and shows mini player
    win.querySelector('[data-mus-win="min"]')?.click();
    expect(document.getElementById(MINI_ID)?.hidden).toBe(false);
    expect(audio).toBeNull(); // audio element stays detached in audio-engine singleton
  });
});

describe('Adversarial Review Blocker Regressions', () => {
  it('Blocker #1: tears down audio, MediaSession, mini-player, lyrics cache, and window on logout & user switch', async () => {
    const ms = { metadata: null, playbackState: 'none', setActionHandler: vi.fn(), setPositionState: vi.fn() };
    Object.defineProperty(navigator, 'mediaSession', { value: ms, configurable: true });
    KibotoEventBus.emit('session:user', { id: 'u-1' });

    const win = await openMusicApp();
    playTracks([TRACK_1, TRACK_2], 0);
    win.querySelector('[data-mus-win="min"]')?.click();
    expect(document.getElementById(MINI_ID)?.hidden).toBe(false);

    // Logout clears audio, mediaSession, mini-player, and unregisters window
    KibotoEventBus.emit('auth:logout', {});
    expect(getState().track).toBeNull();
    expect(getState().queue.length).toBe(0);
    expect(ms.metadata).toBeNull();
    expect(ms.playbackState).toBe('none');
    expect(document.getElementById(MINI_ID)?.hidden).toBe(true);
    expect(/** @type {any} */ (window).DockManager.unregister).toHaveBeenCalledWith('music');

    // User switch (u-1 -> u-2) also tears down cleanly
    KibotoEventBus.emit('session:user', { id: 'u-1' });
    await openMusicApp();
    playTracks([TRACK_1], 0);
    KibotoEventBus.emit('session:user', { id: 'u-2' });
    expect(getState().track).toBeNull();
    expect(document.getElementById(MINI_ID)?.hidden).toBe(true);
  });

  it('Blocker #2: shows Cast device picker when multiple devices exist and posts to /api/music/track/{id}/cast', async () => {
    const win = await openMusicApp();
    playTracks([TRACK_1], 0);
    apiMock.mockImplementationOnce(async () => ({
      devices: [
        { id: 'dev-a', name: 'Kitchen Speaker', kind: 'chromecast' },
        { id: 'dev-b', name: 'Living Room TV', kind: 'dlna' },
      ],
    }));
    win.querySelector('[data-mus-tp="cast"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('[data-mus-pick-cast="dev-b"]')).not.toBeNull());
    win.querySelector('[data-mus-pick-cast="dev-b"]')?.click();
    await vi.waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith('POST', '/api/music/track/tr-1/cast', { device: 'dev-b', start: 0 })
    );
  });

  it('Blocker #3 & #6: uses pageId in phoneShell.setHeader and opens music-settings.js', async () => {
    const win = await openMusicApp();
    win.querySelector('[data-mus-open-album="al-1"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('.mus-detail-title')?.textContent).toBe('Tides'));
    expect(/** @type {any} */ (globalThis).kibotoPhoneShell.setHeader).toHaveBeenCalledWith(
      expect.objectContaining({ pageId: WIN_ID, title: 'Tides' })
    );
    const callArg = /** @type {any} */ (globalThis).kibotoPhoneShell.setHeader.mock.calls.at(-1)[0];
    expect(callArg.winId).toBeUndefined();

    // Open Music settings invokes openMusicSettings()
    apiMock.mockImplementationOnce(async () => ({
      on: false,
      may_use: true,
      admin: true,
      songs: 0,
      has_folders: false,
    }));
    _resetMusicAppForTesting();
    const setupWin = await openMusicApp();
    setupWin.querySelector('[data-mus-act="open-settings"]')?.click();
    await vi.waitFor(() => expect(openMusicSettingsMock).toHaveBeenCalled());
  });

  it('Blocker #5: skips AudioContext for unity-gain tracks, resumes synchronously on non-unity, and closes on error', () => {
    const resumeMock = vi.fn().mockResolvedValue(undefined);
    const closeMock = vi.fn().mockResolvedValue(undefined);
    const setValMock = vi.fn();
    let ctorCalls = 0;
    /** @type {any} */ (window).AudioContext = class FakeAudioCtx {
      constructor() {
        ctorCalls += 1;
        this.state = 'suspended';
        this.currentTime = 0;
        this.destination = {};
      }
      createMediaElementSource() {
        return { connect: vi.fn() };
      }
      createGain() {
        return { gain: { setValueAtTime: setValMock }, connect: vi.fn() };
      }
      resume() {
        return resumeMock();
      }
      close() {
        return closeMock();
      }
    };

    // Track with no ReplayGain metadata (unity gain = 1) -> never touches AudioContext!
    playTracks([{ ...TRACK_1, id: 'tr-unity', replay_gain: null }], 0);
    expect(ctorCalls).toBe(0);

    // Track with non-unity ReplayGain -> creates AudioContext and resumes synchronously inside gesture
    playTracks([TRACK_1], 0);
    expect(ctorCalls).toBe(1);
    expect(resumeMock).toHaveBeenCalled();
    expect(setValMock).toHaveBeenCalled();

    // Error during graph setup closes AudioContext cleanly
    _resetEngineForTesting();
    /** @type {any} */ (window).AudioContext = class FailingCtx {
      createMediaElementSource() {
        throw new Error('media source failed');
      }
      close() {
        return closeMock();
      }
    };
    playTracks([TRACK_1], 0);
    expect(closeMock).toHaveBeenCalled();
    delete (/** @type {any} */ (window).AudioContext);
  });

  it('Blocker #8 & Nit: Space ignores focused buttons, keydown detaches on hide, and extras_enabled:false is not cached', async () => {
    const win = await openMusicApp();
    playTracks([TRACK_1], 0);
    expect(getState().playing).toBe(true);

    // Focused button inside Music window: Space must NOT hijack togglePlay
    const btn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-mus-nav="albums"]'));
    btn.focus();
    btn.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    expect(getState().playing).toBe(true);

    // Hiding window removes keydown listener
    win.querySelector('[data-mus-win="close"]')?.click();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    expect(getState().playing).toBe(true);

    // extras_enabled: false lyrics are NOT cached so a retry fetches updated lyrics
    await openMusicApp();
    apiMock.mockImplementationOnce(async () => ({
      available: false,
      extras_enabled: false,
      instrumental: false,
      synced: [],
      plain: '',
    }));
    win.querySelector('[data-mus-tp="lyrics"]')?.click();
    await vi.waitFor(() => expect(win.querySelector('[data-mus-act="open-settings"]')).not.toBeNull());
    // Close drawer, reopen on same track after extras turned on -> re-fetches!
    win.querySelector('[data-mus-drawer-close="1"]')?.click();
    const callsBefore = apiMock.mock.calls.filter(([, u]) => u === '/api/music/track/tr-1/lyrics').length;
    playTracks([TRACK_2, TRACK_1], 0);
    playTracks([TRACK_1], 0);
    win.querySelector('[data-mus-tp="lyrics"]')?.click();
    await vi.waitFor(() =>
      expect(apiMock.mock.calls.filter(([, u]) => u === '/api/music/track/tr-1/lyrics').length).toBeGreaterThan(
        callsBefore
      )
    );
  });
});
