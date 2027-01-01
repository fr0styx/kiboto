/**
 * setcv-a: Settings part 1 as the boards draw it. The sidebar (Find a setting with its Ctrl K hint,
 * twelve groups, plain marks), the Overview (account card, Everything as cards with live lines, no
 * second list of problems, Getting started elsewhere) and Storage as one page (summary, pools,
 * links, the two settings that keep drives well, Erase a pool), which reads no drive.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';
import { state } from '../state.js';
import { signIn, OWNER } from './helpers/signed-in.js';

const chassis = vi.hoisted(() => ({
  erasePool: vi.fn(),
  openCreateStoragePoolModal: vi.fn(),
  lookForPools: vi.fn(),
}));
vi.mock('../components/chassis-visualizer.js', () => chassis);
// media pools (mkt-v2) add their own rows from their own module, tried in media_pools.test.js
const mediaPools = vi.hoisted(() => ({ drawMediaRows: vi.fn(async () => []) }));
vi.mock('../components/media-pools.js', () => mediaPools);

const home = await import('../components/management/storage-home.js');
const sh = await import('../components/management/settings-home.js');
const { markStorage } = await import('../components/management/status-box.js');
const { renderDriveSleepCard, asleepLine } = await import('../components/drive-sleep-card.js');
const { renderScrubCard } = await import('../components/management/protection.js');
const { renderUpsTelemetry } = await import('../components/management/ups.js');
const { groupOf, syncPageHead, wireSettingsNav } = await import('../components/management/settings-nav.js');
const { wireSettingsSearch } = await import('../components/management.js');
const { renderStatusSummary } = await import('../components/management/overview.js');
const toast = await import('../toast.js');

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));
const TB = 1024 ** 4;
const FAMILY = { username: 'den', role_id: 'share_user', scopes: ['shares:read', 'system:view'] };

/** The real Storage page and sidebar, from the window's markup. */
function realStorage() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(
    /** @type {Element} */ (doc.querySelector('.mgmt-sidebar-nav')),
    /** @type {Element} */ (doc.getElementById('mgmt-sec-storage'))
  );
}

const POOLS = {
  pools: [
    {
      id: 'tank',
      name: 'Primary Storage Pool',
      fs_profile: 'raidz1',
      status: 'ONLINE',
      total_bytes: 8 * TB,
      used_bytes: 5 * TB,
      free_bytes: 3 * TB,
      used_pct: 62.5,
      erasable: true,
      encrypted: true,
      members: [
        { rotational: true, status: 'ONLINE' },
        { rotational: true, status: 'ONLINE' },
        { rotational: false, status: 'ONLINE', role: 'boot' },
      ],
    },
    {
      id: 'fast',
      name: 'fast',
      fs_profile: 'mirror',
      status: 'ONLINE',
      total_bytes: 1 * TB,
      used_bytes: 0.2 * TB,
      free_bytes: 0.8 * TB,
      used_pct: 20,
      erasable: true,
      members: [
        { rotational: false, status: 'ONLINE' },
        { rotational: false, status: 'ONLINE' },
      ],
    },
  ],
};
const JOBS = {
  jobs: [
    { kind: 'scrub', id: 'tank', name: 'tank', status: 'ok', enabled: true, last_ok: 1_800_000_000 },
    { kind: 'scrub', id: 'fast', name: 'fast', status: 'off', enabled: false },
  ],
};

beforeEach(() => signIn(OWNER));
afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  state.latestStats = null;
  sh.forgetLines();
  document.body.innerHTML = '';
});

describe('the sidebar as the board draws it', () => {
  it('Find a setting with its Ctrl K hint; twelve groups; Storage one page that keeps its older pages', () => {
    const nav = MW.slice(MW.indexOf('<nav class="mgmt-sidebar-nav"'), MW.indexOf('</nav>'));
    expect(nav).toContain('placeholder="Find a setting"');
    expect(nav).toContain('id="mgmt-search-kbd"');
    expect([...nav.matchAll(/data-settings-group="([a-z]+)"/g)].length).toBe(12);
    expect(nav).not.toContain('mgmt-sidebar-net-badge'); // no "2 Active" jargon
    const doc = new DOMParser().parseFromString(MW, 'text/html');
    const drives = /** @type {Element} */ (doc.querySelector('[data-settings-page="storage/drives"]'));
    expect(groupOf(drives, doc)?.getAttribute('data-settings-page')).toBe('storage/storage');
    expect(doc.getElementById('mgmt-pages-storage')?.hasAttribute('hidden')).toBe(true);
  });

  it('Ctrl K or ⌘ K in the window puts the focus in the field (Start keeps it outside)', () => {
    document.body.innerHTML =
      '<div id="w"><input id="mgmt-search-input"><kbd id="mgmt-search-kbd">Ctrl K</kbd><button id="b"></button></div>';
    const win = byId('w');
    wireSettingsSearch(win);
    const e = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true });
    byId('b').dispatchEvent(e);
    expect(e.defaultPrevented).toBe(true);
    expect(document.activeElement?.id).toBe('mgmt-search-input');
    const other = new KeyboardEvent('keydown', { key: 'j', ctrlKey: true, bubbles: true, cancelable: true });
    byId('b').dispatchEvent(other);
    expect(other.defaultPrevented).toBe(false);
  });

  it('uses the visible phone search field without leaving the Overview', () => {
    document.body.innerHTML =
      '<div id="w" class="is-hub"><input id="mgmt-search-input"><input id="mgmt-phone-search" value="dock"></div>';
    document.body.classList.add('phone-shell');
    try {
      const win = byId('w');
      wireSettingsSearch(win);
      win.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true, cancelable: true }));
      const phone = /** @type {HTMLInputElement} */ (byId('mgmt-phone-search'));
      expect(document.activeElement).toBe(phone);
      expect(phone.selectionEnd).toBe(4);
    } finally {
      document.body.classList.remove('phone-shell');
    }
  });

  it('waits for the discard decision before focusing phone search from a detail page', async () => {
    const guard = await import('../components/management/dirty-guard.js');
    const pending = vi.spyOn(guard, 'guardDirtyNavigation').mockReturnValue(false);
    document.body.innerHTML =
      '<div id="w"><input id="mgmt-search-input"><input id="mgmt-phone-search"><button class="mgmt-sidebar-item" data-mgmt-target="management-hub-view"></button></div>';
    document.body.classList.add('phone-shell');
    try {
      const win = byId('w');
      wireSettingsSearch(win);
      const open = vi.fn();
      win.querySelector('button')?.addEventListener('click', open);
      win.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true }));
      expect(open).not.toHaveBeenCalled();
      expect(document.activeElement).not.toBe(byId('mgmt-phone-search'));
      pending.mock.calls[0][0]();
      expect(open).toHaveBeenCalledOnce();
      await vi.waitFor(() => expect(document.activeElement).toBe(byId('mgmt-phone-search')));
    } finally {
      pending.mockRestore();
      document.body.classList.remove('phone-shell');
    }
  });

  it('navigates the visible sidebar without opening pages or trapping search keys', () => {
    realStorage();
    wireSettingsNav();
    const key = (name) =>
      document.activeElement?.dispatchEvent(
        new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true })
      );
    byId('mgmt-search-input').focus();
    expect(key('ArrowDown')).toBe(true);
    const overview = /** @type {HTMLElement} */ (document.querySelector('[data-settings-page="overview"]'));
    const you = /** @type {HTMLElement} */ (document.querySelector('[data-settings-group="you"]'));
    const people = /** @type {HTMLElement} */ (document.querySelector('[data-settings-group="people"]'));
    overview.focus();
    key('ArrowDown');
    expect(document.activeElement).toBe(you);
    key('ArrowDown');
    expect(document.activeElement).toBe(people);
    expect(you.getAttribute('aria-expanded')).toBe('false');
    byId('mgmt-pages-you').hidden = false;
    key('ArrowUp');
    expect(document.activeElement?.getAttribute('data-settings-page')).toBe('you/data');
    key('End');
    expect(document.activeElement?.getAttribute('data-settings-group')).toBe('system');
    key('Home');
    expect(document.activeElement).toBe(overview);
  });

  it('the marks are plain: Storage counts the drives to look at; Power is a 1 only when the UPS needs a look', () => {
    document.body.innerHTML =
      '<span id="mgmt-sidebar-storage-badge" hidden></span><span id="mgmt-sidebar-ups-badge"></span>';
    expect(markStorage(null)).toBeNull(); // no answer yet: unchanged
    expect(markStorage({ items: [{ kind: 'drive_warning' }, { kind: 'drive_unreadable' }, { kind: 'ups' }] })).toBe(2);
    expect(byId('mgmt-sidebar-storage-badge').textContent).toBe('2');
    expect(byId('mgmt-sidebar-storage-badge').hidden).toBe(false);
    expect(markStorage({ items: [] })).toBe(0);
    expect(byId('mgmt-sidebar-storage-badge').hidden).toBe(true);
    renderUpsTelemetry({ available: true, status: 'OL', battery_charge_pct: 100 });
    expect(byId('mgmt-sidebar-ups-badge').style.display).toBe('none');
    renderUpsTelemetry({ available: false, permission_error: true });
    expect(byId('mgmt-sidebar-ups-badge').style.display).toBe('inline-block');
    expect(byId('mgmt-sidebar-ups-badge').textContent).toBe('1'); // not "Perm req"
  });

  it('Storage draws its own head: the shared one stays hidden there', () => {
    document.body.innerHTML =
      '<div id="mgmt-content-pane"></div><button data-own-head></button><button id="x"></button>';
    const own = /** @type {Element} */ (document.querySelector('[data-own-head]'));
    expect(syncPageHead(own, null, false)?.hidden).toBe(true);
    expect(syncPageHead(byId('x'), null, false)?.hidden).toBe(false);
  });
});

describe('the Overview as the board draws it', () => {
  it('keeps light secondary button paint off the phone tile, including hover', () => {
    const css = readFileSync(resolve(__dirname, '../styles/light-lazy.css'), 'utf8');
    const selectors = css
      .split('\n')
      .filter((line) => line.startsWith('body.theme-light .btn-pill-toggle:not(.active)'));
    expect(selectors.length).toBeGreaterThanOrEqual(2);
    const view = document.implementation.createHTMLDocument();
    const action = view.createElement('button');
    action.className = 'btn-pill-toggle mgmt-home-act';
    view.body.append(action);
    for (const line of selectors) {
      const selector = line
        .split('{')[0]
        .trim()
        .replace(/:hover$/, '');
      view.body.className = 'theme-light';
      expect(action.matches(selector)).toBe(true);
      view.body.classList.add('phone-shell');
      expect(action.matches(selector)).toBe(false);
      action.classList.remove('mgmt-home-act');
      expect(action.matches(selector)).toBe(true);
      action.classList.add('mgmt-home-act');
    }
  });

  it('the account card says on how many devices the person is signed in', () => {
    expect(sh.devicesLine([{ user_agent: 'a' }, { user_agent: 'a' }, { user_agent: 'b' }])).toBe(
      'signed in on 2 devices'
    );
    expect(sh.devicesLine([{ user_agent: 'a' }])).toBe('signed in on 1 device');
    expect(sh.devicesLine(null)).toBe('');
  });

  it('each card’s line is read, never a fixed sentence', () => {
    expect(sh.youLine('lagoon', 'en', 4 * 3600000)).toBe('Lagoon theme · English · lock after 4h');
    expect(sh.youLine('moss', 'de', 0)).toBe('Moss theme · Deutsch');
    expect(sh.youLine('fjord', 'en', 7 * 24 * 3600000)).toMatch(/lock after 7/);
    expect(sh.youLine('fjord', 'en', 15 * 60000)).toMatch(/lock after 15/);
    localStorage.setItem('kiboto_auto_lock_timeout_ms', '0');
    expect(sh.youLine('lagoon', 'en')).toBe('Lagoon theme · English');
    localStorage.removeItem('kiboto_auto_lock_timeout_ms');
    expect(sh.peopleLine({ users: [{ role_id: 'superadmin' }, { role_id: 'kid' }, { role_id: 'guest' }, {}] })).toBe(
      '4 people · Kid: 1 · Guest: 1'
    );
    expect(sh.awayLine({ state: 'Stopped' })).toBe('Tailscale off');
    expect(sh.awayLine(null)).toBe('');
    expect(sh.securityLine({ items: [{ kind: 'security_look', subject: '2' }] }, { enabled: false })).toEqual([
      'Security check: 2 to look at · Firewall off',
      'warn',
    ]);
    expect(sh.securityLine(null, { enabled: true, possible: false })).toEqual(['', '']);
    expect(sh.notificationsLine(null)).toBe('');
    expect(sh.notificationsLine({}, { preferences: {} })).toBe('In the bell');
    expect(
      sh.notificationsLine(
        { email: 'x@example.com', ntfy_topic: 't' },
        { preferences: { notif: { quiet: { on: true, start: '22:00', end: '07:00' } } } }
      )
    ).toBe('E-mail · Phone · Quiet from 22:00 to 07:00');
    expect(sh.systemLine({ version: '2.1.3' }, { available: false })).toBe('Kiboto 2.1.3 · Up to date');
    expect(sh.systemLine(null, null)).toBe('');
    expect(sh.networkLine({ ip: '192.0.2.20', net: { rx: '1.2 MB/s', tx: '20 KB/s' } })).toBe(
      '192.0.2.20 · ↓ 1.2 MB/s ↑ 20 KB/s'
    );
    expect(sh.networkLine({})).toBe('');
    expect(sh.networkLine({ ip: '?', net: { rx: '0 B/s', tx: '0 B/s' } })).toBe(''); // no "? · ↓ 0 B/s" (lookfix-4)
  });

  it('a card line carries a dot only with a tone', () => {
    document.body.innerHTML = '<span id="l" data-tone="warn"></span>';
    sh.setRowLine(document, 'l', 'x', 'ok');
    expect(byId('l').dataset.tone).toBe('ok');
    sh.setRowLine(document, 'l', 'y');
    expect(byId('l').dataset.tone).toBeUndefined();
    sh.setRowLine(document, 'l', '');
    expect(byId('l').textContent).toBe('y'); // nothing to say: the line keeps what it had
  });

  it('replaces a previous pass immediately when the status read fails inside the firewall cache window', async () => {
    sh.forgetLines();
    document.body.innerHTML = '<span id="mgmt-home-line-security"></span>';
    const get = vi.spyOn(api, 'get').mockResolvedValue(null);
    const line = byId('mgmt-home-line-security');
    await sh.paintRowLines(document, { summary: { items: [] } }, OWNER);
    expect(line.dataset.tone).toBe('ok');
    get.mockClear();
    await sh.paintRowLines(document, { summary: null }, OWNER);
    expect(get).not.toHaveBeenCalled();
    expect(line.dataset.tone).toBe('warn');
    expect(line.textContent).toContain('incomplete');
    sh.forgetLines();
  });

  it('never calls an incomplete security check or a first-time password a pass', () => {
    for (const unchecked of [['security'], ['password']]) {
      expect(sh.securityLine({ items: [], unchecked }, null)).toEqual([
        'Security check incomplete. Try again in Overview.',
        'warn',
      ]);
    }
    expect(sh.securityLine({ items: [{ kind: 'default_password' }] }, null)[1]).toBe('warn');
    expect(sh.securityLine({ items: [] }, null)).toEqual(['Security check passed', 'ok']);
    const mixed = sh.drivesTile({ items: [{ kind: 'drive_warning' }, { kind: 'drive_unreadable' }] });
    expect(mixed.note).toContain("couldn't read");
  });

  it('preserves critical drive instructions even for someone with the Storage tile', async () => {
    document.body.innerHTML = '<div id="management-hub-view"><h2 class="mgmt-hub-heading">Overview</h2></div>';
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/status-summary')
        return { items: [{ kind: 'drive_failing', level: 'critical', subject: 'Bay 2', open: 'drives' }] };
      if (url === '/api/system/protection') return { level: 'good' };
      return {};
    });
    await renderStatusSummary(document);
    expect(byId('mgmt-status-summary').hidden).toBe(false);
    expect(byId('mgmt-status-summary').textContent).toContain('Bay 2 is failing');
    expect(byId('mgmt-status-summary').querySelector('[data-ov-open="drives"]')).not.toBeNull();
  });

  it('shows non-tile warnings with only the actions allowed by the server', async () => {
    document.body.innerHTML = '<div id="management-hub-view"><span id="mgmt-home-look-count"></span></div>';
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/status-summary')
        return {
          items: [
            { kind: 'pool_missing', level: 'critical', subject: 'Archive', open: 'storage' },
            { kind: 'on_battery', level: 'warning', tell_admin: true, open: null },
          ],
        };
      return { level: 'good' };
    });
    await renderStatusSummary(document);
    const box = byId('mgmt-status-summary');
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain('Storage pool Archive was not found');
    expect(box.textContent).toContain('Tell the person who manages Kiboto.');
    expect(box.querySelectorAll('[data-ov-open]')).toHaveLength(1);
    expect(box.querySelector('[data-ov-open="storage"]')).toBeTruthy();
    sh.countLine(document);
    expect(byId('mgmt-home-look-count').textContent).not.toContain('all fine');
  });

  it('explains missed checks, suppresses a healthy drive verdict, and recovers on retry', async () => {
    document.body.innerHTML = '<div id="management-hub-view"></div>';
    let recovered = false;
    const incomplete = { items: [], unchecked: ['drives'] };
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/status-summary') return recovered ? { items: [] } : incomplete;
      if (url === '/api/system/protection' && !recovered) throw new Error('offline');
      return { level: 'good' };
    });
    await renderStatusSummary(document);
    const box = byId('mgmt-status-summary');
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain('Drive health is unknown');
    expect(box.textContent).toContain('could not check for copies');
    expect(sh.drivesTile(incomplete).shown).toBe(false);
    recovered = true;
    box.querySelector('[data-ov-retry]').click();
    await vi.waitFor(() => expect(box.hidden).toBe(true));
    expect(box.querySelector('[data-ov-retry]')).toBeNull();
  });

  it('distinguishes a job with no successful run from an existing older copy', async () => {
    const { backupLine } = await import('../components/management/overview-tiles.js');
    const { protectionRow } = await import('../components/management/status-box.js');
    const pending = { level: 'stale', last_good: null };
    const message = 'No confirmed copy outside this Kiboto yet';
    expect(sh.backupTile(pending)).toMatchObject({
      warn: true,
      big: message,
      note: 'Check the backup schedule and the last run.',
    });
    expect(backupLine(pending)).toBe(message);
    expect(protectionRow(pending, FAMILY).text).toBe(message);
    expect(sh.backupTile({ ...pending, last_good: 1 }).note).toContain('out of date');
  });

  it.each(['drive', 'backup'])('keeps a %s warning visible for a viewer without its tile', async (kind) => {
    signIn(FAMILY);
    document.body.innerHTML = '<div id="management-hub-view"><span id="mgmt-home-look-count"></span></div>';
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/status-summary')
        return {
          items:
            kind === 'drive' ? [{ kind: 'drive_failing', level: 'critical', subject: 'Disk 1', tell_admin: true }] : [],
        };
      if (url === '/api/system/protection')
        return kind === 'backup' ? { level: 'stale', last_good: null } : { level: 'good' };
      return {};
    });
    await renderStatusSummary(document);
    const box = byId('mgmt-status-summary');
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain(
      kind === 'drive' ? 'Drive Disk 1 is failing' : 'No confirmed copy outside this Kiboto yet'
    );
    expect(box.textContent).toContain('Tell the person who manages Kiboto.');
    expect(box.querySelector('[data-ov-open],[data-ov-protect]')).toBeNull();
    sh.countLine(document);
    expect(byId('mgmt-home-look-count').textContent).not.toContain('all fine');
  });

  it('flags an old copy and never lets an earlier healthy response hide a new problem', async () => {
    expect(sh.backupTile({ level: 'stale', last_good: 1 }).warn).toBe(true);
    document.body.innerHTML = '<div id="management-hub-view"></div>';
    let finish;
    const slow = new Promise((resolve) => {
      finish = resolve;
    });
    let first = true;
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url !== '/api/system/status-summary') return { level: 'good' };
      if (first) {
        first = false;
        return slow;
      }
      return { items: [{ kind: 'writes_frozen', level: 'critical' }] };
    });
    const pending = renderStatusSummary(document);
    await renderStatusSummary(document);
    finish({ items: [] });
    await pending;
    expect(byId('mgmt-status-summary').hidden).toBe(false);
    expect(byId('mgmt-status-summary').textContent).toContain('Changes to files are paused');
  });

  it('Getting started is not on the Overview, the heading only for screen readers', () => {
    const hub = MW.slice(MW.indexOf('id="management-hub-view"'), MW.indexOf('id="management-detail-container"'));
    expect(hub).not.toContain('getting-started');
    expect(hub).toContain('mgmt-hub-heading sr-only');
    expect(hub).toContain('mgmt-home-avatar is-big');
  });
});

describe('Storage as one page', () => {
  it('says the pools in words: what they are made of, how full, how they stand', () => {
    const [main, fast] = POOLS.pools;
    expect(home.poolTitle(main)).toBe('Main storage pool');
    expect(home.poolKind(main)).toBe('Hard drives: 2 · raidz1'); // the boot drive holds no data
    expect(home.poolKind(fast)).toBe('SSDs: 2 · mirror');
    expect(home.poolState(main)).toEqual(['3 TB free of 8 TB · healthy', 'ok']);
    expect(home.poolState({ ...main, status: 'DEGRADED' })[1]).toBe('warn');
    expect(home.poolState({ ...main, members: [{ status: 'MISSING' }] })[0]).toMatch(/needs a look$/);
    expect(home.poolState({ ...main, members: [{ spundown: true }] })).toEqual(['Asleep · 3 TB free of 8 TB', 'idle']);
    expect(home.poolState({ ...main, locked: true })[0]).toMatch(/^Locked/);
    expect(home.encryptionLine(POOLS.pools)).toBe('Encrypted: Main storage pool');
    expect(home.encryptionLine([])).toBe('No pool is encrypted');
  });

  it('the summary line comes from the pools, the status answer and the live readings', () => {
    const stats = { disks: [{ standby: true }, { standby: true }, {}, {}] };
    expect(home.summaryLine(POOLS.pools, { items: [{ kind: 'drive_warning' }] }, stats)).toBe(
      '58% used · 3.8 TB free · 4 drives, 1 to check · 2 asleep now'
    );
    expect(home.summaryLine([], null, {})).toBe('');
  });

  it('draws the page, reads no drive, and its buttons follow the rights and the machine', async () => {
    realStorage();
    state.latestStats = { disks: [{ standby: true, rotational: true }, {}] };
    const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/storage/pools') return POOLS;
      if (url === '/api/storage/platform')
        return { capabilities: { can_create_pools: true }, can_look_for_pools: true };
      if (url === '/api/system/status-summary') return { items: [{ kind: 'drive_warning' }] };
      if (url === '/api/protection/jobs') return JOBS;
      throw new Error(`unexpected ${url}`);
    });
    expect(await home.renderStorageHome(document)).toHaveLength(2);
    // the answers the old page read, nothing that asks a drive (no SMART, no discover)
    expect(get.mock.calls.map((c) => c[0]).sort()).toEqual([
      '/api/protection/jobs',
      '/api/storage/platform',
      '/api/storage/pools',
      '/api/system/status-summary',
    ]);
    expect(byId('sth-line').textContent).toMatch(/^58% used/);
    expect(mediaPools.drawMediaRows).toHaveBeenCalledWith(document, expect.objectContaining({ admin: true }));
    expect(document.querySelectorAll('.sth-pool')).toHaveLength(2);
    expect(byId('sth-add-pool').hidden).toBe(false);
    expect(byId('sth-look').hidden).toBe(false);
    expect(byId('sth-erase').hidden).toBe(false);
    expect(byId('sth-erase-pool').hidden).toBe(false); // two pools to choose from
    expect(byId('sth-defaults').hidden).toBe(false);
    expect(byId('mgmt-sidebar-storage-badge').textContent).toBe('1');
    // the buttons call the existing code: Erase is the pool page's own erase (typed name, password)
    /** @type {HTMLSelectElement} */ (byId('sth-erase-pool')).value = 'fast';
    byId('sth-erase-btn').click();
    await vi.waitFor(() => expect(chassis.erasePool).toHaveBeenCalledWith('fast', expect.any(Function)));
    byId('sth-add-pool').click();
    await vi.waitFor(() => expect(chassis.openCreateStoragePoolModal).toHaveBeenCalled());
    byId('sth-look').click();
    await vi.waitFor(() => expect(chassis.lookForPools).toHaveBeenCalledWith(byId('sth-found'), byId('sth-look')));
    // links: a page of Settings, a card on a page, and the drive health app
    const open = vi.fn();
    window.openManagementSection = open;
    /** @type {HTMLElement} */ (document.querySelector('.sth-pool')).click();
    expect(open).toHaveBeenLastCalledWith('settings/storage/drives');
    /** @type {HTMLElement} */ (document.querySelector('[data-sth-open="settings/storage/care#tiering-card"]')).click();
    expect(open).toHaveBeenLastCalledWith('settings/storage/care');
    /** @type {HTMLElement} */ (document.querySelector('.sth-crumb')).click();
    expect(open).toHaveBeenLastCalledWith('settings/overview');
    delete window.openManagementSection;
    expect(home.drawFrame(document)).toBe(false); // drawn once
  });

  it('someone who may not change storage sees no button that would be refused', async () => {
    realStorage();
    signIn(FAMILY);
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/storage/pools') return POOLS;
      if (url === '/api/storage/platform')
        return { capabilities: { can_create_pools: true }, can_look_for_pools: true };
      throw Object.assign(new Error('no'), { status: 403 });
    });
    await home.renderStorageHome(document);
    for (const id of ['sth-add-pool', 'sth-look', 'sth-erase', 'sth-defaults']) expect(byId(id).hidden, id).toBe(true);
    expect(byId('sth-health').hidden).toBe(true); // Drive health is not theirs
  });

  it('a page whose pools cannot be read says so; nothing erasable, no Erase box', async () => {
    realStorage();
    vi.spyOn(api, 'get').mockRejectedValue(new Error('offline'));
    await home.renderStorageHome(document);
    expect(byId('sth-pools').textContent).toBe('The storage pools could not be read.');
    expect(byId('sth-erase').hidden).toBe(true);
    expect(home.drawErase(document, [{ id: 'x', erasable: true, read_only: true }])).toEqual([]);
    document.body.innerHTML = '';
    expect(await home.renderStorageHome(document)).toBeNull();
  });

  it('Back to defaults asks first, then turns drive sleep off and the monthly check back as it came', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    expect(await home.backToDefaults(POOLS.pools, JOBS.jobs, async () => false)).toBe(false);
    expect(put).not.toHaveBeenCalled();
    expect(await home.backToDefaults(POOLS.pools, JOBS.jobs, async () => true)).toBe(true);
    expect(put.mock.calls).toEqual([
      ['/api/system/drive-sleep', { minutes: 0 }],
      ['/api/protection/scrub/tank', { enabled: false }], // hard drives: off, so it never wakes them
      ['/api/protection/scrub/fast', { enabled: true }], // SSDs only: on
    ]);
    const say = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    put.mockRejectedValue(new Error('No right'));
    expect(await home.backToDefaults(POOLS.pools, JOBS.jobs, async () => true)).toBe(false);
    expect(say).toHaveBeenCalledWith(expect.stringContaining('No right'), 'error');
  });

  it('Back to defaults asks with the page’s own question', async () => {
    let yes;
    vi.spyOn(toast, 'showConfirmToast').mockImplementation((title, _msg, ok) => {
      expect(title).toBe('Back to defaults');
      yes = ok;
    });
    vi.spyOn(api, 'put').mockResolvedValue({});
    const done = home.backToDefaults([], []);
    yes();
    expect(await done).toBe(true);
  });

  it('Let hard drives sleep: a switch, how many sleep now, and Sleep after only while on', async () => {
    document.body.innerHTML = '<section id="drive-sleep-card" hidden></section>';
    state.latestStats = { disks: [{ standby: true }, {}, { is_nvme: true }, { usb: true }] };
    expect(asleepLine()).toBe('Asleep now: 1 of 2 drives');
    expect(asleepLine({})).toBe('');
    let st = { minutes: 0, last: [], choices: [0, 10, 30, 60], applies: true };
    vi.spyOn(api, 'get').mockImplementation(async () => st);
    const put = vi.spyOn(api, 'put').mockImplementation(async (_u, body) => {
      st = { ...st, ...body };
      return st;
    });
    await renderDriveSleepCard();
    const sw = /** @type {HTMLInputElement} */ (byId('ds-on'));
    expect(sw.checked).toBe(false);
    expect(byId('ds-after').hidden).toBe(true);
    expect(byId('ds-asleep').textContent).toBe('Asleep now: 1 of 2 drives');
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/system/drive-sleep', { minutes: 30 }));
    await vi.waitFor(() => expect(byId('ds-after').hidden).toBe(false));
    const off = /** @type {HTMLInputElement} */ (byId('ds-on'));
    off.checked = false;
    off.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(put).toHaveBeenLastCalledWith('/api/system/drive-sleep', { minutes: 0 }));
    // a refused change puts the switch back
    put.mockRejectedValue(new Error('No right'));
    await vi.waitFor(() => expect(/** @type {HTMLInputElement} */ (byId('ds-on')).checked).toBe(false));
    const again = /** @type {HTMLInputElement} */ (byId('ds-on'));
    again.checked = true;
    again.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(byId('ds-error').hidden).toBe(false));
    expect(again.checked).toBe(false);
  });

  it('the monthly health check: one pool’s switch sits in the card’s head, with When and the last check', async () => {
    document.body.innerHTML = '<section id="storage-scrub-card" hidden></section>';
    vi.spyOn(api, 'get').mockResolvedValue({ jobs: [JOBS.jobs[0]] });
    expect(await renderScrubCard()).toBe(true);
    const card = byId('storage-scrub-card');
    expect(card.querySelector('.sth-card-head [data-scrub-pool="tank"]')).not.toBeNull();
    expect(card.textContent).toContain('Once a month, at night');
    expect(card.textContent).toMatch(/Last check: /);
    vi.spyOn(api, 'get').mockResolvedValue(JOBS);
    await renderScrubCard();
    expect(card.querySelector('.sth-card-head [data-scrub-pool]')).toBeNull();
    expect(card.querySelectorAll('.sth-scrubs [data-scrub-pool]')).toHaveLength(2);
  });
});
