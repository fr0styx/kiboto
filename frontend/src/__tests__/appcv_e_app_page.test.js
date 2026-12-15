/** appcv-e: an installed app's own page in App Center (boards AppsInspector and AppsInspectorPhone). */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const mounted = [];
vi.mock('../components/app-page-logs.js', () => ({
  mountLogs: (panel, parts, opts) => {
    mounted.push({ tab: 'logs', parts, opts });
    panel.textContent = 'logs';
    return { dispose: vi.fn() };
  },
}));
let composeDirty = false;
vi.mock('../components/app-page-compose.js', () => ({
  mountCompose: (panel, row, opts) => {
    mounted.push({ tab: 'compose', row, opts });
    panel.textContent = 'compose';
    return { dispose: vi.fn(), dirty: () => composeDirty };
  },
}));
vi.mock('../components/container-modal.js', () => ({
  embedContainerInspector: vi.fn(async (host, cid, name, tab, tabs) =>
    mounted.push({ tab: 'inspector', cid, sub: tab, tabs })
  ),
  releaseContainerInspector: vi.fn(),
  clearTerminal: vi.fn(),
}));
const asked = [];
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: (title, msg, ok) => asked.push({ title, ok }),
}));

const page = await import('../components/app-page.js');
const cm = await import('../components/container-modal.js');

const APP = {
  __app: true,
  name: 'paperless',
  stack: 'paperless',
  parts: [
    { id: 'c1', name: 'paperless-web-1', service: 'web', state: 'running' },
    { id: 'c2', name: 'paperless-db-1', service: 'db', state: 'running' },
    { id: 'c3', name: 'paperless-redis-1', service: 'redis', state: 'exited' },
  ],
};

function win() {
  document.body.innerHTML =
    '<div id="w"><div id="aps-installed"><div class="list"></div><div id="aps-inspect" hidden></div></div></div>';
  return /** @type {HTMLElement} */ (document.getElementById('w'));
}

const ctx = (canManage, extra = {}) => ({
  canManage,
  word: 'Running',
  look: 'ok',
  top: '<button type="button" class="aps-pill is-big">Open</button>',
  overview: vi.fn((box) => (box.textContent = 'overview')),
  more: vi.fn(),
  onClose: vi.fn(),
  compose: { done: vi.fn() },
  ...extra,
});
const tabIds = () =>
  [...document.querySelectorAll('[data-apg-tab]')].map((b) => /** @type {HTMLElement} */ (b).dataset.apgTab);
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  page._resetAppPageForTesting();
  mounted.length = 0;
  asked.length = 0;
  composeDirty = false;
});

describe("an app's page (appcv-e)", () => {
  it('Terminal and Compose only for administrators and app managers (owner 14 Dec)', () => {
    expect(page.pageTabs(true)).toEqual(['overview', 'logs', 'terminal', 'compose', 'ports']);
    expect(page.pageTabs(false)).toEqual(['overview', 'logs', 'ports']);
  });

  it('opens in the list’s place, with its state and the tabs this person may use', async () => {
    const w = win();
    const c = ctx(false);
    await page.openAppPage(w, APP, c, 'overview');
    expect(w.querySelector('#aps-installed').classList.contains('aps-inspect-on')).toBe(true);
    expect(w.querySelector('#aps-inspect').hidden).toBe(false);
    expect(w.querySelector('#apg-title').textContent).toBe('paperless');
    expect(w.querySelector('#apg-state').textContent).toBe('Running · Parts running: 2 of 3');
    expect(tabIds()).toEqual(['overview', 'logs', 'ports']);
    expect(c.overview).toHaveBeenCalledWith(w.querySelector('#apg-panel'));
    // a tab it may not use falls back to Overview, even when asked for by name
    await page.showPageTab('terminal');
    expect(page.appPageTab()).toBe('overview');
    expect(mounted.some((m) => m.tab === 'inspector')).toBe(false);
  });

  it('a manager sees every tab; each fills the panel with its own view', async () => {
    const w = win();
    await page.openAppPage(w, APP, ctx(true), 'logs');
    expect(tabIds()).toEqual(['overview', 'logs', 'terminal', 'compose', 'ports']);
    expect(w.querySelector('#apg-state').textContent).toContain('you look after it');
    expect(mounted.at(-1)).toMatchObject({ tab: 'logs', parts: APP.parts });
    await page.showPageTab('terminal');
    expect(mounted.at(-1)).toEqual({ tab: 'inspector', cid: 'c1', sub: 'terminal', tabs: ['terminal'] });
    expect(w.querySelector('[data-apg-part]')).not.toBeNull(); // several parts: a picker
    await page.showPageTab('ports', { part: 'c2', sub: 'edit' });
    expect(mounted.at(-1)).toEqual({ tab: 'inspector', cid: 'c2', sub: 'edit', tabs: page.PORTS_TABS });
    expect(cm.releaseContainerInspector).toHaveBeenCalled(); // the terminal went with its tab
    await page.showPageTab('compose');
    expect(mounted.at(-1)).toMatchObject({ tab: 'compose', row: APP });
  });

  it('the arrows move between tabs; the selected one is the only Tab stop', async () => {
    const w = win();
    await page.openAppPage(w, APP, ctx(true), 'overview');
    const first = /** @type {HTMLElement} */ (w.querySelector('#apg-tab-overview'));
    first.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    await flush();
    expect(page.appPageTab()).toBe('logs');
    expect(w.querySelector('#apg-tab-logs').getAttribute('aria-selected')).toBe('true');
    expect(w.querySelector('#apg-tab-logs').getAttribute('tabindex')).toBe('0');
    expect(first.getAttribute('tabindex')).toBe('-1');
    w.querySelector('#apg-tab-logs').dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    await flush();
    expect(page.appPageTab()).toBe('ports');
  });

  it('asks before leaving unsaved Compose changes; back goes to Installed', async () => {
    const w = win();
    const c = ctx(true);
    await page.openAppPage(w, APP, c, 'compose');
    composeDirty = true;
    /** @type {HTMLElement} */ (w.querySelector('#apg-tab-logs')).click();
    await flush();
    expect(asked).toHaveLength(1);
    expect(page.appPageTab()).toBe('compose');
    asked[0].ok();
    await flush();
    expect(page.appPageTab()).toBe('logs');
    composeDirty = false;
    /** @type {HTMLElement} */ (w.querySelector('[data-apg-back]')).click();
    expect(page.appPageOpen()).toBe(false);
    expect(w.querySelector('#aps-inspect').hidden).toBe(true);
    expect(w.querySelector('#aps-installed').classList.contains('aps-inspect-on')).toBe(false);
    expect(c.onClose).toHaveBeenCalled();
  });

  it('"…" opens the app’s menu; a new list read updates the state line', async () => {
    const w = win();
    const c = ctx(true);
    await page.openAppPage(w, APP, c, 'overview');
    /** @type {HTMLElement} */ (w.querySelector('[data-apg-more]')).click();
    expect(c.more).toHaveBeenCalled();
    const stopped = { ...APP, parts: APP.parts.map((p) => ({ ...p, state: 'exited' })) };
    page.refreshAppPage(stopped, { ...c, word: 'Stopped', look: 'crit', top: '<button type="button">Start</button>' });
    expect(w.querySelector('#apg-state').textContent).toBe('Stopped · Parts running: 0 of 3 · you look after it');
    expect(w.querySelector('#apg-state').getAttribute('data-look')).toBe('crit');
    expect(w.querySelector('#apg-acts').textContent).toContain('Start');
    expect(w.querySelector('[data-apg-more]')).not.toBeNull();
  });
});
