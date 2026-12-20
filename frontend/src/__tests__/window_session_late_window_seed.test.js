// @vitest-environment jsdom
// Two tabs: B was used last, so a new tab starts from B's windows (the Tier-2 seed). A refresh of the older
// tab A whose window loads after the restore's wait must not take that over: the window opening late, and
// the redraws it makes, are not a choice of the person's. Once they use tab A, it is theirs again.
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { DockManager, restoreOpenWindowsState, saveOpenWindowsState } from '../components/dock.js';
import { WIN_SEED_KEY, windowSession } from '../components/dock/window-state.js';
import { KNOWN_APPS } from '../components/dock/apps.js';
import { setAuthProfileReady } from '../route-access.js';
import { setCurrentUser } from '../components/session.js';

const TAB_B_SEED = JSON.stringify({
  v: 3,
  tabId: 'tab-b',
  whoId: '12',
  who: 'sam',
  openApps: ['containers'],
  zOrder: ['containers'],
  windows: { containers: { id: 'containers', appId: 'containers' } },
});

describe('a refreshed older tab and the layout new tabs start from', () => {
  const origNotes = KNOWN_APPS.notes;
  /** @type {(v?: unknown) => void} */
  let finishLoading = () => {};

  // the restore's code loads on demand: load it before the clock is faked
  beforeAll(() => import('../window-session.js'));

  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    sessionStorage.clear();
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    DockManager.windows = {};
    DockManager.activeId = null;
    windowSession.resetForTesting();
    const user = { id: 12, username: 'sam', is_admin: true, scopes: ['*'] };
    setCurrentUser(user);
    setAuthProfileReady(Promise.resolve(user));
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 });
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 900 });
    // tab A's own session (Tier 1) has Notes; tab B was used last and wrote the seed
    windowSession.writeTabSession({
      v: 3,
      tabId: 'tab-a',
      whoId: '12',
      who: 'sam',
      openApps: ['notes'],
      zOrder: ['notes'],
      focusedId: 'notes',
      windows: { notes: { id: 'notes', appId: 'notes', minimized: false } },
    });
    localStorage.setItem(WIN_SEED_KEY, TAB_B_SEED);
    // Notes loads slowly on this refresh: longer than the restore waits (its code is taken as loaded)
    KNOWN_APPS.notes = {
      ...origNotes,
      load: undefined,
      launch: () => new Promise((resolve) => (finishLoading = resolve)),
    };
  });

  afterEach(() => {
    KNOWN_APPS.notes = origNotes;
    windowSession.resetForTesting();
    setAuthProfileReady(null);
    setCurrentUser(null);
    vi.useRealTimers();
  });

  async function refreshWithALateWindow() {
    const restoring = restoreOpenWindowsState();
    await vi.advanceTimersByTimeAsync(3000); // past the restore's 2.5 s wait
    expect((await restoring).status).toBe('settled');
    expect(windowSession.isSettled()).toBe(true);
    expect(windowSession.isRestoring('notes')).toBe(true);
    // the window comes up now: it registers, and its own drawing saves the layout again
    const el = document.createElement('div');
    el.id = 'notes-window';
    document.body.appendChild(el);
    DockManager.register('notes', el, '#i-notes', 'Notes');
    saveOpenWindowsState();
    finishLoading();
    await vi.advanceTimersByTimeAsync(500);
  }

  it('keeps the other tab as the source until the person uses this one', async () => {
    await refreshWithALateWindow();

    expect(localStorage.getItem(WIN_SEED_KEY)).toBe(TAB_B_SEED);
    // this tab's own session is still kept up to date
    expect(windowSession.readTabSession()).toMatchObject({ tabId: 'tab-a', openApps: ['notes'] });
    window.dispatchEvent(new Event('pagehide')); // leaving it untouched changes nothing either
    expect(localStorage.getItem(WIN_SEED_KEY)).toBe(TAB_B_SEED);

    // the person clicks in tab A: what they change there is the layout a new tab starts from
    window.dispatchEvent(new Event('pointerdown'));
    saveOpenWindowsState();
    expect(windowSession.readWinSeed()).toMatchObject({ tabId: 'tab-a', openApps: ['notes'] });
  });

  it('counts a key press as using the tab', async () => {
    await refreshWithALateWindow();
    expect(localStorage.getItem(WIN_SEED_KEY)).toBe(TAB_B_SEED);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'n', bubbles: true }));
    saveOpenWindowsState();
    expect(windowSession.readWinSeed()?.tabId).toBe('tab-a');
  });
});
