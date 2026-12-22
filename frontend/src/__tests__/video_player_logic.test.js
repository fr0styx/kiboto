// The video player's decisions: direct play or conversion (and why), subtitles on the right clock,
// live seeks that don't trip over a busy NAS, resume points, chapters and seek previews.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { canPlayHere, compatMode, containerPlaysHere, videoTypesFor } from '../components/media-support.js';
import { choosePlan, liveUrl, whyLines, hlsBody, hlsPlaylist, audioTracks } from '../components/player/plan.js';
import {
  fillTrack,
  normLang,
  parseVtt,
  pickInitial,
  shiftedCues,
  sidecarsFromNames,
  subtitleChoices,
  subtitleUrl,
} from '../components/player/subtitles.js';
import { createLiveSource, resetHeadProbe, streamStart } from '../components/player/live.js';
import {
  createProgressSaver,
  isFinished,
  loadProgress,
  nextItem,
  resumePoint,
  _test,
} from '../components/player/progress.js';
import { chapterMarks, chaptersOf, introAt, parseThumbVtt, thumbAt } from '../components/player/timeline.js';
import { attachTouch, setMediaSession } from '../components/player/device.js';
import { loadPrefs, savePrefs, syncFor } from '../components/player/prefs.js';

/** A browser that plays what the list names (codec strings or parts of them). */
const browser = (types) => ({ canPlayType: (ty) => (types.some((x) => ty.includes(x)) ? 'probably' : '') });
const CHROME = browser(['avc1', 'vp09', 'vp9', 'av01', 'mp4a', 'opus']);
const SAFARI = browser(['avc1', 'hvc1.1', 'hvc1.2.4.L153.B0', 'ac-3', 'ec-3', 'mpegurl']);

const movie = {
  container: 'matroska,webm',
  duration: 5400,
  video: { codec: 'h264', width: 1920, height: 1080, bit_depth: 8 },
  audio: { codec: 'aac', channels: 2 },
  audio_streams: [
    {
      index: 1,
      codec: 'aac',
      language: 'eng',
      title: 'Stereo',
      channels: 2,
      layout: 'stereo',
      default: true,
      browser_ok: true,
    },
    {
      index: 2,
      codec: 'dts',
      language: 'ger',
      title: '',
      channels: 6,
      layout: '5.1',
      default: false,
      browser_ok: false,
    },
  ],
  subtitle_streams: [
    { index: 3, codec: 'subrip', language: 'eng', title: '', forced: false, default: false, kind: 'text' },
    { index: 4, codec: 'subrip', language: 'ger', title: 'Forced', forced: true, default: false, kind: 'text' },
    { index: 5, codec: 'hdmv_pgs_subtitle', language: 'fre', title: '', forced: false, default: false, kind: 'image' },
  ],
  sidecar_subtitles: [{ path: '/m/Film.en.srt', language: 'en', label: 'English', format: 'srt' }],
  chapters: [
    { start: 0, end: 90, title: 'Intro' },
    { start: 90, end: 2000, title: 'Part 1' },
    { start: 2000, end: 5400, title: 'Part 2' },
  ],
};

describe('direct play first, conversion only when needed', () => {
  it('MKV plays as it is in Chromium and Firefox, and is repacked in Safari', () => {
    expect(containerPlaysHere(movie, 'Film.mkv', CHROME, 'chromium')).toBe('try');
    expect(containerPlaysHere(movie, 'Film.mkv', CHROME, 'firefox')).toBe('try');
    expect(containerPlaysHere(movie, 'Film.mkv', SAFARI, 'safari')).toBe('no');
    const chrome = choosePlan(movie, 'Film.mkv', '/m/Film.mkv', {}, CHROME, 'chromium');
    expect(chrome).toMatchObject({ kind: 'direct', tryDirect: true, src: '/api/fs/stream?path=%2Fm%2FFilm.mkv' });
    const safari = choosePlan(movie, 'Film.mkv', '/m/Film.mkv', {}, SAFARI, 'safari');
    expect(safari).toMatchObject({ kind: 'live', mode: 'copy' });
    expect(whyLines(safari.reasons, 'Film.mkv')[0]).toBe(
      "This browser can't open MKV files, so this Kiboto repacks the video."
    );
  });

  it('Dolby sound plays in Safari, DTS is converted with the picture kept', () => {
    const ac3 = { ...movie, container: 'mov,mp4', audio: { codec: 'eac3', channels: 6 }, audio_streams: [] };
    expect(canPlayHere(ac3, 'a.mp4', SAFARI, 'safari')).toBe(true);
    expect(canPlayHere(ac3, 'a.mp4', CHROME, 'chromium')).toBe(false);
    const dts = { ...ac3, audio: { codec: 'dts', channels: 6 } };
    const p = choosePlan(dts, 'a.mp4', '/a.mp4', {}, SAFARI, 'safari');
    expect(p.mode).toBe('copy');
    expect(whyLines(p.reasons)).toEqual(["This browser can't play DTS sound, so this Kiboto converts the sound."]);
  });

  it('asks about 10-bit HEVC with the Main 10 codec string', () => {
    const v = { codec: 'hevc', bit_depth: 10 };
    expect(videoTypesFor(v)[0]).toBe('video/mp4; codecs="hvc1.2.4.L153.B0"');
    const hdr = { container: 'mov,mp4', video: v, audio: { codec: 'aac' } };
    expect(canPlayHere(hdr, 'a.mov', SAFARI, 'safari')).toBe(true);
    expect(canPlayHere(hdr, 'a.mov', browser(['avc1', 'hvc1.1']), 'safari')).toBe(false);
    expect(compatMode(hdr, browser(['avc1']))).toBe('full');
  });

  it('a chosen sound track, drawn-in subtitles or a smaller size restart a live conversion with those settings', () => {
    const mp4 = { ...movie, container: 'mov,mp4' };
    expect(choosePlan(mp4, 'a.mp4', '/a.mp4', {}, CHROME, 'chromium').kind).toBe('direct');
    const alt = choosePlan(mp4, 'a.mp4', '/a.mp4', { audio: 2, channels: 6 }, CHROME, 'chromium');
    expect(alt).toMatchObject({ kind: 'live', mode: 'copy', opts: { audio: 2, channels: 6 } });
    expect(liveUrl('/a.mp4', { ...alt.opts, start: 61.5 })).toBe(
      '/api/fs/stream/compat?path=%2Fa.mp4&start=61.50&mode=copy&audio=2&channels=6'
    );
    const burn = choosePlan(mp4, 'a.mp4', '/a.mp4', { burn: 5 }, CHROME, 'chromium');
    expect(burn).toMatchObject({ kind: 'live', mode: 'full', opts: { burn: 5 } });
    const small = choosePlan(mp4, 'a.mp4', '/a.mp4', { q: '720' }, CHROME, 'chromium');
    expect(liveUrl('/a.mp4', { ...small.opts, start: 0 })).toContain('&q=720');
    // the default track is no reason to convert
    expect(choosePlan(mp4, 'a.mp4', '/a.mp4', { audio: 1 }, CHROME, 'chromium').kind).toBe('direct');
  });

  it('plays an HLS session natively in Safari when this Kiboto offers it, never an address from elsewhere', () => {
    const avi = { ...movie, container: 'avi', hls: true, audio_streams: [] };
    expect(choosePlan(avi, 'a.avi', '/a.avi', {}, SAFARI, 'safari')).toMatchObject({ kind: 'hls', mode: 'full' });
    expect(choosePlan(avi, 'a.avi', '/a.avi', {}, CHROME, 'chromium').kind).toBe('live');
    expect(choosePlan(avi, 'a.avi', '/a.avi', { live: true }, SAFARI, 'safari').kind).toBe('live');
    expect(choosePlan({ ...avi, hls: undefined }, 'a.avi', '/a.avi', {}, SAFARI, 'safari').kind).toBe('live');
    // the person's choices go into the session
    const alt = choosePlan(
      { ...avi, audio_streams: movie.audio_streams },
      'a.avi',
      '/a.avi',
      { audio: 2, q: '720' },
      SAFARI,
      'safari'
    );
    expect(alt.kind).toBe('hls');
    expect(hlsBody('/a.avi', alt.opts)).toEqual({ path: '/a.avi', audio: 2, q: '720' });
    expect(hlsPlaylist({ playlist_url: 'https://evil.example/x.m3u8' })).toBeNull();
    expect(hlsPlaylist({ playlist_url: '/api/fs/hls/s2/index.m3u8' })).toBe('/api/fs/hls/s2/index.m3u8');
  });

  it('a short clip converts to a kept file, and after direct play failed it says so', () => {
    const clip = {
      container: 'mov,mp4',
      duration: 30,
      video: { codec: 'h264', bit_depth: 8 },
      audio: { codec: 'aac' },
    };
    const forced = choosePlan(clip, 'a.mp4', '/a.mp4', { force: true }, CHROME, 'chromium');
    expect(forced).toMatchObject({ kind: 'file', mode: 'copy' });
    expect(whyLines(forced.reasons)[0]).toMatch(/couldn't play the file as it is/);
    expect(audioTracks(movie).map((a) => a.index)).toEqual([1, 2]);
  });

  it('a video in an encrypted folder (keep: false) always streams live: no kept copy, none asked for', () => {
    const clip = {
      container: 'mov,mp4',
      duration: 30,
      keep: false,
      video: { codec: 'h264', bit_depth: 8 },
      audio: { codec: 'aac' },
    };
    const short = choosePlan(clip, 'a.mp4', '/a.mp4', { force: true }, CHROME, 'chromium');
    expect(short).toMatchObject({ kind: 'live', mode: 'copy', prepare: null });
    const long = choosePlan({ ...clip, duration: 5400 }, 'a.mp4', '/a.mp4', { force: true }, CHROME, 'chromium');
    expect(long).toMatchObject({ kind: 'live', prepare: null });
    const kept = choosePlan({ ...clip, duration: 5400, keep: true }, 'a.mp4', '/a.mp4', { force: true }, CHROME);
    expect(kept.prepare).toContain('/api/fs/video/converted');
  });
});

describe('subtitles', () => {
  it('lists off, files, text tracks and picture tracks, with their addresses', () => {
    const c = subtitleChoices(movie, movie.sidecar_subtitles);
    expect(c.map((x) => x.id)).toEqual(['off', 'side:/m/Film.en.srt', 'emb:3', 'emb:4', 'img:5']);
    expect(subtitleUrl('/m/Film.mkv', c[1])).toBe('/api/fs/subtitles?path=%2Fm%2FFilm.en.srt');
    expect(subtitleUrl('/m/Film.mkv', c[2])).toBe('/api/fs/subtitles?path=%2Fm%2FFilm.mkv&stream=3');
    const local = sidecarsFromNames(['Film.mkv', 'Film.de.srt', 'Other.srt', 'Film.vtt'], '/m/Film.mkv');
    expect(local.map((s) => [s.path, s.language])).toEqual([
      ['/m/Film.de.srt', 'de'],
      ['/m/Film.vtt', ''],
    ]);
    expect(subtitleUrl('/m/Film.mkv', { kind: 'side', ...local[0] })).toBe('/api/fs/download?path=%2Fm%2FFilm.de.srt');
  });

  it('uses the addresses this Kiboto gives, also for subtitles saved in its data folder', () => {
    const saved = [
      {
        path: '/m/Film.mkv',
        saved: 'Film.en.srt',
        language: 'en',
        url: '/api/fs/subtitles?path=%2Fm%2FFilm.mkv&saved=Film.en.srt',
      },
      {
        path: '/m/Film.mkv',
        saved: 'Film.de.srt',
        language: 'de',
        url: '/api/fs/subtitles?path=%2Fm%2FFilm.mkv&saved=Film.de.srt',
      },
    ];
    const c = subtitleChoices({ ...movie, subtitle_streams: [] }, saved);
    expect(c.map((x) => x.id)).toEqual(['off', 'saved:Film.en.srt', 'saved:Film.de.srt']);
    expect(subtitleUrl('/m/Film.mkv', c[2])).toBe('/api/fs/subtitles?path=%2Fm%2FFilm.mkv&saved=Film.de.srt');
    const stream = { index: 3, kind: 'text', url: '/api/fs/subtitles?path=%2Fm%2FFilm.mkv&stream=3' };
    expect(subtitleUrl('/m/Film.mkv', stream)).toBe(stream.url);
    expect(subtitleUrl('/m/Film.mkv', { ...stream, url: 'https://evil.example/x.vtt' })).toBe(stream.url);
  });

  it('remembers the pick per sound language and starts forced tracks on their own', () => {
    const c = subtitleChoices(movie, movie.sidecar_subtitles);
    expect(pickInitial(c, { subsByAudio: { de: 'off' } }, 'ger')).toBe('off');
    expect(pickInitial(c, { subsByAudio: { ja: 'en' } }, 'jpn')).toBe('side:/m/Film.en.srt');
    expect(pickInitial(c, { subsByAudio: {} }, 'ger')).toBe('emb:4'); // forced German for German sound
    expect(pickInitial(subtitleChoices({ subtitle_streams: [movie.subtitle_streams[2]] }, []), {}, 'eng')).toBe('off');
    expect(normLang('ger')).toBe('de');
    expect(normLang('und')).toBe('');
  });

  it('reads WebVTT and SubRip', () => {
    const vtt =
      'WEBVTT\n\n00:00:01.000 --> 00:00:02.500 align:start\nHello\n\n01:02:03.004 --> 01:02:04.000\n<i>Two</i>\nlines\n';
    expect(parseVtt(vtt)).toEqual([
      { start: 1, end: 2.5, text: 'Hello', settings: 'align:start' },
      { start: 3723.004, end: 3724, text: '<i>Two</i>\nlines', settings: '' },
    ]);
    expect(parseVtt('1\n00:00:05,000 --> 00:00:06,000\nSRT line\n')[0]).toMatchObject({
      start: 5,
      end: 6,
      text: 'SRT line',
    });
  });

  it('puts cues on the converted stream clock: file time + sync - where the stream started (the sync bug)', () => {
    const cues = [
      { start: 100, end: 102, text: 'a', settings: '' },
      { start: 30, end: 31, text: 'gone', settings: '' },
    ];
    expect(shiftedCues(cues, -90)).toEqual([{ start: 10, end: 12, text: 'a', settings: '' }]);
    const added = [];
    const track = { cues: [{ old: true }], removeCue: vi.fn(), addCue: (c) => added.push(c) };
    class Cue {
      constructor(s, e, text) {
        Object.assign(this, { startTime: s, endTime: e, text, line: 'auto', snapToLines: true });
      }
    }
    expect(fillTrack(track, cues, 0.5 - 90, 'top', Cue)).toBe(1);
    expect(track.removeCue).toHaveBeenCalledTimes(1);
    expect(added[0]).toMatchObject({ startTime: 10.5, endTime: 12.5, line: 1, snapToLines: true });
    // raised: lines from the bottom, so two cues shown at once stack instead of drawing over each other
    added.length = 0;
    fillTrack(track, cues, 0.5 - 90, 'raised', Cue);
    expect(added[0]).toMatchObject({ line: -4, snapToLines: true });
  });

  it('refilling a track that is switched off leaves one set of cues, not one more each time (stacked captions)', () => {
    // a browser's track: its list is there whatever the mode, but `cues` reads null while it is off
    const list = [];
    const track = {
      mode: 'showing',
      get cues() {
        return this.mode === 'disabled' ? null : list.slice();
      },
      addCue: (c) => list.push(c),
      removeCue: (c) => list.splice(list.indexOf(c), 1),
    };
    class Cue {
      constructor(s, e, text) {
        Object.assign(this, { startTime: s, endTime: e, text });
      }
    }
    const cues = [
      { start: 5, end: 6, text: 'one', settings: '' },
      { start: 7, end: 8, text: 'two', settings: '' },
    ];
    fillTrack(track, cues, 0, 'bottom', Cue);
    for (const shift of [-0.7, -1.4, -2.1]) {
      track.mode = 'disabled'; // subs-ui turns every track off before it shows the chosen one
      fillTrack(track, cues, shift, 'bottom', Cue);
      track.mode = 'showing';
    }
    expect(list).toHaveLength(2);
    expect(list.map((c) => c.startTime)).toEqual([2.9, 4.9]);
  });
});

function fakeMedia() {
  const m = {
    srcs: [],
    _src: '',
    get src() {
      return this._src;
    },
    set src(v) {
      this._src = v;
      this.srcs.push(v);
    },
    removeAttribute: vi.fn(function () {
      this._src = '';
    }),
    load: vi.fn(),
    play: vi.fn(() => Promise.resolve()),
    pause: vi.fn(),
  };
  return m;
}

describe('live conversion: seeks and a busy NAS', () => {
  beforeEach(() => vi.useFakeTimers());

  it('a run of seeks becomes one restart, after the old connection is closed', () => {
    const media = fakeMedia();
    const fetchImpl = vi.fn(async () => ({ status: 405, headers: { get: () => null } }));
    const live = createLiveSource({ media, urlFor: (s) => `/c?start=${s}`, onStatus: () => {}, fetchImpl });
    live.start(0);
    expect(media.srcs).toEqual(['/c?start=0']);
    live.seek(10);
    live.seek(20);
    live.seek(30);
    expect(media.removeAttribute).toHaveBeenCalledWith('src');
    expect(live.offset).toBe(30);
    vi.advanceTimersByTime(400);
    expect(media.srcs).toEqual(['/c?start=0', '/c?start=30']);
    vi.useRealTimers();
  });

  it('503 means busy: tries again with growing pauses, then offers Try again; never "can\'t play"', async () => {
    const media = fakeMedia();
    const seen = [];
    const fetchImpl = vi.fn(async (url, o) => (o && o.method === 'HEAD' ? { status: 405 } : { status: 503 }));
    const live = createLiveSource({
      media,
      urlFor: (s) => `/c?start=${s}`,
      onStatus: (k, d) => seen.push([k, d && d.inS]),
      fetchImpl,
      delays: [1000, 2000],
    });
    live.start(5);
    await live.failed();
    expect(seen.at(-1)).toEqual(['busy', 1]);
    vi.advanceTimersByTime(1000);
    await live.failed();
    expect(seen.at(-1)).toEqual(['busy', 2]);
    vi.advanceTimersByTime(2000);
    await live.failed();
    expect(seen.at(-1)[0]).toBe('busy_stop');
    expect(seen.some(([k]) => k === 'failed')).toBe(false);
    vi.useRealTimers();
  });

  it('a real failure (415) is reported once this Kiboto has answered', async () => {
    const media = fakeMedia();
    const seen = [];
    const fetchImpl = vi.fn(async () => ({ status: 415 }));
    const live = createLiveSource({ media, urlFor: () => '/c', onStatus: (k, d) => seen.push([k, d]), fetchImpl });
    live.start(0);
    await live.failed();
    expect(seen.at(-1)).toEqual(['failed', { status: 415 }]);
    vi.useRealTimers();
  });

  it('asks this Kiboto where a copy-mode conversion really starts, without a second conversion', async () => {
    vi.useRealTimers();
    resetHeadProbe();
    const probe = vi.fn(async () => ({ status: 200, ok: true, json: async () => ({ start: 57.92 }) }));
    const url = '/api/fs/stream/compat?path=%2Fv%2Fa.mkv&start=60.00&mode=copy';
    expect(await streamStart(url, 60, probe)).toBeCloseTo(57.92);
    expect(probe.mock.calls[0][0]).toBe('/api/fs/stream/compat/start?path=%2Fv%2Fa.mkv&start=60.00&mode=copy');
    expect(probe.mock.calls[0][1].method).toBeUndefined(); // a GET the server answers, never HEAD (405)
    // a converted picture starts where asked: no request at all
    expect(await streamStart(url.replace('mode=copy', 'mode=full'), 60, probe)).toBe(60);
    expect(probe).toHaveBeenCalledTimes(1);
    // an older server without the probe: remembered, the asked second is used
    const missing = vi.fn(async () => ({ status: 404, ok: false }));
    expect(await streamStart(url, 60, missing)).toBe(60);
    expect(await streamStart(url, 60, missing)).toBe(60);
    expect(missing).toHaveBeenCalledTimes(1);
    resetHeadProbe();
  });
});

describe('live conversion: picks up where the viewer is', () => {
  function mediaWithClock() {
    const m = fakeMedia();
    const on = {};
    Object.assign(m, {
      currentTime: 0,
      buffered: { length: 0, end: () => 0 },
      addEventListener: (k, f) => (on[k] = on[k] || new Set()).add(f),
      removeEventListener: (k, f) => on[k]?.delete(f),
      emit: (k) => [...(on[k] || [])].forEach((f) => f()),
      listeners: (k) => (on[k] ? on[k].size : 0),
    });
    return m;
  }

  it('a copied stream that starts at the key frame before plays from there and is never moved', async () => {
    // the browser can't seek inside a live stream: currentTime set there went back to the stream's start
    resetHeadProbe();
    const media = mediaWithClock();
    const fetchImpl = vi.fn(async () => ({ status: 200, ok: true, json: async () => ({ start: 57 }) }));
    const url = (s) => `/api/fs/stream/compat?path=%2Fv%2Fa.mkv&start=${s}&mode=copy`;
    const live = createLiveSource({ media, urlFor: url, onStatus: () => {}, fetchImpl });
    live.start(60);
    await vi.waitFor(() => expect(live.offset).toBe(57));
    media.buffered = { length: 1, end: () => 4 };
    media.emit('progress');
    media.emit('timeupdate');
    expect(media.currentTime).toBe(0); // the clock reads 57 + currentTime: honest, with no jump
    expect(media.listeners('progress')).toBe(0);
    resetHeadProbe();
  });

  it('a stream that breaks mid-film starts again from where the viewer is, not from the last seek', async () => {
    resetHeadProbe();
    const media = mediaWithClock();
    const fetchImpl = vi.fn(async () => ({ status: 200, ok: true, json: async () => ({ start: 600 }) }));
    const live = createLiveSource({ media, urlFor: (s) => `/c?start=${s}`, onStatus: () => {}, fetchImpl });
    live.start(600);
    media.currentTime = 900; // fifteen minutes watched since the resume at 10:00
    await live.failed();
    expect(live.target).toBe(1500);
    resetHeadProbe();
  });
});

describe('resume, progress and what plays next', () => {
  beforeEach(() => _test.reset());

  it('offers a resume point only between the start and the end', () => {
    expect(resumePoint({ position: 1353, duration: 5400 })).toBe(1353);
    expect(resumePoint({ position: 10, duration: 5400 })).toBe(0);
    expect(resumePoint({ position: 5390, duration: 5400 })).toBe(0);
    expect(resumePoint({ position: 2000, duration: 5400, finished: true })).toBe(0);
    expect(isFinished(5200, 5400)).toBe(true);
  });

  it('reads the place from this Kiboto, and from this browser when this Kiboto has no such route', async () => {
    expect(await loadProgress('/a.mkv', async () => ({ position: 61, duration: 100, finished: false }))).toEqual({
      position: 61,
      duration: 100,
      finished: false,
    });
    const err = Object.assign(new Error('nope'), { status: 404 });
    expect(await loadProgress('/never.mkv', async () => Promise.reject(err))).toBeNull();
  });

  it('saves every 10 s while playing and on pause, marks finished near the end', () => {
    let clock = 0;
    let pos = 20;
    const put = vi.fn(() => Promise.resolve({}));
    const saver = createProgressSaver(
      '/a.mkv',
      () => ({ position: pos, duration: 600 }),
      put,
      10000,
      () => clock
    );
    saver.tick();
    expect(put).toHaveBeenCalledTimes(1);
    pos = 25;
    clock = 5000;
    saver.tick();
    expect(put).toHaveBeenCalledTimes(1);
    clock = 10001;
    saver.tick();
    expect(put).toHaveBeenCalledTimes(2);
    pos = 595;
    saver.flush(false, true);
    expect(put.mock.calls[2]).toEqual([
      '/api/media/progress?path=%2Fa.mkv',
      { position: 595, duration: 600, finished: true },
      { keepalive: true },
    ]);
  });

  it('next: the server pick first, else the next video in the folder', async () => {
    const g = [
      { path: '/s/e1.mkv', name: 'e1.mkv' },
      { path: '/s/notes.txt', name: 'notes.txt' },
      { path: '/s/e2.mkv', name: 'e2.mkv' },
    ];
    const isVid = (n) => /\.mkv$/.test(n);
    expect(await nextItem('/s/e1.mkv', g, 0, isVid, async () => ({ path: '/s/e5.mkv', name: 'e5.mkv' }))).toMatchObject(
      { path: '/s/e5.mkv' }
    );
    expect(await nextItem('/s/e1.mkv', g, 0, isVid, async () => Promise.reject(new Error('x')))).toMatchObject({
      path: '/s/e2.mkv',
    });
    expect(await nextItem('/s/e2.mkv', g, 2, isVid, async () => ({ path: null }))).toBeNull();
    // the server's own answers: {next: {...details}} and {next: null} at the end
    const server = { next: { path: '/s/S01/e9.mkv', name: 'e9.mkv', reason: 'episode', details: { title: 'Show' } } };
    expect(await nextItem('/s/e1.mkv', g, 0, isVid, async () => server)).toEqual({
      path: '/s/S01/e9.mkv',
      name: 'e9.mkv',
      title: 'Show',
    });
    expect(await nextItem('/s/e1.mkv', g, 0, isVid, async () => ({ next: null }))).toBeNull();
  });
});

describe('timeline extras', () => {
  it('seek previews from a trickplay WebVTT, only from this server', () => {
    const vtt =
      'WEBVTT\n\n00:00:00.000 --> 00:00:10.000\nsprite-0.jpg#xywh=0,0,160,90\n\n00:00:10.000 --> 00:00:20.000\nsprite-0.jpg#xywh=160,0,160,90\n\n00:00:20.000 --> 00:00:30.000\nhttps://evil.example/x.jpg#xywh=0,0,1,1\n';
    const list = parseThumbVtt(vtt, '/api/fs/trickplay/abc/thumbs.vtt');
    expect(list).toHaveLength(2);
    expect(thumbAt(list, 12)).toMatchObject({ url: '/api/fs/trickplay/abc/sprite-0.jpg', x: 160, w: 160, h: 90 });
  });

  it('chapter marks and Skip intro', () => {
    const ch = chaptersOf(movie);
    expect(chapterMarks(ch, 5400).map((m) => m.pct)).toEqual([1.7, 37]);
    expect(introAt(ch, 30)).toMatchObject({ end: 90 });
    expect(introAt(ch, 95)).toBeNull();
    expect(introAt(chaptersOf({ chapters: [{ start: 0, end: 60, title: 'OP' }] }), 59.5)).toBeNull(); // nothing left to skip
  });
});

describe('device: touch and system media controls', () => {
  it('tap shows controls, double tap on a side skips, swipe down leaves full screen', () => {
    vi.useFakeTimers();
    const el = document.createElement('div');
    el.getBoundingClientRect = () => ({ left: 0, top: 0, width: 300, height: 200, right: 300, bottom: 200 });
    const h = { onTap: vi.fn(), onDoubleTap: vi.fn(), onSwipeDown: vi.fn() };
    let now = 0;
    attachTouch(el, h, () => now);
    const ev = (type, x, y) => {
      const e = new Event(type);
      Object.assign(e, { pointerType: 'touch', clientX: x, clientY: y });
      el.dispatchEvent(e);
    };
    ev('pointerdown', 150, 100);
    ev('pointerup', 150, 100);
    vi.advanceTimersByTime(10);
    expect(h.onTap).toHaveBeenCalledTimes(1);
    ev('pointerdown', 280, 100);
    ev('pointerup', 280, 100);
    now = 150;
    ev('pointerdown', 280, 100);
    ev('pointerup', 280, 100);
    expect(h.onDoubleTap).toHaveBeenCalledWith(1);
    now = 2000;
    ev('pointerdown', 150, 20);
    now = 2200;
    ev('pointerup', 155, 160);
    expect(h.onSwipeDown).toHaveBeenCalled();
    vi.useRealTimers();
  });

  it('sets title, artwork and the play, pause, seek and track actions', () => {
    const handlers = {};
    const nav = { mediaSession: { setActionHandler: (a, fn) => (handlers[a] = fn), metadata: null } };
    globalThis.MediaMetadata = class {
      constructor(o) {
        Object.assign(this, o);
      }
    };
    const h = { play: vi.fn(), pause: vi.fn(), seekBy: vi.fn(), seekTo: vi.fn(), prev: vi.fn(), next: vi.fn() };
    const clear = setMediaSession({ title: 'Film', artist: 'S01E02', artwork: '/poster.jpg' }, h, nav);
    expect(nav.mediaSession.metadata).toMatchObject({
      title: 'Film',
      artwork: [{ src: '/poster.jpg', sizes: '512x512' }],
    });
    handlers.seekforward({});
    handlers.seekto({ seekTime: 42 });
    handlers.nexttrack();
    expect(h.seekBy).toHaveBeenCalledWith(10);
    expect(h.seekTo).toHaveBeenCalledWith(42);
    expect(h.next).toHaveBeenCalled();
    clear();
    expect(handlers.play).toBeNull();
    delete globalThis.MediaMetadata;
  });
});

describe('per-person player settings', () => {
  it('kept under the person and bounded', () => {
    const store = new Map();
    const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
    const user = { id: 'u1' };
    savePrefs({ subSize: 'l', sync: { '/a.mkv': -0.5 } }, storage, user);
    expect(store.has('kiboto_player:u1')).toBe(true);
    const p = loadPrefs(storage, user);
    expect(p.subSize).toBe('l');
    expect(syncFor(p, '/a.mkv')).toBe(-0.5);
    expect(loadPrefs(storage, { id: 'u2' }).subSize).toBe('m');
  });

  it('"Automatic" quality picked on another device wins over this browser\'s older pick (FM-25)', () => {
    const store = new Map([['kiboto_player:u3', JSON.stringify({ quality: '720' })]]);
    const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
    expect(loadPrefs(storage, { id: 'u3', preferences: { player: { quality: null } } }).quality).toBeNull();
    expect(loadPrefs(storage, { id: 'u3', preferences: { player: { quality: '1080' } } }).quality).toBe('1080');
    expect(loadPrefs(storage, { id: 'u3', preferences: {} }).quality).toBe('720'); // never synced: this browser's
  });
});
