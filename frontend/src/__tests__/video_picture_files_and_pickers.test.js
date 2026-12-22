// Picture subtitle files beside a film (.sup, .idx+.sub) drawn in the page by libpgs-js, and the
// browser's own cast pickers (AirPlay in Safari, Remote Playback in Chrome) beside the Cast button.
// libpgs itself never loads here: a stand-in class takes its place; the browsers' pickers are stand-ins.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const pics = await import('../components/player/picture-subs.js');
const {
  sidecarChoice,
  isPictureFile,
  pictureUrl,
  textChoices,
  subtitleKind,
  pickInitial,
  subtitleChoices,
  choiceLabel,
} = await import('../components/player/subtitles.js');
const { SLOTS, slotMarkup, attachSlots } = await import('../components/player/slots.js');
const { api } = await import('../api.js');
const pickers = await import('../components/player/cast-pickers.js');

const SUP = {
  path: '/mnt/user/Films/Film.en.sup',
  language: 'en',
  label: '',
  format: 'pgs',
  forced: false,
  track: 0,
  picture: true,
  picture_url: '/api/fs/subtitles/picture?path=%2Fmnt%2Fuser%2FFilms%2FFilm.mkv&file=x&track=0',
};
const IDX = { ...SUP, path: '/mnt/user/Films/Film.idx', language: 'de', format: 'vobsub', track: 2 };
const SRT = { path: '/mnt/user/Films/Film.fr.srt', language: 'fr', format: 'srt', url: '/api/fs/subtitles?path=a' };

/** A stand-in for libpgs's PgsRenderer: keeps what it was given. */
function fakeLibpgs({ fail = false } = {}) {
  const made = [];
  class Fake {
    constructor(opts) {
      this.opts = opts;
      this.timeOffset = opts.timeOffset;
      this.dispose = vi.fn();
      this.renderAtTimestamp = vi.fn();
      this.loadFromUrl = vi.fn(async () => {
        if (fail) throw new Error('not PGS');
      });
      made.push(this);
    }
  }
  return { Fake, made, load: async () => Fake };
}

function inPage() {
  document.body.innerHTML = '<div class="kbp-player"><video></video></div>';
  return /** @type {HTMLVideoElement} */ (document.querySelector('video'));
}

describe('picture subtitle files in the subtitles menu', () => {
  it('each file and each DVD track is its own choice, a picture, never started on its own', () => {
    const sup = sidecarChoice(SUP);
    const idx = sidecarChoice(IDX);
    expect(sup.id).toBe('pic:/mnt/user/Films/Film.en.sup#0');
    expect(idx.id).toBe('pic:/mnt/user/Films/Film.idx#2');
    expect(sidecarChoice({ ...IDX, track: 0 }).id).not.toBe(idx.id);
    expect(isPictureFile(sup)).toBe(true);
    expect(isPictureFile(sidecarChoice(SRT))).toBe(false);
    expect(subtitleKind(sup)).toBe('picture');
    expect(subtitleKind(sidecarChoice(SRT))).toBe('text');
    // Film.en.sup: its label "en" is not said twice
    expect(choiceLabel(sidecarChoice({ ...SUP, label: 'en' }))).toBe('English · file');
    expect(choiceLabel(sidecarChoice({ ...SUP, label: 'Director' }))).toBe('English · Director · file');
    const choices = subtitleChoices({ subtitle_streams: [] }, [SUP, SRT].map(sidecarChoice));
    expect(textChoices(choices).map((c) => c.id)).toEqual([`side:${SRT.path}`]);
    // a person who last chose German still gets no picture file started by itself
    expect(pickInitial([{ id: 'off', kind: 'off' }, idx], { subsLang: 'de' }, 'eng')).toBe('off');
  });

  it('only the NAS’s own picture address is drawn', () => {
    expect(pictureUrl(sidecarChoice(SUP))).toBe(SUP.picture_url);
    expect(pictureUrl(sidecarChoice({ ...SUP, picture_url: 'https://elsewhere.example/a.sup' }))).toBe('');
    expect(pictureUrl(sidecarChoice(SRT))).toBe('');
    expect(pictureUrl({ kind: 'image', picture_url: SUP.picture_url })).toBe('');
    expect(pictureUrl(null)).toBe('');
  });
});

describe('libpgs in the page', () => {
  beforeEach(() => vi.stubGlobal('Worker', class {}));
  afterEach(() => {
    vi.unstubAllGlobals();
    pics.resetLibpgs();
    document.body.innerHTML = '';
  });

  it('needs a worker and a video in the page', () => {
    const video = inPage();
    expect(pics.canDraw(video)).toBe(true);
    expect(pics.canDraw(document.createElement('video'))).toBe(false); // not in the page
    expect(pics.canDraw(null)).toBe(false);
    expect(pics.canDraw(document.createElement('audio'))).toBe(false);
    expect(pics.canDraw(video, { ...globalThis, Worker: undefined, HTMLVideoElement })).toBe(false);
  });

  it('draws over the film on a canvas of its own, follows the timing and goes away', async () => {
    const video = inPage();
    const { Fake, made, load } = fakeLibpgs();
    const ctl = await pics.startPictures(video, SUP.picture_url, { offset: 40, load });
    const [r] = made;
    expect(r.opts.video).toBe(video);
    expect(r.opts.timeOffset).toBe(40);
    expect(r.opts.workerUrl).toMatch(/libpgs\.worker\.js$/);
    expect(r.loadFromUrl).toHaveBeenCalledWith(expect.stringContaining('/api/fs/subtitles/picture?'));
    // the subtitle showing now is drawn at once (libpgs draws on a change of subtitle only)
    expect(r.renderAtTimestamp.mock.calls).toEqual([[-1], [40]]);
    const canvas = /** @type {HTMLCanvasElement} */ (document.querySelector('canvas.kbp-pictures'));
    expect(canvas.previousElementSibling).toBe(video);
    expect(canvas.getAttribute('aria-hidden')).toBe('true');
    expect(r.opts.canvas).toBe(canvas);
    ctl.setOffset(39.75);
    expect(r.timeOffset).toBe(39.75);
    ctl.destroy();
    ctl.destroy();
    expect(r.dispose).toHaveBeenCalledTimes(1);
    expect(document.querySelector('canvas')).toBeNull();
    ctl.setOffset(1); // after the end nothing changes
    expect(r.timeOffset).toBe(39.75);
    expect(Fake).toBeTypeOf('function');
  });

  it('a file it cannot read leaves nothing behind; other addresses and browsers are refused', async () => {
    const video = inPage();
    const bad = fakeLibpgs({ fail: true });
    await expect(pics.startPictures(video, SUP.picture_url, { load: bad.load })).rejects.toThrow('not PGS');
    expect(bad.made[0].dispose).toHaveBeenCalled();
    expect(document.querySelector('canvas')).toBeNull();
    const ok = fakeLibpgs();
    await expect(pics.startPictures(video, 'https://elsewhere.example/a.sup', { load: ok.load })).rejects.toThrow(
      "This browser can't draw picture subtitles."
    );
    vi.stubGlobal('Worker', undefined);
    await expect(pics.startPictures(video, SUP.picture_url, { load: ok.load })).rejects.toThrow(/can't draw/);
    expect(ok.made).toHaveLength(0);
  });

  it('a DVD’s pictures are stretched over the film’s own picture box', async () => {
    // a 16:9 film in a 1000×700 player: letterboxed, 562.5 px tall from y = 68.75
    const box = pics.pictureBox({
      videoWidth: 1024,
      videoHeight: 576,
      clientWidth: 1000,
      clientHeight: 700,
      offsetLeft: 0,
      offsetTop: 0,
    });
    expect(box).toEqual({ x: 0, y: 68.75, w: 1000, h: 562.5 });
    expect(
      pics.pictureBox({ videoWidth: 0, videoHeight: 0, clientWidth: 10, clientHeight: 10, offsetLeft: 0, offsetTop: 0 })
    ).toBeNull();

    const video = inPage();
    Object.defineProperties(video, {
      videoWidth: { value: 720 },
      videoHeight: { value: 576 },
      clientWidth: { value: 500 },
      clientHeight: { value: 500 },
    });
    const observed = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(cb) {
          this.cb = cb;
          this.disconnect = vi.fn();
        }
        observe(el) {
          observed.push([el, this]);
        }
      }
    );
    const { load } = fakeLibpgs();
    const ctl = await pics.startPictures(video, SUP.picture_url, { fill: true, load });
    const canvas = /** @type {HTMLCanvasElement} */ (document.querySelector('canvas.kbp-pictures'));
    expect(canvas.classList.contains('is-fill')).toBe(true);
    expect(canvas.style.getPropertyValue('--kbp-pic-w')).toBe('500px');
    expect(canvas.style.getPropertyValue('--kbp-pic-h')).toBe('400px');
    expect(canvas.style.getPropertyValue('--kbp-pic-y')).toBe('50px');
    expect(observed[0][0]).toBe(video);
    ctl.destroy();
    expect(observed[0][1].disconnect).toHaveBeenCalled();
    // a Blu-ray file keeps its own shape
    const blu = await pics.startPictures(video, SUP.picture_url, { load });
    expect(document.querySelector('canvas.kbp-pictures')?.classList.contains('is-fill')).toBe(false);
    blu.destroy();
  });

  it('the library loads once, and again after a failed load', async () => {
    const importer = vi.fn(async () => ({ PgsRenderer: 'R' }));
    const failing = vi.fn(async () => {
      throw new Error('offline');
    });
    await expect(pics.loadLibpgs(failing)).rejects.toThrow('offline');
    expect(await pics.loadLibpgs(importer)).toBe('R');
    expect(await pics.loadLibpgs(importer)).toBe('R');
    expect(importer).toHaveBeenCalledTimes(1);
  });
});

describe('the subtitles menu with a picture file', () => {
  /** @type {any} */
  let start;
  let ctl;

  beforeEach(() => {
    ctl = { setOffset: vi.fn(), destroy: vi.fn() };
    start = vi.fn(async () => ctl);
    vi.doMock('../components/player/picture-subs.js', async (orig) => ({
      ...(await orig()),
      startPictures: (...a) => start(...a),
    }));
    vi.stubGlobal(
      'VTTCue',
      class {
        constructor(s, e, text) {
          Object.assign(this, { start: s, end: e, text });
        }
      }
    );
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: true, text: async () => 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHi\n' }))
    );
  });

  afterEach(() => {
    vi.doUnmock('../components/player/picture-subs.js');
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
        path: '/mnt/user/Films/Film.mkv',
        info: { subtitle_streams: [], sidecar_subtitles: [SUP, SRT], fonts: [] },
        media: {
          addTextTrack: () => {
            const tr = { mode: 'disabled', cues: [], addCue: (c) => tr.cues.push(c), removeCue: () => {} };
            tracks.push(tr);
            return tr;
          },
          textTracks: [],
        },
        root,
        prefs: { subSize: 'm', subBg: 'shadow', subPos: 'bottom' },
        choice: { burn: null },
        offset: () => offset,
        announce: vi.fn(),
        badge: vi.fn(),
        audioLang: () => 'eng',
        replan: vi.fn(),
      },
      tracks,
      setOffset: (v) => (offset = v),
    };
  }

  it('draws the file, follows the timing, keeps its own look and stops with Off', async () => {
    const { createSubtitles } = await import('../components/player/subs-ui.js');
    const { P, tracks, setOffset } = fakeP();
    const subs = createSubtitles(P);
    await subs.init();
    await subs.select(`pic:${SUP.path}#0`);
    expect(start).toHaveBeenCalledTimes(1);
    const [media, url, opts] = start.mock.calls[0];
    expect(media).toBe(P.media);
    expect(url).toBe(SUP.picture_url);
    expect(opts.offset === 0).toBe(true);
    expect(opts.fill).toBe(false); // a Blu-ray file keeps its shape; a DVD's takes the film's
    expect(tracks.every((t) => t.mode !== 'showing')).toBe(true); // no words beside it
    setOffset(40);
    subs.refresh();
    expect(ctl.setOffset).toHaveBeenLastCalledWith(40);
    subs.nudge(0.25);
    expect(ctl.setOffset).toHaveBeenLastCalledWith(39.75);
    subs.menu(P.root.querySelector('#kbp-cc-btn'));
    const titles = [...document.querySelectorAll('.kbp-menu-title')].map((e) => e.textContent);
    expect(titles).not.toContain('Look');
    const { closeMenu } = await import('../components/player/menu.js');
    closeMenu();
    await subs.select(`side:${SRT.path}`); // words again: the pictures go
    expect(ctl.destroy).toHaveBeenCalledTimes(1);
    await subs.select(`pic:${SUP.path}#0`);
    await subs.select('off');
    expect(ctl.destroy).toHaveBeenCalledTimes(2);
    subs.destroy();
  });

  it('says why when the pictures can’t be drawn, and a late start after closing is undone', async () => {
    const { createSubtitles } = await import('../components/player/subs-ui.js');
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    start.mockImplementationOnce(async () => {
      throw new Error("This browser can't draw picture subtitles.");
    });
    const a = fakeP();
    const subs = createSubtitles(a.P);
    await subs.init();
    await subs.select(`pic:${SUP.path}#0`);
    expect(a.P.announce).toHaveBeenCalledWith("This browser can't draw picture subtitles.");

    let finish;
    start.mockImplementationOnce(() => new Promise((r) => (finish = r)));
    const b = fakeP();
    const subs2 = createSubtitles(b.P);
    await subs2.init();
    const going = subs2.select(`pic:${SUP.path}#0`);
    await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(2));
    subs2.destroy();
    finish(ctl);
    await going;
    expect(ctl.destroy).toHaveBeenCalledTimes(1);
    warn.mockRestore();
  });
});

describe('the browser’s own cast pickers', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
  });

  /** A stand-in for Safari's video: its AirPlay list and events. */
  function safariVideo() {
    const v = /** @type {any} */ (document.createElement('video'));
    v.webkitShowPlaybackTargetPicker = vi.fn();
    v.webkitCurrentPlaybackTargetIsWireless = false;
    return v;
  }

  /** A stand-in for Chrome's video.remote. */
  function chromeVideo() {
    const v = /** @type {any} */ (document.createElement('video'));
    const target = new EventTarget();
    let onAvail = (_yes) => {};
    v.remote = {
      state: 'disconnected',
      prompt: vi.fn(async () => {
        v.remote.state = 'connected';
      }),
      watchAvailability: vi.fn(async (cb) => {
        onAvail = cb;
        return 7;
      }),
      cancelWatchAvailability: vi.fn(async () => {}),
      addEventListener: target.addEventListener.bind(target),
      removeEventListener: target.removeEventListener.bind(target),
      dispatchEvent: target.dispatchEvent.bind(target),
    };
    return { v, available: (yes) => onAvail(yes) };
  }

  function mockApi({
    enabled = true,
    check = { mode: 'direct' },
    link = { id: 'b1', url: '/api/cast/media/T/film.mp4' },
  } = {}) {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ enabled, devices: [] });
    const post = vi.spyOn(api, 'post').mockImplementation(async (_url, body) => {
      if (body.check) {
        if (check instanceof Error) throw check;
        return check;
      }
      return link;
    });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ stopped: true });
    return { get, post, del };
  }

  function opts(media) {
    return { media, path: '/mnt/user/Films/Film.mp4', now: () => 61, useSource: vi.fn(), announce: vi.fn() };
  }

  it('each browser’s picker, its words, and the links it plays', () => {
    vi.stubGlobal('WebKitPlaybackTargetAvailabilityEvent', class {});
    expect(pickers.pickerOf(safariVideo())).toBe('airplay');
    expect(pickers.pickerOf(chromeVideo().v)).toBe('remote');
    expect(pickers.pickerOf(document.createElement('video'))).toBe('');
    expect(pickers.pickerOf(null)).toBe('');
    vi.unstubAllGlobals(); // Chrome on a Mac has the method name but not the event: no AirPlay button
    expect(pickers.pickerOf(safariVideo())).toBe('');
    expect(pickers.pickerLabel('airplay')).toBe('Send with AirPlay');
    expect(pickers.pickerLabel('remote')).toBe('Cast from this browser');
    expect(pickers.linkUrl({ url: '/api/cast/media/T/film.mp4' })).toBe('/api/cast/media/T/film.mp4');
    expect(pickers.linkUrl({ url: 'https://elsewhere.example/film.mp4' })).toBe('');
    expect(pickers.linkUrl(null)).toBe('');
    expect(pickers.attachPicker(opts(document.createElement('video')))).toBeNull();
    expect(SLOTS).toEqual(['together', 'cast', 'pickers']);
    expect(slotMarkup()).toContain('data-kbp-slot="pickers"');
  });

  it('Safari: shown when a device is near and casting is on; picking one plays the link, ending plays here', async () => {
    vi.stubGlobal('WebKitPlaybackTargetAvailabilityEvent', class {});
    const calls = mockApi();
    const v = safariVideo();
    const o = opts(v);
    const p = /** @type {any} */ (pickers.attachPicker(o));
    document.body.append(p.button);
    expect(p.button.id).toBe('kbp-airplay-btn');
    expect(p.button.hidden).toBe(true);
    v.dispatchEvent(Object.assign(new Event('webkitplaybacktargetavailabilitychanged'), { availability: 'available' }));
    await vi.waitFor(() => expect(p.button.hidden).toBe(false));
    expect(calls.post).toHaveBeenCalledWith('/api/cast/link', { path: o.path, picker: 'airplay', check: true });
    p.button.click();
    expect(v.webkitShowPlaybackTargetPicker).toHaveBeenCalled();
    v.webkitCurrentPlaybackTargetIsWireless = true;
    v.dispatchEvent(new Event('webkitcurrentplaybacktargetiswirelesschanged'));
    await vi.waitFor(() => expect(o.useSource).toHaveBeenCalledWith('/api/cast/media/T/film.mp4', 61));
    expect(p.button.classList.contains('active')).toBe(true);
    v.webkitCurrentPlaybackTargetIsWireless = false;
    v.dispatchEvent(new Event('webkitcurrentplaybacktargetiswirelesschanged'));
    expect(o.useSource).toHaveBeenLastCalledWith(null, 61);
    expect(calls.del).toHaveBeenCalledWith('/api/cast/sessions/b1');
    expect(o.announce).toHaveBeenCalledWith('Playing here again');
    p.destroy();
    expect(p.button.isConnected).toBe(false);
  });

  it('Safari: no button while casting is off or the film needs converting', async () => {
    vi.stubGlobal('WebKitPlaybackTargetAvailabilityEvent', class {});
    for (const setup of [{ enabled: false }, { check: Object.assign(new Error('no'), { status: 409 }) }]) {
      mockApi(setup);
      const v = safariVideo();
      const p = /** @type {any} */ (pickers.attachPicker(opts(v)));
      v.dispatchEvent(
        Object.assign(new Event('webkitplaybacktargetavailabilitychanged'), { availability: 'available' })
      );
      await new Promise((r) => setTimeout(r, 0));
      expect(p.button.hidden).toBe(true);
      p.destroy();
      vi.restoreAllMocks();
    }
  });

  it('Chrome: the link plays first, the browser sends it; giving up or the device letting go plays here', async () => {
    const calls = mockApi();
    const { v, available } = chromeVideo();
    const o = opts(v);
    const p = /** @type {any} */ (pickers.attachPicker(o));
    expect(p.button.id).toBe('kbp-remote-btn');
    available(true);
    await vi.waitFor(() => expect(p.button.hidden).toBe(false));
    p.button.click();
    await vi.waitFor(() => expect(v.remote.prompt).toHaveBeenCalledTimes(1));
    expect(o.useSource).toHaveBeenCalledWith('/api/cast/media/T/film.mp4', 61);
    expect(calls.post).toHaveBeenLastCalledWith('/api/cast/link', { path: o.path, picker: 'remote' });
    p.button.click(); // while sent: the browser's own sheet, with its Stop casting
    await vi.waitFor(() => expect(v.remote.prompt).toHaveBeenCalledTimes(2));
    v.remote.dispatchEvent(new Event('disconnect'));
    expect(o.useSource).toHaveBeenLastCalledWith(null, 61);
    expect(calls.del).toHaveBeenCalledWith('/api/cast/sessions/b1');

    // the person closes the list without picking: the link ends at once
    v.remote.state = 'disconnected';
    v.remote.prompt.mockImplementationOnce(async () => {
      throw new DOMException('closed', 'NotAllowedError');
    });
    p.button.click();
    await vi.waitFor(() => expect(calls.del).toHaveBeenCalledTimes(2));
    expect(o.useSource).toHaveBeenLastCalledWith(null, 61);
    p.destroy();
    expect(v.remote.cancelWatchAvailability).toHaveBeenCalledWith(7);
  });

  it('Chrome: a link the NAS won’t give is said, and the slot fills only where a picker exists', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ enabled: true });
    vi.spyOn(api, 'post').mockImplementation(async (_u, body) => (body.check ? { mode: 'direct' } : { url: 'x' }));
    const { v, available } = chromeVideo();
    document.body.innerHTML = `<div id="host">${slotMarkup()}</div>`;
    const root = /** @type {HTMLElement} */ (document.querySelector('#host'));
    const announce = vi.fn();
    const off = attachSlots(root, {
      path: '/mnt/user/Films/Film.mp4',
      media: v,
      now: () => 5,
      useSource: vi.fn(),
      announce,
    });
    const slot = /** @type {HTMLElement} */ (root.querySelector('[data-kbp-slot="pickers"]'));
    expect(slot.querySelector('#kbp-remote-btn')).not.toBeNull();
    available(true);
    const button = /** @type {HTMLButtonElement} */ (slot.querySelector('button'));
    await vi.waitFor(() => expect(button.hidden).toBe(false));
    button.click();
    await vi.waitFor(() => expect(announce).toHaveBeenCalledWith('The film could not be sent from this browser.'));
    expect(v.remote.prompt).not.toHaveBeenCalled();
    off();
  });
});
