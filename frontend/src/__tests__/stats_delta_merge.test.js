import { describe, it, expect, beforeEach, vi } from 'vitest';
import { state, mergeDockerTelemetry, mergeDiskTelemetry, mergeNestedStats, DOCKER_HISTORY_CAP } from '../state.js';
import { statsView } from '../components/dashboard.js';

const container = (id, extra = {}) => ({
  id,
  name: `app-${id}`,
  state: 'running',
  cpu_pct: 1,
  mem_used: 100,
  status: 'Up 3 hours',
  ...extra,
});

const disk = (dev, extra = {}) => ({
  dev,
  name: dev,
  temp: 36,
  active: false,
  standby: false,
  health: 'ok',
  role: 'data',
  ...extra,
});

const fullTick = () => ({
  cpu: { util: 5, temp: 40, model: 'Core', cores: 8 },
  mem: { pct: 30, used_gb: 12, total_gb: 40 },
  net: { rx: '0 B/s', tx: '0 B/s', rx_rate: 0, tx_rate: 0, iface: 'combined' },
  gpu: { present: true, model: 'Arc', util_pct: 10, inference_active: true },
  system: { hostname: 'nas', uptime_str: '2d', kernel: '6.12' },
  docker_state: { available: true, answering: true, as_of: 1000, stale: false },
  layout: { version: 1 },
  events: [{ ts: 1, msg: 'boot' }],
  disks: [disk('sda'), disk('sdb')],
  docker: [container('a'), container('b')],
});

describe('SSE live-stats deltas', () => {
  beforeEach(() => {
    state.latestStats = null;
  });

  it('mergeDockerTelemetry folds compact updates into the held list', () => {
    const current = { docker: [container('a'), container('b')] };
    const merged = mergeDockerTelemetry({ docker_tel: { a: { cpu_pct: 7.5 } } }, current);
    expect(merged.docker_tel).toBeUndefined();
    expect(merged.docker[0].cpu_pct).toBe(7.5);
    expect(merged.docker[0].name).toBe('app-a');
    expect(merged.docker[0].cpu_history).toBeUndefined();
    expect(merged.docker[1]).toBe(current.docker[1]);
    expect(merged.docker[0]).not.toBe(current.docker[0]);
  });

  it('mergeDockerTelemetry appends cpu_pct/mem_pct to history arrays and caps at 30 entries', () => {
    const fullHist = Array.from({ length: DOCKER_HISTORY_CAP }, (_, i) => i + 1);
    const current = {
      docker: [
        container('a', { cpu_history: fullHist, mem_history: [10, 20] }),
        container('b', { cpu_history: [], mem_history: [] }),
      ],
    };
    const merged = mergeDockerTelemetry(
      {
        docker_tel: {
          a: { cpu_pct: 99.5, mem_pct: 33.2 },
          b: { status: 'Up 4 hours' },
        },
      },
      current
    );
    expect(merged.docker[0].cpu_history).toHaveLength(DOCKER_HISTORY_CAP);
    expect(merged.docker[0].cpu_history[0]).toBe(2);
    expect(merged.docker[0].cpu_history[DOCKER_HISTORY_CAP - 1]).toBe(99.5);
    expect(merged.docker[0].mem_history).toEqual([10, 20, 33.2]);
    // Status-only update leaves history references intact
    expect(merged.docker[1].cpu_history).toBe(current.docker[1].cpu_history);
    expect(merged.docker[1].mem_history).toBe(current.docker[1].mem_history);
  });

  it('mergeDockerTelemetry leaves messages without docker_tel untouched', () => {
    const msg = { cpu: { util: 1 } };
    expect(mergeDockerTelemetry(msg, null)).toBe(msg);
  });

  it('mergeDiskTelemetry folds compact disk updates keyed by dev and preserves unchanged references', () => {
    const current = { disks: [disk('sda'), disk('sdb')] };
    const merged = mergeDiskTelemetry({ disks_tel: { sda: { active: true, temp: 39 } } }, current);
    expect(merged.disks_tel).toBeUndefined();
    expect(merged.disks[0]).toMatchObject({ dev: 'sda', active: true, temp: 39, role: 'data' });
    expect(merged.disks[1]).toBe(current.disks[1]);
    expect(merged.disks[0]).not.toBe(current.disks[0]);

    const standby = mergeDiskTelemetry(
      { disks_tel: { sda: { temp: null, standby: true, health: 'standby' } } },
      merged
    );
    expect(standby.disks[0]).toMatchObject({ dev: 'sda', temp: null, standby: true, health: 'standby' });
  });

  it('mergeNestedStats shallow-merges partial nested stat dicts on deltas and replaces on full snapshots', () => {
    state.setStats(fullTick());

    // Partial delta updates only cpu.util and clears gpu.inference_active without dropping static fields
    expect(state.setStats({ cpu: { util: 14 }, gpu: { inference_active: null }, net: { rx_rate: 1200 } })).toBe(true);
    expect(state.latestStats.cpu).toEqual({ util: 14, temp: 40, model: 'Core', cores: 8 });
    expect(state.latestStats.gpu).toEqual({ present: true, model: 'Arc', util_pct: 10, inference_active: null });
    expect(state.latestStats.net).toEqual({ rx: '0 B/s', tx: '0 B/s', rx_rate: 1200, tx_rate: 0, iface: 'combined' });

    // Identical partial delta produces no change event
    expect(state.setStats({ cpu: { util: 14 } })).toBe(false);

    // Full snapshot (with name + status + hardware) replaces nested dicts wholesale
    const snapshot = {
      name: 'nas',
      status: '2 OK',
      hardware: { has_lcd: false },
      cpu: { util: 2, temp: 35 },
      gpu: { present: false },
    };
    expect(mergeNestedStats(snapshot, state.latestStats)).toBe(snapshot);
    expect(state.setStats(snapshot)).toBe(true);
    expect(state.latestStats.cpu).toEqual({ util: 2, temp: 35 });
    expect(state.latestStats.gpu).toEqual({ present: false });
  });

  it('setStats keeps omitted keys and applies container and disk deltas', () => {
    state.setStats(fullTick());
    state.setStats({ cpu: { util: 9 } });
    state.setStats({ docker_tel: { b: { mem_used: 250, status: 'Up 4 hours' } } });
    state.setStats({ disks_tel: { sdb: { active: true, temp: 38 } } });

    expect(state.latestStats.cpu).toEqual({ util: 9, temp: 40, model: 'Core', cores: 8 });
    expect(state.latestStats.mem.pct).toBe(30);
    expect(state.latestStats.layout.version).toBe(1);
    expect(state.latestStats.docker_tel).toBeUndefined();
    expect(state.latestStats.disks_tel).toBeUndefined();
    expect(state.latestStats.docker[1]).toMatchObject({ id: 'b', mem_used: 250, status: 'Up 4 hours', name: 'app-b' });
    expect(state.latestStats.docker[0].mem_used).toBe(100);
    expect(state.latestStats.disks[1]).toMatchObject({ dev: 'sdb', active: true, temp: 38 });
    expect(state.latestStats.disks[0].active).toBe(false);
  });

  it('a full docker or disks list replaces the held list (structural change)', () => {
    state.setStats(fullTick());
    state.setStats({ docker: [container('c')], disks: [disk('nvme0n1')] });
    expect(state.latestStats.docker.map((c) => c.id)).toEqual(['c']);
    expect(state.latestStats.disks.map((d) => d.dev)).toEqual(['nvme0n1']);
  });

  it('statsView gives renderers full stats, with docker/events only when they changed', () => {
    state.setStats(fullTick());
    const raw = { cpu: { util: 9 } };
    state.setStats(raw);
    const view = statsView(raw);
    expect(view.cpu).toEqual({ util: 9, temp: 40, model: 'Core', cores: 8 });
    expect(view.mem.pct).toBe(30);
    expect(view.layout.version).toBe(1);
    expect('docker' in view).toBe(false);
    expect('events' in view).toBe(false);

    const telRaw = { docker_tel: { a: { cpu_pct: 3 } } };
    state.setStats(telRaw);
    const telView = statsView(telRaw);
    expect(telView.docker[0].cpu_pct).toBe(3);
    expect('events' in telView).toBe(false);
  });

  it('statsView passes a full polling payload through intact', () => {
    const full = fullTick();
    state.setStats(full);
    const view = statsView(full);
    expect(view.docker.length).toBe(2);
    expect(view.events.length).toBe(1);
  });
});

describe('main.js SSE v2 URL, hidden-tab tick guard, and LCD poll removal', () => {
  it('connects SSE with v=2, skips tick() when tab is hidden, and does not poll /api/lcd_status every 10s', async () => {
    vi.resetModules();
    vi.useFakeTimers();
    const sseUrls = [];
    class FakeEventSource {
      constructor(url) {
        this.url = url;
        sseUrls.push(url);
        this.close = vi.fn();
      }
    }
    vi.stubGlobal('EventSource', FakeEventSource);
    document.documentElement.className = 'has-auth-session';
    document.body.className = '';
    document.body.innerHTML =
      '<header class="suite-navbar"><span id="lcd-renderer-badge"></span>' +
      '<button id="topbar-security-pill" class="hidden"><span id="topbar-security-count"></span></button></header>' +
      '<div id="desktop-widgets-container"></div>' +
      '<div id="login-overlay"><input id="login-username"><input id="login-password"><button id="login-btn"></button></div>';

    const fetched = [];
    vi.spyOn(window, 'fetch').mockImplementation((url) => {
      const u = String(url);
      fetched.push(u);
      if (u.includes('/api/lcd_status')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ enabled: true, fb_present: true, active: true, fps: 5, power: true, screen_off: false }),
            {
              status: 200,
            }
          )
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ ok: true, files: [] }), { status: 200 }));
    });

    const origHidden = Object.getOwnPropertyDescriptor(document, 'hidden');
    let hidden = false;
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
    const addedDomListeners = [];
    const origAddDomListener = document.addEventListener.bind(document);
    vi.spyOn(document, 'addEventListener').mockImplementation((type, listener, opts) => {
      if (type === 'DOMContentLoaded') addedDomListeners.push([type, listener, opts]);
      return origAddDomListener(type, listener, opts);
    });

    try {
      const { auth } = await import('../api.js');
      const { setCurrentUser } = await import('../components/session.js');
      const mainMod = await import('../main.js');
      const { KibotoEventBus } = await import('../event-bus.js');

      auth.setToken('tok-v2');
      setCurrentUser({
        username: 'admin',
        role_id: 'admin',
        is_admin: true,
        scopes: ['system:config', 'hardware:read'],
      });
      document.dispatchEvent(new Event('DOMContentLoaded'));
      await vi.advanceTimersByTimeAsync(100);

      // SSE URL requests protocol v2
      expect(sseUrls.length).toBeGreaterThanOrEqual(1);
      expect(sseUrls[sseUrls.length - 1]).toContain('v=2');

      // Initial boot fetched /api/lcd_status once; advancing 35s must NOT trigger periodic 10s polls
      const lcdBefore = fetched.filter((u) => u.includes('/api/lcd_status')).length;
      expect(lcdBefore).toBe(1);
      await vi.advanceTimersByTimeAsync(35000);
      const lcdAfter = fetched.filter((u) => u.includes('/api/lcd_status')).length;
      expect(lcdAfter).toBe(lcdBefore);

      // SSE lcd.asleep transition updates the header badge without polling
      const badge = document.getElementById('lcd-renderer-badge');
      KibotoEventBus.emit('stats:updated', { lcd: { asleep: true } });
      await vi.advanceTimersByTimeAsync(20);
      expect(badge.className).toContain('lcd-status-disabled');
      KibotoEventBus.emit('stats:updated', { lcd: { asleep: false } });
      await vi.advanceTimersByTimeAsync(20);
      expect(badge.className).toContain('lcd-status-active');

      // Hidden tab guards fallback tick() from polling /api/stats
      hidden = true;
      const statsBefore = fetched.filter((u) => u.includes('/api/stats')).length;
      await mainMod.tick();
      expect(fetched.filter((u) => u.includes('/api/stats')).length).toBe(statsBefore);

      mainMod.stopSSE();
      auth.clearToken();
    } finally {
      for (const [type, listener, opts] of addedDomListeners) {
        document.removeEventListener(type, listener, opts);
      }
      if (origHidden) Object.defineProperty(document, 'hidden', origHidden);
      else delete document.hidden;
      vi.useRealTimers();
      vi.restoreAllMocks();
    }
  });

  it('clears LCD: SCREEN OFF immediately on wake after booting asleep and refreshes /api/lcd_status once', async () => {
    vi.resetModules();
    vi.useFakeTimers();
    class FakeEventSource {
      constructor(url) {
        this.url = url;
        this.close = vi.fn();
      }
    }
    vi.stubGlobal('EventSource', FakeEventSource);
    document.documentElement.className = 'has-auth-session';
    document.body.className = '';
    document.body.innerHTML =
      '<header class="suite-navbar"><span id="lcd-renderer-badge"></span>' +
      '<button id="topbar-security-pill" class="hidden"><span id="topbar-security-count"></span></button></header>' +
      '<div id="desktop-widgets-container"></div>' +
      '<div id="login-overlay"><input id="login-username"><input id="login-password"><button id="login-btn"></button></div>';

    let lcdFetchCount = 0;
    let useDeferredWake = false;
    let resolveWakeFetch;
    const wakeFetchPromise = new Promise((resolve) => {
      resolveWakeFetch = resolve;
    });
    vi.spyOn(window, 'fetch').mockImplementation((url) => {
      const u = String(url);
      if (u.includes('/api/lcd_status')) {
        lcdFetchCount += 1;
        if (useDeferredWake) {
          useDeferredWake = false;
          return wakeFetchPromise;
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ enabled: true, fb_present: true, active: true, fps: 5, power: true, screen_off: true }),
            { status: 200 }
          )
        );
      }
      if (u.includes('/api/auth/me')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              username: 'admin',
              role_id: 'admin',
              is_admin: true,
              scopes: ['system:config', 'hardware:read'],
            }),
            { status: 200 }
          )
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ ok: true, files: [] }), { status: 200 }));
    });

    const addedDomListeners = [];
    const origAddDomListener = document.addEventListener.bind(document);
    vi.spyOn(document, 'addEventListener').mockImplementation((type, listener, opts) => {
      if (type === 'DOMContentLoaded') addedDomListeners.push([type, listener, opts]);
      return origAddDomListener(type, listener, opts);
    });

    try {
      const { auth } = await import('../api.js');
      const { setCurrentUser } = await import('../components/session.js');
      const mainMod = await import('../main.js');
      const { KibotoEventBus } = await import('../event-bus.js');

      auth.setToken('tok-wake');
      setCurrentUser({
        username: 'admin',
        role_id: 'admin',
        is_admin: true,
        scopes: ['system:config', 'hardware:read'],
      });
      document.dispatchEvent(new Event('DOMContentLoaded'));
      await vi.advanceTimersByTimeAsync(100);

      const badge = document.getElementById('lcd-renderer-badge');
      expect(lcdFetchCount).toBe(1);
      expect(badge.className).toContain('lcd-status-disabled');

      // Still asleep in SSE: no redundant transition or fetch
      KibotoEventBus.emit('stats:updated', { lcd: { asleep: true } });
      await vi.advanceTimersByTimeAsync(20);
      expect(lcdFetchCount).toBe(1);
      expect(badge.className).toContain('lcd-status-disabled');

      // Wake transition: clears SCREEN OFF immediately before /api/lcd_status resolves, and triggers 1 refresh
      useDeferredWake = true;
      KibotoEventBus.emit('stats:updated', { lcd: { asleep: false } });
      await vi.advanceTimersByTimeAsync(20);
      expect(badge.className).toContain('lcd-status-active');
      expect(lcdFetchCount).toBe(2);

      // Wake refresh completes with exact active/power/screen_off/fps state
      resolveWakeFetch(
        new Response(
          JSON.stringify({ enabled: true, fb_present: true, active: true, fps: 6, power: true, screen_off: false }),
          { status: 200 }
        )
      );
      await vi.advanceTimersByTimeAsync(20);
      expect(badge.className).toContain('lcd-status-active');
      expect(badge.textContent).toContain('6');

      // Subsequent awake frames do not trigger duplicate /api/lcd_status fetches
      KibotoEventBus.emit('stats:updated', { lcd: { asleep: false } });
      await vi.advanceTimersByTimeAsync(20);
      expect(lcdFetchCount).toBe(2);

      mainMod.stopSSE();
      auth.clearToken();
    } finally {
      for (const [type, listener, opts] of addedDomListeners) {
        document.removeEventListener(type, listener, opts);
      }
      vi.useRealTimers();
      vi.restoreAllMocks();
    }
  });

  it('discards a stale in-flight wake /api/lcd_status response if LCD goes back to sleep first', async () => {
    vi.resetModules();
    vi.useFakeTimers();
    class FakeEventSource {
      constructor(url) {
        this.url = url;
        this.close = vi.fn();
      }
    }
    vi.stubGlobal('EventSource', FakeEventSource);
    document.documentElement.className = 'has-auth-session';
    document.body.className = '';
    document.body.innerHTML =
      '<header class="suite-navbar"><span id="lcd-renderer-badge"></span>' +
      '<button id="topbar-security-pill" class="hidden"><span id="topbar-security-count"></span></button></header>' +
      '<div id="desktop-widgets-container"></div>' +
      '<div id="login-overlay"><input id="login-username"><input id="login-password"><button id="login-btn"></button></div>';

    let lcdFetchCount = 0;
    let resolveStaleWake;
    const staleWakePromise = new Promise((resolve) => {
      resolveStaleWake = resolve;
    });
    vi.spyOn(window, 'fetch').mockImplementation((url) => {
      const u = String(url);
      if (u.includes('/api/lcd_status')) {
        lcdFetchCount += 1;
        if (lcdFetchCount === 1) {
          return Promise.resolve(
            new Response(
              JSON.stringify({ enabled: true, fb_present: true, active: true, fps: 5, power: true, screen_off: true }),
              { status: 200 }
            )
          );
        }
        if (lcdFetchCount === 2) {
          return staleWakePromise;
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ enabled: true, fb_present: true, active: true, fps: 7, power: true, screen_off: false }),
            { status: 200 }
          )
        );
      }
      if (u.includes('/api/auth/me')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              username: 'admin',
              role_id: 'admin',
              is_admin: true,
              scopes: ['system:config', 'hardware:read'],
            }),
            { status: 200 }
          )
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ ok: true, files: [] }), { status: 200 }));
    });

    const addedDomListeners = [];
    const origAddDomListener = document.addEventListener.bind(document);
    vi.spyOn(document, 'addEventListener').mockImplementation((type, listener, opts) => {
      if (type === 'DOMContentLoaded') addedDomListeners.push([type, listener, opts]);
      return origAddDomListener(type, listener, opts);
    });

    try {
      const { auth } = await import('../api.js');
      const { setCurrentUser } = await import('../components/session.js');
      const mainMod = await import('../main.js');
      const { KibotoEventBus } = await import('../event-bus.js');

      auth.setToken('tok-race');
      setCurrentUser({
        username: 'admin',
        role_id: 'admin',
        is_admin: true,
        scopes: ['system:config', 'hardware:read'],
      });
      document.dispatchEvent(new Event('DOMContentLoaded'));
      await vi.advanceTimersByTimeAsync(100);

      const badge = document.getElementById('lcd-renderer-badge');
      expect(lcdFetchCount).toBe(1);
      expect(badge.className).toContain('lcd-status-disabled');

      // Wake starts /api/lcd_status refresh (#2)
      KibotoEventBus.emit('stats:updated', { lcd: { asleep: false } });
      await vi.advanceTimersByTimeAsync(20);
      expect(lcdFetchCount).toBe(2);
      expect(badge.className).toContain('lcd-status-active');

      // LCD goes back to sleep while wake refresh #2 is still in flight
      KibotoEventBus.emit('stats:updated', { lcd: { asleep: true } });
      await vi.advanceTimersByTimeAsync(20);
      expect(badge.className).toContain('lcd-status-disabled');

      // Stale wake response (#2) resolves late: must be ignored so badge stays SCREEN OFF
      resolveStaleWake(
        new Response(
          JSON.stringify({ enabled: true, fb_present: true, active: true, fps: 6, power: true, screen_off: false }),
          { status: 200 }
        )
      );
      await vi.advanceTimersByTimeAsync(20);
      expect(badge.className).toContain('lcd-status-disabled');
      expect(badge.textContent).not.toContain('6');

      // Next real wake still transitions cleanly and refreshes (#3)
      KibotoEventBus.emit('stats:updated', { lcd: { asleep: false } });
      await vi.advanceTimersByTimeAsync(20);
      expect(lcdFetchCount).toBe(3);
      expect(badge.className).toContain('lcd-status-active');
      expect(badge.textContent).toContain('7');

      mainMod.stopSSE();
      auth.clearToken();
    } finally {
      for (const [type, listener, opts] of addedDomListeners) {
        document.removeEventListener(type, listener, opts);
      }
      vi.useRealTimers();
      vi.restoreAllMocks();
    }
  });
});

describe('phone-shell net rate compatibility', () => {
  it('renders rx_rate/tx_rate when rx_bytes_sec/tx_bytes_sec are omitted on SSE v2', async () => {
    const { updateStatus } = await import('../components/phone-shell.js');
    const box = document.createElement('div');
    box.innerHTML = '<span data-phone-stat="net"></span>';
    updateStatus({ net: { rx_rate: 2097152, tx_rate: 4096 } }, box);
    const text = box.querySelector('[data-phone-stat="net"]').textContent;
    expect(text).toContain('MB/s');
    expect(text).toContain('KB/s');
  });
});

describe('state.setStats disks_tel throughput/status & net.interfaces_tel merging', () => {
  it('merges extended disks_tel throughput and status fields without cloning untouched disks', () => {
    state.latestStats = null;
    state.setStats({
      name: 'nas',
      status: '2 OK',
      hardware: {},
      disks: [
        {
          dev: 'sda',
          temp: 35,
          active: false,
          read_bytes_sec: 0,
          write_bytes_sec: 0,
          read_kbps: 0,
          write_kbps: 0,
          status: 'idle',
        },
        {
          dev: 'sdb',
          temp: 32,
          active: false,
          read_bytes_sec: 0,
          write_bytes_sec: 0,
          read_kbps: 0,
          write_kbps: 0,
          status: 'standby',
        },
      ],
    });
    const untouchedBefore = state.latestStats.disks[1];

    const changed = state.setStats({
      disks_tel: {
        sda: { read_bytes_sec: 2048000, write_bytes_sec: 512000, read_kbps: 2000, write_kbps: 500, status: 'active' },
      },
    });
    expect(changed).toBe(true);
    expect(state.latestStats.disks[0]).toMatchObject({
      dev: 'sda',
      temp: 35,
      read_bytes_sec: 2048000,
      write_bytes_sec: 512000,
      read_kbps: 2000,
      write_kbps: 500,
      status: 'active',
    });
    expect(state.latestStats.disks[1]).toBe(untouchedBefore);
  });

  it('merges net.interfaces_tel into dict-shaped net.interfaces and strips interfaces_tel', () => {
    state.latestStats = null;
    state.setStats({
      name: 'nas',
      status: 'ok',
      hardware: {},
      net: {
        rx: '0 B/s',
        tx: '0 B/s',
        rx_rate: 0,
        tx_rate: 0,
        interfaces: {
          eth0: {
            rx: '0 B/s',
            tx: '0 B/s',
            rx_bytes: 100,
            tx_bytes: 200,
            rx_rate: 0,
            tx_rate: 0,
            operstate: 'up',
            link_speed_mbps: 2500,
          },
          br0: {
            rx: '0 B/s',
            tx: '0 B/s',
            rx_bytes: 300,
            tx_bytes: 400,
            rx_rate: 0,
            tx_rate: 0,
            operstate: 'up',
            link_speed_mbps: 2500,
          },
        },
      },
    });
    const br0Before = state.latestStats.net.interfaces.br0;

    const changed = state.setStats({
      net: {
        rx: '1.0 MB/s',
        rx_rate: 1048576,
        interfaces_tel: {
          eth0: { rx: '1.0 MB/s', rx_bytes: 1048676, rx_rate: 1048576 },
        },
      },
    });
    expect(changed).toBe(true);
    expect(state.latestStats.net.interfaces_tel).toBeUndefined();
    expect(state.latestStats.net.interfaces.eth0).toEqual({
      rx: '1.0 MB/s',
      tx: '0 B/s',
      rx_bytes: 1048676,
      tx_bytes: 200,
      rx_rate: 1048576,
      tx_rate: 0,
      operstate: 'up',
      link_speed_mbps: 2500,
    });
    expect(state.latestStats.net.interfaces.br0).toBe(br0Before);
  });

  it('merges net.interfaces_tel into array-shaped net.interfaces keyed by name or iface', () => {
    state.latestStats = null;
    state.setStats({
      name: 'nas',
      status: 'ok',
      hardware: {},
      net: {
        rx: '0 B/s',
        interfaces: [
          { name: 'eth0', mac: 'aa:bb:cc:dd:ee:01', mtu: 1500, rx_bytes_sec: 0, rx_bytes: 10 },
          { iface: 'eth1', mac: 'aa:bb:cc:dd:ee:02', mtu: 1500, rx_bytes_sec: 0, rx_bytes: 20 },
        ],
      },
    });
    const eth0Before = state.latestStats.net.interfaces[0];

    const changed = state.setStats({
      net: {
        interfaces_tel: {
          eth1: { rx_bytes_sec: 4096, rx_bytes: 8212 },
        },
      },
    });
    expect(changed).toBe(true);
    expect(state.latestStats.net.interfaces_tel).toBeUndefined();
    expect(state.latestStats.net.interfaces[0]).toBe(eth0Before);
    expect(state.latestStats.net.interfaces[1]).toEqual({
      iface: 'eth1',
      mac: 'aa:bb:cc:dd:ee:02',
      mtu: 1500,
      rx_bytes_sec: 4096,
      rx_bytes: 8212,
    });
  });

  it('strips interfaces_tel even when null or non-object', () => {
    state.latestStats = null;
    state.setStats({
      name: 'nas',
      status: 'ok',
      hardware: {},
      net: { rx: '0 B/s', interfaces: { eth0: { rx: '0 B/s' } } },
    });
    state.setStats({ net: { rx: '1 B/s', interfaces_tel: null } });
    expect('interfaces_tel' in state.latestStats.net).toBe(false);
    expect(state.latestStats.net.rx).toBe('1 B/s');
  });
});
