// Make captions with Kib (P1) in the subtitles menu, and the player's Watch together / Cast slots.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { createCaptions, captionsUrl, errorText } = await import('../components/player/captions.js');
const slots = await import('../components/player/slots.js');
const { openInViewer, closeFilePreviewModal } = await import('../components/file-preview-modal.js');
const { closeMenu } = await import('../components/player/menu.js');

const PATH = '/mnt/user/Films/Quiet Film.mkv';
const q = (s) => document.querySelector(s);

function fakeSubs(text = false) {
  const s = { extra: null, added: [], shownCalls: 0 };
  return Object.assign(s, {
    hasText: () => text,
    addExtra: (x) => (s.extra = x),
    addSidecar: (c) => s.added.push(c),
    showButton: () => s.shownCalls++,
  });
}

const fakeP = () => ({ path: PATH, announce: vi.fn() });

describe('captions in the player', () => {
  it('the URL and the error sentence', () => {
    expect(captionsUrl('/a b.mkv')).toBe('/api/videos/captions?path=%2Fa%20b.mkv');
    expect(errorText(null)).toContain("couldn't make captions");
    expect(errorText({ error: 'own words' })).toBe('own words');
    expect(errorText({ error_key: 'captions_none_heard', error: 'x' })).toContain('speech');
  });

  it('offered only for a film without text subtitles, when Kib can make them', async () => {
    const subs = fakeSubs(false);
    const get = vi.fn(async () => ({ available: true, why: '', job: null }));
    const c = createCaptions(fakeP(), subs, { get });
    expect(subs.extra.shown()).toBe(false);
    await c.load();
    expect(get).toHaveBeenCalledWith(captionsUrl(PATH));
    expect(subs.extra.shown()).toBe(true);
    expect(subs.extra.items().map((i) => i.label)).toEqual(['Make captions with Kib']);

    const withText = fakeSubs(true);
    const c2 = createCaptions(fakeP(), withText, { get });
    await c2.load();
    expect(withText.extra.shown()).toBe(false);

    const off = fakeSubs(false);
    const c3 = createCaptions(fakeP(), off, { get: async () => ({ available: false, why: 'off_for_you', job: null }) });
    await c3.load();
    expect(off.extra.shown()).toBe(false);

    const old = fakeSubs(false);
    const c4 = createCaptions(fakeP(), old, {
      get: async () => {
        throw new Error('404');
      },
    });
    await c4.load();
    expect(old.extra.shown()).toBe(false);
    [c, c2, c3, c4].forEach((x) => x.destroy());
  });

  it('a press starts the job; the menu shows how far; done turns them on', async () => {
    const subs = fakeSubs(false);
    const P = fakeP();
    let now = { available: true, job: null };
    const get = vi.fn(async () => now);
    const post = vi.fn(async () => ({ job: { status: 'queued', percent: 0 } }));
    const c = createCaptions(P, subs, { get, post, poll: 5 });
    await c.load();
    expect(subs.extra.items()[0].key).toBe('cap-make');
    now = { available: true, job: { status: 'running', percent: 42.4 } };
    await c.start();
    expect(post).toHaveBeenCalledWith('/api/videos/captions', { path: PATH });
    expect(P.announce).toHaveBeenCalledWith(expect.stringContaining('Kib is making captions'));
    expect(subs.extra.items().map((i) => i.label)).toEqual(['Captions: waiting for Kib…', 'Stop making captions']);
    await vi.waitFor(() => expect(subs.extra.items()[0].label).toBe('Kib is making captions… 42%'));
    subs.extra.items()[0].onSelect();
    expect(P.announce).toHaveBeenLastCalledWith('Kib is making captions… 42%');
    now = {
      available: true,
      job: { status: 'done', sidecar: { path: '/mnt/user/Films/Quiet Film.en.srt', language: 'en', format: 'srt' } },
    };
    await vi.waitFor(() => expect(subs.added.length).toBe(1));
    expect(subs.added[0].path).toBe('/mnt/user/Films/Quiet Film.en.srt');
    expect(P.announce).toHaveBeenLastCalledWith('Kib made the captions. They are on now.');
    c.destroy();
  });

  it('a job that fails says why; one already finished when the player opens adds nothing', async () => {
    const subs = fakeSubs(false);
    const P = fakeP();
    const answers = [
      { available: true, job: { status: 'running', percent: 5 } },
      { available: true, job: { status: 'error', error_key: 'captions_none_heard', error: 'x' } },
    ];
    const c = createCaptions(P, subs, { get: async () => answers.shift(), poll: 5 });
    await c.load();
    await vi.waitFor(() => expect(P.announce).toHaveBeenCalled());
    expect(P.announce.mock.calls[0][0]).toContain('speech');
    c.destroy();

    const done = fakeSubs(false);
    const c2 = createCaptions(fakeP(), done, {
      get: async () => ({ available: true, job: { status: 'done', sidecar: { path: '/x.srt' } } }),
    });
    await c2.load();
    expect(done.added).toEqual([]);
    c2.destroy();
  });

  it('a network blip asks again; Stop cancels; a refusal reads the server sentence', async () => {
    const subs = fakeSubs(false);
    const P = fakeP();
    let n = 0;
    const get = vi.fn(async () => {
      n++;
      if (n === 1) return { available: true, job: { status: 'running', percent: 1 } };
      if (n === 2) throw new Error('blip');
      return { available: true, job: { status: 'running', percent: 2 } };
    });
    const del = vi.fn(async () => {
      throw new Error('already gone');
    });
    const c = createCaptions(P, subs, { get, del, poll: 5 });
    await c.load();
    await vi.waitFor(() => expect(get.mock.calls.length).toBeGreaterThanOrEqual(3));
    await c.stop();
    expect(del).toHaveBeenCalledWith(captionsUrl(PATH));
    expect(c.state.job.status).toBe('cancelled');
    expect(P.announce).toHaveBeenLastCalledWith('Stopped making captions.');
    // no more asking: the menu offers Make again
    expect(subs.extra.items().map((i) => i.key)).toEqual(['cap-make']);

    const post = vi.fn(async () => {
      throw Object.assign(new Error('409'), {
        body: { detail: 'Kib is busy', text: { msg_key: 'srv.captions_busy', params: {} } },
      });
    });
    const c2 = createCaptions(P, fakeSubs(false), { get, post });
    await c2.start();
    expect(P.announce).toHaveBeenLastCalledWith(expect.stringMatching(/./));
    const post2 = vi.fn(async () => {
      throw new Error('offline');
    });
    const c3 = createCaptions(P, fakeSubs(false), { get, post: post2 });
    await c3.start();
    expect(P.announce).toHaveBeenLastCalledWith("Kib couldn't make captions for this film.");
    c.destroy();
    c2.destroy();
    await c2.start(); // after closing, a late answer changes nothing
    c3.destroy();
  });
});

describe('player slots', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('a filler fills open and new players, shows the slot and is undone when the player closes', () => {
    expect(slots.SLOTS).toEqual(['together', 'cast', 'pickers']);
    const root = document.createElement('div');
    root.innerHTML = slots.slotMarkup();
    expect(root.querySelectorAll('.kbp-slot[hidden]').length).toBe(3);
    const detach = slots.attachSlots(root, { path: '/a.mkv' });
    const undo = vi.fn();
    const filler = vi.fn((slot, player) => {
      slot.textContent = `cast ${player.path}`;
      return undo;
    });
    const off = slots.registerPlayerSlot('cast', filler);
    const cast = /** @type {HTMLElement} */ (root.querySelector('[data-kbp-slot="cast"]'));
    expect(cast.hidden).toBe(false);
    expect(cast.textContent).toBe('cast /a.mkv');
    expect(/** @type {HTMLElement} */ (root.querySelector('[data-kbp-slot="together"]')).hidden).toBe(true);

    const root2 = document.createElement('div');
    root2.innerHTML = slots.slotMarkup();
    const detach2 = slots.attachSlots(root2, { path: '/b.mkv' });
    expect(root2.querySelector('[data-kbp-slot="cast"]')?.textContent).toBe('cast /b.mkv');
    detach();
    expect(undo).toHaveBeenCalledTimes(1);
    off();
    const root3 = document.createElement('div');
    root3.innerHTML = slots.slotMarkup();
    const detach3 = slots.attachSlots(root3, {});
    expect(/** @type {HTMLElement} */ (root3.querySelector('[data-kbp-slot="cast"]')).hidden).toBe(true);
    detach2();
    detach3();
  });

  it('unknown slots are refused; a filler that throws or an undo that throws is only logged', () => {
    expect(slots.registerPlayerSlot('nope', () => {})()).toBeUndefined();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const off = slots.registerPlayerSlot('together', () => {
      throw new Error('boom');
    });
    const root = document.createElement('div');
    root.innerHTML = slots.slotMarkup();
    const detach = slots.attachSlots(root, {});
    expect(/** @type {HTMLElement} */ (root.querySelector('[data-kbp-slot="together"]')).hidden).toBe(true);
    off();
    const off2 = slots.registerPlayerSlot('together', () => () => {
      throw new Error('undo boom');
    });
    detach();
    const root2 = document.createElement('div');
    root2.innerHTML = slots.slotMarkup();
    const detach2 = slots.attachSlots(root2, {});
    detach2();
    // the filler that threw, then the undo in both players (the first one was filled late)
    expect(warn).toHaveBeenCalledTimes(3);
    off2();
    warn.mockRestore();
  });
});

describe('the real player', () => {
  const INFO = {
    container: 'matroska,webm',
    duration: 600,
    video: { codec: 'h264', width: 1920, height: 1080, bit_depth: 8 },
    audio: { codec: 'aac', channels: 2 },
    audio_streams: [],
    subtitle_streams: [],
    sidecar_subtitles: [],
    chapters: [],
    converted: { copy: false, full: false },
  };

  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHi\n',
    }));
  });
  afterEach(() => {
    closeMenu();
    closeFilePreviewModal();
    vi.restoreAllMocks();
  });

  it('offers Make captions in the CC menu and fills the Cast slot', async () => {
    let captions = { available: true, why: '', job: null };
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/preview?')) return { status: 'ok', type: 'media', ext: '.mkv', size: 4096 };
      if (url.startsWith('/api/fs/media/info')) return INFO;
      if (url.startsWith('/api/videos/captions')) return captions;
      if (url.startsWith('/api/media/progress')) return {};
      if (url.startsWith('/api/media/next')) return { path: null };
      if (url.startsWith('/api/browse')) return { dirs: [] };
      throw Object.assign(new Error('not here'), { status: 404 });
    });
    vi.spyOn(api, 'put').mockResolvedValue({});
    const post = vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (url === '/api/videos/captions') {
        captions = { available: true, why: '', job: { status: 'running', percent: 10 } };
        return { job: { status: 'queued', percent: 0 } };
      }
      return {};
    });
    await import('../components/player/cast.js'); // the real Cast filler registers on load; this one replaces it
    const off = slots.registerPlayerSlot('cast', (slot) => {
      slot.innerHTML = '<button type="button" class="kbp-btn" id="cast-test">Cast</button>';
    });
    await openInViewer(PATH, 'Quiet Film.mkv', null, [{ path: PATH, name: 'Quiet Film.mkv' }]);
    expect(q('#cast-test')).toBeTruthy();
    expect(q('[data-kbp-slot="cast"]').hidden).toBe(false);
    const cc = q('#kbp-cc-btn');
    await vi.waitFor(() => expect(cc.hidden).toBe(false));
    cc.click();
    const make = [...q('.kbp-menu').querySelectorAll('.kbp-menu-item')].find((b) =>
      b.textContent.includes('Make captions with Kib')
    );
    expect(make).toBeTruthy();
    make.click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/videos/captions', { path: PATH }));
    off();
  });
});
