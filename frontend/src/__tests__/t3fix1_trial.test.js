// t3fix-1 (test-VM trial, 21 Dec): Files' "Who can open" leaves out people off an encrypted folder's own
// list, and reads it again when that list changes; a start whose extra adapters fell back to the private
// network says so in words.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  ApiError: class ApiError extends Error {},
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { forgetWho, loadWho, peopleOf, whoShort } from '../components/fm-who.js';
import { whoRows } from '../components/fm-details.js';
import { startWarnings } from '../components/vm/words.js';

const ACCESS = { shares: [{ name: 'Vault', path: '/mnt/user/Vault', users: { sam: 'write', den: 'read' } }] };
const person = (username, over = {}) => ({ username, name: username, role: 'share_user', admin: false, ...over });
let who = {};

beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = { username: 'alex', scopes: ['*'] };
  who = {
    shares: [
      {
        name: 'Vault',
        people: [
          person('alex', { role: 'superadmin', admin: true, level: 'write' }),
          person('sam', { level: 'write' }),
          person('den', { level: 'read', off_list: true }), // taken off the folder's own list
        ],
      },
    ],
  };
  vi.mocked(api.get).mockImplementation(async (url) =>
    String(url).endsWith('/who') ? who : String(url) === '/api/storage/share-access' ? ACCESS : {}
  );
  forgetWho();
});

afterEach(() => {
  delete (/** @type {any} */ (globalThis).kibotoUser);
  vi.clearAllMocks();
});

describe('who can open an encrypted folder', () => {
  it('leaves out someone off its own list, administrators too', async () => {
    await loadWho(true);
    expect(peopleOf('/mnt/user/Vault/docs')?.others.map((o) => o.name)).toEqual(['sam']);
    expect(whoShort('/mnt/user/Vault')).toBe('You and sam');
    who.shares[0].people[2].off_list = false;
    await loadWho(true);
    expect(whoShort('/mnt/user/Vault')).toBe('Everyone at home'); // all three may open it again
  });

  it('the details panel says No access for them', () => {
    const rows = whoRows([
      person('alex', { admin: true, level: 'write', off_list: true }),
      person('den', { level: 'read', off_list: true }),
      person('sam', { level: 'write' }),
    ]);
    expect(rows.map((r) => [r.name, r.level])).toEqual([
      ['sam', 'write'],
      ['alex (administrator)', 'none'],
      ['den', 'none'],
    ]);
  });

  it('an open Files window reads who can open again when the list changes', async () => {
    document.body.innerHTML =
      '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
    const { DockManager } = await import('../components/dock/dock-manager.js');
    const fmMod = await import('../components/file-manager.js');
    window.DockManager = DockManager;
    DockManager.windows = {};
    window._fmInitialized = false;
    fmMod.initFileManager();
    vi.mocked(api.get).mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/browse')) return { current: '/mnt/user', dirs: [], roots: ['/mnt/user'], can_write: true };
      if (u.endsWith('/who')) return who;
      if (u === '/api/storage/share-access') return ACCESS;
      return {};
    });
    const win = /** @type {any} */ (fmMod.openNewFileManagerWindow('/mnt/user'));
    await vi.waitFor(() => expect(win.windowEl).toBeTruthy());
    await loadWho(true);
    const asked = () => vi.mocked(api.get).mock.calls.filter((c) => String(c[0]).endsWith('/who')).length;
    const before = asked();
    KibotoEventBus.emit('encx:people', { name: 'Vault' });
    await vi.waitFor(() => expect(asked()).toBe(before + 1)); // at once, not after the minute's cache
    fmMod.closeAllFileManagerWindows();
    KibotoEventBus.emit('encx:people', { name: 'Vault' });
    await new Promise((r) => setTimeout(r, 0));
    expect(asked()).toBe(before + 1); // a closed window no longer listens
    delete window.DockManager;
    document.body.innerHTML = '';
  });
});

describe('a start with adapters on the private network', () => {
  it('is said in words, with the adapters as the list numbers them', () => {
    const res = {
      warnings: [
        {
          text_key: 'vmx.start_nics_fell_back',
          params: { name: 'lab', adapters: '2, 4' },
          text: 'lab: these network adapters are on the private network until their bridge or VLAN is there: 2, 4.',
        },
      ],
    };
    expect(startWarnings(res)).toEqual([
      'lab: these network adapters are on the private network until their bridge or VLAN is there: 2, 4.',
    ]);
  });
});
