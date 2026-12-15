/** filesui-c: Files' own Settings — For me for everyone, Household for administrators only. */
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { openFilesSettings } = await import('../components/fm-settings.js');
const { filesChoices, saveFilesView } = await import('../components/fm-view-prefs.js');
const { askConflicts } = await import('../components/fm-conflict-dialog.js');
const { APP_SETTINGS } = await import('../components/settings-search/settings-extra.js');

const q = (s) => document.querySelector(s);
const HOUSEHOLD = {
  bin: { keep_days: 30, max_percent: 10 },
  links: { default_days: 7, allow_no_end: true, always_password: false, upload_mb: 5120 },
  choices: {
    keep_days: [7, 14, 30, 60, 90],
    max_percent: [5, 10, 20, 30],
    link_days: [1, 7, 30],
    upload_mb: [1024, 5120],
  },
  uploads: { max_file_gb: 64, unfinished_days: 3 },
  links_away: false,
};

function server(canChange) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/fs/settings') return { ...HOUSEHOLD, can_change: canChange };
    if (url === '/api/fs/content-index') return { covered: false, can_add: true, index_all_homes: false };
    throw new Error(url);
  });
}

function change(sel, value) {
  const el = q(sel);
  if (el.type === 'checkbox') el.checked = value;
  else el.value = value;
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

describe("Files' Settings (filesui-c)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    document.body.innerHTML = '';
    delete globalThis.kibotoUser;
  });

  it('For me starts at the server defaults and saves each choice with the account', async () => {
    globalThis.kibotoUser = { role_id: 'adult', preferences: {} };
    server(false);
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    vi.useFakeTimers();
    await openFilesSettings(null);
    expect(q('[data-cfg="start"]').value).toBe('home');
    expect(q('[data-cfg="thumbs"]').value).toBe('awake');
    expect(q('[data-cfg="conflict"]').value).toBe('ask');
    expect(q('[data-cfg="reopen_tabs"]').checked).toBe(true);
    expect(q('[data-cfg="ask_bin"]').checked).toBe(false);
    change('[data-cfg="start"]', 'last');
    change('[data-cfg="conflict"]', 'skip');
    change('[data-cfg="one_click"]', 'one');
    vi.advanceTimersByTime(1000);
    expect(put).toHaveBeenCalledWith(
      '/api/auth/me/preferences',
      expect.objectContaining({ files: expect.objectContaining({ start: 'last', conflict: 'skip', one_click: true }) })
    );
    expect(filesChoices()).toMatchObject({ start: 'last', conflict: 'skip', one_click: true });
  });

  it('someone who may not change the household does not see that part', async () => {
    globalThis.kibotoUser = { role_id: 'adult', preferences: {} };
    server(false);
    await openFilesSettings(null);
    expect(q('[data-cfg-tab="household"]').hidden).toBe(true);
    expect(q('#fm-cfg-household').innerHTML).toBe('');
  });

  it('an administrator changes the one bin rule and the link rules at once', async () => {
    globalThis.kibotoUser = { role_id: 'admin', preferences: {} };
    server(true);
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await openFilesSettings(null, 'household');
    expect(q('[data-cfg-tab="household"]').hidden).toBe(false);
    expect(q('#fm-cfg-household').hidden).toBe(false);
    expect(q('[data-cfg="bin.keep_days"]').value).toBe('30');
    change('[data-cfg="bin.keep_days"]', '60');
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/fs/settings', { bin: { keep_days: 60 } }));
    change('[data-cfg="links.allow_no_end"]', false);
    expect(put).toHaveBeenCalledWith('/api/fs/settings', { links: { allow_no_end: false } });
    change('[data-cfg="index_all_homes"]', true);
    expect(put).toHaveBeenCalledWith('/api/fs/content-index/settings', { index_all_homes: true });
    expect(q('#fm-cfg-household').textContent).toContain('64 GB');
  });

  it('a lower bin rule says what leaves the Bin for good and asks first (A11-REL-20)', async () => {
    globalThis.kibotoUser = { role_id: 'admin', preferences: {} };
    const asked = [];
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/fs/settings') return { ...HOUSEHOLD, can_change: true };
      if (url === '/api/fs/content-index') return { covered: false, can_add: true, index_all_homes: false };
      if (url.startsWith('/api/fs/settings/bin-leaving?')) {
        asked.push(url);
        return { items: 12, bytes: 3 * 1024 ** 3, asleep: 0 };
      }
      throw new Error(url);
    });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await openFilesSettings(null, 'household');
    change('[data-cfg="bin.keep_days"]', '7');
    await vi.waitFor(() => expect(q('#fm-cfg-bin-lower')).not.toBeNull());
    expect(asked).toEqual(['/api/fs/settings/bin-leaving?keep_days=7&max_percent=10']);
    expect(q('#fm-cfg-bin-lower').textContent).toContain('next look: 12 (3');
    expect(put).not.toHaveBeenCalled();
    [...q('#fm-cfg-bin-lower').querySelectorAll('button')].find((b) => b.textContent === 'Cancel').click();
    await vi.waitFor(() => expect(q('[data-cfg="bin.keep_days"]').value).toBe('30'));
    expect(put).not.toHaveBeenCalled();
    // asked again, and this time it is changed; a smaller share is then counted from the new 7 days
    change('[data-cfg="bin.keep_days"]', '7');
    await vi.waitFor(() => expect(q('#fm-cfg-bin-lower')).not.toBeNull());
    [...q('#fm-cfg-bin-lower').querySelectorAll('button')]
      .find((b) => b.textContent === 'Empty them and change it')
      .click();
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/fs/settings', { bin: { keep_days: 7 } }));
    change('[data-cfg="bin.max_percent"]', '5');
    await vi.waitFor(() => expect(asked).toContain('/api/fs/settings/bin-leaving?keep_days=7&max_percent=5'));
    await vi.waitFor(() => expect(q('#fm-cfg-bin-lower')).not.toBeNull());
    q('#fm-cfg-bin-lower .fm-clash-x').click(); // closed: the same as Cancel
    await vi.waitFor(() => expect(q('[data-cfg="bin.max_percent"]').value).toBe('10'));
  });

  it('a lower bin rule that empties nothing is saved without asking', async () => {
    globalThis.kibotoUser = { role_id: 'admin', preferences: {} };
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/fs/settings') return { ...HOUSEHOLD, can_change: true };
      if (url === '/api/fs/content-index') return { covered: false, can_add: true, index_all_homes: false };
      if (url.startsWith('/api/fs/settings/bin-leaving?')) return { items: 0, bytes: 0, asleep: 1 };
      throw new Error(url);
    });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await openFilesSettings(null, 'household');
    change('[data-cfg="bin.max_percent"]', '5');
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/fs/settings', { bin: { max_percent: 5 } }));
    expect(q('#fm-cfg-bin-lower')).toBeNull();
  });

  it('a refused change is put back', async () => {
    globalThis.kibotoUser = { role_id: 'admin', preferences: {} };
    server(true);
    vi.spyOn(api, 'put').mockRejectedValue(new Error('no'));
    await openFilesSettings(null, 'household');
    change('[data-cfg="links.always_password"]', true);
    await vi.waitFor(() => expect(q('[data-cfg="links.always_password"]').checked).toBe(false));
  });

  it('one answer for every taken name skips the question', async () => {
    globalThis.kibotoUser = { role_id: 'adult', preferences: {} };
    vi.spyOn(api, 'put').mockResolvedValue({});
    saveFilesView({ view: 'list', sort: 'name', sort_dir: 'asc', hidden: false, conflict: 'keep_both' });
    const answer = await askConflicts({ conflicts: [{ name: 'a.txt' }], action: 'copy' });
    expect(answer).toEqual({ policy: 'keep_both', policies: {}, forRest: true });
    expect(q('#modal-fm-collision')).toBeNull();
  });

  it('Settings › Apps opens Files at its own Settings', async () => {
    expect(APP_SETTINGS.find((a) => a[0] === 'fm').at(-1)).toEqual({ app: 'fm', view: 'settings' });
    const { APP_VIEW_OPENERS } = await import('../components/dock/apps.js');
    expect(typeof APP_VIEW_OPENERS.fm.settings).toBe('function');
  });
});
