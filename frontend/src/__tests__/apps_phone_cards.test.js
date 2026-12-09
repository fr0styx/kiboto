/** Apps on a phone: a short card for each app. What the card no longer shows is in its menu. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'fs';
import path from 'path';
import {
  initContainersManager,
  renderContainersWindowTable,
  runItems,
  stopCwAutoRefresh,
  _resetCwAutoRefreshForTesting,
  _setCwUpdatesCacheForTesting,
} from '../components/containers-manager.js';
import { DockManager } from '../components/dock.js';
import { _setLayoutForTesting } from '../components/apps-layout.js';
import { api } from '../api.js';
import { showBottomSheet } from '../toast.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const css = fs.readFileSync(path.resolve(__dirname, '../styles/containers-lazy.css'), 'utf8');
const phone = css.slice(css.indexOf('/* Apps on a phone: one short card for each app'));
const labels = (items) => items.map((i) => i.label);
/** The declarations of every rule whose selector list holds `sel` (several rules share one list). */
function declsFor(text, sel) {
  const out = [];
  for (let at = text.indexOf(sel); at >= 0; at = text.indexOf(sel, at + 1)) {
    const open = text.indexOf('{', at);
    const close = text.indexOf('}', at);
    if (open < 0 || close < open || !/^\s*(,[^{}]*)?$/.test(text.slice(at + sel.length, open))) continue;
    out.push(text.slice(open + 1, close).trim());
  }
  return out;
}

/** A row's button group as the table draws it: the menu button and the buttons it presses. */
function group(...actions) {
  const wrap = document.createElement('div');
  for (const action of [...actions, 'more-sheet']) {
    const b = document.createElement('button');
    b.dataset.action = action;
    wrap.append(b);
  }
  return /** @type {HTMLElement} */ (wrap.lastElementChild);
}

describe('what starts and stops an app, as menu items', () => {
  it('a running app can be restarted and stopped, a stopped one started, a paused one resumed', () => {
    const more = group('restart', 'stop', 'start', 'unpause');
    expect(labels(runItems({ state: 'running', condition: 'running' }, more))).toEqual(['Restart', 'Stop']);
    expect(labels(runItems({ state: 'exited', condition: 'stopped' }, more))).toEqual(['Start']);
    const paused = runItems({ state: 'paused', condition: 'paused' }, more);
    expect(labels(paused)).toEqual(['Resume', 'Restart', 'Stop']);
    expect(paused[0].icon).toBe('▶'); // a sign the icon set draws: "⏵" was an empty box
  });

  it('an item presses the button of its own row', () => {
    const more = group('restart', 'stop');
    const pressed = [];
    for (const b of more.parentElement.querySelectorAll('button'))
      b.addEventListener('click', () => pressed.push(b.dataset.action));
    const [restart, stop] = runItems({ state: 'running', condition: 'running' }, more);
    restart.onClick();
    stop.onClick();
    expect(pressed).toEqual(['restart', 'stop']);
  });

  it('a row that was drawn again in the meantime is not pressed, and nothing breaks', () => {
    const gone = document.createElement('button'); // no longer in a row
    const bare = group(); // a row without that button
    for (const more of [gone, bare])
      for (const item of runItems({ state: 'exited', condition: 'stopped' }, more))
        expect(item.onClick()).toBeUndefined();
  });
});

describe('the Apps window, for a phone', () => {
  beforeEach(() => {
    localStorage.setItem('kiboto_apps_details', '1');
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    _resetCwAutoRefreshForTesting();
    vi.clearAllMocks();
    vi.spyOn(api, 'get').mockResolvedValue([]);
    vi.spyOn(api, 'post').mockResolvedValue({});
  });
  afterEach(() => {
    stopCwAutoRefresh();
    _resetCwAutoRefreshForTesting();
    _setCwUpdatesCacheForTesting(null);
    vi.restoreAllMocks();
    localStorage.removeItem('kiboto_apps_details');
  });

  it('with the Docker details, the menu of an app starts with restart and stop', () => {
    initContainersManager();
    renderContainersWindowTable([
      { id: 'c1', name: 'web', image: 'nginx', state: 'running' },
      { id: 'c2', name: 'bare', image: 'nginx', state: 'exited' },
    ]);
    const more = (id) =>
      /** @type {HTMLElement} */ (
        document.querySelector(`#cw-docker-containers-tbody [data-action="more-sheet"][data-id="${id}"]`)
      );
    more('c1').click();
    const running = showBottomSheet.mock.calls.at(-1)[0].items;
    expect(labels(running).slice(0, 4)).toEqual(['Restart', 'Stop', 'Show the log', 'Terminal']);
    // its details are on its own Settings page, the same one its name opens (appui-b)
    expect(labels(running)).toContain('Settings and details');
    running[1].onClick(); // the menu acts itself: the row has one button, not one per action
    expect(api.post).toHaveBeenCalledWith('/api/docker/containers/c1/action', { action: 'stop' });
    more('c2').click();
    expect(labels(showBottomSheet.mock.calls.at(-1)[0].items)[0]).toBe('Start');
  });

  it('one main action and "⋯" beside the status line; the details switch lives in Settings (appui-b)', () => {
    initContainersManager();
    const win = document.getElementById('containers-manager-window');
    expect(win.querySelector('#cw-details-toggle')).toBeNull();
    expect(win.querySelector('.cw-action-btns-wrap #btn-cw-more')).not.toBeNull();
    // a desktop keeps the buttons at the right end of the line
    expect(css).toContain('#containers-manager-window .cwm-row > .cw-action-btns-wrap { margin-left: auto; }');
  });

  it('a card is a grid: name over state, the buttons beside both, the details on a third line', () => {
    expect(phone).toMatch(/@media \(max-width: 768px\) \{/);
    const at = (cell) =>
      (phone.match(new RegExp(`tbody td\\.${cell} \\{ grid-area: ([0-9 /]+);`)) || [])[1]?.replace(/\s/g, '');
    expect(at('docker-name-cell')).toBe('1/1/2/5');
    expect(at('docker-status-cell')).toBe('2/1/3/5');
    expect(at('docker-open-cell')).toBe('1/5/3/6');
    // the stack and the hardware badge moved into the name line; the third line is load and ports
    expect(at('docker-telemetry-cell')).toBe('3/1/4/3');
    expect(at('docker-ports-cell')).toBe('3/3/4/7');
  });

  it('the right column: Open, Start and Resume at one place, a word on a button of one width, then the menu', () => {
    // the main button leaves its cell (display: contents) for the place Open has; "···" at the edge
    expect(phone).toContain('td.docker-actions-cell > .docker-actions-btn-group { display: contents !important; }');
    const place = (sel) => (phone.match(new RegExp(`${sel} \\{ grid-area: ([0-9 /]+);`)) || [])[1]?.replace(/\s/g, '');
    expect(place('> :is\\(\\.btn-docker-start, \\.btn-docker-resume\\)')).toBe('1/5/3/6');
    expect(place('> \\.cw-more-btn')).toBe('1/6/3/7');
    // one style for the three: the same width whatever the word, the word shown (not the icon)
    const primary = phone.match(
      /:is\(td\.docker-open-cell > \.cw-open-btn, \.docker-actions-btn-group > \.btn-docker-start, \.docker-actions-btn-group > \.btn-docker-resume\) \{([^}]*)\}/
    )?.[1];
    expect(primary).toContain('height: 44px');
    expect(
      declsFor(
        phone,
        '.docker-table tbody :is(td.docker-open-cell > .cw-open-btn, .docker-actions-btn-group > .btn-docker-start, .docker-actions-btn-group > .btn-docker-resume)'
      )
    ).toContain('min-width: 88px !important;');
    expect(declsFor(phone, '.cw-card-foot > :is(.cw-open-btn, .cw-main-act)').join(' ')).toContain('height: 44px');
    expect(phone).toContain(':is(.btn-docker-start, .btn-docker-resume) .cw-main-label { display: inline; }');
    expect(phone).toContain(':is(.btn-docker-start, .btn-docker-resume) > [aria-hidden="true"] { display: none; }');
    expect(declsFor(phone, 'td.docker-open-cell:empty')).toContain('display: none !important;');
  });

  it('the load and the ports wear one chip, and the port is a label beside Open', () => {
    expect(phone).toMatch(
      /> :is\(\.docker-telemetry-pill, \.btn-webui-badge, \.docker-port-tag\) \{[^}]*border: 1px solid var\(--kb-line-8\);[^}]*\}/
    );
    expect(phone).toContain('.docker-ports-cell > .btn-webui-badge { pointer-events: none; }');
  });

  it('above the list: one flow of lines, the sentence with "Show them" on a line of its own', () => {
    expect(phone).toContain(
      '.containers-telemetry-header > :is(.cwm-row, .cwm-row-4) { display: contents !important; }'
    );
    const order = (cls) => Number((phone.match(new RegExp(`header \\.${cls} \\{ order: (\\d+);`)) || [])[1]);
    const lines = [
      'cwm-row-2',
      'cw-action-btns-wrap',
      'cw-docker-filter-pills',
      'cw-docker-search-wrap',
      'cw-folder-bar',
    ];
    expect(lines.map(order)).toEqual([1, 2, 3, 4, 6]);
    // little before the first app: List/Cards is chosen in Settings, not above the list
    expect(phone).toContain('.containers-telemetry-header .cw-view-toggle { display: none; }');
    expect(phone).toMatch(/\.cw-needs-look-btn \{[^}]*white-space: nowrap;/);
    // the window's title bar is gone on the phone's page (Back above, the Apps tab lit below)
    expect(declsFor(css, 'body.phone-shell #containers-manager-window > .os-window-header')).toContain(
      'display: none !important;'
    );
  });

  it('a list too long to draw at once has no empty band above its first app', () => {
    // a plain box of its height (the rule for a row with one wide cell), the gap after it taken back
    expect(phone).toContain('tbody tr:has(> td[colspan]) { display: block !important; padding: 0 !important; }');
    expect(phone).toContain('tr.cw-virtual-spacer { margin-bottom: -8px; }');
    expect(phone).toContain('tr:not(.cw-virtual-spacer) > td[colspan] { display: block !important;');
  });

  it('the household view keeps its two filters on touch screens, and a hidden filter stays hidden', () => {
    expect(
      declsFor(
        css,
        '#containers-manager-window.cw-simple .cw-filter-btn:not([data-filter="all"], [data-filter="look"])'
      )
    ).toContain('display: none !important;');
    expect(declsFor(css, '#containers-manager-window .cw-filter-btn[hidden]')).toContain('display: none !important;');
  });

  it('the bar of ticked apps is solid and at the foot of the list', () => {
    expect(phone).toMatch(/> #cw-docker-bulk-bar \{[^}]*background: var\(--card\) !important;/);
  });

  it('List or Cards: the chosen half is pressed and looks chosen', () => {
    initContainersManager();
    const btn = (view) => /** @type {HTMLElement} */ (document.querySelector(`.cw-view-btn[data-view="${view}"]`));
    expect(btn('table').getAttribute('aria-pressed')).toBe('true');
    expect(btn('table').classList.contains('active')).toBe(true);
    expect(btn('cards').classList.contains('active')).toBe(false);
    btn('cards').click();
    expect(btn('cards').getAttribute('aria-pressed')).toBe('true');
    expect(btn('cards').classList.contains('active')).toBe(true);
    expect(btn('table').classList.contains('active')).toBe(false);
    expect(btn('table').getAttribute('aria-pressed')).toBe('false');
    btn('table').click();
    localStorage.removeItem('kiboto_apps_view');
    expect(phone).toContain(
      '.cw-view-toggle > .cw-view-btn:last-child { border-radius: 0 8px 8px 0; margin-left: -1px; }'
    );
  });

  it('the folders row is watched for the arrow once it shows (a hidden row has no flex layout to carry it)', () => {
    initContainersManager();
    const bar = /** @type {HTMLElement} */ (document.getElementById('cw-folder-bar'));
    _setLayoutForTesting({ folders: [], pinned: [], order: [] }, false);
    renderContainersWindowTable([{ id: 'c1', name: 'web', image: 'nginx', state: 'running' }]);
    expect(bar.hidden).toBe(true);
    expect(bar.dataset.sideWatch).toBeUndefined();
    _setLayoutForTesting({ folders: [{ name: 'Media', apps: ['web'] }], pinned: [], order: [] }, true);
    renderContainersWindowTable();
    expect(bar.hidden).toBe(false);
    expect(bar.dataset.sideWatch).toBe('1');
    _setLayoutForTesting({ folders: [], pinned: [], order: [] }, false);
  });

  it('a card shows one button for what the app can do now, and the menu', () => {
    expect(
      declsFor(
        phone,
        '.docker-actions-btn-group > .btn-container-act:not(.cw-more-btn, .btn-docker-start, .btn-docker-resume)'
      )
    ).toContain('display: none !important;');
    expect(phone).toContain('.docker-name-cell code { display: none; }'); // the id is under Details
  });

  it('above the list, the counts are left to the filter buttons, and nothing to list stands in the middle', () => {
    expect(declsFor(phone, '.cwm-row-xs-muted')).toContain('display: none !important;');
    expect(
      declsFor(
        phone,
        '#containers-manager-window.cw-simple .docker-table tbody td:is(.docker-telemetry-cell, .docker-ports-cell)'
      )
    ).toContain('display: none !important;');
    expect(phone).toMatch(
      /> td\[colspan\] \{ display: block !important; width: 100% !important;[^}]*text-align: center !important; \}/
    );
  });
});
