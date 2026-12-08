/**
 * The Activity app's window: My activity for everyone, the household's timeline only for
 * administrators and Auditors (audit:read). Someone without it never gets the tab and the window
 * never asks the server for the household's entries (the server refuses them too: actlog tests).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { WIN_ID, DOCK_ID, viewsFor, pickView, openActivityApp, showView } from '../components/activity-app.js';

const ADMIN = { scopes: ['*'] };
const AUDITOR = { scopes: ['system:view', 'logs:read', 'audit:read'] };
const MEMBER = { scopes: ['shares:read', 'shares:user_write', 'system:view'] };

/** Every URL the window asked for. */
const asked = () => vi.mocked(api.get).mock.calls.map(([url]) => String(url));
const household = () => asked().filter((u) => u.startsWith('/api/activity?') || u.startsWith('/api/activity/groups'));
const mine = () => asked().filter((u) => u.startsWith('/api/activity/mine'));

let dock;
beforeEach(() => {
  vi.spyOn(api, 'get').mockResolvedValue({ items: [], next: null });
  dock = { windows: {}, register: vi.fn(), restore: vi.fn(), minimize: vi.fn(), unregister: vi.fn() };
  dock.register.mockImplementation((id) => (dock.windows[id] = {}));
  /** @type {any} */ (window).DockManager = dock;
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = null;
  delete (/** @type {any} */ (window).DockManager);
  delete (/** @type {any} */ (window).openManagementSection);
});

const win = () => /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
const tab = (view) => /** @type {HTMLElement} */ (win().querySelector(`[data-actapp-view="${view}"]`));
const pane = (view) => /** @type {HTMLElement} */ (win().querySelector(`[data-actapp-pane="${view}"]`));

describe('which views a person gets', () => {
  it('the household only with audit:read; My activity for everyone', () => {
    expect(viewsFor(ADMIN)).toEqual(['all', 'mine']);
    expect(viewsFor(AUDITOR)).toEqual(['all', 'mine']);
    expect(viewsFor(MEMBER)).toEqual(['mine']);
    expect(viewsFor(null)).toEqual(['mine']);
  });

  it('a view that is not allowed falls back to the first allowed', () => {
    expect(pickView('all', ['mine'])).toBe('mine');
    expect(pickView('mine', ['all', 'mine'])).toBe('mine');
    expect(pickView('', ['all', 'mine'])).toBe('all');
  });
});

describe('the Activity window', () => {
  it('an administrator gets both tabs and the household first', async () => {
    /** @type {any} */ (globalThis).kibotoUser = ADMIN;
    openActivityApp();
    expect(win().classList.contains('open')).toBe(true);
    expect(dock.register).toHaveBeenCalledWith(DOCK_ID, win(), '#i-activity', 'Activity');
    expect(dock.restore).toHaveBeenCalledWith(DOCK_ID);
    expect(/** @type {HTMLElement} */ (win().querySelector('.actapp-tabs')).hidden).toBe(false);
    expect(tab('all').getAttribute('aria-selected')).toBe('true');
    // each tab names its panel, and the panel its tab (OS10-UI-17e)
    expect(tab('all').getAttribute('aria-controls')).toBe(pane('all').id);
    expect(pane('mine').getAttribute('aria-labelledby')).toBe(tab('mine').id);
    expect(pane('all').hidden).toBe(false);
    expect(pane('mine').hidden).toBe(true);
    await vi.waitFor(() => expect(household().length).toBe(1));
    expect(mine()).toEqual([]);
    tab('mine').click(); // My activity is drawn the first time it is shown
    await vi.waitFor(() => expect(mine().length).toBe(1));
    expect(tab('mine').getAttribute('aria-selected')).toBe('true');
    expect(pane('all').hidden).toBe(true);
    tab('all').click(); // drawn once: no second request when it comes back
    expect(household().length).toBe(1);
  });

  it('an Auditor gets the household too', async () => {
    /** @type {any} */ (globalThis).kibotoUser = AUDITOR;
    openActivityApp({ view: 'all' });
    expect(tab('all').hidden).toBe(false);
    await vi.waitFor(() => expect(household().length).toBe(1));
  });

  it('a family member sees only their own, even when the household is asked for', async () => {
    /** @type {any} */ (globalThis).kibotoUser = MEMBER;
    openActivityApp({ view: 'all' });
    expect(/** @type {HTMLElement} */ (win().querySelector('.actapp-tabs')).hidden).toBe(true);
    expect(tab('all').hidden).toBe(true);
    expect(pane('all').hidden).toBe(true);
    expect(pane('mine').hidden).toBe(false);
    expect(showView(win(), 'all')).toBe('mine');
    await vi.waitFor(() => expect(mine().length).toBe(1));
    expect(household()).toEqual([]);
    expect(win().querySelector('[data-actapp-mount="all"]')?.childElementCount).toBe(0);
  });

  it('opens once: a second open brings the same window forward', () => {
    /** @type {any} */ (globalThis).kibotoUser = MEMBER;
    openActivityApp();
    openActivityApp();
    expect(document.querySelectorAll(`#${WIN_ID}`).length).toBe(1);
    expect(dock.register).toHaveBeenCalledTimes(1);
  });

  it('minimises to the dock and closes away', () => {
    /** @type {any} */ (globalThis).kibotoUser = MEMBER;
    openActivityApp();
    /** @type {HTMLElement} */ (win().querySelector('[data-actw="min"]')).click();
    expect(dock.minimize).toHaveBeenCalledWith(DOCK_ID);
    expect(win().classList.contains('window-minimized')).toBe(true);
    openActivityApp();
    /** @type {HTMLElement} */ (win().querySelector('[data-actw="close"]')).click();
    expect(dock.unregister).toHaveBeenCalledWith(DOCK_ID);
    expect(document.getElementById(WIN_ID)).toBeNull();
  });

  it("the dock's own Close closes the window", () => {
    /** @type {any} */ (globalThis).kibotoUser = MEMBER;
    openActivityApp();
    dock.windows[DOCK_ID].onClose();
    expect(document.getElementById(WIN_ID)).toBeNull();
  });

  it('works without a dock', () => {
    delete (/** @type {any} */ (window).DockManager);
    /** @type {any} */ (globalThis).kibotoUser = MEMBER;
    openActivityApp();
    /** @type {HTMLElement} */ (win().querySelector('[data-actw="close"]')).click();
    expect(document.getElementById(WIN_ID)).toBeNull();
  });

  it('"This wasn\'t me" opens My account first, where the password fields are', async () => {
    /** @type {any} */ (globalThis).kibotoUser = MEMBER;
    const order = [];
    /** @type {any} */ (window).openManagementSection = vi.fn(async (id) => {
      order.push(id);
      document.body.insertAdjacentHTML('beforeend', '<input id="sec-cur-pwd"><input id="sec-new-pwd">');
    });
    openActivityApp();
    const go = await vi.waitFor(() => {
      const b = win().querySelector('[data-go="password"]');
      if (!b) throw new Error('not drawn yet');
      return /** @type {HTMLElement} */ (b);
    });
    go.click();
    await vi.waitFor(() => expect(document.activeElement?.id).toBe('sec-cur-pwd'));
    expect(order).toEqual(['mgmt-pane-account']);
  });
});
