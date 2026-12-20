import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }, auth: {} }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showDangerConfirm: vi.fn() }));
const { api } = await import('../api.js');
const toast = await import('../toast.js');
const { appsEntryHtml, appsLine, appsStopHtml } = await import('../components/apps-in-backup.js');
const { appsStepHtml, summaryHtml, restoreFiles, waitForApps, askOverwrite, loadApps } =
  await import('../components/restore-box-apps.js');
const { planHtml, openRestoreBox } = await import('../components/restore-box.js');
const { issueText, issueAction } = await import('../components/backup-verdict.js');
const { renderOffsite, reposHtml } = await import('../components/offsite-backup.js');
const guide = await import('../components/protect-nas.js');

const APPS = { count: 2, names: ['notes', 'wiki'], stop: ['wiki'] };
const click = (node) => node.dispatchEvent(new MouseEvent('click', { bubbles: true }));
const el = (markup) => {
  const div = document.createElement('div');
  div.innerHTML = String(markup);
  return div;
};

describe('ADR 0008: apps and their data in the backups', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('groups shared volumes once per backup, escapes the names and keeps the guide read-only', () => {
    const box = el(
      appsLine(
        {
          apps: true,
          apps_outside: [
            { app: 'wiki', volumes: ['db', 'db'] },
            { app: 'notes <b>', volumes: ['db', '<img>'] },
          ],
        },
        APPS
      )
    );
    expect([...box.querySelectorAll('details ul li')].map((li) => li.textContent)).toEqual([
      'db is used by wiki, notes <b>.',
      '<img> is used by notes <b>.',
    ]);
    expect(box.querySelector('img, b, button, input')).toBeNull();
    expect(box.querySelector('details').open).toBe(false);
    expect(box.querySelectorAll('ol li')).toHaveLength(4);
    const [check, move] = box.querySelectorAll('ol li');
    expect(check.textContent).toContain('already covers its folder, run it again');
    expect(check.textContent).toContain('create a separate backup');
    expect(check.textContent).toContain('shared folder that contains it and “Apps and their data”');
    expect(move.textContent).toContain('only if you need to move');
    expect(move.textContent).toContain('Pause new writes');
    const verify = box.querySelector('ol li:last-child');
    expect(verify.textContent).toContain('check the data before allowing writes');
    expect(verify.textContent).toContain('transfer any new changes back to the original before switching back');
    expect(box.textContent).toContain('test a restore');
    expect(appsLine({ apps: true, apps_outside: [{ app: 'photos', folders: ['/photos'] }] }, APPS)).not.toContain(
      'details'
    );
    expect(appsLine({ apps: true }, APPS)).not.toContain('details');
  });

  it('a new backup ticks "Apps and their data" when apps are installed', () => {
    expect(appsEntryHtml({ count: 0 })).toBe('');
    const box = el(appsEntryHtml(APPS)).querySelector('input[name="apps"]');
    expect(box.checked).toBe(true);
    expect(el(appsEntryHtml(APPS)).textContent).toContain('2 apps with their settings and databases');
  });

  it('a backup made before is offered the apps once, and one that holds them says what it leaves out', () => {
    const offer = el(appsLine({ id: 'usb', apps: false, apps_offered: false }, APPS));
    expect(offer.querySelector('[data-off="apps-add"]')).not.toBeNull();
    expect(offer.querySelector('[data-off="apps-no"]')).not.toBeNull();
    expect(appsLine({ id: 'usb', apps: false, apps_offered: true }, APPS)).toBe('');
    expect(appsLine({ id: 'usb', apps: false }, { count: 0 })).toBe('');
    const held = el(
      appsLine({ apps: true, apps_outside: [{ app: 'plex', folders: ['/mnt/pool/films'], volumes: ['cache'] }] }, APPS)
    ).textContent;
    expect(held).toContain('With apps and their data');
    expect(held).toContain('plex uses /mnt/pool/films, cache');
  });

  it('"stop while backing up" is a switch per app, off until ticked', () => {
    const boxes = [...el(appsStopHtml(APPS)).querySelectorAll('[data-app-stop]')];
    expect(boxes.map((b) => [b.getAttribute('data-app-stop'), b.checked])).toEqual([
      ['notes', false],
      ['wiki', true],
    ]);
    expect(appsStopHtml(null)).toBe('');
  });

  it('the Off-site page sends the apps with a new backup, the offer and the stop switch', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/offsite')
        return {
          available: true,
          apps: APPS,
          repos: [
            {
              id: 'old',
              name: 'Old',
              location: '/mnt/disks/usb/b',
              paths: ['/mnt/user/photos'],
              keep: { daily: 7, weekly: 4, monthly: 12 },
              apps: false,
            },
          ],
        };
      if (url === '/api/storage/shares') return { shares: [{ name: 'Photos', mountpoint: '/mnt/user/photos' }] };
      return null;
    });
    api.put.mockResolvedValue({});
    api.post.mockResolvedValue({});
    const mount = document.createElement('div');
    document.body.appendChild(mount);
    await renderOffsite(mount);
    const stop = mount.querySelector('[data-app-stop="notes"]');
    stop.checked = true;
    stop.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/offsite/apps/notes/stop', { stop: true }));
    click(mount.querySelector('[data-off="apps-add"]'));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/offsite/repos/old/apps', { apps: true }));
    expect(toast.showToast).toHaveBeenCalledWith('Your apps are in this copy from the next backup on.', 'success');
    const form = mount.querySelector('[data-off-form]');
    form.querySelector('[name="name"]').value = 'Cloud';
    form.querySelector('[name="location"]').value = 'rclone:b2:kiboto';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/offsite/repos', expect.anything()));
    const body = api.put.mock.calls.find((c) => c[0] === '/api/offsite/repos')[1];
    expect(body.apps).toBe(true);
  });

  it('explains gaps, offers a settings retry and escapes names on the backup page', () => {
    const reasons = ['settings_copy', 'database', 'app_inventory', 'excluded'];
    const repo = {
      id: 'usb',
      name: '<demo>',
      location: 'usb',
      paths: [],
      keep: {},
      backup_gaps: reasons,
      database_exports: [{ name: '<wiki-db>', ok: false }],
      check_failed: true,
      last_complete_backup: 100,
    };
    const shown = el(reposHtml({ available: true, repos: [repo] }));
    for (const kind of [...reasons, 'check_failed']) {
      const message = issueText({ kind, name: repo.name });
      expect(message).not.toEqual(repo.name);
      expect(shown.textContent).toContain(message);
    }
    expect(shown.querySelector('demo, wiki-db')).toBeNull();
    expect(shown.textContent).toContain('Database export failed for <wiki-db>');
    expect(shown.textContent).toContain('Last backup without warnings');
    expect(issueAction({ kind: 'settings_copy', engine: 'offsite', id: 'usb' }).act).toBe('backup');
    expect(issueAction({ kind: 'excluded', engine: 'offsite', id: 'usb' }).act).toBe('open');
  });

  it('a stop switch the server refuses goes back', async () => {
    api.get.mockImplementation(async (url) =>
      url === '/api/offsite' ? { available: true, apps: APPS, repos: [] } : { shares: [] }
    );
    api.put.mockRejectedValue(new Error('no'));
    const mount = document.createElement('div');
    await renderOffsite(mount);
    const stop = mount.querySelector('[data-app-stop="notes"]');
    stop.checked = true;
    stop.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(stop.checked).toBe(false));
  });

  it('Protect this Kiboto sends the apps with the copy, and the apps alone are enough', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/offsite/destinations') return { usb: ['/mnt/disks/usb1'], nas: [], cloud: [] };
      if (url === '/api/offsite') return { apps: APPS, repos: [] };
      return { shares: [{ name: 'Photos', mountpoint: '/mnt/user/photos' }] };
    });
    api.put.mockResolvedValue({});
    api.post.mockResolvedValue({});
    const dlg = await guide.openProtectGuide();
    const form = dlg.querySelector('[data-protect-form]');
    expect(form.querySelector('input[name="apps"]').checked).toBe(true);
    dlg.querySelector('input[value="usb|/mnt/disks/usb1"]').checked = true;
    form.querySelector('input[name="paths"]').checked = false;
    await guide.protect(form);
    expect(api.put.mock.calls[0][1]).toMatchObject({ paths: [], apps: true });
  });

  it('the verdict names apps that are in no backup', () => {
    expect(issueText({ kind: 'apps_out', count: 3 })).toContain('3 apps and their data are in no backup');
  });
});

describe('ADR 0008: the whole-box restore brings the apps back', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  const LISTING = {
    found: true,
    apps: [
      { name: 'wiki', in_version: true, here: true },
      { name: 'gone', in_version: false, here: false },
    ],
  };

  it('shows database outcomes and leaves uncertain volumes for review', () => {
    const listing = {
      found: true,
      database_exports: [
        { name: 'music-db', ok: true },
        { name: 'wiki-db', ok: false },
      ],
      apps: [{ name: 'wiki', in_version: true, volumes: ['wiki-store'] }],
    };
    const step = el(appsStepHtml(listing, null));
    expect(step.textContent).toContain('Database export failed for wiki-db');
    expect(step.textContent).toContain('Database export saved for music-db');
    expect(step.textContent).toContain('wiki-store');
    expect(step.querySelector('input').checked).toBe(false);
  });

  it('lists the apps with ticks, and waits for the files first', () => {
    const step = el(appsStepHtml(LISTING, { state: 'files_pending' }));
    const ticks = [...step.querySelectorAll('input[name="rb-app"]')].map((b) => [b.value, b.checked]);
    expect(ticks).toEqual([
      ['wiki', true],
      ['gone', false],
    ]);
    expect(step.textContent).toContain('install it again from the App Store');
    const missing = el(
      appsStepHtml({ found: true, apps: [{ ...LISTING.apps[0], outside: ['/mnt/pool/films'] }] }, null)
    );
    expect(missing.textContent).toContain('/mnt/pool/films');
    expect(missing.querySelector('input').checked).toBe(false);
    const failed = el(appsStepHtml({ ...LISTING, database_exports: [{ name: 'db', ok: false }] }, null));
    expect(failed.querySelector('input').checked).toBe(false);
    expect(step.querySelector('[data-rb="apps"]').disabled).toBe(true);
    expect(el(appsStepHtml(LISTING, { state: 'apps_running' })).textContent).toContain('The apps are starting');
    expect(el(appsStepHtml(LISTING, { state: 'apps_pending' })).querySelector('[data-rb="apps"]').disabled).toBe(false);
    expect(appsStepHtml({ found: false, apps: [] }, null)).toContain('No matching app list');
    expect(appsStepHtml({ found: true, apps: [] }, null)).toContain('holds no apps');
    expect(appsStepHtml(null, null)).toContain('Looking for the apps');
    const plan = planHtml({
      repo: { id: 'usb' },
      versions: [{ id: 'a', time: '2026-12-03T02:00:00Z', paths: ['/mnt/pool/appdata'] }],
      settings: [],
      apps: LISTING,
      flow: { state: 'apps_pending' },
    });
    expect(el(plan).querySelectorAll('.restorebox-steps > li')).toHaveLength(3);
  });

  it('the summary asks before the current image of a tag replaces a digest that is gone', () => {
    const done = el(
      summaryHtml({
        state: 'done',
        results: {
          wiki: { status: 'started' },
          vpn: { status: 'needs_ok' },
          db: { status: 'needs_tag_ok', image: 'postgres:16', error: 'manifest unknown' },
          old: { status: 'no_files' },
          plex: { status: 'folders_missing', folders: ['/mnt/pool/films'] },
          bad: { status: 'failed', error: 'port taken' },
        },
      })
    );
    expect(done.textContent).toContain('wiki: started.');
    expect(done.textContent).toContain('vpn: asks for access to the machine itself');
    expect(done.textContent).toContain('old: its files are not here');
    expect(done.textContent).toContain('plex: waits for /mnt/pool/films');
    expect(done.textContent).toContain('bad: did not start: port taken');
    const tag = done.querySelector('[data-rb="tag"]');
    expect(tag.getAttribute('data-app')).toBe('db');
    expect(tag.getAttribute('data-image')).toBe('postgres:16');
    expect(done.querySelector('[data-rb="close"]')).not.toBeNull();
    expect(summaryHtml({ state: 'none' })).toBe('');
  });

  it('asks before the backed-up app folders replace older files, and sends the answer', async () => {
    const asked = Object.assign(new Error('older files'), {
      status: 409,
      body: { ask: 'apps_overwrite', folders: ['/mnt/pool/appdata'] },
    });
    api.post.mockRejectedValueOnce(asked).mockResolvedValueOnce({ paths: ['/mnt/pool/appdata'] });
    const ask = vi.fn(async () => true);
    expect(await restoreFiles('usb', ask)).toEqual({ paths: ['/mnt/pool/appdata'] });
    expect(ask).toHaveBeenCalledWith(['/mnt/pool/appdata']);
    expect(api.post).toHaveBeenLastCalledWith('/api/offsite/repos/usb/restore-all', {
      snapshot: 'latest',
      apps_overwrite: true,
    });
    api.post.mockReset();
    api.post.mockRejectedValueOnce(asked);
    expect(await restoreFiles('usb', async () => null)).toBeNull(); // cancelled: nothing decided
    expect(api.post).toHaveBeenCalledTimes(1);
    api.post.mockRejectedValueOnce(new Error('other'));
    await expect(restoreFiles('usb', ask)).rejects.toThrow('other');
  });

  it('the question offers replace, keep and cancel', async () => {
    const answers = [];
    toast.showConfirmToast.mockImplementation((title, msg, ok, cancel, opts) => {
      answers.push(title, msg.includes('/mnt/pool/appdata'), opts.okText);
      opts.onEject();
    });
    expect(await askOverwrite(['/mnt/pool/appdata'])).toBe(false);
    expect(answers).toEqual(['Replace the app folders?', true, 'Replace with the backup']);
    toast.showConfirmToast.mockImplementation((title, msg, ok) => ok());
    expect(await askOverwrite(['/x'])).toBe(true);
    toast.showConfirmToast.mockImplementation((title, msg, ok, cancel) => cancel());
    expect(await askOverwrite(['/x'])).toBeNull();
  });

  it('follows the apps step until it is done', async () => {
    api.get.mockResolvedValueOnce({ state: 'apps_running' }).mockResolvedValueOnce({ state: 'done', results: {} });
    const flow = await waitForApps({ sleep: async () => {} });
    expect(flow.state).toBe('done');
    expect(api.get).toHaveBeenCalledWith('/api/offsite/restore-state');
    api.get.mockRejectedValue(new Error('down'));
    expect(await loadApps('usb')).toEqual({ found: false, apps: [] });
  });

  it('the restore window starts the ticked apps, agrees to a tag and finishes the restore', async () => {
    const snapshot = 'a'.repeat(64);
    const versions = ['b'.repeat(64), snapshot].map((full_id) => ({
      full_id,
      time: '2026-12-03T02:00:00Z',
      paths: ['/mnt/pool/appdata'],
    }));
    const copies = versions.map((v) => ({ files_id: v.full_id, full_id: v.full_id.toUpperCase() }));
    let flow = { state: 'apps_pending', repo: 'usb', files_id: snapshot };
    api.get.mockImplementation(async (url) => {
      if (url === '/api/offsite') return { repos: [{ id: 'usb', name: 'USB', location: '/l' }] };
      if (url.endsWith('/snapshots')) return { snapshots: versions };
      if (url.endsWith('/settings-copies')) return { copies };
      if (url.endsWith('/apps')) return LISTING;
      if (url === '/api/offsite/restore-state') return flow;
      return {};
    });
    api.post.mockImplementation(async () => {
      flow = {
        ...flow,
        state: 'done',
        results: { db: { status: 'needs_tag_ok', image: 'postgres:16', error: 'gone' } },
      };
      return { apps: ['wiki'] };
    });
    api.delete.mockResolvedValue({ closed: true });
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    const until = async (cond) => {
      for (let i = 0; i < 40 && !cond(); i += 1) await vi.advanceTimersByTimeAsync(1000);
      expect(cond()).toBeTruthy();
    };
    try {
      const dlg = await openRestoreBox('usb');
      await until(() => dlg.querySelector('[data-rb="apps"]'));
      click(dlg.querySelector('[data-rb="apps"]'));
      await until(() => dlg.querySelector('[data-rb="tag"]'));
      expect(api.post).toHaveBeenCalledWith('/api/offsite/repos/usb/restore-apps', {
        snapshot,
        apps: ['wiki'],
        use_tag: [],
      });
      click(dlg.querySelector('[data-rb="tag"]'));
      await until(() => api.post.mock.calls.length === 2 && dlg.querySelector('[data-rb="close"]'));
      expect(api.post).toHaveBeenLastCalledWith('/api/offsite/repos/usb/restore-apps', {
        snapshot,
        apps: ['db'],
        use_tag: ['postgres:16'],
      });
      flow = { state: 'none' };
      click(dlg.querySelector('[data-rb="close"]'));
      await until(() => api.delete.mock.calls.length === 1 && !dlg.querySelector('[data-rb="close"]'));
      expect(api.delete).toHaveBeenCalledWith('/api/offsite/restore-state');
      // none ticked: says so
      dlg.querySelectorAll('input[name="rb-app"]').forEach((b) => {
        b.checked = false;
      });
      click(dlg.querySelector('[data-rb="apps"]'));
      await until(() => toast.showToast.mock.calls.some((c) => c[0] === 'Tick at least one app.'));
    } finally {
      vi.useRealTimers();
    }
  });
});
