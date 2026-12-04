/** Watch together (4 Dec): removing someone asks nothing, shows "Removed" with Undo for about five
 *  seconds, and only then sends the removal; Undo keeps them in. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { showToast } from '../toast.js';
import { UNDO_MS, createTogether } from '../components/player/together.js';

class FakeES {
  static last = null;
  constructor(url) {
    this.url = url;
    this.on = {};
    FakeES.last = this;
  }
  addEventListener(type, fn) {
    this.on[type] = fn;
  }
  emit(type, data) {
    this.on[type]?.({ data: JSON.stringify(data) });
  }
  close() {}
}

const SESSION = {
  id: 'feedfacefeedface',
  token: `zwt_${'b'.repeat(43)}`,
  link: `/watch/#zwt_${'b'.repeat(43)}`,
  outside: false,
  outside_url: '',
  shared: false,
  expires_at: Date.now() / 1000 + 3600,
  people: [
    { id: 'host', name: 'admin', host: true, online: true },
    { id: 'g1', name: 'Ana', online: true },
  ],
  chat: [],
  state: { playing: false, position: 0, rate: 1, at: Date.now() / 1000 },
};

function timers() {
  const t = { list: new Map(), next: 1 };
  t.setTimeout = vi.fn((fn, ms) => {
    const id = t.next++;
    t.list.set(id, { fn, ms });
    return id;
  });
  t.clearTimeout = vi.fn((id) => t.list.delete(id));
  t.runAll = () => {
    const due = [...t.list.values()];
    t.list.clear();
    due.forEach((x) => x.fn());
  };
  return t;
}

const player = () => ({
  path: '/mnt/pool/Film.mkv',
  now: () => 0,
  duration: () => 100,
  playing: () => false,
  play: vi.fn(),
  pause: vi.fn(),
  seek: vi.fn(),
});

async function startedPanel(t, net) {
  document.body.innerHTML = '<div id="root"></div>';
  const root = document.getElementById('root');
  const btn = document.createElement('button');
  const p = createTogether(root, player(), btn, { api: net, EventSource: FakeES, copy: vi.fn(), ...t });
  p.toggle();
  p.panel.querySelector('[data-act="start"]').click();
  await vi.waitFor(() => expect(p.panel.querySelector('[data-remove="g1"]')).not.toBeNull());
  return p;
}

const removeUrl = `/api/watch/sessions/${SESSION.id}/people/g1`;

describe('removing someone from Watch together', () => {
  let net;
  beforeEach(() => {
    vi.mocked(showToast).mockReset();
    net = {
      post: vi.fn(async (url) => (url === '/api/watch/sessions' ? structuredClone(SESSION) : {})),
      put: vi.fn(async () => ({})),
      delete: vi.fn(async () => ({ status: 'ok' })),
    };
  });

  it('asks nothing, shows Removed with Undo, and sends the removal after the undo time', async () => {
    const t = timers();
    const p = await startedPanel(t, net);
    p.panel.querySelector('[data-remove="g1"]').click();
    const row = p.panel.querySelector('.kbt-person.is-removed');
    expect(row.textContent).toContain('Ana removed.');
    const undo = p.panel.querySelector('[data-undo="g1"]');
    expect(undo.textContent).toContain('Undo');
    expect(undo.getAttribute('aria-label')).toBe('Undo removing Ana');
    expect(document.activeElement).toBe(undo);
    expect(t.setTimeout).toHaveBeenCalledWith(expect.any(Function), UNDO_MS);
    expect(UNDO_MS).toBe(5000);
    expect(net.delete).not.toHaveBeenCalled(); // their link still works meanwhile

    // a people update from the channel keeps the row as it is
    FakeES.last.emit('people', { people: SESSION.people });
    expect(p.panel.querySelector('[data-undo="g1"]')).not.toBeNull();

    p.panel.querySelector('[data-remove="host"]')?.click(); // the host has no Remove
    t.runAll();
    await vi.waitFor(() => expect(net.delete).toHaveBeenCalledWith(removeUrl));
    await vi.waitFor(() => expect(p.panel.querySelector('[data-id="g1"]')).toBeNull());
    expect(showToast).not.toHaveBeenCalled();
    p.destroy();
  });

  it('Undo keeps them in: nothing is sent', async () => {
    const t = timers();
    const p = await startedPanel(t, net);
    p.panel.querySelector('[data-remove="g1"]').click();
    p.panel.querySelector('[data-remove="g1"]')?.click(); // pressed twice: one removal
    expect(t.setTimeout).toHaveBeenCalledTimes(1);
    p.panel.querySelector('[data-undo="g1"]').click();
    expect(t.clearTimeout).toHaveBeenCalledTimes(1);
    expect(p.panel.querySelector('.is-removed')).toBeNull();
    expect(document.activeElement).toBe(p.panel.querySelector('[data-remove="g1"]'));
    t.runAll();
    expect(net.delete).not.toHaveBeenCalled();
    p.destroy();
  });

  it('someone who left meanwhile is not an error; another failure is said and they stay listed', async () => {
    const t = timers();
    const p = await startedPanel(t, net);
    net.delete.mockRejectedValueOnce({ error: 'not_found' });
    p.panel.querySelector('[data-remove="g1"]').click();
    t.runAll();
    await vi.waitFor(() => expect(p.panel.querySelector('[data-id="g1"]')).toBeNull());
    expect(showToast).not.toHaveBeenCalled();

    FakeES.last.emit('people', { people: SESSION.people });
    net.delete.mockRejectedValueOnce({ error: 'busy' });
    p.panel.querySelector('[data-remove="g1"]').click();
    t.runAll();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(p.panel.querySelector('[data-remove="g1"]')).not.toBeNull();
    p.destroy();
  });

  it('ending the session drops a removal still waiting', async () => {
    const t = timers();
    const p = await startedPanel(t, net);
    p.panel.querySelector('[data-remove="g1"]').click();
    p.panel.querySelector('[data-act="end"]').click();
    await vi.waitFor(() => expect(t.clearTimeout).toHaveBeenCalled());
    t.runAll();
    expect(net.delete).toHaveBeenCalledTimes(1); // the session itself, not the person
    expect(net.delete).toHaveBeenCalledWith(`/api/watch/sessions/${SESSION.id}`);
    p.destroy();
  });
});
