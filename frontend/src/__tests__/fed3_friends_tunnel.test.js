// fed-3: friends on another network (friends-tunnel.js) inside the Friends' Kiboto card: the invite's
// way, why this box cannot host, and each friend's node or tunnel with Restart.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn(), showPromptToast: vi.fn() }));

import { api } from '../api.js';
import { showPromptToast, showToast } from '../toast.js';
import { healthHtml, healthLine, inviteWay, renderTunnels, wayHtml, whyText } from '../components/friends-tunnel.js';
import { renderFriendsCard } from '../components/friends-kiboto.js';

const HOSTING = {
  host: { can: true, why: '' },
  friends: [
    { id: 'eeeeeeeeeeeeeeee', name: 'cellar', role: 'host', node: true, online: true, last_seen: 0 },
    { id: '5555555555555555', name: 'garage', role: 'guest', tunnel: 'up', online: false },
    { id: '6666666666666666', name: 'shed', role: 'guest', tunnel: 'missing', online: false },
  ],
};
const ON = { enabled: true, fingerprint: 'kb-ZZZZ', friends: [], waiting: [], invites: [], blocked: [] };

const settle = () => new Promise((r) => setTimeout(r, 0));

function mount() {
  const m = document.createElement('div');
  m.innerHTML = '<div id="friends-tunnel" hidden></div>';
  document.body.append(m);
  return m;
}

describe('friends on another network', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('offers the way only where this box can host, and says why not', () => {
    expect(String(wayHtml(HOSTING))).toContain('id="fedtun-way"');
    expect(String(wayHtml(HOSTING))).toContain('value="headscale" selected');
    const cannot = String(wayHtml({ host: { can: false, why: 'no_server' }, friends: [] }));
    expect(cannot).not.toContain('fedtun-way');
    expect(cannot).toContain('own remote access server');
    expect(whyText('server_down')).toContain('not running');
    expect(whyText('not_joined')).toContain('not joined');
    expect(wayHtml(null)).toBe('');
  });

  it('words each node and tunnel', () => {
    expect(healthLine(HOSTING.friends[0])).toBe("cellar: online on this NAS's server.");
    expect(healthLine({ name: 'a', role: 'host', node: false })).toContain('has not joined');
    expect(healthLine({ name: 'a', role: 'host', node: true, online: false, last_seen: 0 })).toContain('offline');
    expect(healthLine({ name: 'a', role: 'host', node: true, online: false, last_seen: 1_800_000_000 })).toContain(
      'last seen'
    );
    expect(healthLine(HOSTING.friends[1])).toBe('garage: the tunnel is up, their box is offline.');
    expect(healthLine({ name: 'a', role: 'guest', tunnel: 'up', online: true })).toContain('online');
    for (const [state, words] of [
      ['starting', 'starting'],
      ['signed_out', 'new invite'],
      ['stopped', 'stopped'],
      ['missing', 'gone'],
    ])
      expect(healthLine({ name: 'a', role: 'guest', tunnel: state })).toContain(words);
    const shown = String(healthHtml(HOSTING));
    expect(shown).toContain('data-fedtun-restart="5555555555555555"');
    expect(shown).not.toContain('data-fedtun-restart="6666666666666666"'); // nothing to restart
    expect(shown).not.toContain('data-fedtun-restart="eeeeeeeeeeeeeeee"'); // the host has no tunnel
    expect(healthHtml({ friends: [] })).toBe('');
  });

  it('draws into the card and restarts a tunnel', async () => {
    vi.mocked(api.get).mockResolvedValue(HOSTING);
    vi.mocked(api.post).mockResolvedValue({ ok: true });
    const m = mount();
    await renderTunnels(m);
    expect(api.get).toHaveBeenCalledWith('/api/federation/tunnels');
    const box = /** @type {HTMLElement} */ (m.querySelector('#friends-tunnel'));
    expect(box.hidden).toBe(false);
    expect(inviteWay(m)).toBe('headscale');
    /** @type {HTMLElement} */ (m.querySelector('[data-fedtun-restart]')).click();
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/federation/friends/5555555555555555/tunnel/restart', {});
    expect(showToast).toHaveBeenCalled();
  });

  it('says a failed restart, and hides itself when the server cannot say', async () => {
    vi.mocked(api.get).mockResolvedValue(HOSTING);
    vi.mocked(api.post).mockRejectedValue(new Error('nope'));
    const fail = vi.fn();
    const m = mount();
    await renderTunnels(m, fail);
    /** @type {HTMLElement} */ (m.querySelector('[data-fedtun-restart]')).click();
    await settle();
    expect(fail).toHaveBeenCalled();
    vi.mocked(api.get).mockRejectedValue(new Error('off'));
    expect(await renderTunnels(m)).toBeNull();
    expect(/** @type {HTMLElement} */ (m.querySelector('#friends-tunnel')).hidden).toBe(true);
    expect(await renderTunnels(document.createElement('div'))).toBeNull();
    vi.mocked(api.get).mockResolvedValue({ host: null, friends: [] });
    await renderTunnels(m);
    expect(/** @type {HTMLElement} */ (m.querySelector('#friends-tunnel')).hidden).toBe(true);
    expect(inviteWay(m)).toBe('');
  });

  it("sends the way picked with the card's invite", async () => {
    vi.mocked(api.get).mockImplementation(async (url) => (url.endsWith('/tunnels') ? HOSTING : ON));
    vi.mocked(api.post).mockResolvedValue({ invite: 'kbinv1:AAAA', id: 'a', expires: 1_800_000_000, way: 'tailnet' });
    vi.mocked(showPromptToast).mockImplementation((_t, _m, _d, ok) => ok('pw'));
    const m = document.createElement('div');
    document.body.append(m);
    await renderFriendsCard(m);
    /** @type {HTMLSelectElement} */ (m.querySelector('#fedtun-way')).value = 'tailnet';
    /** @type {HTMLElement} */ (m.querySelector('#friends-invite')).click();
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/federation/invites', { current_password: 'pw', how: 'tailnet' });
  });
});
