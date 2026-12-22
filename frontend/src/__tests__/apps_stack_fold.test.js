// Installed's stacks fold (ui-apps-stacks): with the Docker details each stack has a heading with an
// arrow in the list and in the cards, the apps in no stack last under "Standalone"; what a person
// folds is kept for them in this browser; filters still work inside the groups; "···" folds them all.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { DockManager } from '../components/dock.js';
import {
  initContainersManager,
  renderContainersWindowTable,
  stopCwAutoRefresh,
  setCwFilter,
  cwMoreItems,
  _resetCwAutoRefreshForTesting,
  CW_VIRTUALIZE_MIN_ROWS,
} from '../components/containers-manager.js';
import { clearSelectedContainers, getSelectedContainerIds } from '../components/docker-table.js';
import {
  withFolds,
  isFolded,
  setFolded,
  groupCounts,
  foldAllItem,
  resetFoldsForTesting,
} from '../components/apps-stack-fold.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const app = (name, stack = '', more = {}) => ({
  id: `${name}-0123456789abcdef`,
  name,
  stack,
  image: `lscr.io/x/${name}:1`,
  state: 'running',
  status: 'Up 2 days',
  condition: { kind: 'running', text_key: 'apc.cond.running', params: {}, dismissed: false },
  ports: [],
  ...more,
});
const stopped = (name, stack = '') =>
  app(name, stack, {
    state: 'exited',
    condition: { kind: 'crashed', text_key: 'apc.cond.crashed', params: {}, exit_code: 1, dismissed: false },
  });

const LIST = [
  app('immich_server', 'immich'),
  app('immich_redis', 'immich'),
  stopped('immich_postgres', 'immich'),
  app('sonarr', 'downloads'),
  app('radarr', 'downloads'),
  app('jellyfin'),
];

describe('a list cut into stacks', () => {
  beforeEach(() => {
    localStorage.clear();
    resetFoldsForTesting();
    /** @type {any} */ (globalThis).kibotoUser = { id: 7, username: 'sam' };
  });
  afterEach(() => {
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('puts a heading with its counts before each stack and Standalone last', () => {
    const out = withFolds([LIST[5], ...LIST.slice(0, 5)]);
    expect(out.map((c) => c.__stack ?? c.name)).toEqual([
      'immich',
      'immich_server',
      'immich_redis',
      'immich_postgres',
      'downloads',
      'sonarr',
      'radarr',
      '',
      'jellyfin',
    ]);
    expect(out[0]).toMatchObject({ open: true, count: 3, running: 2, look: 1 });
    expect(groupCounts(out[0])).toBe('3 apps · 2 running · 1 needs a look');
    expect(groupCounts(out[4])).toBe('2 apps · 2 running');
    expect(withFolds([LIST[5]])).toEqual([LIST[5]]); // nothing in a stack: no headings
  });

  it('leaves a folded stack its heading only, and remembers it for this person', () => {
    setFolded('immich', true);
    const out = withFolds(LIST);
    expect(out.map((c) => c.__stack ?? c.name)).toEqual(['immich', 'downloads', 'sonarr', 'radarr', '', 'jellyfin']);
    expect(out[0]).toMatchObject({ open: false, count: 3 });
    expect(JSON.parse(localStorage.getItem('kiboto_apps_folded:7') || '[]')).toEqual(['immich']);
    resetFoldsForTesting();
    expect(isFolded('immich')).toBe(true); // read back after a reload
    /** @type {any} */ (globalThis).kibotoUser = { id: 8 };
    expect(isFolded('immich')).toBe(false); // someone else's folds are their own
    setFolded('', true);
    expect(isFolded('')).toBe(true);
    setFolded('', false);
    expect(isFolded('')).toBe(false);
  });

  it('reads a broken or missing saved value as all unfolded', () => {
    localStorage.setItem('kiboto_apps_folded:7', '{not json');
    expect(isFolded('immich')).toBe(false);
    resetFoldsForTesting();
    localStorage.setItem('kiboto_apps_folded:7', '"immich"');
    expect(isFolded('immich')).toBe(false);
    resetFoldsForTesting();
    delete (/** @type {any} */ (globalThis).kibotoUser);
    setFolded('downloads', true);
    expect(localStorage.getItem('kiboto_apps_folded')).toBe('["downloads"]');
  });

  it('folds every stack shown from one menu item, then unfolds them all', () => {
    const redraw = vi.fn();
    const item = foldAllItem(['immich', 'downloads', ''], redraw);
    expect(item.label).toBe('Fold all stacks');
    item.onClick();
    expect(redraw).toHaveBeenCalled();
    expect(['immich', 'downloads', ''].every(isFolded)).toBe(true);
    const again = foldAllItem(['immich', 'downloads', ''], redraw);
    expect(again.label).toBe('Unfold all stacks');
    again.onClick();
    expect(isFolded('immich')).toBe(false);
  });
});

describe('the Apps window with stacks', () => {
  beforeEach(() => {
    localStorage.clear();
    resetFoldsForTesting();
    localStorage.setItem('kiboto_apps_details', '1');
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    _resetCwAutoRefreshForTesting();
    clearSelectedContainers();
    vi.spyOn(api, 'get').mockResolvedValue({});
    initContainersManager();
    setCwFilter('all');
    // shown, so its buttons can hold the focus
    /** @type {HTMLElement} */ (document.getElementById('containers-manager-window')).style.display = 'block';
  });
  afterEach(() => {
    stopCwAutoRefresh();
    _resetCwAutoRefreshForTesting();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  const tbody = () => /** @type {HTMLElement} */ (document.getElementById('cw-docker-containers-tbody'));
  const shown = () =>
    [...tbody().children].map((tr) =>
      tr.classList.contains('cw-stack-head')
        ? `# ${tr.querySelector('.cw-stack-name')?.textContent}`
        : tr.querySelector('.btn-docker-name-link')?.textContent
    );
  const fold = (stack, where = '#cw-docker-containers-tbody') =>
    /** @type {HTMLButtonElement} */ (document.querySelector(`${where} .cw-fold[data-stack="${stack}"]`));

  it('folds a stack from its heading, a real button that says whether it is open', () => {
    renderContainersWindowTable(LIST);
    expect(shown()).toEqual([
      '# downloads',
      'radarr',
      'sonarr',
      '# immich',
      'immich_postgres',
      'immich_redis',
      'immich_server',
      '# Standalone',
      'jellyfin',
    ]);
    const btn = fold('immich');
    expect(btn.tagName).toBe('BUTTON');
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(btn.querySelector('.cw-stack-counts')?.textContent).toBe('3 apps · 2 running · 1 needs a look');
    btn.focus();
    btn.click();
    expect(shown()).toEqual(['# downloads', 'radarr', 'sonarr', '# immich', '# Standalone', 'jellyfin']);
    expect(fold('immich').getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(fold('immich')); // the keyboard stays where it was
    fold('immich').click();
    expect(shown()).toContain('immich_server');
    fold('').click(); // Standalone folds the same way
    expect(shown().slice(-1)).toEqual(['# Standalone']);
  });

  it('the heading box still selects the whole stack while it is folded', () => {
    renderContainersWindowTable(LIST);
    fold('downloads').click();
    const box = /** @type {HTMLInputElement} */ (tbody().querySelector('.cw-stack-select[data-stack="downloads"]'));
    expect(box.getAttribute('aria-label')).toBe('Select everything in downloads');
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    expect(getSelectedContainerIds().sort()).toEqual(['radarr-0123456789abcdef', 'sonarr-0123456789abcdef']);
    expect(box.checked).toBe(true);
  });

  it('keeps the filters inside the groups and hides a group with nothing to show', () => {
    renderContainersWindowTable(LIST);
    setCwFilter('look');
    expect(shown()).toEqual(['# immich', 'immich_postgres']);
    expect(fold('immich').querySelector('.cw-stack-counts')?.textContent).toBe('1 app · 0 running · 1 needs a look');
    setCwFilter('standalone');
    expect(shown()).toEqual(['jellyfin']); // nothing in a stack shown: no headings
    setCwFilter('all');
  });

  it('offers to fold every stack in the "···" menu, only where stacks have headings', () => {
    renderContainersWindowTable(LIST);
    const item = cwMoreItems().find((i) => i.key === 'fold-all');
    expect(item?.label).toBe('Fold all stacks');
    item?.onClick();
    expect(shown()).toEqual(['# downloads', '# immich', '# Standalone']);
    expect(cwMoreItems().find((i) => i.key === 'fold-all')?.label).toBe('Unfold all stacks');
    localStorage.removeItem('kiboto_apps_details');
    renderContainersWindowTable(LIST);
    expect(cwMoreItems().find((i) => i.key === 'fold-all')).toBeUndefined(); // one row per app there
  });

  it('groups the cards under the same headings', () => {
    renderContainersWindowTable(LIST);
    /** @type {HTMLElement} */ (document.querySelector('.cw-view-btn[data-view="cards"]')).click();
    const grid = /** @type {HTMLElement} */ (document.getElementById('cw-cards-grid'));
    const cards = () =>
      [...grid.children].map((el) =>
        el.classList.contains('cw-group-head')
          ? `# ${el.querySelector('.cw-stack-name')?.textContent}`
          : el.getAttribute('aria-label')
      );
    expect(cards()).toEqual([
      '# downloads',
      'radarr',
      'sonarr',
      '# immich',
      'immich_postgres',
      'immich_redis',
      'immich_server',
      '# Standalone',
      'jellyfin',
    ]);
    const head = /** @type {HTMLElement} */ (grid.querySelector('.cw-group-head'));
    expect(head.getAttribute('role')).toBe('heading');
    const inCards = (stack) => fold(stack, '#cw-cards-grid');
    inCards('downloads').focus();
    inCards('downloads').click();
    expect(cards().slice(0, 2)).toEqual(['# downloads', '# immich']);
    expect(document.activeElement).toBe(inCards('downloads')); // not the hidden list's heading
    renderContainersWindowTable(LIST); // a redraw with nothing changed keeps the heading as it is
    expect(inCards('downloads').getAttribute('aria-expanded')).toBe('false');
  });

  it('keeps the folds in a long list drawn in parts', () => {
    const list = [];
    for (let i = 0; i < CW_VIRTUALIZE_MIN_ROWS + 10; i += 1)
      list.push(app(`app${String(i).padStart(2, '0')}`, i < 40 ? 'arr' : ''));
    renderContainersWindowTable(list);
    expect(tbody().querySelector('.cw-virtual-spacer')).not.toBeNull();
    fold('arr').click();
    expect(tbody().querySelector('.cw-virtual-spacer')).toBeNull(); // short enough to draw whole now
    expect(shown()[0]).toBe('# arr');
    expect(shown()[1]).toBe('# Standalone');
  });
});
