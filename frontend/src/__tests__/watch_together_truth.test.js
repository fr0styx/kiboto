/**
 * Watch together keeps to what the players really do: a system pause (locked phone, a call, iOS full
 * screen) is seen and undone or sent, a play or pause right after a correction jump is still sent, and
 * the guests' page says when its channel closes for good or the NAS is busy or can't convert the film.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';

import { POLL_MS, SETTLE_S, createSync } from '../components/player/watch-sync.js';
import { createGuestPlayer, startSession } from '../watch-page.js';

const PAGE = readFileSync('frontend/watch/index.html', 'utf8');

function loadPage() {
  const body = PAGE.slice(PAGE.indexOf('<body>') + 6, PAGE.indexOf('</body>'));
  document.body.innerHTML = body;
  const v = /** @type {any} */ (document.getElementById('wt-video'));
  v.play = vi.fn(() => Promise.resolve());
  v.pause = vi.fn();
  v.load = vi.fn();
  return v;
}

class FakeES {
  static all = [];
  constructor(url) {
    this.url = url;
    this.on = {};
    this.closed = false;
    this.readyState = 1;
    FakeES.all.push(this);
  }
  static get last() {
    return FakeES.all[FakeES.all.length - 1];
  }
  addEventListener(type, fn) {
    this.on[type] = fn;
  }
  emit(type, data) {
    this.on[type]?.({ data: JSON.stringify(data) });
  }
  close() {
    this.closed = true;
    this.readyState = 2;
  }
}

function fakeFetch(answers = {}) {
  return vi.fn(async (url) => {
    const path = url.replace('/watch/api', '');
    const a = answers[path] || { ok: true, status: 200, body: { now: Date.now() / 1000 } };
    if (a instanceof Error) throw a;
    return { ok: a.ok, status: a.status, json: async () => a.body };
  });
}

const view = (extra = {}) => ({
  id: '0123456789abcdef',
  film: 'Film.mkv',
  duration: 5400,
  subs: [],
  people: [{ id: 'host', name: 'Mo', host: true, online: true }],
  chat: [],
  state: { playing: false, position: 0, rate: 1, at: Date.now() / 1000 },
  can_control: false,
  expires_at: Date.now() / 1000 + 3600,
  me: 'g1',
  now: Date.now() / 1000,
  ...extra,
});

/** A player whose playing() is what the element does, as the real ones now report. */
function realPlayer(pos = 0, on = false) {
  const p = {
    pos,
    on,
    now: () => p.pos,
    playing: () => p.on,
    play: vi.fn(() => {
      p.on = true;
    }),
    pause: vi.fn(() => {
      p.on = false;
    }),
    seek: vi.fn((s) => {
      p.pos = s;
    }),
    setRate: vi.fn(),
  };
  return p;
}

describe('the sync engine with what the player really does', () => {
  it('sends a pause made right after a correction jump (it used to wait 3 s and drop it)', () => {
    const p = realPlayer(50, true);
    const c = { t: 1000 };
    const send = vi.fn();
    const sync = createSync({ player: p, send, clock: () => c.t, host: true, me: 'host' });
    sync.receive({ playing: true, position: 50, rate: 1, at: 1000, action: 'tick', who: 'host' });
    sync.receive({ playing: true, position: 400, rate: 1, at: 1000, action: 'seek', who: 'g7' }); // jump: quiet 3 s
    expect(p.seek).toHaveBeenCalledWith(400);
    c.t += 0.5;
    p.pos = 400.5;
    p.on = false; // the host presses Pause at once
    sync.step();
    expect(send).toHaveBeenCalledWith('pause', 400.5);
    expect(send).not.toHaveBeenCalledWith('seek', expect.anything()); // the jump itself is still not a seek
  });

  it('a player the system paused is asked to play again, at most once per settle time', () => {
    const p = realPlayer(10, true);
    const c = { t: 1000 };
    const send = vi.fn();
    const sync = createSync({ player: p, send, clock: () => c.t, me: 'g1' });
    sync.receive({ playing: true, position: 10, rate: 1, at: 1000 });
    p.play.mockImplementation(() => {}); // the phone is locked: play() does nothing
    c.t += 4;
    p.pos = 14;
    p.on = false;
    sync.step();
    expect(p.play).toHaveBeenCalledTimes(1);
    c.t += POLL_MS / 1000;
    sync.step();
    c.t += POLL_MS / 1000;
    sync.step();
    expect(p.play).toHaveBeenCalledTimes(1); // not every half second
    c.t += SETTLE_S;
    sync.step();
    expect(p.play).toHaveBeenCalledTimes(2);
    expect(send).not.toHaveBeenCalled(); // a guest without control never sends
  });
});

describe("the guest's player reports a system pause", () => {
  it('a pause event means not playing; a swapped src or the end is not a pause', () => {
    const v = loadPage();
    const p = createGuestPlayer(v);
    p.play();
    expect(p.playing()).toBe(true);
    v.dispatchEvent(new Event('pause')); // iOS: the phone locked
    expect(p.playing()).toBe(false);
    v.dispatchEvent(new Event('play')); // played again from the lock screen
    expect(p.playing()).toBe(true);
    Object.defineProperty(v, 'ended', { configurable: true, get: () => true });
    v.dispatchEvent(new Event('pause'));
    expect(p.playing()).toBe(true);
    Object.defineProperty(v, 'ended', { configurable: true, get: () => false });
    v.removeAttribute('src');
    v.dispatchEvent(new Event('pause'));
    expect(p.playing()).toBe(true);
  });

  it('on the page: a guest without control whose phone paused the film plays on with the host', () => {
    vi.useFakeTimers();
    try {
      const v = loadPage();
      const timers = { setInterval: vi.fn(() => 1), clearInterval: vi.fn() };
      const s = startSession(view({ state: { playing: true, position: 0, rate: 1, at: Date.now() / 1000 } }), {
        fetch: fakeFetch(),
        EventSource: FakeES,
        timers,
      });
      v.dispatchEvent(new Event('canplay'));
      expect(v.play).toHaveBeenCalledTimes(1);
      v.dispatchEvent(new Event('pause')); // the guest's phone locked
      vi.advanceTimersByTime(SETTLE_S * 1000 + 100);
      s.sync.step();
      expect(v.play).toHaveBeenCalledTimes(2);
      s.stop();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('the guests page says what went wrong', () => {
  beforeEach(() => {
    FakeES.all = [];
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  function withLive() {
    const live = { start: vi.fn(), seek: vi.fn(), want: vi.fn(), failed: vi.fn(), retry: vi.fn(), destroy: vi.fn() };
    let made = null;
    const deps = {
      fetch: fakeFetch(),
      EventSource: FakeES,
      timers: { setInterval: vi.fn(() => 41), clearInterval: vi.fn() },
      createGuestPlayer: (v, o) =>
        createGuestPlayer(v, {
          ...o,
          createLiveSource: (lo) => {
            made = lo;
            return live;
          },
        }),
    };
    return { live, deps, status: (k, d) => made.onStatus(k, d) };
  }

  it('a busy NAS and a failed conversion show a note with Try again; playing takes it away', () => {
    const v = loadPage();
    const { live, deps, status } = withLive();
    startSession(view(), deps);
    v.dispatchEvent(new Event('error')); // the browser can't play the file: the NAS converts it
    const box = document.getElementById('wt-note');
    status('busy', { inS: 4, attempt: 1 });
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain('The NAS is busy with other videos. Trying again in 4 s');
    box.querySelector('button').click();
    expect(live.retry).toHaveBeenCalledTimes(1);
    expect(box.hidden).toBe(true);
    status('busy_stop', { status: 503 });
    expect(box.textContent).toContain('The NAS is busy converting other videos');
    status('failed', { status: 500 });
    expect(box.textContent).toContain("The NAS couldn't convert this film for your browser.");
    expect(box.querySelector('button').textContent).toBe('Try again');
    v.dispatchEvent(new Event('playing'));
    expect(box.hidden).toBe(true);
    status('failed', { status: 409 }); // another guest has the conversion: said in the controls, no note
    expect(box.hidden).toBe(true);
  });

  it('asks "Start watching" once, not again under the finger', async () => {
    const v = loadPage();
    v.play = vi.fn(() => Promise.reject(new Error('NotAllowed')));
    const s = startSession(view(), {
      fetch: fakeFetch(),
      EventSource: FakeES,
      timers: { setInterval: vi.fn(), clearInterval: vi.fn() },
    });
    s.player.play();
    await vi.waitFor(() => expect(document.querySelector('#wt-note button')).not.toBeNull());
    const first = document.querySelector('#wt-note button');
    s.player.play();
    await Promise.resolve();
    await Promise.resolve();
    expect(document.querySelector('#wt-note button')).toBe(first);
    v.dispatchEvent(new Event('playing'));
    expect(document.getElementById('wt-note').hidden).toBe(true);
  });

  it('the end of the session stops the 60 s ping too', () => {
    loadPage();
    let id = 70;
    const timers = { setInterval: vi.fn((_fn, ms) => (ms === 60000 ? 77 : ++id)), clearInterval: vi.fn() };
    startSession(view(), { fetch: fakeFetch(), EventSource: FakeES, timers });
    expect(timers.setInterval).toHaveBeenCalledWith(expect.any(Function), 60000);
    FakeES.last.emit('ended', { why: 'host' });
    expect(timers.clearInterval).toHaveBeenCalledWith(71); // the sync's poll
    expect(timers.clearInterval).toHaveBeenCalledWith(77); // and the ping
  });

  it('a channel the NAS closed for good asks why and says it', async () => {
    loadPage();
    const timers = { setInterval: vi.fn((_fn, ms) => (ms === 60000 ? 5 : 6)), clearInterval: vi.fn() };
    const f = fakeFetch({ '/state': { ok: false, status: 403, body: { why: 'removed' } } });
    startSession(view(), { fetch: f, EventSource: FakeES, timers });
    const es = FakeES.last;
    es.readyState = 0; // a dropped connection: the browser reconnects by itself
    es.emit('error', {});
    expect(f).not.toHaveBeenCalledWith('/watch/api/state', expect.anything());
    es.readyState = 2;
    es.emit('error', {});
    await vi.waitFor(() => expect(document.getElementById('wt-note').textContent).toContain('The host removed you'));
    expect(es.closed).toBe(true);
    expect(timers.clearInterval).toHaveBeenCalledWith(5);
  });

  it('reconnects when the session is still there, and asks again while the NAS is out of reach', async () => {
    vi.useFakeTimers();
    loadPage();
    let state = new Error('offline');
    const f = vi.fn(async (url) => {
      if (url.endsWith('/state')) {
        if (state instanceof Error) throw state;
        return { ok: true, status: 200, json: async () => state };
      }
      return { ok: true, status: 200, json: async () => ({ now: Date.now() / 1000 }) };
    });
    startSession(view(), { fetch: f, EventSource: FakeES, timers: { setInterval: vi.fn(), clearInterval: vi.fn() } });
    const first = FakeES.last;
    first.readyState = 2;
    first.emit('error', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(document.getElementById('wt-note').hidden).toBe(true); // no answer is not "ended"
    state = view();
    await vi.advanceTimersByTimeAsync(10000);
    await vi.advanceTimersByTimeAsync(3000);
    expect(FakeES.all.length).toBe(2);
    expect(FakeES.last).not.toBe(first);
    first.emit('error', {}); // the old channel's late error is ignored
    await vi.advanceTimersByTimeAsync(20000);
    expect(FakeES.all.length).toBe(2);
  });
});
