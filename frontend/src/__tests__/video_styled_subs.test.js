// Styled subtitles (ASS/SSA through JASSUB) and what each subtitle track is made of. JASSUB itself
// (frontend/vendor/jassub/) never loads here: a stand-in class takes its place.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const styled = await import('../components/player/styled-subs.js');
const { subtitleKind, kindLabel, styledUrl, choiceLabel } = await import('../components/player/subtitles.js');

const RAW = '/api/fs/subtitles?path=%2Ff.mkv&stream=2&raw=1';
const ASS = '[Script Info]\nScriptType: v4.00+\n\n[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hi\n';

/** A stand-in for JASSUB's class: keeps what it was given. */
function fakeJassub({ fail = false } = {}) {
  const made = [];
  class Fake {
    constructor(opts) {
      this.opts = opts;
      this.timeOffset = opts.timeOffset;
      this.ready = fail ? Promise.reject(new Error('no wasm')) : Promise.resolve();
      this.destroy = vi.fn(async () => {});
      this.resize = vi.fn(async () => {});
      made.push(this);
    }
  }
  return { Fake, made, load: async () => Fake };
}

describe('what each subtitle track is made of', () => {
  it('styled, picture or plain text, shown beside each choice', () => {
    expect(subtitleKind({ kind: 'off' })).toBe('');
    expect(subtitleKind(null)).toBe('');
    expect(subtitleKind({ kind: 'image', codec: 'hdmv_pgs_subtitle' })).toBe('picture');
    expect(subtitleKind({ kind: 'text', codec: 'ass', raw_url: RAW })).toBe('styled');
    expect(subtitleKind({ kind: 'side', format: 'ssa' })).toBe('styled');
    expect(subtitleKind({ kind: 'side', format: 'srt' })).toBe('text');
    expect(kindLabel({ kind: 'text', codec: 'ass' })).toBe('Styled');
    expect(kindLabel({ kind: 'image' })).toBe('Picture');
    expect(kindLabel({ kind: 'text', codec: 'subrip' })).toBe('Plain text');
    expect(kindLabel({ kind: 'off' })).toBe('');
    // a picture track's label is its language; the kind says the rest
    expect(choiceLabel({ kind: 'image', language: 'fre', index: 4 })).toBe('French');
  });

  it('only the NAS’s own subtitle address counts as a styled source', () => {
    expect(styledUrl({ raw_url: RAW })).toBe(RAW);
    expect(styledUrl({ raw_url: 'https://elsewhere.example/a.ass' })).toBe('');
    expect(styledUrl({})).toBe('');
    expect(styledUrl(null)).toBe('');
  });
});

describe('JASSUB in the page', () => {
  afterEach(() => styled.resetJassub());

  it('needs a worker, an off-screen canvas, frame callbacks and WebAssembly', () => {
    class C {}
    C.prototype.transferControlToOffscreen = () => {};
    class V {}
    V.prototype.requestVideoFrameCallback = () => {};
    const g = {
      Worker: class {},
      WebAssembly: {},
      ResizeObserver: class {},
      HTMLCanvasElement: C,
      HTMLVideoElement: V,
    };
    expect(styled.canStyle(new V(), g)).toBe(true);
    expect(styled.canStyle(null, g)).toBe(false);
    expect(styled.canStyle({}, g)).toBe(false); // an audio element, say
    expect(styled.canStyle(new V(), { ...g, Worker: undefined })).toBe(false);
    expect(styled.canStyle(new V(), { ...g, WebAssembly: undefined })).toBe(false);
    class NoOffscreen {}
    expect(styled.canStyle(new V(), { ...g, HTMLCanvasElement: NoOffscreen })).toBe(false);
    class NoFrames {}
    expect(styled.canStyle(new NoFrames(), { ...g, HTMLVideoElement: NoFrames })).toBe(false);
    // jsdom: no worker that runs WebAssembly, so the player keeps plain words there
    expect(styled.canStyle(document.createElement('video'))).toBe(false);
  });

  it('the film’s own fonts, signed, within the limits', () => {
    const sign = (u) => `${u}&kv=1`;
    const fonts = [
      { url: '/api/fs/subtitles/font?path=a&index=3', size: 10 },
      { url: 'https://fonts.example/x.ttf', size: 10 }, // never anything but the NAS
      { url: '/api/fs/subtitles/font?path=a&index=4', size: 20 },
    ];
    expect(styled.fontUrls(fonts, sign)).toEqual([
      '/api/fs/subtitles/font?path=a&index=3&kv=1',
      '/api/fs/subtitles/font?path=a&index=4&kv=1',
    ]);
    expect(styled.fontUrls(null)).toEqual([]);
    const big = [
      { url: '/api/a', size: styled.MAX_FONT_BYTES - 5 },
      { url: '/api/b', size: 10 },
    ];
    expect(styled.fontUrls(big)).toEqual(['/api/a']);
    const many = Array.from({ length: styled.MAX_FONTS + 3 }, (_, i) => ({ url: `/api/f${i}` }));
    expect(styled.fontUrls(many)).toHaveLength(styled.MAX_FONTS);
  });

  it('loads JASSUB once, and again after a failed load', async () => {
    let calls = 0;
    const flaky = () => {
      calls += 1;
      return calls === 1 ? Promise.reject(new Error('offline')) : Promise.resolve({ default: 'J' });
    };
    await expect(styled.loadJassub(flaky)).rejects.toThrow('offline');
    expect(await styled.loadJassub(flaky)).toBe('J');
    expect(await styled.loadJassub(flaky)).toBe('J');
    expect(calls).toBe(2);
  });

  it('starts with the track, the fonts and the clock, never the computer’s fonts', async () => {
    const { made, load } = fakeJassub();
    const video = /** @type {any} */ ({ paused: false });
    const ctl = await styled.startStyled(video, ASS, { fonts: ['/api/f'], offset: 40, load });
    expect(made[0].opts).toEqual({ video, subContent: ASS, fonts: ['/api/f'], timeOffset: 40, queryFonts: false });
    ctl.setOffset(39.5);
    expect(made[0].timeOffset).toBe(39.5);
    expect(made[0].resize).not.toHaveBeenCalled();
    video.paused = true;
    ctl.setOffset(39); // a still picture is drawn again with the new timing
    expect(made[0].resize).toHaveBeenCalledWith(true);
    ctl.setOffset(39);
    expect(made[0].resize).toHaveBeenCalledTimes(1);
    ctl.destroy();
    ctl.destroy();
    expect(made[0].destroy).toHaveBeenCalledTimes(1);
    ctl.setOffset(10);
    expect(made[0].timeOffset).toBe(39);
  });

  it('a renderer that cannot start is taken down and the error passed on', async () => {
    const { made, load } = fakeJassub({ fail: true });
    await expect(styled.startStyled(/** @type {any} */ ({}), ASS, { load })).rejects.toThrow('no wasm');
    expect(made[0].destroy).toHaveBeenCalled();
  });
});

describe('the subtitles menu with a styled track', () => {
  /** @type {any} */
  let ctl;
  /** @type {any} */
  let start;
  let canStyleNow = true;

  beforeEach(() => {
    canStyleNow = true;
    ctl = { setOffset: vi.fn(), destroy: vi.fn() };
    start = vi.fn(async () => ctl);
    vi.doMock('../components/player/styled-subs.js', async (orig) => ({
      ...(await orig()),
      canStyle: () => canStyleNow,
      startStyled: (...a) => start(...a),
    }));
    vi.stubGlobal(
      'VTTCue',
      class {
        constructor(start, end, text) {
          Object.assign(this, { start, end, text });
        }
      }
    );
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url) => ({
        ok: true,
        text: async () => (String(url).includes('raw=1') ? ASS : 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHi\n'),
      }))
    );
  });

  afterEach(() => {
    vi.doUnmock('../components/player/styled-subs.js');
    vi.unstubAllGlobals();
    vi.resetModules();
    document.body.innerHTML = '';
  });

  function fakeP() {
    const root = document.createElement('div');
    root.innerHTML = '<button id="kbp-cc-btn"></button>';
    document.body.appendChild(root);
    const tracks = [];
    let offset = 0;
    return {
      P: {
        path: '/mnt/user/Films/f.mkv',
        info: {
          subtitle_streams: [
            { index: 2, codec: 'ass', language: 'eng', kind: 'text', url: '/api/fs/subtitles?x=1', raw_url: RAW },
          ],
          sidecar_subtitles: [],
          fonts: [{ index: 5, name: 'Sample Sans.ttf', size: 100, url: '/api/fs/subtitles/font?path=f&index=5' }],
        },
        media: {
          addTextTrack: () => {
            const tr = { mode: 'disabled', cues: [], addCue: (c) => tr.cues.push(c), removeCue: () => {} };
            tracks.push(tr);
            return tr;
          },
        },
        root,
        prefs: { subSize: 'm', subBg: 'shadow', subPos: 'bottom' },
        choice: { burn: null },
        offset: () => offset,
        announce: vi.fn(),
        badge: vi.fn(),
        audioLang: () => 'jpn',
        replan: vi.fn(),
      },
      tracks,
      setOffset: (v) => (offset = v),
    };
  }

  it('draws the track with its styles and fonts, follows the timing and goes away with the player', async () => {
    const { createSubtitles } = await import('../components/player/subs-ui.js');
    const { P, tracks, setOffset } = fakeP();
    const subs = createSubtitles(P);
    await subs.init();
    await subs.select('emb:2');
    expect(start).toHaveBeenCalledTimes(1);
    const [, text, opts] = start.mock.calls[0];
    expect(text).toBe(ASS);
    expect(opts.fonts).toEqual(['/api/fs/subtitles/font?path=f&index=5']);
    expect(opts.offset === 0).toBe(true);
    expect(subs.styled).toBe(true);
    expect(tracks).toEqual([]); // no plain-word track beside it
    expect(P.announce).toHaveBeenCalledWith(expect.stringContaining('English'));

    setOffset(40); // the converted stream starts at 40 s
    subs.refresh();
    expect(ctl.setOffset).toHaveBeenLastCalledWith(40);
    subs.nudge(0.25); // later by a quarter second
    expect(ctl.setOffset).toHaveBeenLastCalledWith(39.75);

    // the look settings don't apply to a styled track, so the menu leaves them out
    subs.menu(P.root.querySelector('#kbp-cc-btn'));
    const titles = [...document.querySelectorAll('.kbp-menu-title')].map((e) => e.textContent);
    expect(titles).not.toContain('Look');
    expect(document.querySelector('.kbp-menu-hint')?.textContent).toBe('Styled');
    const { closeMenu } = await import('../components/player/menu.js');
    closeMenu();

    await subs.select('off');
    expect(ctl.destroy).toHaveBeenCalledTimes(1);
    expect(subs.styled).toBe(false);

    await subs.select('emb:2'); // shown again: the text is not fetched twice
    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    subs.destroy();
    expect(ctl.destroy).toHaveBeenCalledTimes(2);
  });

  it('shows the words of the same track where JASSUB cannot run or fails', async () => {
    const { createSubtitles } = await import('../components/player/subs-ui.js');
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const a = fakeP();
    canStyleNow = false;
    const subs = createSubtitles(a.P);
    await subs.init();
    await subs.select('emb:2');
    expect(start).not.toHaveBeenCalled();
    expect(a.tracks[0].mode).toBe('showing');
    expect(a.tracks[0].cues).toHaveLength(1);

    canStyleNow = true;
    start.mockImplementationOnce(async () => {
      throw new Error('blocked');
    });
    const b = fakeP();
    const subs2 = createSubtitles(b.P);
    await subs2.init();
    await subs2.select('emb:2');
    expect(subs2.styled).toBe(false);
    expect(b.tracks[0].mode).toBe('showing');
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it('"In my style" (Video settings) shows the words of a styled track in the person’s own look', async () => {
    const { createSubtitles } = await import('../components/player/subs-ui.js');
    const a = fakeP();
    a.P.prefs = { ...a.P.prefs, subStyle: 'mine' };
    const subs = createSubtitles(a.P);
    await subs.init();
    await subs.select('emb:2');
    expect(start).not.toHaveBeenCalled();
    expect(subs.styled).toBe(false);
    expect(a.tracks[0].mode).toBe('showing');
  });

  it('a styled start that finishes after another choice, or after the player closed, is dropped', async () => {
    const { createSubtitles } = await import('../components/player/subs-ui.js');
    let finish;
    start.mockImplementationOnce(
      () =>
        new Promise((r) => {
          finish = r;
        })
    );
    const { P } = fakeP();
    const subs = createSubtitles(P);
    await subs.init();
    const first = subs.select('emb:2');
    await vi.waitFor(() => expect(start).toHaveBeenCalled());
    subs.destroy();
    finish(ctl);
    await first;
    expect(ctl.destroy).toHaveBeenCalledTimes(1);
    expect(subs.styled).toBe(false);
  });

  it('a subtitle text that cannot be fetched falls back to plain words', async () => {
    const { createSubtitles } = await import('../components/player/subs-ui.js');
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    globalThis.fetch = vi.fn(async (url) =>
      String(url).includes('raw=1')
        ? { ok: false, status: 500, text: async () => '' }
        : { ok: true, text: async () => 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHi\n' }
    );
    const { P, tracks } = fakeP();
    const subs = createSubtitles(P);
    await subs.init();
    await subs.select('emb:2');
    expect(start).not.toHaveBeenCalled();
    expect(tracks[0].mode).toBe('showing');
    warn.mockRestore();
  });
});
