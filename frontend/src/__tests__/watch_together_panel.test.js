/** Watch together, the host's side: the button in the player and its panel. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { showToast } from '../toast.js';
import { mountTogether } from '../components/player/together-slot.js';
import { attachSlots, slotMarkup } from '../components/player/slots.js';
import { chatLine, createTogether, errorWords, outsideProblem, timeLeft } from '../components/player/together.js';
import { detailsFor } from '../error-text.js';
import fs from 'node:fs';
import path from 'node:path';

function controls() {
  document.body.innerHTML = `<div id="root"><div class="quicklook-video-ctrl-group"><button id="ql-video-fs-btn"></button></div></div>`;
  return document.getElementById('root');
}

function host(over = {}) {
  return {
    path: '/mnt/pool/Films/Film.mkv',
    name: 'Film.mkv',
    pos: 42,
    on: true,
    now() {
      return this.pos;
    },
    duration: () => 6000,
    playing() {
      return this.on;
    },
    play: vi.fn(),
    pause: vi.fn(),
    seek: vi.fn(),
    ...over,
  };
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

const SESSION = {
  id: '0123456789abcdef',
  film: 'Film.mkv',
  token: `zwt_${'a'.repeat(43)}`,
  link: `/watch/#zwt_${'a'.repeat(43)}`,
  outside: false,
  outside_url: '',
  shared: false,
  expires_at: Date.now() / 1000 + 24 * 3600,
  people: [{ id: 'host', name: 'admin', host: true, online: true }],
  chat: [{ id: 1, name: 'admin', host: true, text: 'hi' }],
  state: { playing: false, position: 0, rate: 1, at: Date.now() / 1000 },
};

function fakeApi() {
  return {
    post: vi.fn(async (url) => (url === '/api/watch/sessions' ? { ...SESSION, chat: [...SESSION.chat] } : {})),
    put: vi.fn(async () => ({ ...SESSION, shared: true, result: {} })),
    delete: vi.fn(async () => ({ status: 'ok' })),
  };
}

// a started session has its channel open
const started = () => vi.waitFor(() => expect(FakeES.last?.url).toBe(`/api/watch/sessions/${SESSION.id}/events`));

describe('the Watch together button', () => {
  beforeEach(() => vi.mocked(showToast).mockReset());

  it("fills a video player's together slot and leaves a song's slot hidden", () => {
    document.body.innerHTML = `<div id="root">${slotMarkup()}</div>`;
    const root = document.getElementById('root');
    const slot = root.querySelector('[data-kbp-slot="together"]');
    const h = host();
    const player = { ...h, kind: 'video', root, seekTo: h.seek };
    const detach = attachSlots(root, player);
    expect(slot.hidden).toBe(false);
    expect(slot.querySelector('#kbp-together-btn')).toBeTruthy();
    detach();
    expect(root.querySelector('#kbp-together-btn')).toBeNull();
    document.body.innerHTML = `<div id="root">${slotMarkup()}</div>`;
    const song = document.getElementById('root');
    const detachSong = attachSlots(song, { ...player, kind: 'audio', root: song });
    expect(song.querySelector('[data-kbp-slot="together"]').hidden).toBe(true);
    detachSong();
  });

  it('sits before full screen and loads the panel only when pressed', async () => {
    const root = controls();
    const panel = { toggle: vi.fn(), destroy: vi.fn() };
    const load = vi.fn(async () => ({ createTogether: () => panel }));
    const slot = mountTogether(root, host(), load);
    const btn = root.querySelector('#kbp-together-btn');
    expect(btn.nextElementSibling.id).toBe('ql-video-fs-btn');
    expect(btn.getAttribute('aria-label')).toBe('Watch together');
    expect(load).not.toHaveBeenCalled();
    btn.click();
    await vi.waitFor(() => expect(panel.toggle).toHaveBeenCalledTimes(1));
    btn.click();
    await vi.waitFor(() => expect(panel.toggle).toHaveBeenCalledTimes(2));
    expect(load).toHaveBeenCalledTimes(1);
    slot.destroy();
    expect(panel.destroy).toHaveBeenCalled();
    expect(root.querySelector('#kbp-together-btn')).toBeNull();
  });

  it('does nothing in a player without controls, and survives a panel that fails to load', async () => {
    document.body.innerHTML = '<div id="bare"></div>';
    expect(() => mountTogether(document.getElementById('bare'), host()).destroy()).not.toThrow();
    const root = controls();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const slot = mountTogether(root, host(), () => Promise.reject(new Error('offline')));
    root.querySelector('#kbp-together-btn').click();
    await vi.waitFor(() => expect(warn).toHaveBeenCalled());
    warn.mockRestore();
    slot.destroy();
  });

  it('a panel that arrives after the player closed is thrown away', async () => {
    const root = controls();
    const panel = { toggle: vi.fn(), destroy: vi.fn() };
    let release;
    const slot = mountTogether(root, host(), () => new Promise((r) => (release = r)));
    root.querySelector('#kbp-together-btn').click();
    slot.destroy();
    release({ createTogether: () => panel });
    await vi.waitFor(() => expect(panel.destroy).toHaveBeenCalled());
    expect(panel.toggle).not.toHaveBeenCalled();
  });
});

describe('the panel', () => {
  let root;
  let btn;
  let net;
  let h;
  beforeEach(() => {
    vi.mocked(showToast).mockReset();
    FakeES.last = null;
    root = controls();
    btn = document.createElement('button');
    net = fakeApi();
    h = host();
  });

  it('starts a session for this film and shows the link, people and chat', async () => {
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy: vi.fn() });
    p.toggle();
    expect(p.panel.hidden).toBe(false);
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    p.panel.querySelector('[data-act="start"]').click();
    await started();
    expect(net.post).toHaveBeenCalledWith('/api/watch/sessions', { path: h.path });
    expect(net.post).toHaveBeenCalledWith(`/api/watch/sessions/${SESSION.id}/control`, {
      action: 'play',
      position: 42,
    });
    expect(FakeES.last.url).toBe(`/api/watch/sessions/${SESSION.id}/events`);
    expect(p.panel.querySelector('#kbt-link').value).toBe(new URL(SESSION.link, window.location.origin).href);
    expect(p.panel.querySelector('.kbt-chat').textContent).toContain('hi');
    expect(btn.classList.contains('is-active')).toBe(true);
    p.panel.querySelector('[data-act="close"]').click();
    expect(p.panel.hidden).toBe(true);
    p.destroy();
  });

  it('copies the link, shares control and lists who joins and what they say', async () => {
    const copy = vi.fn(async () => {});
    // the undo time is over at once here (dec4_watch_undo.test.js has the undo itself)
    const now = { setTimeout: (fn) => (queueMicrotask(fn), 1), clearTimeout: () => {} };
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy, ...now });
    p.toggle();
    p.panel.querySelector('[data-act="start"]').click();
    await started();
    p.panel.querySelector('[data-act="copy"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Link copied', 'success'));
    expect(copy).toHaveBeenCalledWith(expect.stringContaining('/watch/#zwt_'));
    const shared = p.panel.querySelector('input[data-act="shared"]');
    shared.checked = true;
    shared.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(net.put).toHaveBeenCalled());
    expect(net.put).toHaveBeenCalledWith(`/api/watch/sessions/${SESSION.id}`, { shared: true });
    const es = FakeES.last;
    es.emit('people', {
      now: Date.now() / 1000,
      people: [...SESSION.people, { id: 'g1234abcd', name: 'Ana', online: true, outside: true }],
    });
    expect(p.panel.querySelector('.kbt-people').textContent).toContain('Ana');
    expect(p.panel.querySelector('.kbt-people').textContent).toContain('From outside');
    es.emit('chat', { message: { id: 2, name: 'Ana', text: 'hello <b>' } });
    expect(p.panel.querySelector('.kbt-chat').lastElementChild.textContent).toBe('Ana: hello <b>');
    es.emit('state', {
      state: { playing: true, position: 900, rate: 1, at: Date.now() / 1000, action: 'seek', who: 'g1234abcd' },
    });
    expect(h.seek).toHaveBeenCalled();
    p.panel.querySelector('[data-remove="g1234abcd"]').click();
    await vi.waitFor(() =>
      expect(net.delete).toHaveBeenCalledWith(`/api/watch/sessions/${SESSION.id}/people/g1234abcd`)
    );
    p.destroy();
  });

  it('sends chat, makes a new link and ends the session', async () => {
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy: vi.fn() });
    p.toggle();
    p.panel.querySelector('[data-act="start"]').click();
    await started();
    const input = p.panel.querySelector('form [name=text]');
    input.value = 'popcorn';
    p.panel.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(input.value).toBe(''));
    expect(net.post).toHaveBeenCalledWith(`/api/watch/sessions/${SESSION.id}/chat`, { text: 'popcorn' });
    net.post.mockResolvedValueOnce({ ...SESSION, token: 'zwt_new', link: '/watch/#zwt_new' });
    p.panel.querySelector('[data-act="new_link"]').click();
    await vi.waitFor(() => expect(p.panel.querySelector('#kbt-link').value).toContain('zwt_new'));
    p.panel.querySelector('[data-act="end"]').click();
    await vi.waitFor(() => expect(p.session).toBeNull());
    expect(net.delete).toHaveBeenCalledWith(`/api/watch/sessions/${SESSION.id}`);
    expect(p.session).toBeNull();
    expect(p.panel.querySelector('[data-act="start"]')).not.toBeNull();
    p.destroy();
  });

  it('says why people outside can not join yet and puts the switch back', async () => {
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy: vi.fn() });
    p.toggle();
    p.panel.querySelector('[data-act="start"]').click();
    await started();
    net.put.mockResolvedValueOnce({
      ...SESSION,
      outside: false,
      result: { ok: false, funnel: { ready: false, connected: true, https: false } },
    });
    const sw = p.panel.querySelector('input[data-act="outside"]');
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith('Turn on HTTPS certificates in your Tailscale admin console first.')
    );
    expect(p.panel.querySelector('input[data-act="outside"]').checked).toBe(false);
    net.put.mockRejectedValueOnce({ error: 'forbidden' });
    const again = p.panel.querySelector('input[data-act="outside"]');
    again.checked = true;
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenLastCalledWith('Only an admin can let people outside join.'));
    expect(again.checked).toBe(false);
    p.destroy();
  });

  it('shows the outside link while people outside may join, and tells when the session ended', async () => {
    net.post.mockResolvedValueOnce({
      ...SESSION,
      outside: true,
      outside_url: 'https://nas.example.ts.net:8443/watch/#zwt_x',
    });
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy: vi.fn() });
    p.toggle();
    p.panel.querySelector('[data-act="start"]').click();
    await started();
    expect(p.panel.querySelector('#kbt-link').value).toBe('https://nas.example.ts.net:8443/watch/#zwt_x');
    FakeES.last.emit('ended', { why: 'expired' });
    expect(showToast).toHaveBeenCalledWith('The session has ended.', 'info');
    expect(FakeES.last.closed).toBe(true);
    p.destroy();
  });

  it('shows where to allow Funnel while Tailscale still waits for it, instead of saying outsiders can join', async () => {
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy: vi.fn() });
    p.toggle();
    p.panel.querySelector('[data-act="start"]').click();
    await started();
    net.put.mockResolvedValueOnce({
      ...SESSION,
      outside: true,
      outside_url: 'https://nas.example.ts.net:8443/watch/#zwt_x',
      result: { ok: true, error: '', approval_url: 'https://login.tailscale.com/f/funnel?node=n1' },
    });
    const sw = p.panel.querySelector('input[data-act="outside"]');
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(p.panel.querySelector('[data-approve]')).not.toBeNull());
    const note = p.panel.querySelector('[data-outside-note]');
    expect(note.textContent).toContain('One step left');
    expect(note.textContent).not.toContain('can join with this link');
    expect(p.panel.querySelector('[data-approve]').getAttribute('href')).toBe(
      'https://login.tailscale.com/f/funnel?node=n1'
    );
    net.put.mockResolvedValueOnce({ ...SESSION, outside: false, result: { ok: true, error: '' } });
    const off = p.panel.querySelector('input[data-act="outside"]');
    off.checked = false;
    off.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(p.panel.querySelector('[data-approve]')).toBeNull());
    p.destroy();
  });

  it('closes with Escape and gives the focus back to its button; Remove names the person', async () => {
    document.body.append(btn);
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy: vi.fn() });
    p.toggle();
    p.panel.querySelector('[data-act="start"]').click();
    await started();
    FakeES.last.emit('people', {
      now: Date.now() / 1000,
      people: [...SESSION.people, { id: 'g1', name: 'Ana', online: true }],
    });
    const remove = p.panel.querySelector('[data-remove="g1"]');
    expect(remove.getAttribute('aria-label')).toBe('Remove Ana');
    expect(remove.classList.contains('kbt-remove')).toBe(true);
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/watch-together-lazy.css'), 'utf8');
    expect(css).toMatch(/\.kbt-remove \{[^}]*min-height: 44px[^}]*min-width: 44px/); // a finger-sized target
    remove.focus();
    remove.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await vi.waitFor(() => expect(p.panel.hidden).toBe(true));
    expect(document.activeElement).toBe(btn);
    p.toggle();
    p.panel.querySelector('[data-act="close"]').click();
    await vi.waitFor(() => expect(p.panel.hidden).toBe(true));
    expect(document.activeElement).toBe(btn);
    p.destroy();
  });

  it('ends the session when the player closes', async () => {
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy: vi.fn() });
    p.toggle();
    p.panel.querySelector('[data-act="start"]').click();
    await started();
    p.destroy();
    expect(net.delete).toHaveBeenCalledWith(`/api/watch/sessions/${SESSION.id}`, { keepalive: true });
    expect(root.querySelector('#kbp-together')).toBeNull();
  });

  it('a failed start says why', async () => {
    net.post.mockRejectedValueOnce({ error: 'busy' });
    const p = createTogether(root, h, btn, { api: net, EventSource: FakeES, copy: vi.fn() });
    p.toggle();
    p.panel.querySelector('[data-act="start"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Too many sessions are running. End one first.'));
    p.destroy();
  });
});

describe('words', () => {
  it('for refusals, Funnel steps and time left', () => {
    expect(errorWords({ error: 'not_video' })).toBe('Only a video can be watched together.');
    expect(errorWords(null)).toBe('That did not work. Try again.');
    expect(errorWords({ error: 'watch_role' })).toBe("Kids and guests can't start Watch together.");
    expect(outsideProblem({ ok: true })).toBe('');
    expect(outsideProblem({ ok: false, funnel: { ready: false, connected: false } })).toContain('Connect this NAS');
    expect(outsideProblem({ ok: false, funnel: { ready: false, connected: true, https: true } })).toContain(
      'Allow Funnel'
    );
    // Tailscale's own (English) words never become the message: they stay under Details
    expect(outsideProblem({ ok: false, error: 'port busy' })).toBe('That did not work. Try again.');
    expect(detailsFor('That did not work. Try again.')).toBe('port busy');
    expect(outsideProblem({ ok: false, code: 'tailscale_failed', error: 'funnel: exit 1' })).toBe(
      'Tailscale did not put the page on the internet. Try again.'
    );
    expect(detailsFor('Tailscale did not put the page on the internet. Try again.')).toBe('funnel: exit 1');
    expect(outsideProblem({ ok: false, code: 'not_connected', error: "Tailscale isn't connected" })).toContain(
      'Connect this NAS'
    );
    expect(outsideProblem({ ok: false, code: 'others_on_port', error: 'x' })).toContain('another port');
    expect(outsideProblem({ ok: false, code: 'not_off', error: 'x' })).toContain('off the internet');
    expect(timeLeft(3 * 3600, 0)).toBe('3 hours left');
    expect(timeLeft(60, 0)).toBe('1 minute left');
    const li = chatLine({ name: 'A', text: '<i>x</i>', host: true });
    expect(li.className).toBe('kbt-msg is-host');
    expect(li.innerHTML).not.toContain('<i>');
  });
});
