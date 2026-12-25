import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import {
  DESKTOP_KEYS,
  OWNER_KEY,
  _resetDesktopSync,
  _setAtLoad,
  flushDesktopPrefs,
  followAccountDesktop,
  planDesktop,
} from '../account-desktop-prefs.js';
import { KibotoEventBus } from '../event-bus.js';

/** A browser's own storage, empty like a browser that never opened Kiboto. */
class FakeStorage {
  constructor(values = {}) {
    this.map = new Map(Object.entries(values));
  }
  get length() {
    return this.map.size;
  }
  key(i) {
    return [...this.map.keys()][i] ?? null;
  }
  getItem(k) {
    return this.map.has(k) ? this.map.get(k) : null;
  }
  setItem(k, v) {
    this.map.set(k, String(v));
  }
  removeItem(k) {
    this.map.delete(k);
  }
  clear() {
    this.map.clear();
  }
}

const PLACE = JSON.stringify({ weatherCity: 'Oslo', weatherLat: 59.91, weatherLon: 10.75, weatherCountry: 'NO' });
const ANNA = 'user-anna';
const BEN = 'user-ben';

let store;
let fetchMock;

function sent() {
  return fetchMock.mock.calls.map(([url, init]) => ({ url, body: JSON.parse(init.body) }));
}

beforeEach(() => {
  _resetDesktopSync();
  store = new FakeStorage();
  vi.stubGlobal('localStorage', store);
  fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200 });
  vi.stubGlobal('fetch', fetchMock);
  window.fetch = fetchMock;
});

afterEach(() => {
  _resetDesktopSync();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('the desktop follows the account (planDesktop)', () => {
  const base = { owner: null, userId: ANNA, atLoad: {}, pending: {} };

  it("puts the account's values into the browser and sends nothing the account has", () => {
    const plan = planDesktop({ kiboto_dock_size: 'large' }, { kiboto_dock_size: 'small' }, base);
    expect(plan).toEqual({ put: { kiboto_dock_size: 'large' }, drop: [], send: {} });
  });

  it('on the first sign-in after the update, uploads only what the browser held before this page wrote defaults', () => {
    const local = { kiboto_dock_size: 'large', kiboto_language: 'en' };
    const plan = planDesktop({}, local, { ...base, atLoad: { kiboto_dock_size: 'large' } });
    expect(plan.send).toEqual({ kiboto_dock_size: 'large' }); // kiboto_language was this page's default
    expect(plan.put).toEqual({});
  });

  it('never replaces an account value with what the browser has', () => {
    const plan = planDesktop(
      { kiboto_dock_size: 'small' },
      { kiboto_dock_size: 'large' },
      {
        ...base,
        atLoad: { kiboto_dock_size: 'large' },
      }
    );
    expect(plan.send).toEqual({});
    expect(plan.put).toEqual({ kiboto_dock_size: 'small' });
  });

  it("drops another person's settings and sends none of them", () => {
    const plan = planDesktop(
      { kiboto_glass_blur: '10' },
      { kiboto_dock_size: 'large', kiboto_glass_blur: '30' },
      {
        ...base,
        owner: BEN,
        atLoad: { kiboto_dock_size: 'large' },
      }
    );
    expect(plan).toEqual({ put: { kiboto_glass_blur: '10' }, drop: ['kiboto_dock_size'], send: {} });
  });

  it('keeps a change made on this page that is not saved yet', () => {
    const plan = planDesktop(
      { kiboto_dock_size: 'small' },
      { kiboto_dock_size: 'large' },
      {
        ...base,
        owner: ANNA,
        pending: { kiboto_dock_size: 'large' },
      }
    );
    expect(plan).toEqual({ put: {}, drop: [], send: { kiboto_dock_size: 'large' } });
  });
});

describe('signing in (followAccountDesktop)', () => {
  it('a new browser shows the weather place kept with the account', async () => {
    const applied = vi.fn();
    const off = KibotoEventBus.on('desktop-prefs:applied', applied);
    const changed = followAccountDesktop({ id: ANNA, preferences: { desktop: { kiboto_widgets_config: PLACE } } });
    off();
    expect(changed).toEqual(['kiboto_widgets_config']);
    expect(store.getItem(OWNER_KEY)).toBe(ANNA);
    expect(applied).toHaveBeenCalledWith({ keys: ['kiboto_widgets_config'] }, expect.anything());
    const { loadWidgetConfig } = await import('../components/widgets.js');
    const cfg = loadWidgetConfig();
    expect(cfg.weatherCity).toBe('Oslo');
    expect(cfg.weatherLat).toBe(59.91);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('waits for the full account read when the sign-in answer has no settings', () => {
    store.setItem('kiboto_dock_size', 'large');
    expect(followAccountDesktop({ id: ANNA, username: 'anna' })).toEqual([]);
    expect(store.getItem(OWNER_KEY)).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('the first browser to sign in after the update gives the account what it had', () => {
    store.setItem('kiboto_dock_size', 'large');
    store.setItem('kiboto_widgets_config', PLACE);
    store.setItem('kiboto_token', 'Dummy-Other-77'); // per device: never sent
    store.setItem('kiboto_window_bounds_v2', '{}');
    _setAtLoad({ kiboto_dock_size: 'large', kiboto_widgets_config: PLACE });
    store.setItem('kiboto_language', 'de'); // written by this page before sign-in: a default
    followAccountDesktop({ id: ANNA, preferences: {} });
    expect(sent()).toEqual([
      {
        url: '/api/auth/me/preferences?minimal=1',
        body: { desktop: { kiboto_widgets_config: PLACE, kiboto_dock_size: 'large' } },
      },
    ]);
  });

  it("another person signing in on the same browser doesn't see the last person's desktop", () => {
    store.setItem(OWNER_KEY, ANNA);
    store.setItem('kiboto_widgets_config', PLACE);
    store.setItem('kiboto_dock_size', 'large');
    store.setItem('kiboto_glass_blur', '30');
    _setAtLoad({ kiboto_widgets_config: PLACE, kiboto_dock_size: 'large', kiboto_glass_blur: '30' });
    const changed = followAccountDesktop({ id: BEN, preferences: { desktop: { kiboto_glass_blur: '8' } } });
    expect(store.getItem('kiboto_widgets_config')).toBeNull();
    expect(store.getItem('kiboto_dock_size')).toBeNull();
    expect(store.getItem('kiboto_glass_blur')).toBe('8');
    expect(store.getItem(OWNER_KEY)).toBe(BEN);
    expect(changed.sort()).toEqual(['kiboto_dock_size', 'kiboto_glass_blur', 'kiboto_widgets_config']);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('a change is sent about a second later, only the names that changed, and a removal as null', async () => {
    vi.useFakeTimers();
    followAccountDesktop({
      id: ANNA,
      preferences: { desktop: { kiboto_dock_size: 'small', kiboto_eco_mode: 'true' } },
    });
    store.setItem('kiboto_dock_size', 'large');
    store.removeItem('kiboto_eco_mode');
    store.setItem('kiboto_mobile_mode', '1'); // per device
    KibotoEventBus.emit('desktop-prefs:changed');
    vi.advanceTimersByTime(900);
    expect(fetchMock).not.toHaveBeenCalled();
    vi.advanceTimersByTime(200);
    expect(sent()).toEqual([
      {
        url: '/api/auth/me/preferences?minimal=1',
        body: { desktop: { kiboto_dock_size: 'large', kiboto_eco_mode: null } },
      },
    ]);
    await vi.runOnlyPendingTimersAsync();
    expect(fetchMock).toHaveBeenCalledTimes(1); // nothing left to send
  });

  it('a change written straight into storage is found by the regular look', async () => {
    vi.useFakeTimers();
    followAccountDesktop({ id: ANNA, preferences: { desktop: {} } });
    store.setItem('kiboto_collapsed_cards', '["ups"]');
    await vi.advanceTimersByTimeAsync(5200);
    expect(sent()).toEqual([
      { url: '/api/auth/me/preferences?minimal=1', body: { desktop: { kiboto_collapsed_cards: '["ups"]' } } },
    ]);
  });

  it('an account read while a change waits keeps the change (it is the newer choice)', () => {
    vi.useFakeTimers();
    followAccountDesktop({ id: ANNA, preferences: { desktop: { kiboto_dock_size: 'small' } } });
    store.setItem('kiboto_dock_size', 'large');
    followAccountDesktop({ id: ANNA, preferences: { desktop: { kiboto_dock_size: 'small' } } });
    expect(store.getItem('kiboto_dock_size')).toBe('large');
    expect(sent()).toEqual([
      { url: '/api/auth/me/preferences?minimal=1', body: { desktop: { kiboto_dock_size: 'large' } } },
    ]);
  });

  it("signing out stops sending, so the next person's account never gets them", async () => {
    vi.useFakeTimers();
    followAccountDesktop({ id: ANNA, preferences: { desktop: {} } });
    store.setItem('kiboto_dock_size', 'large');
    KibotoEventBus.emit('desktop-prefs:changed');
    followAccountDesktop(null);
    await vi.advanceTimersByTimeAsync(6000);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(await flushDesktopPrefs()).toBe(false);
  });

  it('flushes what waits before signing out', async () => {
    followAccountDesktop({ id: ANNA, preferences: { desktop: {} } });
    store.setItem('kiboto_screensaver_mode', 'stars');
    expect(await flushDesktopPrefs()).toBe(true);
    expect(sent()[0].body).toEqual({ desktop: { kiboto_screensaver_mode: 'stars' } });
  });

  it('a refused save is not tried again and again', async () => {
    vi.useFakeTimers();
    fetchMock.mockResolvedValue({ ok: false, status: 422 });
    followAccountDesktop({ id: ANNA, preferences: { desktop: {} } });
    store.setItem('kiboto_dock_size', 'large');
    await vi.advanceTimersByTimeAsync(20000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('a save that did not reach the server is tried again', async () => {
    vi.useFakeTimers();
    fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    followAccountDesktop({ id: ANNA, preferences: { desktop: {} } });
    store.setItem('kiboto_dock_size', 'large');
    await vi.advanceTimersByTimeAsync(11000);
    expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('keeps only the allowed names that the server keeps too', () => {
    expect(DESKTOP_KEYS).toContain('kiboto_widgets_config');
    for (const perDevice of ['kiboto_token', 'kiboto_signed_in', 'kiboto_mobile_mode', 'kiboto_window_bounds_v2']) {
      expect(DESKTOP_KEYS).not.toContain(perDevice);
    }
    followAccountDesktop({ id: ANNA, preferences: { desktop: { kiboto_token: 'Dummy-Other-77' } } });
    expect(store.getItem('kiboto_token')).toBeNull();
  });
});

describe('desktop icons from the account', () => {
  const ICONS = `
    <div id="desktop-icons-container">
      <div id="management-desktop-icon" class="chassis-hero-box"><div class="icon-text">Settings</div></div>
      <div id="fm-desktop-icon" class="chassis-hero-box"><div class="icon-text">Files</div></div>
    </div>`;

  it('are drawn inside a smaller window, and the spots the person chose are kept as chosen', async () => {
    document.body.innerHTML = ICONS;
    const far = { 'fm-desktop-icon': { left: 2400, top: 1300 } }; // placed on a large screen
    const { stampGrid } = await import('../components/dock/icon-grid.js');
    store.setItem('kiboto_desktop_icon_positions_v3', JSON.stringify(stampGrid({ ...far })));
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    initDraggableDesktopIcons();
    const el = document.getElementById('fm-desktop-icon');
    expect(parseInt(el.style.left, 10)).toBeLessThanOrEqual(window.innerWidth);
    expect(parseInt(el.style.top, 10)).toBeLessThanOrEqual(window.innerHeight);
    const kept = JSON.parse(store.getItem('kiboto_desktop_icon_positions_v3'));
    expect(kept['fm-desktop-icon']).toEqual({ left: 2400, top: 1300 });
    expect(kept['management-desktop-icon']).toEqual({ left: 24, top: 77 }); // a new icon takes its spot
  });

  it("move to the account's spots when the account is read after they were drawn", async () => {
    document.body.innerHTML = ICONS;
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    initDraggableDesktopIcons();
    const spots = { 'management-desktop-icon': { left: 24, top: 77 }, 'fm-desktop-icon': { left: 336, top: 189 } };
    const { stampGrid } = await import('../components/dock/icon-grid.js');
    followAccountDesktop({
      id: ANNA,
      preferences: { desktop: { kiboto_desktop_icon_positions_v3: JSON.stringify(stampGrid(spots)) } },
    });
    const el = document.getElementById('fm-desktop-icon');
    expect(el.style.left).toBe('336px');
    expect(el.style.top).toBe('189px');
  });
});
