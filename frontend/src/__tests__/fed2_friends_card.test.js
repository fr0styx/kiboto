// fed-2: Friends' Kiboto on Away from home (friends-kiboto.js): the switch, inviting, taking an invite,
// the check numbers, each friend's trust, unpairing, blocking, a new box key.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn(), showPromptToast: vi.fn() }));
vi.mock('../components/remote-access.js', () => ({ qrSvg: vi.fn(async () => '<svg data-qr></svg>') }));

import { api } from '../api.js';
import { showDangerConfirm, showPromptToast, showToast } from '../toast.js';
import { cardHtml, friendLine, grantLabel, renderFriendsCard, scanInvite } from '../components/friends-kiboto.js';

const FRIEND = {
  id: 'eeeeeeeeeeeeeeee',
  name: 'cellar',
  fingerprint: 'kb-AAAA-BBBB-CCCC-DDDD-EEEE',
  grants: ['backups'],
  both: true,
  reachable: true,
  last_contact: 1_800_000_000,
};
const ON = {
  enabled: true,
  fingerprint: 'kb-ZZZZ-YYYY-XXXX-WWWW-VVVV',
  friends: [FRIEND],
  waiting: [
    {
      id: '5555555555555555',
      name: 'garage',
      fingerprint: 'kb-GGGG-GGGG-GGGG-GGGG-GGGG',
      numbers: '123 456 789 012',
      role: 'host',
    },
  ],
  invites: [{ id: 'abcdefabcdefabcd', expires: 1_800_000_000 }],
  blocked: [{ fingerprint: 'kb-BAD0-BAD0-BAD0-BAD0-BAD0', name: 'shed', at: 1 }],
};

function mount() {
  const m = document.createElement('div');
  m.id = 'friends-kiboto-mount';
  m.hidden = true;
  document.body.append(m);
  return m;
}

const settle = () => new Promise((r) => setTimeout(r, 0));
const click = (m, sel) => /** @type {HTMLElement} */ (m.querySelector(sel)).click();
/** The prompt answers with `pw` (null: cancelled). */
const answerPrompt = (pw) =>
  vi.mocked(showPromptToast).mockImplementation((_t, _m, _d, ok, cancel) => (pw === null ? cancel() : ok(pw)));

describe("Friends' Kiboto card", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vi.mocked(api.get).mockResolvedValue(ON);
    vi.mocked(api.post).mockResolvedValue({});
    vi.mocked(api.put).mockResolvedValue({});
    vi.mocked(api.delete).mockResolvedValue({});
  });

  it('shows only the switch and what it is while off', () => {
    const box = document.createElement('div');
    box.innerHTML = cardHtml({ enabled: false });
    const sw = /** @type {HTMLInputElement} */ (box.querySelector('#friends-toggle'));
    expect([sw.getAttribute('role'), sw.checked]).toEqual(['switch', false]);
    expect(box.querySelector('#friends-invite')).toBeNull();
    expect(box.textContent).toContain("Friends' Kiboto");
  });

  it('shows the check numbers, the friends, open invites and blocked boxes while on', () => {
    const box = document.createElement('div');
    box.innerHTML = cardHtml(ON);
    expect(box.querySelector('[data-friends-numbers]')?.textContent).toBe('123 456 789 012');
    expect(box.textContent).toContain('kb-ZZZZ-YYYY-XXXX-WWWW-VVVV');
    const checks = [...box.querySelectorAll('[data-friends-grant]')].map((c) => [
      c.getAttribute('data-friends-grant'),
      /** @type {HTMLInputElement} */ (c).checked,
    ]);
    expect(checks).toEqual([
      ['backups', true],
      ['sharing', false],
      ['household', false],
    ]);
    expect(box.querySelectorAll('[data-friends-withdraw]').length).toBe(1);
    expect(box.textContent).toContain('shed (kb-BAD0-BAD0-BAD0-BAD0-BAD0)');
    expect(box.querySelector('#friends-paste')?.getAttribute('id')).toBe('friends-paste');
    expect(box.querySelector('label[for="friends-paste"]')).not.toBeNull();
  });

  it('says how each friend is doing', () => {
    expect(friendLine({ ...FRIEND, both: false })).toBe('Waiting for cellar to confirm the check numbers.');
    expect(friendLine({ ...FRIEND, new_key_waiting: true })).toContain('new key');
    expect(friendLine({ ...FRIEND, reachable: false })).toBe('Did not answer at the last try.');
    expect(friendLine({ ...FRIEND, last_contact: 0 })).toBe('Paired.');
    expect(friendLine(FRIEND)).toMatch(/^Last talked /);
    expect(['backups', 'sharing', 'household'].map(grantLabel).every((s) => s.length > 5)).toBe(true);
  });

  it('hides itself when the server cannot be asked', async () => {
    vi.mocked(api.get).mockRejectedValueOnce(new Error('no'));
    const m = mount();
    expect(await renderFriendsCard(m)).toBeNull();
    expect(m.hidden).toBe(true);
    expect(await renderFriendsCard(null)).toBeNull();
  });

  it('hides the friend backup code part under the page while off or unanswered (fed-5)', async () => {
    const pane = document.createElement('div');
    pane.className = 'mgmt-tab-pane';
    pane.innerHTML = '<div id="friends-kiboto-mount"></div><div id="friends-restore"></div>';
    document.body.append(pane);
    const m = /** @type {HTMLElement} */ (pane.querySelector('#friends-kiboto-mount'));
    const part = /** @type {HTMLElement} */ (pane.querySelector('#friends-restore'));
    vi.mocked(api.get).mockResolvedValueOnce({ enabled: false });
    await renderFriendsCard(m);
    expect(part.hidden).toBe(true);
    part.hidden = false;
    vi.mocked(api.get).mockRejectedValueOnce(new Error('no'));
    await renderFriendsCard(m);
    expect(part.hidden).toBe(true);
    pane.remove();
  });

  it('turns the switch on and off', async () => {
    vi.mocked(api.get).mockResolvedValue({ enabled: false });
    const m = mount();
    await renderFriendsCard(m);
    expect(m.hidden).toBe(false);
    click(m, '#friends-toggle');
    await settle();
    expect(api.put).toHaveBeenCalledWith('/api/federation', { enabled: true });
  });

  it('makes an invite with the password and shows it as text and a QR code', async () => {
    vi.mocked(api.post).mockResolvedValue({ invite: 'kbinv1:ABCDEF', id: 'x', expires: 1_800_000_000 });
    answerPrompt('secret-pw');
    const m = mount();
    await renderFriendsCard(m);
    click(m, '#friends-invite');
    await vi.waitFor(() => expect(m.querySelector('[data-friends-qr] svg')).not.toBeNull());
    expect(api.post).toHaveBeenCalledWith('/api/federation/invites', { current_password: 'secret-pw' });
    expect(/** @type {HTMLTextAreaElement} */ (m.querySelector('[data-friends-text]')).value).toBe('kbinv1:ABCDEF');
    Object.assign(navigator, { clipboard: { writeText: vi.fn(async () => {}) } });
    click(m, '[data-friends-copy]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('kbinv1:ABCDEF');
  });

  it('asks nothing when the password prompt is cancelled', async () => {
    answerPrompt(null);
    const m = mount();
    await renderFriendsCard(m);
    click(m, '#friends-invite');
    await settle();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('says why an invite was refused', async () => {
    answerPrompt('wrong');
    vi.mocked(api.post).mockRejectedValue(new Error("That password isn't right."));
    const m = mount();
    await renderFriendsCard(m);
    click(m, '#friends-invite');
    await vi.waitFor(() => expect(m.querySelector('#friends-error')?.textContent).toBe("That password isn't right."));
  });

  it('takes a pasted invite, and answers the check numbers', async () => {
    const m = mount();
    await renderFriendsCard(m);
    /** @type {HTMLTextAreaElement} */ (m.querySelector('#friends-paste')).value = '  kbinv1:XYZ \n';
    click(m, '#friends-join');
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/federation/join', { invite: 'kbinv1:XYZ' });
    await settle();
    click(m, '[data-friends-match]');
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/federation/waiting/5555555555555555', { match: true });
    click(m, '[data-friends-nomatch]');
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/federation/waiting/5555555555555555', { match: false });
  });

  it('gives less at once and more only with the password', async () => {
    const m = mount();
    await renderFriendsCard(m);
    const box = (g) => /** @type {HTMLInputElement} */ (m.querySelector(`[data-friends-grant="${g}"]`));
    box('backups').checked = false;
    box('backups').dispatchEvent(new Event('change'));
    await settle();
    expect(showPromptToast).not.toHaveBeenCalled();
    expect(api.put).toHaveBeenCalledWith(`/api/federation/friends/${FRIEND.id}/trust`, {
      grants: [],
      current_password: '',
    });
    answerPrompt('pw');
    await renderFriendsCard(m);
    box('sharing').checked = true;
    box('sharing').dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith(`/api/federation/friends/${FRIEND.id}/trust`, {
        grants: ['backups', 'sharing'],
        current_password: 'pw',
      })
    );
  });

  it('renews, withdraws, unpairs and blocks after asking', async () => {
    vi.mocked(showDangerConfirm).mockImplementation((_t, _m, ok) => ok());
    const m = mount();
    await renderFriendsCard(m);
    click(m, '[data-friends-renew]');
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/friends/${FRIEND.id}/renew`, {});
    click(m, '[data-friends-withdraw]');
    await settle();
    expect(api.delete).toHaveBeenCalledWith('/api/federation/invites/abcdefabcdefabcd');
    click(m, '[data-friends-unpair]');
    await settle();
    expect(api.delete).toHaveBeenCalledWith(`/api/federation/friends/${FRIEND.id}`);
    click(m, '[data-friends-block]');
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/friends/${FRIEND.id}/block`, {});
    expect(showDangerConfirm).toHaveBeenCalledTimes(2);
  });

  it('makes a new box key after a warning and the password', async () => {
    vi.mocked(showDangerConfirm).mockImplementation((_t, _m, ok) => ok());
    answerPrompt('pw');
    const m = mount();
    await renderFriendsCard(m);
    click(m, '#friends-newkey');
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/federation/box-key', { current_password: 'pw' })
    );
  });
});

describe('scanning an invite with the camera', () => {
  it('gives nothing where the browser cannot', async () => {
    expect(await scanInvite(null, /** @type {any} */ ({}))).toBe('');
  });

  it('reads the first invite the camera sees, and lets go of the camera', async () => {
    const stop = vi.fn();
    const seen = [[], [{ rawValue: 'something else' }], [{ rawValue: 'kbinv1:QR' }]];
    const win = {
      BarcodeDetector: class {
        async detect() {
          return seen.shift() || [];
        }
      },
      navigator: { mediaDevices: { getUserMedia: vi.fn(async () => ({ getTracks: () => [{ stop }] })) } },
      document: {
        createElement: () => {
          const v = document.createElement('div');
          return Object.assign(v, { play: async () => {} });
        },
      },
    };
    vi.useFakeTimers();
    const shown = document.createElement('div');
    const found = scanInvite(shown, /** @type {any} */ (win), 5);
    await vi.runAllTimersAsync();
    expect(await found).toBe('kbinv1:QR');
    vi.useRealTimers();
    expect(stop).toHaveBeenCalled();
    expect(shown.children.length).toBe(0);
  });
});
