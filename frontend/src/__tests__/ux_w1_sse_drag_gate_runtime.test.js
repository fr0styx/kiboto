/**
 * Runtime SSE drag-pause gate, hidden-window 2s guards,
 * In-Place Monitor/Right-Now/Front-Screen/Events Updates, Chart.js In-Place Refresh & Settings CLS.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const chartInstances = [];
vi.mock('chart.js', () => {
  class Chart {
    static register() {}
    static getChart() {
      return null;
    }
    constructor(_ctx, config) {
      this.config = config;
      this.data = config.data;
      this.options = config.options;
      this.destroyed = false;
      this.updateCalls = [];
      chartInstances.push(this);
    }
    update(mode) {
      this.updateCalls.push(mode);
    }
    destroy() {
      this.destroyed = true;
    }
    resetZoom() {}
  }
  Chart.defaults = { font: {} };
  const part = {};
  return {
    Chart,
    LineController: part,
    LineElement: part,
    PointElement: part,
    LinearScale: part,
    CategoryScale: part,
    Legend: part,
    Tooltip: part,
    Filler: part,
  };
});

vi.mock('../api.js', async (importOriginal) => {
  const actual = await importOriginal();
  const api = {
    get: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  };
  return { ...actual, api, default: api };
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
const { applyStats, isConsoleVisible } = await import('../components/dashboard.js');
const { installHubTiles } = await import('../components/management/overview-tiles.js');
const { wireHome, primeHome } = await import('../components/management/settings-home.js');
const { renderStatusSummary } = await import('../components/management/overview.js');
const { renderRightNow, installRightNow } = await import('../components/right-now.js');
const { renderEventLog } = await import('../components/events.js');
const { fetchAndRenderMetrics, stopMetricsRefresh } = await import('../components/metrics-chart.js');
const { initWidgets, loadWidgetConfig } = await import('../components/widgets.js');
const { signIn, OWNER } = await import('./helpers/signed-in.js');

const nextRaf = () => new Promise((r) => requestAnimationFrame(r));

describe('SSE drag-pause gate, hidden-window guards & runtime smoothness', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    Object.defineProperty(document, 'hidden', { value: false, configurable: true });
    state.latestStats = null;
    state.isLcdDirect = false;
    chartInstances.length = 0;
    stopMetricsRefresh();
    vi.clearAllMocks();
  });

  afterEach(() => {
    stopMetricsRefresh();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('EventBus holds coalesced telemetry during kb-window-interacting and flushes single latest payload on window:interact end', async () => {
    const received = [];
    const unsub = KibotoEventBus.on('stats:updated', (d) => received.push(d));
    try {
      document.body.classList.add('kb-window-interacting');
      KibotoEventBus.emit('stats:updated', { seq: 1 });
      KibotoEventBus.emit('stats:updated', { seq: 2 });
      KibotoEventBus.emit('stats:updated', { seq: 3 });

      await nextRaf();
      await nextRaf();
      expect(received).toEqual([]);

      document.body.classList.remove('kb-window-interacting');
      KibotoEventBus.emit('window:interact', { active: false });
      await nextRaf();
      expect(received).toEqual([{ seq: 3 }]);
    } finally {
      document.body.classList.remove('kb-window-interacting');
      unsub();
    }
  });

  it('EventBus holds telemetry while document.hidden is true and flushes latest payload on visibilitychange', async () => {
    const received = [];
    const unsub = KibotoEventBus.on('stats_tick', (d) => received.push(d));
    try {
      Object.defineProperty(document, 'hidden', { value: true, configurable: true });
      KibotoEventBus.emit('stats_tick', { seq: 10 });
      KibotoEventBus.emit('stats_tick', { seq: 11 });

      await nextRaf();
      expect(received).toEqual([]);

      Object.defineProperty(document, 'hidden', { value: false, configurable: true });
      document.dispatchEvent(new Event('visibilitychange'));
      await nextRaf();
      expect(received).toEqual([{ seq: 11 }]);
    } finally {
      Object.defineProperty(document, 'hidden', { value: false, configurable: true });
      unsub();
    }
  });

  it('dashboard.js isConsoleVisible() is false on desktop when console overlay is closed/minimized/absent and refreshes on restore', () => {
    // Absent on desktop -> false (no desktop bypass!)
    expect(isConsoleVisible()).toBe(false);

    // Closed overlay -> false
    document.body.innerHTML = `
      <div id="topbar-ups-pill" class="hidden"><span id="topbar-ups-text"></span><span id="topbar-ups-dot"></span></div>
      <div id="console-modal-overlay" style="display:none">
        <div id="screen">
          <span id="nasName">INIT</span>
          <span id="cpuTemp">0</span>
        </div>
      </div>`;
    expect(isConsoleVisible()).toBe(false);

    applyStats({
      name: 'DeskBox',
      cpu: { util: 22, temp: 51 },
      ups: { available: true, power_state: 'online', battery_charge_pct: 94 },
    });
    // Topbar pill updated, hidden console DOM skipped
    expect(document.getElementById('topbar-ups-text')?.textContent).toBe('94%');
    expect(document.getElementById('nasName')?.textContent).toBe('INIT');

    // Minimized -> still false
    const overlay = document.getElementById('console-modal-overlay');
    overlay.style.display = '';
    overlay.classList.add('open', 'window-minimized');
    expect(isConsoleVisible()).toBe(false);

    // Restored -> true, and window:state-changed restore repaints console immediately
    overlay.classList.remove('window-minimized');
    expect(isConsoleVisible()).toBe(true);
    KibotoEventBus.emit('window:state-changed', { id: 'console', action: 'restore' });
    expect(document.getElementById('nasName')?.textContent).toBe('DeskBox');

    // LCD direct mode -> always true
    overlay.classList.remove('open');
    state.isLcdDirect = true;
    expect(isConsoleVisible()).toBe(true);
  });

  it('overview-tiles.js and settings-home.js skip stats:updated DOM mutations while Settings is closed/minimized', async () => {
    signIn(OWNER);
    document.body.innerHTML = `
      <div id="management-modal-overlay" style="display:none">
        <div id="management-hub-view">
          <span id="mgmt-hub-storage-line">INITIAL</span>
          <section id="mgmt-home-look" hidden>
            <span id="mgmt-home-look-count"></span>
            <div id="mgmt-home-tiles"></div>
          </section>
          <div id="mgmt-home-rows"></div>
        </div>
      </div>`;
    installHubTiles(document);
    wireHome(document);

    const closedStats = {
      storage: { used: '2 TB', total: '8 TB' },
      disks: [{ name: 'sda', health: 'ok' }],
      events: [{ id: 'e1', ts: Date.now() / 1000, level: 'error', title: 'Test failure' }],
    };
    state.latestStats = closedStats;
    KibotoEventBus.emit('stats:updated', closedStats);
    await nextRaf();
    // Skipped while closed
    expect(document.getElementById('mgmt-hub-storage-line')?.textContent).toBe('INITIAL');

    // Open & restore triggers immediate refresh
    const overlay = document.getElementById('management-modal-overlay');
    overlay.style.display = 'flex';
    overlay.classList.add('open');
    KibotoEventBus.emit('window:state-changed', { id: 'management', action: 'restore' });
    expect(document.getElementById('mgmt-hub-storage-line')?.textContent).toContain('2 TB');
  });

  it('monitor-app.js updates sparklines/bars in-place and builds right rail directly without re-parsing renderOverview()', async () => {
    const src = readFileSync(resolve(__dirname, '../components/monitor-app/monitor-app.js'), 'utf8');
    expect(src).not.toContain('temp.innerHTML = String(renderOverview())');
    expect(src).toContain('renderOverviewRightRail(');
    expect(src).toContain('patchSparklineInPlace(');
    expect(src).toContain('patchThresholdBarInPlace(');

    signIn(OWNER);
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/monitor/summary')) {
        return {
          edition: 'os',
          capabilities: { can_view_apps: true, can_manage_apps: false },
          pressure: { psi_supported: false, memory: {} },
          cpu_breakdown: {
            available: true,
            user_pct: 10,
            system_pct: 5,
            iowait_pct: 1,
            per_core: [{ core: 0, util_pct: 20 }],
          },
        };
      }
      return {};
    });
    state.latestStats = {
      name: 'TestBox',
      cpu: { util: 20, temp: 45, cores: 4 },
      mem: { pct: 40, used_gb: 8, total_gb: 20 },
      net: { rx_rate: 1024, tx_rate: 512, iface: 'eth0' },
      storage: { pct: 50, used: '2 TB', total: '4 TB' },
      disks: [{ dev: 'sda', name: 'sda', temp: 35, standby: false }],
      docker: [],
    };
    const mon = await import('../components/monitor-app/monitor-app.js');
    await mon.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mon.WIN_ID);
    const cpuSparkBefore = win.querySelector('[data-mon-live="cpu-spark"] svg.mon-spark');
    const cpuBarBefore = win.querySelector('[data-mon-live="cpu-bar"] svg.mon-tbar');
    const coreBarBefore = win.querySelector('[data-mon-live="cpu-cores"] svg.mon-tbar');
    expect(cpuSparkBefore).not.toBeNull();
    expect(cpuBarBefore).not.toBeNull();
    expect(coreBarBefore).not.toBeNull();

    // Emit next live tick with updated CPU value
    const nextStats = {
      ...state.latestStats,
      cpu: {
        util: 55,
        temp: 48,
        cores: 4,
        breakdown: {
          available: true,
          user_pct: 40,
          system_pct: 15,
          iowait_pct: 0,
          per_core: [{ core: 0, util_pct: 55 }],
        },
      },
    };
    state.latestStats = nextStats;
    KibotoEventBus.emit('stats:updated', nextStats);
    await nextRaf();

    // Exact same SVG element instances were patched in-place
    expect(win.querySelector('[data-mon-live="cpu-spark"] svg.mon-spark')).toBe(cpuSparkBefore);
    expect(win.querySelector('[data-mon-live="cpu-bar"] svg.mon-tbar')).toBe(cpuBarBefore);
    expect(win.querySelector('[data-mon-live="cpu-cores"] svg.mon-tbar')).toBe(coreBarBefore);
    expect(cpuBarBefore.querySelector('rect.mon-tbar-fill')?.getAttribute('width')).toBe('55');

    // Blocker 1 regression: 0% -> 42% -> 0% core bar transition must replace only <svg>, keeping .mon-core-id & .mon-core-pct
    const zeroStats = {
      ...nextStats,
      cpu: {
        ...nextStats.cpu,
        util: 0,
        breakdown: { available: true, user_pct: 0, system_pct: 0, iowait_pct: 0, per_core: [{ core: 0, util_pct: 0 }] },
      },
    };
    state.latestStats = zeroStats;
    KibotoEventBus.emit('stats:updated', zeroStats);
    await nextRaf();
    const coreCell = win.querySelector('[data-mon-live="cpu-cores"] .mon-core-cell');
    expect(coreCell?.querySelector('.mon-core-id')?.textContent).toBe('C0');
    expect(coreCell?.querySelector('.mon-core-pct')?.textContent).toBe('0%');
    expect(coreCell?.querySelector('rect.mon-tbar-fill')).toBeNull();

    const activeStats = {
      ...nextStats,
      cpu: {
        ...nextStats.cpu,
        util: 42,
        breakdown: {
          available: true,
          user_pct: 30,
          system_pct: 12,
          iowait_pct: 0,
          per_core: [{ core: 0, util_pct: 42 }],
        },
      },
    };
    state.latestStats = activeStats;
    KibotoEventBus.emit('stats:updated', activeStats);
    await nextRaf();
    expect(coreCell?.querySelector('.mon-core-id')?.textContent).toBe('C0');
    expect(coreCell?.querySelector('.mon-core-pct')?.textContent).toBe('42%');
    expect(coreCell?.querySelector('rect.mon-tbar-fill')?.getAttribute('width')).toBe('42');

    // Transition back 42% -> 0% still preserves siblings
    state.latestStats = zeroStats;
    KibotoEventBus.emit('stats:updated', zeroStats);
    await nextRaf();
    expect(coreCell?.querySelector('.mon-core-id')?.textContent).toBe('C0');
    expect(coreCell?.querySelector('.mon-core-pct')?.textContent).toBe('0%');
    expect(coreCell?.querySelector('rect.mon-tbar-fill')).toBeNull();

    mon.closeMonitorApp();
  });

  it('right-now.js avoids offsetParent layout reads, deduplicates identical renders, and avoids double render per tick', async () => {
    const src = readFileSync(resolve(__dirname, '../components/right-now.js'), 'utf8');
    expect(src).not.toContain('offsetParent');

    document.body.innerHTML = `
      <div id="management-modal-overlay" class="open">
        <div id="management-detail-container">
          <div id="mgmt-sec-activity">
            <div id="right-now"></div>
          </div>
        </div>
      </div>`;
    const mount = document.getElementById('right-now');
    const stats = { cpu: { util: 12, cores: 4, load_avg: [0.2, 0.2, 0.1] }, docker: [] };
    vi.mocked(api.get).mockResolvedValue({ active: [] });
    state.latestStats = stats;

    const spy = vi.spyOn(mount, 'replaceChildren');
    renderRightNow(mount, stats, []);
    expect(spy).toHaveBeenCalledTimes(1);

    // Identical stats/jobs -> dirty-check skips replaceChildren
    renderRightNow(mount, stats, []);
    expect(spy).toHaveBeenCalledTimes(1);

    // installRightNow + stats:updated with unchanged jobs does not double-render
    spy.mockClear();
    installRightNow(mount);
    await Promise.resolve();
    const nextStats = { cpu: { util: 42, cores: 4, load_avg: [1.5, 0.9, 0.5] }, docker: [] };
    state.latestStats = nextStats;
    KibotoEventBus.emit('stats:updated', nextStats);
    await nextRaf();
    await Promise.resolve();
    expect(spy).toHaveBeenCalledTimes(1);
  });

  it('events.js populates <pre> JSON lazily on expand and dashboard.js skips renderEventLog when Events panel is closed', () => {
    document.body.innerHTML = '<div id="events-list"></div>';
    const sample = { id: 'ev-1', ts: 1700000000, level: 'info', title: 'Backup finished', message: 'All good' };
    renderEventLog([sample]);

    const pre = document.querySelector('#events-list pre');
    const more = /** @type {HTMLButtonElement} */ (document.querySelector('#events-list .history-more'));
    expect(pre).not.toBeNull();
    // Collapsed row does NOT eagerly stringify JSON
    expect(pre.textContent).toBe('');

    // Clicking Technical details populates <pre> lazily
    more.click();
    expect(pre.textContent).toContain('"Backup finished"');
    expect(more.getAttribute('aria-expanded')).toBe('true');

    // When Events panel is inside a closed Settings overlay, dashboard applyStats skips rendering
    document.body.innerHTML = `
      <div id="management-modal-overlay" style="display:none">
        <div id="management-detail-container" style="display:none">
          <div id="mgmt-sec-activity" style="display:none">
            <div id="events-list"></div>
          </div>
        </div>
      </div>`;
    applyStats({
      name: 'NAS',
      events: [{ id: 'ev-2', ts: 1700000100, level: 'warning', title: 'Hidden event', message: 'skip' }],
    });
    expect(document.querySelector('#events-list .history-entry')).toBeNull();
  });

  it('metrics-chart.js sets resizeDelay: 120 and updates in-place with update("none") on background refresh', async () => {
    HTMLCanvasElement.prototype.getContext = () => ({});
    document.body.innerHTML = `
      <select id="metrics-range-select"><option value="24h" selected>24h</option></select>
      <button id="metrics-reset-zoom-btn" hidden></button>
      <div id="metrics-device-summary-strip"></div>
      <div><canvas id="metricsChart"></canvas></div>`;
    const sample1 = [{ ts: 1700000000, cpu_temp: 42, cpu_util: 15, mem_pct: 35 }];
    const sample2 = [
      { ts: 1700000000, cpu_temp: 42, cpu_util: 15, mem_pct: 35 },
      { ts: 1700000300, cpu_temp: 44, cpu_util: 25, mem_pct: 36 },
    ];
    vi.mocked(api.get).mockResolvedValueOnce(sample1).mockResolvedValueOnce(sample2);

    await fetchAndRenderMetrics(false);
    expect(chartInstances).toHaveLength(1);
    const chart = chartInstances[0];
    expect(chart.options.resizeDelay).toBe(120);
    expect(chart.destroyed).toBe(false);

    // Background in-place refresh reuses the same Chart instance and calls update('none')
    await fetchAndRenderMetrics(false, { inPlace: true });
    expect(chartInstances).toHaveLength(1);
    expect(chart.destroyed).toBe(false);
    expect(chart.updateCalls).toEqual(['none']);
    expect(chart.data.labels).toHaveLength(2);
  });

  it('widgets.js dirty-checks aiEngineStatus.innerHTML and skips onStats during kb-window-interacting', async () => {
    document.body.innerHTML = `
      <div id="desktop-widgets-container">
        <svg><circle id="w-ai-npu-arc"></circle></svg>
        <div id="w-ai-engine-status"></div>
        <span id="w-cpu-val">0%</span>
      </div>`;
    loadWidgetConfig({ enabled: true, widgets: { cpu: true, ai: true } });
    initWidgets();

    const aiStatus = document.getElementById('w-ai-engine-status');
    const stats = {
      cpu: { util: 15 },
      npu: { present: true, util_pct: 0 },
      gpu: { present: true, util_pct: 0 },
    };
    KibotoEventBus.emit('stats:updated', stats);
    await nextRaf();
    const firstSpan = aiStatus.querySelector('span');
    expect(firstSpan).not.toBeNull();

    // Unchanged AI status keeps the exact same DOM node (no innerHTML wipe)
    KibotoEventBus.emit('stats:updated', { ...stats, cpu: { util: 20 } });
    await nextRaf();
    expect(aiStatus.querySelector('span')).toBe(firstSpan);
    expect(document.getElementById('w-cpu-val')?.textContent).toBe('20%');

    // During kb-window-interacting, CPU widget is not mutated mid-drag
    document.body.classList.add('kb-window-interacting');
    KibotoEventBus.emit('stats:updated', { ...stats, cpu: { util: 77 } });
    await nextRaf();
    expect(document.getElementById('w-cpu-val')?.textContent).toBe('20%');
    document.body.classList.remove('kb-window-interacting');
    KibotoEventBus.emit('window:interact', { active: false });
    await nextRaf();
    expect(document.getElementById('w-cpu-val')?.textContent).toBe('77%');
  });

  it('Settings Overview primes account and Needs a look synchronously without flashing #mgmt-status-summary on healthy load (0 CLS)', async () => {
    signIn(OWNER);
    const lazyCss = readFileSync(resolve(__dirname, '../styles/management-lazy.css'), 'utf8');
    expect(lazyCss).toContain('.mgmt-home-account');
    expect(lazyCss).toContain('contain: layout style');
    expect(lazyCss).toContain('#mgmt-home-look');

    document.body.innerHTML = `
      <nav class="mgmt-sidebar-nav">
        <button class="mgmt-sidebar-item" data-settings-group="storage"><svg class="mgmt-sidebar-svg"></svg><span class="mgmt-sidebar-text">Storage</span></button>
      </nav>
      <div id="management-hub-view">
        <h2 class="mgmt-hub-heading sr-only">Overview</h2>
        <section id="mgmt-home-account" class="mgmt-home-account" hidden>
          <span id="mgmt-home-avatar"></span>
          <strong id="mgmt-home-name"></strong>
          <span id="mgmt-home-account-line"></span>
        </section>
        <section class="mgmt-home-block" id="mgmt-home-look" hidden>
          <span id="mgmt-home-look-count"></span>
          <div class="mgmt-home-tiles" id="mgmt-home-tiles"></div>
        </section>
        <section class="mgmt-home-block">
          <div class="mgmt-home-rows" id="mgmt-home-rows"></div>
        </section>
      </div>`;

    let resolveStatus;
    const statusPromise = new Promise((r) => {
      resolveStatus = r;
    });
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/system/status-summary') return statusPromise;
      if (url === '/api/system/protection') return { level: 'good', last_good: 1700000000 };
      return {};
    });

    const pending = renderStatusSummary(document);
    // Synchronously on frame 0: account & look are already unhidden, status-summary does NOT flash visible
    expect(document.getElementById('mgmt-home-account')?.hidden).toBe(false);
    expect(document.getElementById('mgmt-home-look')?.hidden).toBe(false);
    expect(document.getElementById('mgmt-status-summary')?.hidden).toBe(true);

    primeHome(document);
    expect(document.getElementById('mgmt-home-name')?.textContent).toBeTruthy();
    expect(document.querySelectorAll('#mgmt-home-tiles .mgmt-home-tile').length).toBeGreaterThan(0);

    resolveStatus({ items: [] });
    await pending;
    // Healthy status stays hidden -> zero shift
    expect(document.getElementById('mgmt-status-summary')?.hidden).toBe(true);
  });

  it('front-screen-app.js memoizes page-list signature and guards hold.innerHTML by paused state', () => {
    const src = readFileSync(resolve(__dirname, '../components/front-screen-app.js'), 'utf8');
    expect(src).toContain('list.dataset.pagesSig === sig');
    expect(src).toContain('hold.dataset.holdSig !== holdSig');
  });

  it('vm/details.js skips poll rebuilds when hidden or interacting and dirty-checks HTML', async () => {
    vi.useFakeTimers();
    const { vmState } = await import('../components/vm/state.js');
    const { openVmDetails } = await import('../components/vm/details.js');
    vmState.list = [{ id: 'vm-1', name: 'Debian', status: 'running', state: 'running', cpus: 2, memory_mb: 2048 }];
    vi.mocked(api.get).mockResolvedValueOnce({ ...vmState.list[0] });

    const modal = await openVmDetails('vm-1');
    const box = modal.querySelector('.vmx-details');
    expect(box).not.toBeNull();
    const firstChild = box.firstElementChild;

    // Unchanged VM state: dirty-check keeps exact same child node
    await vi.advanceTimersByTimeAsync(10000);
    expect(box.firstElementChild).toBe(firstChild);

    // Hidden or interacting: even if state changes, poll skips rebuild
    vmState.list = [{ id: 'vm-1', name: 'Debian', status: 'shutoff', state: 'shut off', cpus: 2, memory_mb: 2048 }];
    document.body.classList.add('kb-window-interacting');
    await vi.advanceTimersByTimeAsync(10000);
    expect(box.firstElementChild).toBe(firstChild);

    document.body.classList.remove('kb-window-interacting');
    await vi.advanceTimersByTimeAsync(10000);
    expect(box.firstElementChild).not.toBe(firstChild);
    modal.remove();
  });

  it('containers-manager.js skips table patching on stats ticks when not on Installed tab and refreshes on return', () => {
    const src = readFileSync(resolve(__dirname, '../components/containers-manager.js'), 'utf8');
    expect(src).toContain("if (currentTab() !== 'installed')");
    expect(src).toContain('_cwStatsDirty = true');
    expect(src).toContain('if (_cwStatsDirty && Array.isArray(state.latestStats?.docker))');
  });

  it('front-screen-app.js restores toggled page switch checkbox on failed saveScreen rollback despite drawPages memoization', async () => {
    signIn(OWNER);
    const fsapp = await import('../components/front-screen-app.js');
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/screen') {
        return {
          power: true,
          brightness: 80,
          cycle_seconds: 10,
          pages: [0, 1, 2, 3],
          page_order: ['overview', 'drives', 'network', 'copy', 'clock'],
        };
      }
      if (url === '/api/lcd_status') return { brightness_possible: true, renderer: 'pil' };
      if (url === '/api/system/client-preferences') return { preferences: {} };
      return {};
    });
    vi.mocked(api.post).mockRejectedValueOnce(new Error('save failed'));

    fsapp.openFrontScreenApp();
    const win = document.getElementById(fsapp.WIN_ID);
    await vi.waitFor(() => {
      expect(win?.querySelector('input[data-fsapp-show="drives"]')).not.toBeNull();
    });
    const toggle = /** @type {HTMLInputElement} */ (win?.querySelector('input[data-fsapp-show="drives"]'));
    expect(toggle.checked).toBe(true);

    // User unchecks the switch, API fails -> rollback must force-redraw and restore checked === true
    toggle.checked = false;
    toggle.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => {
      const restored = /** @type {HTMLInputElement | null} */ (win?.querySelector('input[data-fsapp-show="drives"]'));
      expect(restored?.checked).toBe(true);
    });
    win?.querySelector('#fsapp-close')?.click();
  });

  it('EventBus delivers telemetry when state.isLcdDirect is true even if document.hidden is true', async () => {
    const received = [];
    const unsub = KibotoEventBus.on('stats:updated', (d) => received.push(d));
    try {
      state.isLcdDirect = true;
      Object.defineProperty(document, 'hidden', { value: true, configurable: true });
      KibotoEventBus.emit('stats:updated', { seq: 99 });
      await nextRaf();
      expect(received).toEqual([{ seq: 99 }]);
    } finally {
      state.isLcdDirect = false;
      Object.defineProperty(document, 'hidden', { value: false, configurable: true });
      unsub();
    }
  });

  it('dashboard.js updates drawer-nas-name while drawer is open, defers console layout changes until visible, and respects #mgmt-pane-events', () => {
    document.body.innerHTML = `
      <span id="drawer-nas-name">NAS</span>
      <div id="management-modal-overlay" class="open">
        <div id="management-detail-container">
          <div id="mgmt-sec-activity">
            <div id="mgmt-pane-events" class="mgmt-tab-pane" style="display:none">
              <div id="events-list"></div>
            </div>
          </div>
        </div>
      </div>
      <div id="console-modal-overlay" style="display:none"><div id="screen"></div></div>`;
    document.body.classList.add('drawer-is-open');
    state.activeLayoutVersion = 1;

    applyStats({
      name: 'StudioBox',
      layout: { version: 42, timezone: 'UTC', clock_format: '24' },
      events: [{ id: 'ev-hidden-tab', ts: 1700000200, level: 'info', title: 'Hidden pane event' }],
    });

    // Drawer name updated even though console is closed
    expect(document.getElementById('drawer-nas-name')?.textContent).toBe('STUDIOBOX');
    // Clock timezone synced immediately, while activeLayoutVersion waited for consoleVisible
    expect(state.currentTimezone).toBe('UTC');
    expect(state.activeLayoutVersion).toBe(1);
    // Events skipped because #mgmt-pane-events tab pane is display:none
    expect(document.querySelector('#events-list .history-entry')).toBeNull();

    // Opening console applies deferred layout version
    const overlay = document.getElementById('console-modal-overlay');
    overlay.style.display = '';
    overlay.classList.add('open');
    applyStats(state.latestStats, { force: true });
    expect(state.activeLayoutVersion).toBe(42);
  });

  it('management-lazy.css scopes reserved Settings Overview heights to desktop (body:not(.phone-shell))', () => {
    const lazyCss = readFileSync(resolve(__dirname, '../styles/management-lazy.css'), 'utf8');
    expect(lazyCss).toContain('body:not(.phone-shell) .mgmt-home-tile');
    expect(lazyCss).toContain('body:not(.phone-shell) #mgmt-home-look');
    expect(lazyCss).toContain('body:not(.phone-shell) .mgmt-home-account');
  });
});
