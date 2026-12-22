// The old versions an update kept (ui-kept-copies): "<app>.backup.<unix seconds>" containers are never
// an app of their own in Installed (no row, card, count, filter or bulk choice); each is one line under
// its app, "Old version kept until <date>", with Go back (its app's way back) and Remove (its delete,
// asked in red). A copy whose app is gone keeps a row of its own that says so.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { DockManager } from '../components/dock.js';
import {
  initContainersManager,
  loadContainersData,
  renderContainersWindowTable,
  onCwStatsTick,
  stopCwAutoRefresh,
  setCwFilter,
  _resetCwAutoRefreshForTesting,
} from '../components/containers-manager.js';
import { clearSelectedContainers } from '../components/docker-table.js';
import { copiesFor, keptLineHtml, keptOf, onKeptAct, splitKept } from '../components/apps-kept.js';
import { resetFoldsForTesting } from '../components/apps-stack-fold.js';
import { showDangerConfirm, showToast } from '../toast.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
  showActionToast: vi.fn(),
}));

const T0 = 1_800_000_000; // when the copies were kept (seconds)
const app = (name, stack = '', more = {}) => ({
  id: `${name.replace(/\W/g, '')}0123456789abcdef`,
  name,
  stack,
  image: `lscr.io/x/${name}:1`,
  state: 'running',
  status: 'Up 2 days',
  condition: { kind: 'running', text_key: 'apc.cond.running', params: {}, dismissed: false },
  ports: [],
  ...more,
});
const copy = (name, stack = '', state = 'exited') =>
  app(`${name}.backup.${T0}`, stack, { state, condition: { kind: 'never_started', params: {}, dismissed: false } });

const LIST = [
  app('immich_server', 'immich'),
  app('immich_redis', 'immich'),
  copy('immich_server', 'immich', 'created'),
  copy('immich_redis', 'immich'),
  app('jellyfin'),
  copy('jellyfin'),
  copy('mealie'), // its app is gone
];
const WAY_BACK = {
  apps: {
    immich: {
      until: T0 + 7 * 86400,
      parts: ['immich_server', 'immich_redis'],
      kept: [`immich_server.backup.${T0}`],
      kept_ids: [LIST[3].id.slice(0, 12)], // Docker's short id
    },
  },
  keep_days: 30,
};

describe('kept copies, split from the apps', () => {
  it('knows a kept copy by its name only', () => {
    expect(keptOf(`/jellyfin.backup.${T0}`)).toEqual({ base: 'jellyfin', ts: T0 });
    expect(keptOf('jellyfin')).toBeNull();
    expect(keptOf('jellyfin.backup.12')).toBeNull();
    expect(keptOf(undefined)).toBeNull();
  });

  it('puts each copy under its container, with until when, and keeps an orphan as a row', () => {
    const { rows, byBase } = splitKept(LIST, WAY_BACK.apps, 30);
    expect(rows.map((c) => c.name)).toEqual(['immich_server', 'immich_redis', 'jellyfin', `mealie.backup.${T0}`]);
    expect(byBase.get('immich_server')).toEqual([
      expect.objectContaining({ app: 'immich', until: (T0 + 7 * 86400) * 1000, base: 'immich_server' }),
    ]);
    expect(byBase.get('immich_redis')?.[0].app).toBe('immich'); // found by its id
    // no way back remembers it: it goes once the household's days are over
    expect(byBase.get('jellyfin')).toEqual([expect.objectContaining({ app: '', until: (T0 + 30 * 86400) * 1000 })]);
    expect(rows[3].kept_orphan).toMatchObject({ base: 'mealie', app: '' });
    expect(splitKept([copy('x')], undefined, 0).rows[0].kept_orphan.until).toBe((T0 + 7 * 86400) * 1000);
  });

  it('gathers an app row’s copies from its parts', () => {
    const { byBase } = splitKept(LIST, WAY_BACK.apps);
    const row = { __app: true, name: 'immich', parts: [{ name: 'immich_server' }, { name: 'immich_redis' }] };
    expect(copiesFor(row, byBase).map((c) => c.base)).toEqual(['immich_server', 'immich_redis']);
    expect(copiesFor({ name: 'jellyfin' }, byBase)).toHaveLength(1);
    expect(copiesFor({ name: 'sonarr' }, byBase)).toEqual([]);
  });

  it('draws one line with Go back and Remove, only for someone who may manage apps', () => {
    const { byBase } = splitKept(LIST, WAY_BACK.apps);
    const box = document.createElement('div');
    box.innerHTML = keptLineHtml({ name: 'immich_server' }, byBase.get('immich_server'), true);
    expect(box.querySelector('.cw-kept-text')?.textContent).toMatch(/^Old version kept until /);
    const back = /** @type {HTMLElement} */ (box.querySelector('[data-kept-act="back"]'));
    expect(back.dataset.app).toBe('immich');
    expect(back.getAttribute('aria-label')).toBe('Go back to the old version of immich_server');
    const remove = /** @type {HTMLElement} */ (box.querySelector('[data-kept-act="remove"]'));
    expect(remove.dataset.ids).toBe(byBase.get('immich_server')?.[0].id);
    expect(remove.classList.contains('is-danger')).toBe(true);
    box.innerHTML = keptLineHtml({ name: 'immich_server' }, byBase.get('immich_server'), false);
    expect(box.querySelector('button')).toBeNull(); // the line, without what the server would refuse
    box.innerHTML = keptLineHtml({ name: 'jellyfin' }, byBase.get('jellyfin'), true);
    expect(box.querySelector('[data-kept-act="back"]')).toBeNull(); // nothing remembered to go back to
    expect(keptLineHtml({ name: 'x' }, [], true)).toBe('');
  });

  it('says on an orphan’s own row that its app is gone, with Remove only', () => {
    const { rows } = splitKept(LIST, WAY_BACK.apps);
    const orphan = rows[3];
    const box = document.createElement('div');
    box.innerHTML = keptLineHtml(orphan, [orphan.kept_orphan], true);
    expect(box.textContent).toMatch(/^Old version of mealie, kept until .+\. mealie itself is no longer installed\./);
    expect([...box.querySelectorAll('button')].map((b) => b.dataset.keptAct)).toEqual(['remove']);
  });
});

describe('the line’s buttons', () => {
  afterEach(() => vi.restoreAllMocks());

  it('Go back runs the app’s own way back', () => {
    const goBack = vi.fn();
    const btn = document.createElement('button');
    Object.assign(btn.dataset, { keptAct: 'back', app: 'immich', name: 'immich_server' });
    onKeptAct(btn, { goBack, reload: vi.fn() });
    expect(goBack).toHaveBeenCalledWith({ name: 'immich_server', stack: 'immich' });
  });

  it('Remove asks in red, then deletes each copy without a copy of its folders', async () => {
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ success: true });
    const reload = vi.fn();
    const btn = document.createElement('button');
    Object.assign(btn.dataset, { keptAct: 'remove', ids: 'aaa bbb', name: 'immich' });
    onKeptAct(btn, { goBack: vi.fn(), reload });
    const call = vi.mocked(showDangerConfirm).mock.calls.at(-1) || [];
    expect(call[0]).toBe('Remove the old version of “immich”?');
    expect(call[1]).toMatch(/going back to that version is no longer possible/);
    expect(call[4]).toEqual({ okText: 'Remove' });
    expect(del).not.toHaveBeenCalled(); // nothing before the answer
    await /** @type {any} */ (call[2])();
    expect(del.mock.calls).toEqual([
      ['/api/docker/containers/aaa?force=true&archive_data=false', { confirmed: true }],
      ['/api/docker/containers/bbb?force=true&archive_data=false', { confirmed: true }],
    ]);
    expect(showToast).toHaveBeenLastCalledWith('The old version of immich is removed.', 'success');
    expect(reload).toHaveBeenCalled();
    del.mockRejectedValue(new Error('No such container'));
    await /** @type {any} */ (call[2])();
    expect(showToast).toHaveBeenLastCalledWith('The old version of immich was not removed: No such container', 'error');
    const none = document.createElement('button');
    Object.assign(none.dataset, { keptAct: 'remove', ids: '' });
    expect(onKeptAct(none, { goBack: vi.fn(), reload })).toBeUndefined();
  });
});

describe('Installed with kept copies', () => {
  beforeEach(() => {
    localStorage.clear();
    resetFoldsForTesting();
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    /** @type {any} */ (globalThis).kibotoUser = { id: 1, username: 'admin', role: 'admin', scopes: ['*'] };
    _resetCwAutoRefreshForTesting();
    clearSelectedContainers();
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).startsWith('/api/docker/containers')) return LIST;
      if (String(url).startsWith('/api/docker/apps/way-back')) return WAY_BACK;
      return {};
    });
    initContainersManager();
    setCwFilter('all');
    /** @type {HTMLElement} */ (document.getElementById('containers-manager-window')).style.display = 'block';
  });
  afterEach(() => {
    stopCwAutoRefresh();
    _resetCwAutoRefreshForTesting();
    vi.restoreAllMocks();
    localStorage.clear();
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  const tbody = () => /** @type {HTMLElement} */ (document.getElementById('cw-docker-containers-tbody'));
  const names = () => [...tbody().querySelectorAll('.btn-docker-name-link')].map((b) => b.textContent);
  const lineOf = (name) =>
    [...tbody().querySelectorAll('tr')]
      .find((tr) => tr.querySelector('.btn-docker-name-link')?.textContent === name)
      ?.querySelector('.cw-kept-line');

  it('lists no copy as an app: the line is under its app, an orphan has its own row', async () => {
    await loadContainersData();
    // a stack is one app here, named in words; an orphaned copy keeps its own name
    expect(names()).toEqual(['Immich', 'Jellyfin', `mealie.backup.${T0}`]);
    expect(lineOf('Immich')?.textContent).toMatch(/Old version kept until/);
    expect(
      lineOf('Immich')?.querySelector('[data-kept-act="remove"]')?.getAttribute('data-ids')?.split(' ')
    ).toHaveLength(2);
    expect(lineOf('Jellyfin')?.querySelector('[data-kept-act="back"]')).toBeNull();
    expect(lineOf(`mealie.backup.${T0}`)?.textContent).toMatch(/mealie itself is no longer installed/);
    // a phone draws the line on a row of the card's whole width: its own cell, only in rows with copies
    expect(tbody().querySelectorAll('td.docker-kept-cell .cw-kept-line')).toHaveLength(3);
    // the counts: two apps running, the orphan stopped; the copies are not counted
    expect(document.getElementById('aps-inst-counts')?.textContent).toMatch(/2 running.*1 stopped/);
  });

  it('with the Docker details: each container’s own copy under it, none in the stack’s count', async () => {
    localStorage.setItem('kiboto_apps_details', '1');
    await loadContainersData();
    expect(names()).toEqual(['immich_redis', 'immich_server', 'jellyfin', `mealie.backup.${T0}`]);
    expect(tbody().querySelector('.cw-fold[data-stack="immich"] .cw-stack-counts')?.textContent).toBe(
      '2 apps · 2 running'
    );
    expect(lineOf('immich_server')?.querySelector('[data-kept-act="back"]')?.getAttribute('data-app')).toBe('immich');
    setCwFilter('stopped');
    expect(names()).toEqual([`mealie.backup.${T0}`]); // a stopped copy is no stopped app
    setCwFilter('all');
  });

  it('draws the line on the cards too, and keeps the copies out on every stats tick', async () => {
    await loadContainersData();
    /** @type {HTMLElement} */ (document.querySelector('.cw-view-btn[data-view="cards"]')).click();
    const grid = /** @type {HTMLElement} */ (document.getElementById('cw-cards-grid'));
    const card = (n) => [...grid.querySelectorAll('.cw-card')].find((el) => el.getAttribute('aria-label') === n);
    expect([...grid.querySelectorAll('.cw-card')].map((el) => el.getAttribute('aria-label'))).toEqual([
      'Immich',
      'Jellyfin',
      `mealie.backup.${T0}`,
    ]);
    expect(card('Jellyfin')?.querySelector('.cw-kept-line')).not.toBeNull();
    onCwStatsTick(LIST.filter((c) => c.name !== `jellyfin.backup.${T0}`)); // the copy was removed
    expect(card('Jellyfin')?.querySelector('.cw-kept-line')).toBeNull();
    renderContainersWindowTable(LIST);
    expect(card('Jellyfin')?.querySelector('.cw-kept-line')).not.toBeNull();
  });

  it('opens the red question from the line’s Remove', async () => {
    await loadContainersData();
    /** @type {HTMLElement} */ (lineOf('Jellyfin')?.querySelector('[data-kept-act="remove"]')).click();
    expect(vi.mocked(showDangerConfirm).mock.calls.at(-1)?.[0]).toBe('Remove the old version of “jellyfin”?');
  });
});
