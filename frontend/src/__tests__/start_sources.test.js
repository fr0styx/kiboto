// The household's apps and virtual machines in Start (stage 3): each app's logo over its letter, its
// state as a shape and a word, "New" until first opened; opening goes to the app's page in a new
// tab, a stopped app starts first for someone who looks after it, or Start says whom to ask; apps
// hidden by the person or by an administrator; apps shared with the person fill Pinned's first row;
// VM consoles and LXC entries with their own permissions; a list arriving while the pointer is over Start waits.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import axe from 'axe-core';

const replies = {};
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (url) => {
      const r = replies[url];
      if (r instanceof Error) throw r;
      return typeof r === 'function' ? r() : r;
    }),
    post: vi.fn(async () => ({ ok: true })),
    put: vi.fn(async () => ({})),
  };
  return { api, default: api, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() };
});
const vmManager = { initVmManager: vi.fn(), openVmConsole: vi.fn() };
vi.mock('../components/vm-manager.js', () => vmManager);

const { APPS, APP_GROUPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { api } = await import('../api.js');
const panel = await import('../components/start/start-panel.js');
const src = await import('../components/start/start-sources.js');
const model = await import('../components/start/start-model.js');

// an adult with every right: every administrator role, guests and children get the compact view
const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const MEMBER = {
  id: 'u3',
  role_id: 'share_user',
  display_name: 'Sam',
  scopes: ['shares:read', 'shares:user_write', 'system:view'],
  ai: { chat: false },
};
const app = (name, over = {}) => ({
  name,
  stack: '',
  logo: `/api/apps/${name}/logo?v=1`,
  category: 'Media',
  tags: ['films'],
  state: 'running',
  url: 'http://[HOST]:8096',
  public_url: '',
  level: 'open',
  can: ['open'],
  in_start: true,
  ask: [],
  ...over,
});

let user = OWNER;
let toasts = [];
let button;
const ctx = () => ({
  button,
  apps: APPS,
  groups: APP_GROUPS,
  user: () => user,
  canOpen,
  hasScope,
  advancedOn: () => true,
  hasLcd: () => false,
  open: vi.fn(),
  pinDock: vi.fn(),
  isDockPinned: () => false,
  canPinDock: () => false,
  addToDesktop: vi.fn(),
  toast: (msg, kind) => toasts.push([msg, kind]),
});
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const tile = (k, nav = 'all') => $(`[data-nav="${nav}"] .kb-start-tile[data-key="${k}"]`);
const settle = () => new Promise((r) => setTimeout(r, 0));
const type = (text) => {
  const input = $('#kb-start-search');
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
};
const menu = (el) => {
  el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
  return $$('[role="menuitem"]');
};
const pick = (items, label) => items.find((b) => b.textContent.trim() === label);
async function openStart() {
  panel.toggleStart(ctx(), { opener: button });
  await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
  await settle();
  await settle();
}

window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
src.setWaitForTests(async () => {});

beforeEach(() => {
  panel.close();
  src.resetSources();
  localStorage.clear();
  for (const k of Object.keys(replies)) delete replies[k];
  replies['/api/apps/mine'] = { apps: [] };
  replies['/api/vms?launcher=1'] = [];
  api.get.mockClear();
  api.post.mockClear();
  api.put.mockClear();
  vmManager.openVmConsole.mockClear();
  document.body.innerHTML =
    '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><button id="kb-start-btn">Start</button></div>';
  document.getElementById('kb-start')?.remove();
  button = $('#kb-start-btn');
  user = OWNER;
  toasts = [];
});
afterEach(() => {
  panel.close();
  vi.restoreAllMocks();
});

describe('reading the lists', () => {
  it('reads both lists when Start opens, again only after 30 seconds, and keeps the last good list', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(1_000_000); // a frozen clock
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await openStart();
    expect(tile('docker:jellyfin')).not.toBeNull();
    expect(api.get.mock.calls.map((c) => c[0]).sort()).toEqual([
      '/api/apps/mine',
      '/api/containers',
      '/api/start/defaults', // the household's pins for the role (stage 6b)
      '/api/vms?launcher=1',
    ]);
    panel.close();
    api.get.mockClear();
    panel.toggleStart(ctx(), { opener: button });
    expect(api.get).not.toHaveBeenCalled(); // read a moment ago
    panel.close();
    clock.mockReturnValue(1_000_000 + 31000);
    replies['/api/apps/mine'] = new Error('offline');
    await openStart();
    expect(api.get).toHaveBeenCalledWith('/api/apps/mine');
    expect(tile('docker:jellyfin')).not.toBeNull(); // the last good list stays
  });

  it('a list that arrives while the pointer is over Start waits until it leaves', async () => {
    let release;
    replies['/api/apps/mine'] = () => new Promise((r) => (release = r));
    panel.toggleStart(ctx(), { opener: button });
    const p = $('#kb-start');
    p.dispatchEvent(new Event('pointermove'));
    const before = tile('fm');
    release({ apps: [app('jellyfin')] });
    await settle();
    await settle();
    expect(tile('docker:jellyfin')).toBeNull();
    expect(tile('fm')).toBe(before); // the same node: nothing moved under the pointer
    p.dispatchEvent(new Event('pointerleave'));
    expect(tile('docker:jellyfin')).not.toBeNull();
  });

  it('keeps the chosen search result when a late list adds one above it', async () => {
    let release;
    replies['/api/apps/mine'] = () => new Promise((r) => (release = r));
    panel.toggleStart(ctx(), { opener: button });
    type('photo');
    const input = $('#kb-start-search');
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    const chosen = $(`#${input.getAttribute('aria-activedescendant')}`).textContent;
    release({ apps: [app('photoprism', { category: '' })] });
    await settle();
    await settle();
    expect($(`#${input.getAttribute('aria-activedescendant')}`).textContent).toBe(chosen);
  });

  it('another person’s apps are not kept', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await openStart();
    KibotoEventBus.emit('session:user', MEMBER);
    expect(panel.isOpen()).toBe(false);
    expect(src.householdSource.items({ ctx: ctx() })).toEqual([]);
  });

  it('an answer that arrives after a change of person is dropped: nothing in the next person’s Start, seen list or pins', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(2_000_000); // a frozen clock: the late list would look fresh
    let release;
    replies['/api/apps/mine'] = () => new Promise((r) => (release = r));
    panel.toggleStart(ctx(), { opener: button });
    await vi.waitFor(() => expect(release).toBeTypeOf('function'));
    // the owner picks Switch person; Sam signs in before the owner's answer arrives
    KibotoEventBus.emit('session:user', MEMBER);
    user = MEMBER;
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', 'management']));
    localStorage.setItem(model.SEEN_STORE, JSON.stringify({ known: [], fresh: [] }));
    release({ apps: [app('secret-app')] });
    await settle();
    await settle();
    expect(src.householdSource.items({ ctx: ctx() })).toEqual([]);
    expect(model.readSeen().known).toEqual([]);
    expect(model.storedPins()).toEqual(['fm', 'management']);
    replies['/api/apps/mine'] = { apps: [app('immich')] };
    api.get.mockClear();
    await openStart();
    expect(api.get).toHaveBeenCalledWith('/api/apps/mine'); // Sam's own list, read now
    expect(tile('docker:secret-app')).toBeNull();
    expect(tile('docker:immich')).not.toBeNull();
    expect(model.readSeen().known).toEqual(['docker:immich']);
    expect(model.storedPins()).not.toContain('docker:secret-app');
    clock.mockRestore();
  });
});

describe('a household app', () => {
  it('shows its logo over its letter, its state as a shape and a word, and its search words', async () => {
    replies['/api/apps/mine'] = {
      apps: [
        app('jellyfin'),
        app('gitea', { state: 'exited', logo: '', category: 'Developer', tags: ['git'] }),
        app('broken', { state: 'dead', logo: 'https://elsewhere.example/x.png' }),
        app('nextcloud', { state: 'restarting' }),
      ],
    };
    await openStart();
    const jf = tile('docker:jellyfin');
    expect(jf.querySelector('.kb-start-letter').textContent).toBe('J');
    expect(jf.querySelector('img').getAttribute('src')).toBe('/api/apps/jellyfin/logo?v=1');
    expect(jf.querySelector('.kb-start-state').dataset.shape).toBe('run');
    expect(jf.querySelector('.kb-start-state').textContent).toBe('Running');
    expect(jf.getAttribute('aria-label')).toBe('jellyfin, Docker app, Running, opens in a new tab');
    expect(tile('docker:gitea').querySelector('img')).toBeNull();
    expect(tile('docker:gitea').querySelector('.kb-start-state').textContent).toBe('Not running');
    expect(tile('docker:broken').querySelector('img')).toBeNull(); // only Kiboto's own logo address
    expect(tile('docker:broken').querySelector('.kb-start-state').dataset.shape).toBe('bad');
    expect(tile('docker:nextcloud').querySelector('.kb-start-state').textContent).toBe('Starting');
    $('.kb-start-view').click();
    expect($('#kb-start-grp-installed')).not.toBeNull();
    type('git');
    expect($$('.kb-start-opt .kb-start-name').map((n) => n.textContent)).toContain('gitea');
  });

  it('shows the name a person knows (ui-start-stacks): the catalog app’s, kept under the container’s key', async () => {
    replies['/api/apps/mine'] = {
      apps: [app('immich_server', { label: 'Immich', stack: 'immich' }), app('jellyfin', { label: '' })],
    };
    await openStart();
    const im = tile('docker:immich_server'); // pins and hidden marks keep matching the container
    expect(im.querySelector('.kb-start-name').textContent).toBe('Immich');
    expect(im.querySelector('.kb-start-letter').textContent).toBe('I');
    expect(im.querySelector('img').getAttribute('src')).toBe('/api/apps/immich_server/logo?v=1');
    expect(im.getAttribute('aria-label')).toBe('Immich, Docker app, Running, opens in a new tab');
    expect(tile('docker:jellyfin').querySelector('.kb-start-name').textContent).toBe('jellyfin'); // no label
    $('.kb-start-view').click(); // the Groups view names it the same
    expect($('#kb-start-grp-installed')).not.toBeNull();
    expect(tile('docker:immich_server').querySelector('.kb-start-name').textContent).toBe('Immich');
    type('immich_server'); // still found by the name Apps lists it by
    expect($$('.kb-start-opt .kb-start-name').map((n) => n.textContent)).toContain('Immich');
  });

  it('a logo that does not load leaves the letter', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await openStart();
    const img = tile('docker:jellyfin').querySelector('img');
    img.dispatchEvent(new Event('error'));
    expect(tile('docker:jellyfin').querySelector('img')).toBeNull();
    expect(tile('docker:jellyfin').querySelector('.kb-start-letter')).not.toBeNull();
  });

  it('opens its page in a new tab, with this page’s host', async () => {
    replies['/api/apps/mine'] = {
      apps: [app('jellyfin'), app('remote', { url: '', public_url: 'https://r.example.ts.net' })],
    };
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    await openStart();
    tile('docker:jellyfin').click();
    expect(open).toHaveBeenCalledWith(`http://${location.hostname}:8096`, '_blank', 'noopener,noreferrer');
    expect(panel.isOpen()).toBe(false);
    expect(src.appAddress({ url: 'http://[HOST]:1' }, 'fe80::1')).toBe('http://[fe80::1]:1');
    expect(src.appAddress({ url: 'javascript:alert(1)' })).toBe('');
    await openStart();
    tile('docker:remote').click();
    expect(open).toHaveBeenLastCalledWith('https://r.example.ts.net', '_blank', 'noopener,noreferrer');
  });

  it('says so when it has no page', () => {
    expect(src.openApp(app('db', { url: '' }), ctx())).toBe(false);
    expect(toasts[0][0]).toBe('db has no web page to open.');
  });

  it('is New until first opened; the first time Start opens, everything counts as seen', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    vi.spyOn(window, 'open').mockReturnValue(null);
    await openStart();
    expect(tile('docker:jellyfin').querySelector('.kb-start-new')).toBeNull();
    panel.close();
    src.resetSources();
    replies['/api/apps/mine'] = { apps: [app('jellyfin'), app('immich')] };
    await openStart();
    expect(tile('docker:immich').querySelector('.kb-start-new').textContent).toBe('New');
    expect(tile('docker:immich').getAttribute('aria-label')).toBe(
      'immich, Docker app, Running, New, opens in a new tab'
    );
    tile('docker:immich').click();
    await openStart();
    expect(tile('docker:immich').querySelector('.kb-start-new')).toBeNull();
    expect(model.readSeen().fresh).toEqual([]);
  });
});

describe('the Docker app chip (APPBADGE-1)', () => {
  const chip = (el) => el?.querySelector('.kb-start-chip') || null;

  it('a household app carries it after its name in Pinned, Recent and All apps; Kiboto’s own apps never', async () => {
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', 'docker:jellyfin', 'management']));
    localStorage.setItem(model.RECENT_STORE, JSON.stringify({ on: true, apps: ['docker:jellyfin', 'photos'] }));
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await openStart();
    for (const nav of ['pinned', 'recent', 'all']) {
      const jf = tile('docker:jellyfin', nav);
      expect(chip(jf).textContent).toBe('Docker app');
      // the chip comes right after the name, on the name's line
      expect(chip(jf).previousElementSibling.classList.contains('kb-start-name')).toBe(true);
      expect(jf.querySelector('.kb-start-nl .kb-start-name').textContent).toBe('jellyfin');
    }
    expect(chip(tile('fm', 'pinned'))).toBeNull();
    expect(chip(tile('photos', 'recent'))).toBeNull();
    expect(chip(tile('management', 'all'))).toBeNull();
    expect($$('.kb-start-chip').length).toBe(3); // only the household app's three tiles
    $('.kb-start-view').click(); // Groups
    expect(chip(tile('docker:jellyfin')).textContent).toBe('Docker app');
    expect(chip(tile('fm'))).toBeNull();
  });

  it('distinguishes same-name machines and Docker apps in pinned, grouped and search results', async () => {
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['vm:vm1', 'lxc:lab']));
    replies['/api/vms?launcher=1'] = [{ id: 'vm1', name: 'lab', os_family: 'linux', state: 'stopped', console: true }];
    replies['/api/containers'] = {
      here: true,
      on: true,
      containers: [{ name: 'lab', distro: 'debian', state: 'running' }],
    };
    replies['/api/apps/mine'] = { apps: [app('lab')] };
    await openStart();
    for (const nav of ['pinned', 'all']) {
      expect(chip(tile('vm:vm1', nav)).textContent).toBe('VM');
      expect(chip(tile('lxc:lab', nav)).textContent).toBe('Light machine');
    }
    expect(chip(tile('docker:lab', 'all')).textContent).toBe('Docker app');
    expect(tile('lxc:lab', 'all').getAttribute('aria-label')).toBe('lab, Linux container (LXC), Running');
    $('.kb-start-view').click();
    expect(chip(tile('lxc:lab', 'all')).textContent).toBe('Light machine');
    type('lab');
    const labels = $$('.kb-start-opt')
      .filter((o) => o.querySelector('.kb-start-name')?.textContent === 'lab')
      .map((o) => chip(o).textContent);
    expect(labels.sort()).toEqual(['Docker app', 'Light machine', 'VM']);
  });

  it('search results: the app’s option has it and is named with it, once; Files’s has none', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await openStart();
    type('jelly');
    const opt = $$('.kb-start-opt').find((o) => o.querySelector('.kb-start-name')?.textContent === 'jellyfin');
    expect(chip(opt).textContent).toBe('Docker app');
    expect(opt.getAttribute('aria-label')).toBe('jellyfin, Docker app, Running, opens in a new tab');
    type('file explorer');
    const fm = $$('.kb-start-opt').find((o) => o.querySelector('.kb-start-name')?.textContent === 'Files');
    expect(fm).toBeTruthy();
    expect(chip(fm)).toBeNull();
    expect(fm.hasAttribute('aria-label')).toBe(false); // named by its text, as before
  });

  it('the tile’s accessible name says it once, right after the name', async () => {
    replies['/api/apps/mine'] = { apps: [app('Plex')] };
    await openStart();
    const label = tile('docker:Plex').getAttribute('aria-label');
    expect(label.startsWith('Plex, Docker app, ')).toBe(true);
    expect(label.split('Docker app').length - 1).toBe(1);
    expect(src.nameHtml({ name: 'Photos' }).toString()).toBe('<span class="kb-start-name">Photos</span>');
  });
});

describe('a stopped app', () => {
  it('starts and opens for someone who looks after it: the tab opens at once, then goes to the app', async () => {
    const stoppedApp = app('jellyfin', { state: 'exited', level: 'look_after', can: ['open', 'restart'] });
    replies['/api/apps/mine'] = { apps: [stoppedApp] };
    const tab = {
      document: { title: '', body: { textContent: '' } },
      location: { href: '' },
      opener: {},
      close: vi.fn(),
    };
    vi.spyOn(window, 'open').mockReturnValue(tab);
    await openStart();
    expect(pick(menu(tile('docker:jellyfin')), 'Start and open')).toBeTruthy();
    document.body.click();
    let n = 0;
    replies['/api/apps/mine'] = () => ({ apps: [{ ...stoppedApp, state: ++n > 1 ? 'running' : 'exited' }] });
    tile('docker:jellyfin').click();
    expect(window.open).toHaveBeenCalledWith('', '_blank');
    expect(tab.opener).toBeNull();
    expect(tab.document.body.textContent).toBe('Starting jellyfin…');
    await vi.waitFor(() => expect(tab.location.href).toBe(`http://${location.hostname}:8096`));
    expect(api.post).toHaveBeenCalledWith('/api/apps/jellyfin/restart', {});
  });

  it('closes the tab and says so when it does not start; says it runs when no tab could open', async () => {
    const stoppedApp = app('gitea', { state: 'exited', can: ['open', 'restart'] });
    const tab = { document: { body: {} }, location: { href: '' }, close: vi.fn() };
    vi.spyOn(window, 'open').mockReturnValue(tab);
    api.post.mockResolvedValueOnce({ failed: ['gitea'] });
    expect(await src.startAndOpen(stoppedApp, ctx())).toBe(false);
    expect(tab.close).toHaveBeenCalled();
    expect(toasts.pop()).toEqual(['gitea did not start. Try again in a moment.', 'error']);
    window.open.mockReturnValue(null);
    replies['/api/apps/mine'] = { apps: [{ ...stoppedApp, state: 'running' }] };
    expect(await src.startAndOpen(stoppedApp, ctx())).toBe(true);
    expect(toasts.pop()).toEqual(['gitea is running now. Choose it again to open it.', 'success']);
  });

  it('stops waiting when the person changes: nothing marked, no toast, no more requests', async () => {
    const stoppedApp = app('gitea', { state: 'exited', can: ['open', 'restart'] });
    const tab = { document: { body: {} }, location: { href: '' }, close: vi.fn() };
    vi.spyOn(window, 'open').mockReturnValue(tab);
    localStorage.setItem(model.SEEN_STORE, JSON.stringify({ known: ['docker:gitea'], fresh: ['docker:gitea'] }));
    let reads = 0;
    replies['/api/apps/mine'] = () => {
      reads++;
      src.resetSources(); // signed out while the app was starting (the panel resets on session:user)
      return { apps: [{ ...stoppedApp, state: 'running' }] };
    };
    expect(await src.startAndOpen(stoppedApp, ctx())).toBe(false);
    expect(reads).toBe(1);
    expect(tab.close).toHaveBeenCalled();
    expect(tab.location.href).toBe('');
    expect(toasts).toEqual([]);
    expect(model.readSeen().fresh).toEqual(['docker:gitea']); // not marked opened in the next person's store
  });

  it('otherwise says whom to ask, and opens nothing', async () => {
    const open = vi.spyOn(window, 'open');
    expect(src.openApp(app('gitea', { state: 'exited', ask: ['Alex', 'Kim'] }), ctx())).toBe(false);
    expect(toasts.pop()[0]).toBe('gitea is not running. Ask Alex or Kim to start it.');
    src.openApp(app('gitea', { state: 'exited' }), ctx());
    expect(toasts.pop()[0]).toBe('gitea is not running. Ask the person who runs this Kiboto to start it.');
    expect(open).not.toHaveBeenCalled();
  });
});

describe('hiding', () => {
  it('the person hides an app from their Start; search still finds it, marked', async () => {
    user = MEMBER;
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await openStart();
    expect(pick(menu(tile('docker:jellyfin')), 'Hide from everyone’s Start')).toBeUndefined(); // not an administrator
    pick(menu(tile('docker:jellyfin')), 'Hide from my Start').click();
    expect(tile('docker:jellyfin')).toBeNull();
    expect(JSON.parse(localStorage.getItem(model.HIDDEN_STORE))).toEqual(['docker:jellyfin']);
    expect($('.kb-start-home').textContent).toContain('1 app is hidden from Start. Search finds it.');
    type('jelly');
    const opt = $('.kb-start-opt');
    expect(opt.textContent).toContain('Hidden from your Start');
    pick(menu(opt), 'Show in my Start').click();
    expect(model.hiddenKeys().has('docker:jellyfin')).toBe(false);
  });

  it('hiding an app keeps focus in Start: on the tile now in its place, or the heading when none is left', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin'), app('immich')] };
    await openStart();
    const tiles = $$('[data-nav="all"] .kb-start-tile');
    const at = tiles.indexOf(tile('docker:jellyfin'));
    const after = tiles[at + 1].dataset.key;
    tile('docker:jellyfin').focus();
    pick(menu(tile('docker:jellyfin')), 'Hide from my Start').click();
    expect(tile('docker:jellyfin')).toBeNull();
    expect(panel.isOpen()).toBe(true);
    expect(document.activeElement.closest('[data-nav="all"]')).not.toBeNull();
    expect(document.activeElement.dataset.key).toBe(after);
    expect(document.activeElement.tabIndex).toBe(0);
    // the only pinned app hidden: Pinned's heading takes focus
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['docker:immich']));
    panel.close();
    await openStart();
    tile('docker:immich', 'pinned').focus();
    pick(menu(tile('docker:immich', 'pinned')), 'Hide from my Start').click();
    expect($('[data-nav="pinned"]')).toBeNull();
    expect(document.activeElement.id).toBe('kb-start-pinned-h');
    expect(panel.isOpen()).toBe(true);
  });

  it('an administrator hides an app from everyone’s Start; others no longer get it at all', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin', { level: 'admin', can: ['open', 'restart'] })] };
    await openStart();
    pick(menu(tile('docker:jellyfin')), 'Hide from everyone’s Start').click();
    await vi.waitFor(() => expect(tile('docker:jellyfin')).toBeNull());
    expect(api.put).toHaveBeenCalledWith('/api/docker/apps/jellyfin/start', { show: false });
    type('jelly');
    expect($('.kb-start-opt').textContent).toContain('Hidden from Start for everyone');
    pick(menu($('.kb-start-opt')), 'Show in everyone’s Start').click();
    await vi.waitFor(() => expect(api.put).toHaveBeenLastCalledWith('/api/docker/apps/jellyfin/start', { show: true }));
    const member = { ...ctx(), hasScope: () => false };
    expect(src.householdSource.items({ ctx: member }).map((i) => i.key)).toEqual(['docker:jellyfin']);
    replies['/api/apps/mine'] = { apps: [app('jellyfin', { in_start: false })] };
    src.resetSources();
    await src.householdSource.refresh({ user: MEMBER, ctx: member, visibleKeys: () => new Set() });
    expect(src.householdSource.items({ ctx: member })).toEqual([]);
  });

  it('a change that does not save says so', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin', { level: 'admin' })] };
    api.put.mockRejectedValueOnce(new Error('403'));
    await openStart();
    pick(menu(tile('docker:jellyfin')), 'Hide from everyone’s Start').click();
    await vi.waitFor(() => expect(toasts.pop()).toEqual(['That did not save. Try again.', 'error']));
  });
});

describe('Pinned', () => {
  it('apps shared with the person fill the first row, before Settings', async () => {
    user = MEMBER;
    replies['/api/apps/mine'] = { apps: [app('jellyfin'), app('immich'), app('gitea', { level: 'admin' })] };
    await openStart();
    const pins = $$('[data-nav="pinned"] .kb-start-tile').map((b) => b.dataset.key);
    expect(pins.at(-1)).toBe('management');
    expect(pins).toContain('docker:jellyfin'); // the first shared app, in the row's room
    expect(pins).not.toContain('docker:gitea'); // an administrator's own app is not shared
    expect(pins.length).toBeLessThanOrEqual(model.PIN_ROW);
    model.setAutoFill(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']);
    expect(model.defaultPins('share_user').length).toBe(model.PIN_ROW); // the row of 8 is full
  });

  it('a newly shared app goes in when the row has room; the person’s pins stay theirs', async () => {
    user = MEMBER;
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', 'management']));
    // one app shared before this visit: only the newly shared one goes in
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await openStart();
    panel.close();
    src.resetSources();
    replies['/api/apps/mine'] = { apps: [app('jellyfin'), app('immich')] };
    await openStart();
    expect(model.storedPins()).toEqual(['fm', 'docker:immich', 'management']);
    pick(menu(tile('docker:immich', 'pinned')), 'Unpin from Start').click();
    expect(model.storedPins()).toEqual(['fm', 'management']);
  });
});

describe('virtual machines', () => {
  it('lists only machines whose screen the person may open, and opens the console', async () => {
    replies['/api/vms?launcher=1'] = [
      { id: 'vm1', name: 'Windows', state: 'running', os_family: 'windows', console: true },
      { id: 'vm2', name: 'Locked', state: 'stopped', os_family: 'linux', console: false },
    ];
    await openStart();
    expect(tile('vm:vm2')).toBeNull();
    const vm = tile('vm:vm1');
    expect(vm.getAttribute('aria-label')).toBe('Windows, Virtual machine (VM), Running');
    expect(pick(menu(vm), 'Open console')).toBeTruthy();
    document.body.click();
    vm.click();
    await vi.waitFor(() => expect(vmManager.openVmConsole).toHaveBeenCalledWith('vm1', 'Windows', 'gui'));
    expect(vmManager.initVmManager).toHaveBeenCalled();
  });

  it('opens the LXC card without sending a power action or asking for a VM console', async () => {
    replies['/api/containers'] = { here: true, on: true, containers: [{ name: 'build', state: 'stopped' }] };
    const open = vi.fn();
    vi.stubGlobal('openVmManager', open);
    try {
      await openStart();
      const row = tile('lxc:build');
      expect(row.querySelector('.kb-start-state').textContent).toContain('Not running');
      expect(menu(row).map((b) => b.textContent.trim())).toEqual(['Open', 'Pin to Start']);
      document.body.click();
      row.click();
      await vi.waitFor(() => expect(open).toHaveBeenCalledWith(undefined, 'build'));
      expect(vmManager.openVmConsole).not.toHaveBeenCalled();
      expect(api.post).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('shows accurate container states and omits a malformed entry', async () => {
    replies['/api/containers'] = {
      here: true,
      on: true,
      containers: [
        null,
        {},
        { name: 'db', state: 'creating' },
        { name: 'tools', state: 'failed' },
        { name: 'lab', state: 'unknown' },
      ],
    };
    await openStart();
    expect(tile('lxc:db').textContent).toContain('Being made');
    expect(tile('lxc:tools').textContent).toContain('Could not be made');
    expect(tile('lxc:lab').textContent).toContain('State not known');
    expect(tile('lxc:undefined')).toBeNull();
  });

  it('never requests light machines with VM-only rights', async () => {
    user = { ...MEMBER, scopes: ['vms:read', 'vms:write'] };
    replies['/api/vms?launcher=1'] = [{ id: 'vm1', name: 'test', state: 'running', console: true }];
    await openStart();
    expect(tile('vm:vm1')).not.toBeNull();
    expect(api.get).not.toHaveBeenCalledWith('/api/containers');
  });

  it.each([{ here: false, on: true }, { here: true, on: false }, new Error('offline')])(
    'keeps VM entries when LXC is unavailable: %o',
    async (availability) => {
      replies['/api/containers'] =
        availability instanceof Error ? availability : { ...availability, containers: [{ name: 'private' }] };
      replies['/api/vms?launcher=1'] = [{ id: 'vm1', name: 'test', console: true }];
      await openStart();
      expect(tile('lxc:private')).toBeNull();
      expect(tile('vm:vm1')).not.toBeNull();
    }
  );

  it('asks nothing for someone who may not see machines', async () => {
    user = MEMBER;
    await openStart();
    expect(api.get.mock.calls.map((c) => c[0])).toEqual(['/api/apps/mine', '/api/start/defaults']);
  });
});

describe('accessibility', () => {
  it('axe finds nothing with household apps, machines and a hidden app', async () => {
    replies['/api/apps/mine'] = {
      apps: [app('jellyfin'), app('gitea', { state: 'exited' }), app('old', { in_start: false })],
    };
    replies['/api/vms?launcher=1'] = [{ id: 'vm1', name: 'Windows', state: 'stopped', console: true }];
    await openStart();
    const check = async () => {
      const res = await axe.run($('#kb-start'), { rules: { 'color-contrast': { enabled: false } } });
      expect(res.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.html).join(' | ')}`)).toEqual([]);
    };
    await check();
    type('old');
    await check();
  });
});
