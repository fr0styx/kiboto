// The Apps rebuild (3 Dec), the screen: rows like the phone card, the condition in words with
// "Needs a look", stack headings in a long list, select-all on the shown list, the details window's
// "Why it stopped", updates as jobs, the stack editor's guard, catalog trust, wiring, cards, folders.
// Fixtures follow the backend's shapes (condition object, update facts, update job report, wire answer).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast, showConfirmToast, showBottomSheet } from '../toast.js';
import { DockManager } from '../components/dock.js';
import { appsSummary, conditionOf, conditionRank, conditionView, needsLook } from '../components/app-condition.js';
import { buildContainerRowInner, mainAction } from '../components/docker-table.js';
import {
  initContainersManager,
  renderContainersWindowTable,
  onCwStatsTick,
  stopCwAutoRefresh,
  setCwFilter,
  _resetCwAutoRefreshForTesting,
  _setCwUpdatesCacheForTesting,
  CW_VIRTUALIZE_MIN_ROWS,
} from '../components/containers-manager.js';
import { clearSelectedContainers } from '../components/docker-table.js';
import { whyFacts, whyStoppedHtml, restartWords } from '../components/app-why-stopped.js';
import {
  updateQuestionHtml,
  updateFacts,
  followUpdateJob,
  updateJobSaid,
  rolledBackSaid,
  sparkPoints,
  dismissItems,
} from '../components/app-more.js';
import { backupSaid } from '../components/app-backup-said.js';
import { removedSaid } from '../components/container-modal.js';
import { composeProblem, openStackModal, stackDirty, _resetStackModalForTesting } from '../components/stack-modal.js';
import {
  _setLayoutForTesting,
  moveBy,
  moveBefore,
  layoutCompare,
  inActiveFolder,
  PINNED,
} from '../components/apps-layout.js';
import { trustPanelHtml, precheckHtml, wiringHtml, connectApps } from '../components/catalog-trust.js';
import { installedIndex, isChecked } from '../components/catalog-view.js';
import { signatureFact } from '../components/apps-page.js';
import { convertRun, nameFromRun, runWarningText } from '../components/add-own-app.js';
import { openAppMenu, closeAppMenu } from '../components/app-menu.js';
import { networkMapListHtml, layoutNetworkMap } from '../components/container-network-map.js';
import { appsView, saveAppsView } from '../components/apps-cards.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const cond = (kind, more = {}) => ({
  kind,
  text_key: `apc.cond.${kind}`,
  params: {},
  exit_code: null,
  oom: false,
  restart_count: 0,
  finished_at: null,
  restart_policy: 'unless-stopped',
  will_restart: true,
  health: null,
  one_shot: false,
  dismissed: false,
  ...more,
});
const box = (name, kind = 'running', more = {}) => ({
  id: `${name}-0123456789abcdef`,
  name,
  image: `lscr.io/x/${name}:1`,
  state: ['running', 'unhealthy', 'restarting'].includes(kind) ? 'running' : kind === 'paused' ? 'paused' : 'exited',
  status: 'Up 2 days',
  condition: cond(kind),
  condition_word: kind === 'oom' ? 'crashed' : kind,
  cpu_pct: 1,
  mem_used: 50 * 1024 * 1024,
  ports: [],
  ...more,
});

describe('the condition object', () => {
  it('reads every kind, the one word, and a dismissed stop', () => {
    expect(conditionOf(box('a', 'oom'))).toBe('crashed');
    expect(conditionOf(box('a', 'stopped_by_you'))).toBe('stopped');
    expect(conditionOf(box('a', 'finished'))).toBe('finished');
    expect(conditionOf(box('a', 'never_started'))).toBe('created');
    expect(conditionOf(box('a', 'paused'))).toBe('paused');
    expect(conditionOf({ state: 'exited', condition: { kind: 'new_kind' }, condition_word: 'crashed' })).toBe(
      'crashed'
    );
    const dead = box('a', 'crashed', { condition: cond('crashed', { exit_code: 1 }) });
    expect(needsLook(dead)).toBe(true);
    const seen = box('a', 'crashed', { condition: cond('crashed', { exit_code: 1, dismissed: true }) });
    expect(needsLook(seen)).toBe(false);
    expect(conditionView(seen)).toMatchObject({ look: 'muted', dismissed: true });
    // a one-shot that did its job: no warning
    expect(needsLook(box('a', 'finished'))).toBe(false);
    expect(conditionView(box('a', 'finished')).why).toBe('It did its job and ended. That is normal for this app.');
    expect(conditionView(box('a', 'oom', { condition: cond('oom', { oom: true }) })).why).toBe(
      'It was ended for using more memory than it may.'
    );
  });

  it('sorts the ones that need a look first, and counts them above the list', () => {
    const list = [box('ok'), box('loop', 'restarting'), box('dead', 'crashed'), box('done', 'finished')];
    expect(list.map(conditionRank)).toEqual([5, 2, 0, 9]);
    expect(appsSummary(list)).toMatchObject({ look: 'crit', count: 2 });
    const seen = box('dead', 'crashed', { condition: cond('crashed', { dismissed: true }) });
    expect(appsSummary([box('ok'), seen])).toMatchObject({ look: 'ok' });
  });
});

describe('a row like the phone card', () => {
  it('has the app, its state with the reason, one main action and the menu', () => {
    const tr = document.createElement('tr');
    tr.innerHTML = buildContainerRowInner(
      box('frigate', 'crashed', {
        condition: cond('crashed', { exit_code: 1 }),
        hardware_badges: [{ id: 'gpu', label: 'GPU' }],
      }),
      'nas.local'
    );
    const buttons = [...tr.querySelectorAll('.docker-actions-btn-group > button')].map((b) => b.dataset.action);
    expect(buttons).toEqual(['start', 'more-sheet']);
    expect(tr.querySelector('.docker-name-cell .docker-hw-badge')?.textContent).toBe('GPU');
    expect(tr.querySelector('.btn-docker-name-link')?.getAttribute('title')).toBe('frigate · ID frigate-0123');
    expect(tr.querySelector('.docker-status-text')?.textContent).toBe('It ended by itself with error 1.');
    expect(tr.querySelectorAll('td')).toHaveLength(6);
    expect(tr.querySelector('[data-action="more-sheet"]')?.getAttribute('aria-label')).toBe('More for frigate');
    expect(mainAction(box('x', 'restarting')).act).toBe('stop');
    expect(mainAction(box('x', 'paused')).act).toBe('unpause');
    expect(mainAction(box('x')).act).toBe('restart');
  });
});

describe('the Apps window', () => {
  beforeEach(() => {
    localStorage.setItem('kiboto_apps_details', '1');
    localStorage.removeItem('kiboto_apps_view');
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    _resetCwAutoRefreshForTesting();
    clearSelectedContainers();
    vi.clearAllMocks();
    vi.spyOn(api, 'get').mockResolvedValue({});
    initContainersManager();
    setCwFilter('all'); // the filter is the window's own state, kept between openings
  });
  afterEach(() => {
    stopCwAutoRefresh();
    _resetCwAutoRefreshForTesting();
    _setCwUpdatesCacheForTesting(null);
    vi.restoreAllMocks();
    localStorage.removeItem('kiboto_apps_details');
  });

  it('is called App Center (the installed apps and the catalog, one name everywhere)', () => {
    expect(document.querySelector('#containers-manager-window .os-window-title')?.textContent.trim()).toBe(
      'App Center'
    );
  });

  it('keeps the stack headings when a long list is drawn in parts', () => {
    const list = [];
    for (let i = 0; i < CW_VIRTUALIZE_MIN_ROWS + 10; i += 1)
      list.push(box(`app${String(i).padStart(2, '0')}`, 'running', { stack: i < 8 ? 'arr' : i < 12 ? 'immich' : '' }));
    renderContainersWindowTable(list);
    const tbody = document.getElementById('cw-docker-containers-tbody');
    expect(tbody.querySelector('.cw-virtual-spacer')).not.toBeNull(); // drawn in parts
    expect([...tbody.querySelectorAll('.cw-stack-head .cw-stack-name')].map((x) => x.textContent)).toContain('arr');
  });

  it('select-all compares with the shown list, not every app', () => {
    renderContainersWindowTable([box('a'), box('b', 'crashed'), box('c', 'stopped_by_you')]);
    setCwFilter('stopped');
    const all = /** @type {HTMLInputElement} */ (document.getElementById('cw-docker-select-all'));
    all.checked = true;
    all.dispatchEvent(new Event('change'));
    expect(all.checked).toBe(true);
    expect(all.indeterminate).toBe(false);
    expect(document.getElementById('cw-docker-bulk-count')?.textContent).toBe('2 selected');
  });

  it('the sentence about stopped apps is a button to the "Needs a look" filter', async () => {
    vi.spyOn(api, 'get').mockImplementation((url) =>
      Promise.resolve(
        url === '/api/docker/containers'
          ? [
              box('fine'),
              box('dead', 'crashed', { condition: cond('crashed', { exit_code: 1 }) }),
              box('sick', 'unhealthy'),
            ]
          : {}
      )
    );
    const { loadContainersData } = await import('../components/containers-manager.js');
    await loadContainersData();
    const btn = /** @type {HTMLButtonElement} */ (document.getElementById('cw-needs-look-btn'));
    expect(btn.hidden).toBe(false);
    btn.click();
    const names = [...document.querySelectorAll('#cw-docker-containers-tbody tr[data-id] .btn-docker-name-link')].map(
      (b) => b.textContent
    );
    expect(names.sort()).toEqual(['dead', 'sick']);
    expect(document.querySelector('.cw-filter-btn[data-filter="look"]')?.getAttribute('aria-pressed')).toBe('true');
  });

  it('sorts by status with the keyboard, worst first; a third press gives the own order back', () => {
    renderContainersWindowTable([box('b'), box('a', 'crashed'), box('c', 'unhealthy')]);
    const th = /** @type {HTMLElement} */ (document.querySelector('th[data-sort-col="status"]'));
    const press = () => th.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    const order = () =>
      [...document.querySelectorAll('#cw-docker-containers-tbody tr[data-id] .btn-docker-name-link')].map(
        (b) => b.textContent
      );
    press();
    expect(order()).toEqual(['a', 'c', 'b']);
    expect(th.getAttribute('aria-sort')).toBe('ascending');
    press();
    press();
    expect(th.getAttribute('aria-sort')).toBe('none');
    expect(order()).toEqual(['a', 'b', 'c']);
  });

  it('a live tick with the same apps patches the numbers, not the rows', () => {
    renderContainersWindowTable([box('a'), box('b')]);
    const row = document.querySelector('#cw-docker-containers-tbody tr[data-id]');
    const name = row.querySelector('.btn-docker-name-link');
    onCwStatsTick([box('a', 'running', { cpu_pct: 42.5 }), box('b')]);
    expect(document.querySelector('#cw-docker-containers-tbody tr[data-id] .btn-docker-name-link')).toBe(name);
    expect(row.querySelector('.telem-cpu')?.textContent).toBe('42.5%');
    // the status words are a live region only where they change
    const said = document.getElementById('cw-stat-daemon');
    const before = said.textContent;
    onCwStatsTick([box('a', 'running', { cpu_pct: 3 }), box('b')]);
    expect(said.textContent).toBe(before);
  });

  it('sorted by processor use, a tick patches the rows where they are and moves them only when the order changes (A11-PERF-20)', () => {
    _setLayoutForTesting({ folders: [], pinned: [], order: [] }, true);
    try {
      renderContainersWindowTable([box('a', 'running', { cpu_pct: 1 }), box('b', 'running', { cpu_pct: 5 })]);
      const th = /** @type {HTMLElement} */ (document.querySelector('th[data-sort-col="cpu"]'));
      const press = () => th.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      const order = () =>
        [...document.querySelectorAll('#cw-docker-containers-tbody tr[data-id] .btn-docker-name-link')].map(
          (b) => b.textContent
        );
      press();
      expect(th.getAttribute('aria-sort')).toBe('ascending');
      expect(order()).toEqual(['a', 'b']);
      const chip = document.querySelector('#cw-folder-bar .cw-folder-new');
      expect(chip).not.toBeNull();
      // new numbers, same order: patched in place (the folder bar and the rows are not drawn again)
      onCwStatsTick([box('a', 'running', { cpu_pct: 2 }), box('b', 'running', { cpu_pct: 4 })]);
      expect(document.querySelector('#cw-folder-bar .cw-folder-new')).toBe(chip);
      expect(document.querySelector('#cw-docker-containers-tbody tr[data-id] .telem-cpu')?.textContent).toBe('2.0%');
      // a now works harder than b: the rows change places
      onCwStatsTick([box('a', 'running', { cpu_pct: 9 }), box('b', 'running', { cpu_pct: 4 })]);
      expect(order()).toEqual(['b', 'a']);
      press();
      press();
      expect(th.getAttribute('aria-sort')).toBe('none');
    } finally {
      _setLayoutForTesting({ folders: [], pinned: [], order: [] }, false);
    }
  });

  it('the menu acts itself and offers the new things only where the server has them', () => {
    _setCwUpdatesCacheForTesting({ containers: { dead: { has_update: false, update_policy: 'auto' } } });
    renderContainersWindowTable([box('dead', 'crashed', { condition: cond('crashed', { exit_code: 1 }) })]);
    document.querySelector('#cw-docker-containers-tbody [data-action="more-sheet"]').click();
    const labels = showBottomSheet.mock.calls.at(-1)[0].items.map((i) => i.label);
    expect(labels).toEqual(
      expect.arrayContaining(['Dismiss: this stop is fine', 'Restore from a backup', 'Settings and details'])
    );
    // the app's own update choice is on its Settings page (appui-b)
    expect(labels.some((l) => l.startsWith('New versions'))).toBe(false);
    expect(labels).not.toContain('Who can open it'); // the access dialog is not on this page
    window.openAppAccess = vi.fn();
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['system:config'] };
    document.querySelector('#cw-docker-containers-tbody [data-action="more-sheet"]').click();
    const items = showBottomSheet.mock.calls.at(-1)[0].items;
    items.find((i) => i.label === 'Who can open it').onClick();
    expect(window.openAppAccess).toHaveBeenCalledWith('dead');
    delete window.openAppAccess;
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('the cards view is remembered in this browser', () => {
    expect(appsView()).toBe('table');
    document.querySelector('.cw-view-btn[data-view="cards"]').click();
    expect(appsView()).toBe('cards');
    renderContainersWindowTable([box('a'), box('b')]);
    const cards = document.querySelectorAll('#cw-cards-grid .cw-card');
    expect(cards).toHaveLength(2);
    expect(cards[0].querySelector('.cw-spark')?.getAttribute('role')).toBe('img');
    saveAppsView('table');
  });

  it('"Update all" follows the update job and says how each app went', async () => {
    _setCwUpdatesCacheForTesting({ updates_available_count: 2, containers: { a: { has_update: true } } });
    renderContainersWindowTable([box('a'), box('b')]);
    vi.spyOn(api, 'post').mockResolvedValue({ status: 'started', job_id: 'j1', job: 'j1', apps: ['a', 'b'] });
    vi.spyOn(api, 'get').mockImplementation((url) =>
      Promise.resolve(
        url === '/api/docker/updates/jobs/j1'
          ? {
              job_id: 'j1',
              kind: 'all',
              finished: true,
              apps: [
                { app: 'a', status: 'updated', reason: '', params: { app: 'a' } },
                {
                  app: 'b',
                  status: 'rolled_back',
                  reason: 'it did not start',
                  params: { app: 'b', reason: 'it did not start' },
                },
              ],
            }
          : []
      )
    );
    document.getElementById('btn-cw-update-all').click();
    await showConfirmToast.mock.calls.at(-1)[2]();
    await vi.waitFor(() =>
      expect(showToast.mock.calls.some(([m]) => m.startsWith('1 updated, 1 put back'))).toBe(true)
    );
    const [title, msg] = showConfirmToast.mock.calls.at(-1);
    expect(title).toBe('Update all: done');
    expect(msg).toContain('b: put back on the version before (it did not start)');
  });
});

describe('the details window: why it stopped', () => {
  it('says the facts in words, with the health check log', () => {
    const f = whyFacts(
      box('webui', 'oom', {
        condition: cond('oom', {
          exit_code: 137,
          oom: true,
          restart_count: 2,
          finished_at: '2026-12-03T10:00:00Z',
          restart_policy: 'no',
          will_restart: false,
        }),
      })
    );
    const text = f.facts.map(([k, v]) => `${k}: ${v}`);
    expect(text[0]).toBe('Exit code: 137 (ended from outside, often for using too much memory)');
    expect(text).toContain('Out of memory: Yes: it used more memory than it may.');
    expect(text).toContain('Restarts: 2 times');
    expect(text).toContain("Starts again: It won't restart by itself.");
    expect(f.canDismiss).toBe(true);
    const sick = whyFacts(
      box('paperless', 'unhealthy', {
        condition: cond('unhealthy', {
          health: {
            status: 'unhealthy',
            log: [{ at: '2026-12-03T10:00:00Z', exit_code: 1, output: 'curl: (7) refused' }],
          },
        }),
      })
    );
    const div = document.createElement('div');
    div.innerHTML = whyStoppedHtml(sick);
    expect(div.querySelector('.ci-why-title')?.textContent).toBe('Why it needs a look');
    expect(div.querySelector('.ci-why-out')?.textContent).toBe('curl: (7) refused');
    expect(div.querySelector('[data-why="log"]')).not.toBeNull();
    expect(whyFacts(box('ok'))).toBeNull();
    expect(whyFacts(box('stopped', 'stopped_by_you'))).toBeNull();
    expect(restartWords('unless-stopped')).toBe('It starts again by itself, unless you stopped it.');
  });

  it('dismissing posts for each stopped part', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const items = dismissItems(box('dead', 'crashed', { id: 'c9' }), null);
    await items[0].onClick();
    expect(post).toHaveBeenCalledWith('/api/docker/containers/c9/condition/dismiss');
    vi.restoreAllMocks();
  });
});

describe('updates', () => {
  it('asks with from and to, a major version, a pinned tag and what changed', () => {
    const facts = updateFacts(
      { name: 'nextcloud', id: 'n1' },
      {
        containers: {
          nextcloud: {
            update: {
              from_tag: '30.0.4',
              to_tag: '31.0.0',
              from_version: '30.0.4',
              to_version: '31.0.0',
              major_jump: true,
              changelog_url: 'https://nextcloud.com/changelog/',
              pinned: false,
            },
          },
        },
      }
    );
    const div = document.createElement('div');
    div.innerHTML = String(updateQuestionHtml('nextcloud', facts));
    expect(div.textContent).toContain('nextcloud: from 30.0.4 to 31.0.0.');
    expect(div.querySelector('.cw-upd-warn')?.textContent).toContain('new major version');
    expect(div.querySelector('a.cw-upd-link')?.getAttribute('href')).toBe('https://nextcloud.com/changelog/');
    div.innerHTML = String(
      updateQuestionHtml('jf', {
        from_tag: '10.10.3',
        to_tag: '10.10.4',
        pinned: '10.10',
        changelog_url: 'javascript:alert(1)',
      })
    );
    expect(div.textContent).toContain('held at 10.10');
    expect(div.querySelector('a')).toBeNull(); // only https links
  });

  it('follows an update job to its end, and says a put-back update with its log', async () => {
    const reports = [
      { job_id: 'j', finished: false, apps: [{ app: 'a', status: 'waiting' }] },
      {
        job_id: 'j',
        finished: true,
        apps: [
          { app: 'a', status: 'updated' },
          { app: 'b', status: 'failed', reason: 'pull failed' },
        ],
      },
    ];
    vi.spyOn(api, 'get').mockImplementation(() => Promise.resolve(reports.shift()));
    const seen = [];
    const end = await followUpdateJob('j', { wait: () => Promise.resolve(), progress: (r) => seen.push(r.finished) });
    expect(seen).toEqual([false, true]);
    expect(updateJobSaid(end)).toEqual([
      '1 updated, 0 put back, 1 not updated, 0 skipped.',
      'warn',
      ['a: updated', 'b: not updated (pull failed)'],
    ]);
    expect(rolledBackSaid({ body: { reason: 'its health check failed', log_tail: 'a\nb\nboom' } }, 'sonarr')).toBe(
      'sonarr was put back on the version it ran before: its health check failed The end of its log: a ⏎ b ⏎ boom'
    );
    vi.restoreAllMocks();
  });
});

describe('backups and removals say what they left', () => {
  it('names the folders a backup left out, in either shape', () => {
    expect(
      backupSaid(
        { backup: { filename: 'a.tar.gz' }, skipped: [{ path: '/mnt/media', why: 'bulk_media_excluded' }] },
        'plex'
      )
    ).toEqual([
      'App "plex" backed up (a.tar.gz). Not in this backup: /mnt/media (a large media folder; a backup task covers it).',
      'warn',
    ]);
    expect(
      backupSaid(
        { backup: { filename: 'a.tar.gz', skipped_mounts: [{ source: '/x', reason: 'host_path_not_found' }] } },
        'p'
      )[0]
    ).toContain('/x (the folder is not there)');
    expect(backupSaid({ backup: { filename: 'a.tar.gz' } }, 'p')[1]).toBe('success');
  });

  it('says which unnamed storage a removal kept', () => {
    const vol = 'f'.repeat(64);
    expect(removedSaid({ archived: false, anonymous_volumes: { names: [vol], removed: false } }, 'db')).toBe(
      `db was removed. Its unnamed storage was kept: ${'f'.repeat(12)}.`
    );
    expect(removedSaid({ anonymous_volumes: { names: [vol], removed: true } }, 'db')).toBe('db was removed.');
  });
});

describe('the stack editor', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    _resetStackModalForTesting();
    vi.clearAllMocks();
  });
  afterEach(() => vi.restoreAllMocks());

  it('checks the file before it is saved', () => {
    expect(composeProblem('services:\n\tweb:\n')).toBe('Line 2 starts with a tab. Compose files need spaces there.');
    // valid YAML a line-by-line quote count used to refuse: the server's preview judges quotes
    expect(composeProblem('services:\n  db:\n    environment:\n      - "POSTGRES_PASSWORD=abc #1"\n')).toBe('');
    expect(composeProblem('services:\n  web:\n    command: "echo hi\n      and more"\n')).toBe('');
    expect(composeProblem('services:\n  web:\n    command: \'sh -c\n      "run it"\'\n')).toBe('');
    expect(composeProblem('version: "3"\n')).toBe('The file has no “services:” part, so it would start nothing.');
    expect(composeProblem("services:\n  web:\n    command: echo it's fine\n")).toBe('');
  });

  it('asks before leaving unsaved changes, and has one "Apply changes"', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      name: 'web',
      compose_yaml: 'services:\n  a:\n    image: x\n',
      env_content: '',
      containers: [],
    });
    await openStackModal('web');
    expect(document.getElementById('stack-apply-btn')?.textContent).toBe('Apply changes');
    expect(document.getElementById('stack-save-redeploy-btn')).toBeNull();
    const ed = /** @type {HTMLTextAreaElement} */ (document.getElementById('stack-compose-editor'));
    ed.value += '# more\n';
    ed.dispatchEvent(new Event('input'));
    expect(stackDirty()).toBe(true);
    expect(document.getElementById('stack-dirty')?.hidden).toBe(false);
    document.getElementById('stack-cancel-btn').click();
    expect(showConfirmToast.mock.calls.at(-1)[0]).toBe('Leave without saving?');
    expect(document.getElementById('stack-inspector-overlay').classList.contains('open')).toBe(true);
    showConfirmToast.mock.calls.at(-1)[2]();
    expect(document.getElementById('stack-inspector-overlay').style.display).toBe('none');
  });
});

describe('folders, pins and the own order', () => {
  it('keeps pinned apps above, moves within a group, and filters by folder', () => {
    _setLayoutForTesting(
      { folders: [{ name: 'Media', apps: ['plex', 'arr'] }], pinned: ['plex'], order: ['arr', 'b'] },
      true
    );
    const rows = [{ name: 'b' }, { name: 'zz' }, { name: 'plex' }, { __app: true, stack: 'arr', name: 'arr' }];
    rows.sort(layoutCompare((a, b) => (a.name < b.name ? -1 : 1)));
    expect(rows.map((r) => r.name)).toEqual(['plex', 'arr', 'b', 'zz']);
    expect(moveBy(['plex', 'arr', 'b'], 'arr', -1)).toBeNull(); // not above a pinned app
    expect(moveBy(['plex', 'arr', 'b'], 'b', -1)).toEqual(['plex', 'b', 'arr']);
    expect(moveBefore(['plex', 'arr', 'b'], 'b', 'arr')).toEqual(['plex', 'b', 'arr']);
    _setLayoutForTesting(
      { folders: [{ name: 'Media', apps: ['plex', 'arr'] }], pinned: ['plex'], order: [] },
      true,
      'Media'
    );
    expect(inActiveFolder({ name: 'plex' })).toBe(true);
    expect(inActiveFolder({ name: 'sonarr', stack: 'arr' })).toBe(true); // a stack's part follows its app
    expect(inActiveFolder({ name: 'b' })).toBe(false);
    _setLayoutForTesting({ folders: [], pinned: ['plex'], order: [] }, true, PINNED);
    expect(inActiveFolder({ name: 'b' })).toBe(false);
    _setLayoutForTesting({ folders: [], pinned: [], order: [] }, false);
  });
});

describe('the catalog: trust, checks, wiring', () => {
  it('labels trust, and says nothing about signing before it was checked', () => {
    const curated = {
      trust: { source: 'curated', signed: null, catalog_version: '1.0', upstream_version: '1.1', privileges: [] },
    };
    expect(isChecked(curated)).toBe(true);
    expect(signatureFact(curated)).toBe('');
    const div = document.createElement('div');
    div.innerHTML = trustPanelHtml({
      trust: {
        source: 'community',
        signed: null,
        privileges: [{ key: 'docker_socket', text_key: 'apc.trust.docker_socket' }], // gitleaks:allow (text keys, not secrets)
      },
    });
    expect(div.textContent).toContain('Kiboto did not review it');
    expect(div.textContent).not.toContain('signed');
    expect(div.querySelectorAll('.adm-trust-rights li')).toHaveLength(1);
    expect(isChecked({})).toBeNull();
  });

  it('shows the checks before an install', () => {
    const div = document.createElement('div');
    div.innerHTML = precheckHtml({
      ok: false,
      problems: [
        { kind: 'port_in_use', params: { port: 8080 } },
        { kind: 'memory', params: { free_mb: 700, need_mb: 1024 } },
      ],
    });
    expect(div.textContent).toContain('Port 8080 is already in use.');
    expect(div.textContent).toContain('700 MB free, it needs 1024 MB');
    expect(precheckHtml({ ok: true, problems: [] })).toContain('This machine has what the app needs.');
  });

  it('wiring says what to copy into the app, with the key shown only when asked', async () => {
    const answer = {
      app: 'sonarr',
      to: 'prowlarr',
      linked: true,
      filled: [
        { key: 'network', value: 'kiboto_links' },
        { key: 'address', value: 'http://prowlarr:9696' },
        { key: 'api_key', value: 'abcd••••••••', masked: true },
      ],
      needs_user: [{ key: 'paste', text_key: 'apc.wire.need_paste', params: { app: 'sonarr', to: 'prowlarr' } }], // gitleaks:allow (text keys, not secrets)
    };
    const div = document.createElement('div');
    div.innerHTML = wiringHtml(answer, 'Sonarr', 'Prowlarr');
    expect(div.querySelector('h2')?.textContent).toBe('Copy these into Sonarr');
    expect(div.querySelector('[data-wire-copy]')?.getAttribute('data-wire-copy')).toBe('http://prowlarr:9696');
    expect(div.querySelector('[data-wire-show]')).not.toBeNull();
    const post = vi.spyOn(api, 'post').mockResolvedValue(answer);
    await connectApps('sonarr', 'prowlarr', 'Sonarr', 'Prowlarr');
    expect(post).toHaveBeenCalledWith('/api/docker/apps/sonarr/wire', { to: 'prowlarr', show_key: false });
    expect(document.getElementById('app-wire-dialog')).not.toBeNull();
    vi.restoreAllMocks();
  });

  it('looks installed apps up once per list', () => {
    const find = installedIndex([{ name: 'sonarr', image: 'lscr.io/linuxserver/sonarr:4.0.1' }]);
    expect(find({ image: 'lscr.io/linuxserver/sonarr' })?.name).toBe('sonarr');
    expect(find({ image: 'nginx' })).toBeNull();
  });
});

describe('a pasted docker run', () => {
  it('becomes a Compose file, with what it could not carry over said in words', async () => {
    expect(nameFromRun('docker run -d --name Web.App -p 1:1 nginx')).toBe('web-app');
    expect(nameFromRun('docker run -d lscr.io/linuxserver/sonarr:latest')).toBe('sonarr');
    expect((await convertRun('ls -la')).why).toBe('Paste a command that starts with "docker run".');
    vi.spyOn(api, 'post').mockResolvedValue({
      compose: 'services:\n  web:\n    image: nginx\n',
      service: 'web',
      warnings: [{ key: 'rm_ignored', text_key: 'apc.cnv.rm_ignored', params: { option: '--rm' } }], // gitleaks:allow (text keys, not secrets)
    });
    const got = await convertRun('docker run --rm --name web nginx');
    expect(got.compose).toContain('image: nginx');
    expect(got.why).toBe('Check these before adding it: --rm was left out: an app from a Compose file stays.');
    expect(runWarningText({ key: 'privileged', params: { option: '--privileged' } })).toBe(
      'It asks for full control of the machine (--privileged).'
    );
    vi.restoreAllMocks();
  });
});

describe('the menu of an app on a desktop', () => {
  afterEach(() => {
    closeAppMenu();
    delete window.matchMedia;
  });

  it('is a bottom sheet without a desktop, and a keyboard menu beside its button on one', () => {
    const items = [
      { icon: '▶', label: 'Start', onClick: vi.fn() },
      { label: 'Remove', destructive: true, onClick: vi.fn() },
    ];
    openAppMenu(null, { title: 'web', items });
    expect(showBottomSheet).toHaveBeenCalled();
    window.matchMedia = /** @type {any} */ (() => ({ matches: false }));
    const anchor = document.createElement('button');
    document.body.append(anchor);
    const menu = openAppMenu(anchor, { title: 'web', items });
    expect(menu.getAttribute('role')).toBe('menu');
    expect(document.activeElement?.textContent).toContain('Start');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(document.activeElement?.textContent).toBe('Remove');
    /** @type {HTMLElement} */ (document.activeElement).click();
    expect(items[1].onClick).toHaveBeenCalled();
    expect(document.querySelector('.cw-menu')).toBeNull();
  });
});

describe('small things', () => {
  it('the network map has a list in words, and a sparkline needs two points', () => {
    const layout = layoutNetworkMap({
      networks: [{ name: 'arr_default' }],
      containers: [{ name: 'sonarr', networks: [{ network: 'arr_default', ip: '172.18.0.2' }] }],
    });
    const div = document.createElement('div');
    div.innerHTML = String(networkMapListHtml(layout));
    expect(div.textContent).toContain('arr_default: sonarr (172.18.0.2)');
    expect(sparkPoints([1])).toBe('');
    expect(sparkPoints([0, 2], 10, 10).split(' ')).toHaveLength(2);
  });
});
