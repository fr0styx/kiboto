import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import {
  renderMyActivity,
  waysInHtml,
  loadWaysIn,
  goTo,
  goToPasskeys,
  goToSmbPassword,
  goToTokens,
} from '../components/my-activity.js';

describe('"This wasn\'t me" lists what else signs in as the person', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    delete (/** @type {any} */ (globalThis).openManagementSection);
    document.body.innerHTML = '';
  });

  it('a row per passkey and token, and the shared folders password, each with its link', () => {
    const out = document.createElement('ul');
    out.innerHTML = waysInHtml({
      passkeys: [{ id: 'p1', name: 'Phone', last_used_at: null }],
      tokens: [{ id: 't1', name: 'Backup <script>', last_used_at: 1764000000 }],
      smb: 'own',
    });
    const rows = [...out.querySelectorAll('li')];
    expect(rows.map((r) => r.querySelector('button')?.dataset.go)).toEqual(['passkeys', 'tokens', 'smb']);
    expect(rows[0].textContent).toContain('Passkey "Phone", never used');
    expect(rows[1].textContent).toContain('Access token "Backup <script>", last used');
    expect(out.querySelector('script')).toBeNull(); // names are text, never markup
    expect(rows[2].textContent).toContain('Your shared folders password (SMB)');
    const account = document.createElement('ul');
    account.innerHTML = waysInHtml({ passkeys: [], tokens: [], smb: 'account' });
    expect(account.textContent).toContain('Your account password also opens the shared folders');
    expect(account.querySelector('button')?.dataset.go).toBe('password');
    expect(waysInHtml({})).toBe('');
  });

  it('loads when first opened, and says so when it cannot', async () => {
    document.body.innerHTML = '<div id="m"></div>';
    const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [], next: null });
    await renderMyActivity(document.getElementById('m'));
    const ways = () => get.mock.calls.filter(([u]) => String(u) === '/api/auth/me/ways-in');
    expect(ways()).toHaveLength(0); // nothing extra until the list is opened
    get.mockClear();
    expect(document.querySelector('.actlog-ways-box')).toBeNull();
    get.mockResolvedValue({ passkeys: [], tokens: [], smb: 'account' });
    // the devices card's link opens the list
    document.querySelector('.actlog-mine-side')?.insertAdjacentHTML('afterbegin', '<button data-ways>x</button>');
    /** @type {HTMLElement} */ (document.querySelector('[data-ways]')).click();
    const box = await vi.waitFor(() => {
      const b = document.querySelector('.actlog-ways-box');
      if (!b) throw new Error('not open yet');
      return /** @type {HTMLElement} */ (b);
    });
    await vi.waitFor(() => expect(box.querySelectorAll('.actlog-way').length).toBe(1));
    expect(String(get.mock.calls[0][0])).toBe('/api/auth/me/ways-in');
    const bare = document.createElement('details');
    bare.innerHTML = '<p class="actlog-ways-msg"></p><ul class="actlog-ways"></ul>';
    get.mockRejectedValueOnce(new Error('offline'));
    await loadWaysIn(bare);
    expect(bare.textContent).toContain("Couldn't load the list: offline");
    expect(bare.dataset.loaded).toBeUndefined();
    get.mockResolvedValueOnce({});
    await loadWaysIn(bare);
    expect(bare.textContent).toContain('only your password signs in as you');
  });

  it('the links bring the passkeys, the shared folders password and the tokens into view', async () => {
    document.body.innerHTML =
      '<div id="passkeys-card" tabindex="-1"></div><button id="btn-smb-password"></button><ul id="api-tokens-list"></ul>';
    expect(goToPasskeys()).toBe(true);
    expect(goToSmbPassword()).toBe(true);
    expect(document.activeElement?.id).toBe('btn-smb-password');
    const open = vi.fn();
    /** @type {any} */ (globalThis).openManagementSection = open;
    expect(await goToTokens()).toBe(true);
    expect(open).toHaveBeenCalledWith('mgmt-pane-connections');
    expect(await goTo('passkeys')).toBe(true);
    document.body.innerHTML = '';
    expect(goToPasskeys()).toBe(false);
  });
});
