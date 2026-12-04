/** Watch together, the guests' page (watch-page.js): the link, joining, the player and the channel. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';

import {
  boot,
  call,
  clockText,
  createGuestPlayer,
  joinCard,
  refusalWords,
  startSession,
  takeToken,
} from '../watch-page.js';

const PAGE = readFileSync('frontend/watch/index.html', 'utf8');

function loadPage() {
  const body = PAGE.slice(PAGE.indexOf('<body>') + 6, PAGE.indexOf('</body>'));
  document.body.innerHTML = body;
  const v = document.getElementById('wt-video');
  v.play = vi.fn(() => Promise.resolve());
  v.pause = vi.fn();
  v.load = vi.fn();
  return v;
}

class FakeES {
  static last = null;
  constructor(url) {
    this.url = url;
    this.on = {};
    this.closed = false;
    FakeES.last = this;
  }
  addEventListener(type, fn) {
    this.on[type] = fn;
  }
  emit(type, data) {
    this.on[type]?.({ data: JSON.stringify(data) });
  }
  close() {
    this.closed = true;
  }
}

const VIEW = {
  id: '0123456789abcdef',
  film: 'Film.mkv',
  duration: 5400,
  subs: [{ n: 0, label: 'Deutsch', language: 'de' }],
  people: [
    { id: 'host', name: 'Mo', host: true, online: true },
    { id: 'g1', name: 'Ana', online: true },
  ],
  chat: [{ id: 1, name: 'Mo', host: true, text: 'welcome' }],
  state: { playing: false, position: 0, rate: 1, at: Date.now() / 1000 },
  can_control: false,
  expires_at: Date.now() / 1000 + 3600,
  me: 'g1',
  now: Date.now() / 1000,
};

function fakeFetch(answers = {}) {
  return vi.fn(async (url, init) => {
    const path = url.replace('/watch/api', '');
    const a = answers[path] || { ok: true, status: 200, body: { now: Date.now() / 1000 } };
    return { ok: a.ok, status: a.status, json: async () => a.body, init };
  });
}

const timers = { setInterval: vi.fn(() => 1), clearInterval: vi.fn() };

describe('the link', () => {
  it('takes the token from the fragment and clears it at once', () => {
    const replaced = [];
    const hist = { replaceState: (_s, _t, url) => replaced.push(url) };
    const token = `zwt_${'b'.repeat(43)}`;
    expect(takeToken({ hash: `#${token}`, pathname: '/watch/', search: '' }, hist)).toBe(token);
    expect(replaced).toEqual(['/watch/']);
    expect(takeToken({ hash: '#zcs_nope', pathname: '/watch/', search: '' }, hist)).toBe('');
    expect(takeToken({ hash: '', pathname: '/watch/', search: '' }, hist)).toBe('');
  });

  it('says why the session does not open, and writes times', () => {
    expect(refusalWords('removed')).toBe('The host removed you from this session.');
    expect(refusalWords('outside')).toBe('This session is open only on the home network.');
    expect(refusalWords('anything')).toBe("The session couldn't be opened.");
    expect(clockText(3723)).toBe('1:02:03');
    expect(clockText(65)).toBe('1:05');
  });

  it('asks for a name and remembers it', () => {
    const store = new Map([['kiboto_watch_name', 'Ana']]);
    const storage = { getItem: (k) => store.get(k), setItem: (k, v) => store.set(k, v) };
    const onJoin = vi.fn();
    const form = joinCard(onJoin, storage);
    document.body.replaceChildren(form);
    expect(form.querySelector('input').value).toBe('Ana');
    form.querySelector('input').value = '  Bo ';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    expect(onJoin).toHaveBeenCalledWith('Bo');
    expect(store.get('kiboto_watch_name')).toBe('Bo');
    form.querySelector('input').value = ' ';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    expect(onJoin).toHaveBeenCalledTimes(1);
  });

  it('posts with the page origin and reads answers, also when the network fails', async () => {
    const f = fakeFetch({ '/join': { ok: false, status: 404, body: { why: 'unknown' } } });
    const r = await call('/join', { token: 'x' }, f);
    expect(r).toEqual({ ok: false, status: 404, data: { why: 'unknown' } });
    expect(f.mock.calls[0][1].method).toBe('POST');
    expect(f.mock.calls[0][1].referrerPolicy).toBe('same-origin');
    expect((await call('/state', undefined, f)).ok).toBe(true);
    expect(await call('/state', undefined, () => Promise.reject(new Error('down')))).toEqual({
      ok: false,
      status: 0,
      data: {},
    });
  });
});

describe('the film on the page', () => {
  it('plays the file as it is first, and switches to the NAS converting it when the browser cannot', () => {
    const v = loadPage();
    const live = {
      offset: 12,
      target: 30,
      start: vi.fn(),
      seek: vi.fn(),
      want: vi.fn(),
      failed: vi.fn(),
      destroy: vi.fn(),
    };
    let made = null;
    const modes = [];
    const p = createGuestPlayer(v, {
      createLiveSource: (o) => {
        made = o;
        return live;
      },
      onMode: (m) => modes.push(m),
    });
    expect(v.getAttribute('src')).toBe('/watch/api/stream');
    p.seek(20);
    expect(v.currentTime).toBe(20);
    p.play();
    expect(p.playing()).toBe(true);
    v.dispatchEvent(new Event('error'));
    expect(p.live).toBe(true);
    expect(modes).toEqual(['direct', 'live']);
    expect(made.urlFor(61.23456)).toBe('/watch/api/compat?start=61.235');
    expect(live.start).toHaveBeenCalledWith(20, true);
    expect(p.now()).toBe(30); // still loading: the place it is going to
    v.dispatchEvent(new Event('playing'));
    expect(p.now()).toBe(12 + v.currentTime);
    p.seek(100);
    expect(live.seek).toHaveBeenCalledWith(100, true);
    p.pause();
    expect(live.want).toHaveBeenCalledWith(false);
    v.dispatchEvent(new Event('error'));
    expect(live.failed).toHaveBeenCalled();
    p.setRate(1.06);
    expect(v.playbackRate).toBe(1.06);
    p.destroy();
    expect(live.destroy).toHaveBeenCalled();
  });

  it("tells only when another guest has the session's conversion", () => {
    const v = loadPage();
    let made = null;
    const onNoRoom = vi.fn();
    const onRestart = vi.fn();
    createGuestPlayer(v, {
      createLiveSource: (o) => {
        made = o;
        return { start: vi.fn(), failed: vi.fn(), destroy: vi.fn() };
      },
      onNoRoom,
      onRestart,
    });
    v.dispatchEvent(new Event('error'));
    made.onStatus('failed', { status: 500 });
    made.onStatus('busy', { inS: 2 });
    expect(onNoRoom).not.toHaveBeenCalled();
    made.onStatus('failed', { status: 409 });
    expect(onNoRoom).toHaveBeenCalledTimes(1);
    made.onStatus('offset', { offset: 3 });
    expect(onRestart).toHaveBeenCalledTimes(1);
  });

  it('says when the browser waits for a tap', async () => {
    const v = loadPage();
    v.play = vi.fn(() => Promise.reject(new Error('NotAllowed')));
    const onBlocked = vi.fn();
    createGuestPlayer(v, { onBlocked }).play();
    await vi.waitFor(() => expect(onBlocked).toHaveBeenCalled());
  });
});

describe('a session on the page', () => {
  beforeEach(() => {
    loadPage();
  });

  it('shows the film, people and chat, follows the host and hides controls it may not use', async () => {
    const f = fakeFetch();
    const s = startSession({ ...VIEW }, { fetch: f, EventSource: FakeES, timers });
    expect(document.getElementById('wt-title').textContent).toBe('Film.mkv');
    expect(document.getElementById('wt-people').textContent).toContain('Ana (you)');
    expect(document.getElementById('wt-people').textContent).toContain('Mo (host)');
    expect(document.getElementById('wt-chat').textContent).toContain('welcome');
    expect(document.getElementById('wt-play').hidden).toBe(true);
    expect(document.getElementById('wt-who').textContent).toBe('The host pauses and seeks');
    expect(document.querySelector('main').hidden).toBe(false);
    expect(FakeES.last.url).toBe('/watch/api/events');
    await vi.waitFor(() => expect(f).toHaveBeenCalledWith('/watch/api/ping', expect.anything()));
    const es = FakeES.last;
    es.emit('state', {
      state: { playing: true, position: 600, rate: 1, at: Date.now() / 1000, action: 'seek', who: 'host' },
    });
    expect(document.getElementById('wt-video').currentTime).toBeGreaterThanOrEqual(600);
    es.emit('settings', { shared: true }); // an older NAS: guests still watch only
    expect(document.getElementById('wt-play').hidden).toBe(true);
    es.emit('people', { people: [{ id: 'host', name: 'Mo', host: true, online: false }] });
    expect(document.getElementById('wt-people').textContent).not.toContain('Ana');
    es.emit('chat', { message: { id: 2, name: 'Mo', host: true, text: 'snacks?' } });
    expect(document.getElementById('wt-chat').lastElementChild.textContent).toBe('Mo: snacks?');
    es.emit('hello', { ...VIEW, can_control: true });
    expect(s.sync.remote.position).toBe(0);
    es.emit('removed', {});
    expect(document.getElementById('wt-note').textContent).toContain('The host removed you');
    expect(es.closed).toBe(true);
  });

  it('says on the page that another guest has the conversion, also after a settings message', () => {
    let opts = null;
    const player = {
      play: vi.fn(),
      pause: vi.fn(),
      playing: () => false,
      offset: () => 0,
      now: () => 0,
      destroy: vi.fn(),
    };
    startSession(
      { ...VIEW },
      {
        fetch: fakeFetch(),
        EventSource: FakeES,
        timers,
        createGuestPlayer: (_v, o) => {
          opts = o;
          return player;
        },
      }
    );
    const who = document.getElementById('wt-who');
    expect(who.textContent).toBe('The host pauses and seeks');
    opts.onNoRoom();
    expect(who.textContent).toContain('once per session');
    FakeES.last.emit('settings', { shared: true });
    expect(who.textContent).toContain('once per session');
  });

  it('chats, picks subtitles, plays when allowed and leaves', async () => {
    const f = fakeFetch({ '/chat': { ok: false, status: 429, body: { why: 'wait' } } });
    startSession({ ...VIEW, can_control: true }, { fetch: f, EventSource: FakeES, timers });
    const say = document.getElementById('wt-say');
    say.querySelector('input').value = 'hi';
    say.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() =>
      expect(document.getElementById('wt-who').textContent).toBe('Too many tries. Wait a few minutes.')
    );
    expect(f).toHaveBeenCalledWith(
      '/watch/api/chat',
      expect.objectContaining({ body: JSON.stringify({ text: 'hi' }) })
    );
    const subs = document.getElementById('wt-subs');
    expect(subs.hidden).toBe(false);
    subs.value = '0';
    subs.dispatchEvent(new Event('change'));
    expect(document.querySelector('track').getAttribute('src')).toBe('/watch/api/subs/0?offset=0');
    subs.value = '';
    subs.dispatchEvent(new Event('change'));
    expect(document.querySelector('track')).toBeNull();
    document.getElementById('wt-play').click();
    expect(document.getElementById('wt-video').play).toHaveBeenCalled();
    document.getElementById('wt-mute').click();
    expect(document.getElementById('wt-video').muted).toBe(true);
    const seek = document.getElementById('wt-seek');
    seek.value = '120';
    seek.dispatchEvent(new Event('change'));
    expect(document.getElementById('wt-video').currentTime).toBe(120);
    document.getElementById('wt-video').dispatchEvent(new Event('timeupdate'));
    expect(document.getElementById('wt-time').textContent).toBe('2:00 / 1:30:00');
    expect(document.getElementById('wt-note').hidden).toBe(true);
    document.getElementById('wt-leave').click();
    await vi.waitFor(() => expect(document.getElementById('wt-note').hidden).toBe(false));
    expect(f).toHaveBeenCalledWith('/watch/api/leave', expect.anything());
  });

  it('ends with the session', () => {
    startSession({ ...VIEW }, { fetch: fakeFetch(), EventSource: FakeES, timers });
    FakeES.last.emit('ended', { why: 'expired' });
    expect(document.getElementById('wt-note').textContent).toContain('24 hours at most');
  });
});

describe('opening the page', () => {
  it('asks for a name when it has a link, else says what to do', async () => {
    loadPage();
    const token = `zwt_${'c'.repeat(43)}`;
    window.history.replaceState(null, '', `/watch/#${token}`);
    globalThis.fetch = fakeFetch({ '/state': { ok: false, status: 401, body: { why: 'no_cookie' } } });
    await boot();
    expect(document.getElementById('wt-name')).not.toBeNull();
    expect(window.location.hash).toBe('');
    await boot();
    expect(document.getElementById('wt-note').textContent).toContain('Open the link you were given again.');
    globalThis.fetch = fakeFetch({ '/state': { ok: true, status: 200, body: { ...VIEW } } });
    await boot();
    expect(document.getElementById('wt-note').textContent).toContain('Film.mkv');
  });
});
