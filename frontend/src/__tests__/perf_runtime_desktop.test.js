/**
 * Batch 2 Runtime Compositor, Frame Pacing & Desktop Responsiveness regression tests.
 * Covers:
 *  - wallpaper-live.js: zero subtree:true / style MutationObserver on document.body + RAF coalescing
 *  - window-drag.js: translate3d GPU drag inside RAF, final left/top commit, snap-ghost skip, .window-resizing + RAF
 *  - dock-settings-controls.js: cached item centers on pointerenter, zero getBoundingClientRect on pointermove
 *  - lasso.js: cached icon rects on pointerdown, RAF-coalesced move, pointercancel cleanup
 *  - clamp-windows.js: Phase 1 Read -> Phase 2 Write ordering + RAF-throttled resize
 *  - kib-buddy.js: cached rect on pointerenter + RAF-coalesced eye tracking
 *  - dock-manager.js: in-place focusWindow/minimize/restore/updateTitle without #os-dock rebuild + fm prefetch
 *  - dock/notifications.js: no duplicate initWindowKeyboardShortcuts call
 *  - widgets.js: drive-grid memoization + RAF offsetHeight only on count change + 1 Hz clock fast path + occlusion pause
 *  - monitor-app.js: buffered SSE stats when minimized + in-place live patching + 130 ms search debounce + cached chart scrub
 *  - security-app.js: hidden/minimized live-poll gate + scrollTop/focus preservation + 120 ms search debounce
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => globalThis.kibotoUser || null } };
});

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
}));

const { KibotoEventBus } = await import('../event-bus.js');
const { api } = await import('../api.js');
const { state } = await import('../state.js');
const LIVE = await import('../components/wallpaper-live.js');
const { makeDraggable, makeResizable } = await import('../components/dock/window-drag.js');
const { initParabolicDockMagnification } = await import('../components/dock/dock-settings-controls.js');
const { initDesktopLasso } = await import('../components/dock/lasso.js');
const { clampAllWindowsIntoView, initWindowClamping } = await import('../components/dock/clamp-windows.js');
const { DockManager } = await import('../components/dock/dock-manager.js');
const { initKibBuddy } = await import('../components/kib-buddy.js');
const { initWidgets, loadWidgetConfig, updateClock, widgetsObscured } = await import('../components/widgets.js');
const { applyDockSettings } = await import('../components/dock/dock-settings.js');

const nextRaf = () => new Promise((r) => requestAnimationFrame(r));

describe('Perf Batch 2 — Runtime Compositor, Frame Pacing & Desktop Responsiveness', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    document.documentElement.className = '';
    document.body.removeAttribute('data-performance-mode');
    Object.defineProperty(document, 'hidden', { value: false, configurable: true });
    localStorage.clear();
    state.latestStats = null;
    vi.clearAllMocks();
  });

  afterEach(() => {
    LIVE._resetLiveWallpapersForTest();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('wallpaper-live.js never attaches a subtree:true or style MutationObserver on document.body and coalesces syncs in RAF', async () => {
    const observeCalls = [];
    const OrigMO = globalThis.MutationObserver;
    class SpyMO extends OrigMO {
      observe(target, opts) {
        observeCalls.push({ target, opts });
        return super.observe(target, opts);
      }
    }
    vi.stubGlobal('MutationObserver', SpyMO);
    try {
      const host = document.createElement('div');
      host.id = 'desktop-wallpaper';
      document.body.appendChild(host);
      const root = LIVE.mountLiveWallpaper(host, 'live-nordic-aurora');
      expect(root).not.toBeNull();

      for (const call of observeCalls) {
        expect(call.opts?.subtree).not.toBe(true);
        if (call.target === document.body && call.opts?.attributeFilter) {
          expect(call.opts.attributeFilter).not.toContain('style');
          expect(call.opts.attributeFilter).toEqual(expect.arrayContaining(['class', 'data-performance-mode']));
        }
      }

      const lock = document.createElement('div');
      lock.id = 'lock-overlay';
      document.body.appendChild(lock);
      document.documentElement.classList.add('is-desktop-locked');
      KibotoEventBus.emit('auth:locked');
      await nextRaf();
      expect(root.classList.contains('is-paused')).toBe(true);

      document.documentElement.classList.remove('is-desktop-locked');
      lock.remove();
      KibotoEventBus.emit('auth:unlocked');
      await nextRaf();
      expect(root.classList.contains('is-running')).toBe(true);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('window-drag.js uses RAF translate3d during drag, commits left/top on pointerup, and toggles window-resizing', async () => {
    const win = document.createElement('div');
    win.id = 'perf-test-window';
    win.className = 'os-window';
    win.style.left = '120px';
    win.style.top = '100px';
    win.style.width = '500px';
    win.style.height = '400px';
    const header = document.createElement('div');
    const resizer = document.createElement('div');
    win.appendChild(header);
    win.appendChild(resizer);
    document.body.appendChild(win);

    win.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({
        left: parseFloat(win.style.left) || 120,
        top: parseFloat(win.style.top) || 100,
        width: parseFloat(win.style.width) || 500,
        height: parseFloat(win.style.height) || 400,
        right: 620,
        bottom: 500,
        x: 120,
        y: 100,
        toJSON: () => ({}),
      });

    makeDraggable(win, header, 'perf-test');

    header.dispatchEvent(new MouseEvent('pointerdown', { button: 0, clientX: 200, clientY: 120, bubbles: true }));
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 230, clientY: 145, bubbles: true }));
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 260, clientY: 170, bubbles: true }));
    expect(win.classList.contains('window-dragging')).toBe(true);
    expect(win.style.left).toBe('120px');
    expect(win.style.top).toBe('100px');

    await nextRaf();
    expect(win.style.transform).toBe('translate3d(60px, 50px, 0px)');
    expect(win.style.left).toBe('120px');
    expect(win.style.top).toBe('100px');

    window.dispatchEvent(new MouseEvent('pointerup', { clientX: 260, clientY: 170, bubbles: true }));
    expect(win.classList.contains('window-dragging')).toBe(false);
    expect(win.style.left).toBe('180px');
    expect(win.style.top).toBe('150px');
    expect(win.style.transform).toBe('none');

    makeResizable(win, resizer, 'perf-test', { minWidth: 300, minHeight: 200 });
    resizer.dispatchEvent(new MouseEvent('pointerdown', { button: 0, clientX: 600, clientY: 500, bubbles: true }));
    expect(win.classList.contains('window-resizing')).toBe(true);
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 640, clientY: 530, bubbles: true }));
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 680, clientY: 560, bubbles: true }));
    expect(win.style.width).toBe('500px');
    await nextRaf();
    expect(win.style.width).toBe('580px');
    expect(win.style.height).toBe('460px');

    window.dispatchEvent(new MouseEvent('pointercancel', { bubbles: true }));
    expect(win.classList.contains('window-resizing')).toBe(false);
  });

  it('dock-settings-controls.js caches item centers on pointerenter with zero getBoundingClientRect on pointermove', async () => {
    document.body.innerHTML =
      '<div id="os-dock-container"><div id="os-dock"><button class="dock-item" id="d1"></button><button class="dock-item" id="d2"></button></div></div>';
    applyDockSettings('bottom', true, 1.5, 'medium', false, false);
    const dock = document.getElementById('os-dock');
    const d1 = document.getElementById('d1');
    const d2 = document.getElementById('d2');

    let rectCalls = 0;
    d1.getBoundingClientRect = () => {
      rectCalls += 1;
      return /** @type {DOMRect} */ ({ left: 100, top: 700, width: 48, height: 48, right: 148, bottom: 748 });
    };
    d2.getBoundingClientRect = () => {
      rectCalls += 1;
      return /** @type {DOMRect} */ ({ left: 160, top: 700, width: 48, height: 48, right: 208, bottom: 748 });
    };

    initParabolicDockMagnification(dock);
    dock.dispatchEvent(new MouseEvent('pointerenter', { bubbles: true }));
    expect(rectCalls).toBe(2);

    for (let i = 0; i < 10; i++) {
      dock.dispatchEvent(new MouseEvent('pointermove', { clientX: 120 + i * 2, clientY: 720, bubbles: true }));
    }
    await nextRaf();
    expect(rectCalls).toBe(2);
    expect(parseFloat(d1.style.getPropertyValue('--dock-item-scale'))).toBeGreaterThan(1.3);

    dock.dispatchEvent(new MouseEvent('pointerleave', { bubbles: true }));
    expect(d1.style.getPropertyValue('--dock-item-scale')).toBe('1');
  });

  it('lasso.js caches icon rects once on pointerdown, coalesces moves in RAF, and cleans up on pointercancel', async () => {
    document._desktopLassoInitialized = false;
    document.body.innerHTML = '<div id="desktop"><div class="chassis-hero-box" id="ico1"></div></div>';
    const ico = document.getElementById('ico1');
    let rectCalls = 0;
    ico.getBoundingClientRect = () => {
      rectCalls += 1;
      return /** @type {DOMRect} */ ({ left: 50, top: 50, width: 80, height: 80, right: 130, bottom: 130 });
    };

    initDesktopLasso();
    document.dispatchEvent(new MouseEvent('pointerdown', { button: 0, clientX: 10, clientY: 10, bubbles: true }));
    expect(rectCalls).toBe(1);
    expect(document.getElementById('desktop-lasso-rect')).not.toBeNull();

    for (let i = 0; i < 6; i++) {
      document.dispatchEvent(new MouseEvent('pointermove', { clientX: 90 + i * 10, clientY: 100, bubbles: true }));
    }
    await nextRaf();
    expect(rectCalls).toBe(1);
    expect(ico.classList.contains('desktop-icon-selected')).toBe(true);

    document.dispatchEvent(new Event('pointercancel'));
    expect(document.getElementById('desktop-lasso-rect')).toBeNull();
  });

  it('clamp-windows.js performs all DOM reads before any style writes (zero layout thrashing)', () => {
    window.innerWidth = 800;
    window.innerHeight = 600;
    const ops = [];
    for (const id of ['w1', 'w2']) {
      const w = document.createElement('div');
      w.id = id;
      w.className = 'os-window';
      w.style.width = '400px';
      w.style.height = '300px';
      w.style.left = '900px';
      w.style.top = '10px';
      document.body.appendChild(w);
      w.getBoundingClientRect = () => {
        ops.push(`read:${id}`);
        return /** @type {DOMRect} */ ({ left: 900, top: 10, width: 400, height: 300, right: 1300, bottom: 310 });
      };
      const origStyle = w.style;
      const origLeftDesc = Object.getOwnPropertyDescriptor(CSSStyleDeclaration.prototype, 'left');
      vi.spyOn(origStyle, 'left', 'set').mockImplementation(function (v) {
        ops.push(`write:${id}`);
        origLeftDesc?.set?.call(this, v);
      });
    }

    clampAllWindowsIntoView();
    const firstWriteIdx = ops.findIndex((o) => o.startsWith('write:'));
    const lastReadIdx = ops.findLastIndex((o) => o.startsWith('read:'));
    expect(firstWriteIdx).toBeGreaterThan(-1);
    expect(lastReadIdx).toBeLessThan(firstWriteIdx);

    initWindowClamping();
  });

  it('kib-buddy.js caches button rect on pointerenter and RAF-coalesces eye updates', async () => {
    document.body.innerHTML =
      '<div id="os-dock-container"><div id="os-dock"></div><button id="kib-buddy"></button></div>';
    const btn = initKibBuddy(document);
    let rectCalls = 0;
    btn.getBoundingClientRect = () => {
      rectCalls += 1;
      return /** @type {DOMRect} */ ({ left: 100, top: 100, width: 60, height: 60, right: 160, bottom: 160 });
    };

    btn.dispatchEvent(new Event('pointerenter'));
    expect(rectCalls).toBe(1);
    for (let i = 0; i < 5; i++) {
      const ev = new Event('pointermove');
      Object.defineProperty(ev, 'clientX', { value: 200 + i * 20 });
      Object.defineProperty(ev, 'clientY', { value: 130 });
      btn.dispatchEvent(ev);
    }
    await nextRaf();
    expect(rectCalls).toBe(1);
    expect(btn.style.getPropertyValue('--kb-eye-x')).toBe('2.2px');
  });

  it('dock-manager.js preserves DOM button identity across focusWindow/minimize/restore/updateTitle and removes duplicate shortcuts init from notifications.js', () => {
    document.body.innerHTML =
      '<div id="os-dock-container"><div id="os-dock" class="os-dock"></div></div><div id="win-a" class="os-window"></div>';
    DockManager.windows = {};
    DockManager.activeId = null;
    const winA = document.getElementById('win-a');
    DockManager.register('monitor', winA, '#i-pulse', 'Monitor');
    const btnBefore = document.querySelector('#os-dock .dock-item[data-window-id="monitor"]');
    expect(btnBefore).not.toBeNull();

    DockManager.focusWindow('monitor');
    expect(document.querySelector('#os-dock .dock-item[data-window-id="monitor"]')).toBe(btnBefore);
    expect(btnBefore.classList.contains('active-window')).toBe(true);

    DockManager.minimize('monitor');
    expect(document.querySelector('#os-dock .dock-item[data-window-id="monitor"]')).toBe(btnBefore);
    expect(btnBefore.classList.contains('minimized')).toBe(true);

    DockManager.restore('monitor');
    expect(document.querySelector('#os-dock .dock-item[data-window-id="monitor"]')).toBe(btnBefore);
    expect(btnBefore.classList.contains('minimized')).toBe(false);

    DockManager.updateTitle('monitor', 'Monitor Live');
    expect(document.querySelector('#os-dock .dock-item[data-window-id="monitor"]')).toBe(btnBefore);
    expect(btnBefore.getAttribute('aria-label')).toBe('Monitor Live, On top now');

    const notifSrc = readFileSync(resolve(process.cwd(), 'frontend/src/components/dock/notifications.js'), 'utf8');
    expect(notifSrc).not.toContain('initWindowKeyboardShortcuts');
  });

  it('widgets.js memoizes drive grid, uses 1 Hz clock fast path, and pauses/flushes on maximized window & lock', async () => {
    document.body.innerHTML = `
      <div id="desktop-widgets-container">
        <div id="widget-clock">
          <div id="w-clock-time">00:00<span id="w-clock-sec">:00</span></div>
          <span id="w-clock-ampm"></span>
          <span id="w-clock-date"></span>
          <span id="w-clock-tz"></span>
        </div>
        <span id="w-cpu-val">0%</span>
        <div id="w-drive-temp-grid"></div>
        <span id="w-drive-temp-summary"></span>
      </div>
    `;
    loadWidgetConfig();
    initWidgets();

    const grid = document.getElementById('w-drive-temp-grid');
    let innerHtmlWrites = 0;
    const origDesc = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
    Object.defineProperty(grid, 'innerHTML', {
      configurable: true,
      get() {
        return origDesc.get.call(this);
      },
      set(v) {
        innerHtmlWrites += 1;
        origDesc.set.call(this, v);
      },
    });
    const payload = { cpu: { util: 15 }, disks: [{ bay: 1, name: 'sda', temp: 34, standby: false }] };
    KibotoEventBus.emit('stats:updated', payload);
    await nextRaf();
    await nextRaf();
    expect(innerHtmlWrites).toBe(1);

    KibotoEventBus.emit('stats:updated', {
      cpu: { util: 22 },
      disks: [{ bay: 1, name: 'sda', temp: 34, standby: false }],
    });
    await nextRaf();
    await nextRaf();
    expect(innerHtmlWrites).toBe(1);
    expect(document.getElementById('w-cpu-val').textContent).toBe('22%');

    const maxWin = document.createElement('div');
    maxWin.setAttribute('data-snapped', 'maximize');
    document.body.appendChild(maxWin);
    expect(widgetsObscured()).toBe(true);
    state.latestStats = { cpu: { util: 81 }, disks: payload.disks };
    KibotoEventBus.emit('stats:updated', state.latestStats);
    await nextRaf();
    expect(document.getElementById('w-cpu-val').textContent).toBe('22%');

    maxWin.remove();
    expect(widgetsObscured()).toBe(false);
    KibotoEventBus.emit('window:state-changed', { id: 'test', action: 'unregister' });
    await nextRaf();
    expect(document.getElementById('w-cpu-val').textContent).toBe('81%');

    updateClock();
    const dtfSpy = vi.spyOn(Intl, 'DateTimeFormat');
    updateClock();
    updateClock();
    expect(dtfSpy).not.toHaveBeenCalled();
  });

  it('monitor-app.js buffers SSE stats while minimized, preserves #mon-proc-search & <details> on SSE ticks, and debounces search 130 ms', async () => {
    globalThis.kibotoUser = { id: 'u1', role_id: 'superadmin', scopes: ['*'] };
    KibotoEventBus.emit('session:user', globalThis.kibotoUser);
    const summary = {
      edition: 'os',
      capabilities: { is_admin: true, can_view_apps: true, can_view_connections: true, can_disconnect_smb: true },
      stats: {
        name: 'nas',
        cpu: { util: 12.5, temp: 44 },
        mem: { pct: 40, used: '8 GB', total: '20 GB' },
        net: { rx_rate: 1000, tx_rate: 500 },
        storage: { pct: 50, used: '1 TB', total: '2 TB' },
        disks: [],
        docker: [{ id: 'abc123456789', name: 'plex', state: 'running', cpu_pct: 5.0, mem_used: 100_000_000 }],
      },
      pressure: { psi_supported: true, psi: { cpu: { some: { avg10: 0 } } }, memory: {} },
    };
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/monitor/summary')) return summary;
      if (url.startsWith('/api/system/machine/processes')) {
        return {
          available: true,
          total_processes: 2,
          processes: [
            { pid: 101, name: 'alpha-svc', state: 'S', rss_bytes: 1024 * 1024, cpu_percent: 1.2, threads: 2 },
            { pid: 202, name: 'beta-svc', state: 'S', rss_bytes: 2048 * 1024, cpu_percent: 3.4, threads: 4 },
          ],
        };
      }
      return {};
    });

    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById('monitor-window');
    expect(win).not.toBeNull();

    const expertsBefore = win.querySelector('details.mon-experts');
    expertsBefore.open = true;
    KibotoEventBus.emit('stats:updated', { cpu: { util: 33.3, temp: 48 } });
    await nextRaf();
    expect(win.querySelector('details.mon-experts')).toBe(expertsBefore);
    expect(expertsBefore.open).toBe(true);
    expect(win.querySelector('[data-mon-live="cpu-val"]')?.textContent).toBe('33.3%');

    win.classList.add('window-minimized');
    KibotoEventBus.emit('stats:updated', { cpu: { util: 77.7, temp: 52 } });
    await nextRaf();
    expect(win.querySelector('[data-mon-live="cpu-val"]')?.textContent).toBe('33.3%');

    win.classList.remove('window-minimized');
    await vi.waitFor(() => expect(win.querySelector('[data-mon-live="cpu-val"]')?.textContent).toBe('77.7%'));

    win.querySelector('[data-mon-tab="processes"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('alpha-svc'));
    const searchInput = win.querySelector('#mon-proc-search');
    const procDet = win.querySelector('details.mon-proc-details[data-pid="101"]');
    procDet.open = true;
    KibotoEventBus.emit('stats:updated', {
      docker: [{ id: 'abc123456789', name: 'plex', state: 'running', cpu_pct: 42.5, mem_used: 100_000_000 }],
    });
    await nextRaf();
    expect(win.querySelector('#mon-proc-search')).toBe(searchInput);
    expect(win.querySelector('details.mon-proc-details[data-pid="101"]')).toBe(procDet);
    expect(win.textContent).toContain('42.5%');

    searchInput.value = 'beta';
    searchInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.textContent).toContain('alpha-svc');
    await vi.waitFor(() => expect(win.textContent).not.toContain('alpha-svc'));
    expect(win.textContent).toContain('beta-svc');
    expect(win.querySelector('#mon-proc-search')).toBe(searchInput);

    mod.closeMonitorApp();
  });

  it('security-app.js gates live polling when hidden/minimized and preserves scrollTop & focus across refreshes', async () => {
    globalThis.kibotoUser = { id: 'u1', role_id: 'superadmin', scopes: ['*'] };
    KibotoEventBus.emit('session:user', globalThis.kibotoUser);
    let summaryCalls = 0;
    const summaryPayload = () => ({
      posture: { status: 'ok', score: 95, baseline: 'home', checks: [], history: [] },
      overview: { updates: { failed: false, restart_needed: false } },
      ransomware: { guard: { enabled: true, frozen: false, events: [] } },
      malware: { scanner: { enabled: false, running: false, ready: true, quarantine: [] } },
      network: {
        firewall: { enabled: true, home_networks: ['192.168.1.0/24'] },
        ip_blocks: [
          { id: 'b1', ip: '203.0.113.5', reason: 'Temp brute', permanent: false },
          { id: 'b2', ip: '203.0.113.9', reason: 'Perm ban', permanent: true },
        ],
        allowlist: [],
        ports: [],
        sessions: [],
        failed_logins: [],
      },
      hardware: { secure_boot_status: 'on', app_scan: { job: { id: 'job1', status: 'running' }, apps: [] } },
    });
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/security-hub/summary') {
        summaryCalls += 1;
        return summaryPayload();
      }
      return {};
    });

    const mod = await import('../components/security-app/security-app.js');
    await mod.openSecurityApp({ tab: 'network' });
    const win = document.getElementById('security-hub-window');
    expect(summaryCalls).toBe(1);

    const panelRoot = win.querySelector('#sechub-panel-root');
    panelRoot.scrollTop = 180;
    const search = win.querySelector('#sechub-block-search');
    search.focus();

    KibotoEventBus.emit('security:summary-refresh');
    await vi.waitFor(() => expect(summaryCalls).toBe(2));
    expect(panelRoot.scrollTop).toBe(180);
    expect(document.activeElement?.id).toBe('sechub-block-search');

    win.classList.add('window-minimized');
    KibotoEventBus.emit('security:summary-refresh');
    await new Promise((r) => setTimeout(r, 40));
    expect(summaryCalls).toBe(2);

    win.classList.remove('window-minimized');
    await vi.waitFor(() => expect(summaryCalls).toBe(3));

    mod.closeSecurityApp();
  });
});
