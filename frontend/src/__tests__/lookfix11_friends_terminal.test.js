// lookfix-11: Friends' Kiboto on Away from home drawn as its boards show it (SettingsAway, SettingsAwayFriends):
// its own card with the rows' icon tile, a Preview tag and a switch; one filled button at a time; the grants as
// small checkboxes. And the Terminal's empty screen: each "still running" row keeps Open at its right.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn(), showPromptToast: vi.fn() }));
vi.mock('../components/remote-access.js', () => ({ qrSvg: vi.fn(async () => '<svg></svg>') }));

import { api } from '../api.js';
import { cardHtml, renderFriendsCard } from '../components/friends-kiboto.js';
import { emptySessionsHtml } from '../components/terminal-app/term-sessions.js';

const FRIEND = {
  id: 'f1',
  name: 'Jo’s Kiboto',
  fingerprint: 'C3VW-9RMB-K2JS',
  grants: ['backups'],
  both: true,
  reachable: true,
};
const WAIT = { id: 'w1', name: 'Mia’s Kiboto', fingerprint: 'H8PD-2LQX-6TNA', numbers: '482 913 507' };
const ON = { enabled: true, fingerprint: 'B4XN-7KQ2-WD9M', friends: [FRIEND], waiting: [], invites: [], blocked: [] };

function draw(st) {
  const box = document.createElement('div');
  box.innerHTML = cardHtml(st);
  return box;
}

const filled = (box) => [...box.querySelectorAll('.btn-pill-toggle.is-primary')].map((b) => b.textContent?.trim());

describe("Friends' Kiboto card as its boards draw it", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('heads the card like the rows above it: icon tile, name with a Preview tag, a switch', () => {
    const off = draw({ enabled: false });
    expect(off.querySelector('.fedk-head > .nsv-row-4 > .fedk-tile svg use')?.getAttribute('href')).toBe(
      '/zi-sprite.svg#zi-users'
    );
    expect(off.querySelector('#friends-title .kb-tag.kb-tag--info')?.textContent).toBe('Preview');
    const sw = /** @type {HTMLInputElement} */ (off.querySelector('.fedk-head > input#friends-toggle'));
    expect([sw.type, sw.getAttribute('role'), sw.className, sw.checked]).toEqual([
      'checkbox',
      'switch',
      'sth-switch',
      false,
    ]);
    expect(sw.getAttribute('aria-label')).toBe("Friends' Kiboto");
    expect(off.querySelector('.fedk-fp')).toBeNull(); // no key while off
    const on = draw(ON);
    expect(/** @type {HTMLInputElement} */ (on.querySelector('#friends-toggle')).checked).toBe(true);
    const key = on.querySelector('.fedk-head .fedk-fp');
    expect(key?.tagName).toBe('CODE');
    expect(key?.parentElement?.textContent).toBe('This box: B4XN-7KQ2-WD9M');
  });

  it('fills one button only: They match while numbers wait, else Invite', () => {
    expect(filled(draw(ON))).toEqual(["Invite a friend's box"]);
    const both = draw({ ...ON, waiting: [WAIT] });
    expect(filled(both)).toEqual(['They match']);
    expect(both.querySelector('#friends-invite')?.classList.contains('is-primary')).toBe(false);
  });

  it("puts a friend's name, key and state on one line and its grants as small checkboxes", () => {
    const box = draw(ON);
    const head = box.querySelector('[data-friends-friend="f1"] > .fedk-friend-head');
    expect(head?.querySelector('code.fedk-fp')?.textContent).toBe('C3VW-9RMB-K2JS');
    expect(head?.querySelector('.fedk-line')?.textContent).toBe('Paired.');
    const labels = [...box.querySelectorAll('.fedbk-checks > label.fedbk-check.fedk-grant')];
    expect(labels.length).toBe(3);
    expect(labels.every((l) => l.querySelector(':scope > input[type="checkbox"][data-friends-grant]'))).toBe(true);
  });

  it('turns on with the switch, and shows the old state again when that fails', async () => {
    const m = document.createElement('div');
    document.body.append(m);
    vi.mocked(api.get).mockResolvedValue({ enabled: false });
    vi.mocked(api.put).mockRejectedValueOnce(new Error('Only the superadmin can do this.'));
    await renderFriendsCard(m);
    const sw = /** @type {HTMLInputElement} */ (m.querySelector('#friends-toggle'));
    sw.click();
    await vi.waitFor(() => expect(m.querySelector('#friends-error')?.hasAttribute('hidden')).toBe(false));
    expect(api.put).toHaveBeenCalledWith('/api/federation', { enabled: true });
    expect(sw.checked).toBe(false);
    expect(m.querySelector('#friends-error')?.textContent).toBe('Only the superadmin can do this.');
    vi.mocked(api.put).mockResolvedValueOnce({});
    vi.mocked(api.get).mockResolvedValue(ON);
    /** @type {HTMLInputElement} */ (m.querySelector('#friends-toggle')).click();
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ (m.querySelector('#friends-toggle')).checked).toBe(true)
    );
  });
});

describe("Terminal's still running rows", () => {
  it('marks the list so Open stays right, with the whole name as its tooltip', () => {
    const box = document.createElement('div');
    const name = 'A very long session name that will not fit on a phone';
    box.innerHTML = String(emptySessionsHtml([{ id: 's1', name, kind: 'host', viewers: 0, busy: 'rsync' }]));
    const row = box.querySelector('.tsess-empty > .tsess-list.is-kept > .tsess-row');
    expect(row?.querySelector('.tsess-name')?.getAttribute('title')).toBe(name);
    expect(row?.lastElementChild?.matches('.tsess-acts')).toBe(true);
    expect(row?.querySelector('.tsess-acts [data-tm-act="sess-open"]')?.textContent).toBe('Open');
  });
});
