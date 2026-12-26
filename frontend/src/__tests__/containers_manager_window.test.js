import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import {
  initContainersManager,
  openContainersManager,
  renderContainersWindowTable,
  loadContainersData,
  startCwAutoRefresh,
  stopCwAutoRefresh,
  _resetCwAutoRefreshForTesting,
  CW_WATCHDOG_MS,
} from '../components/containers-manager.js';
import { DockManager } from '../components/dock.js';
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';

describe('Dedicated Containers Window & Desktop Icon Suite', () => {
  beforeEach(() => {
    localStorage.clear();
    // these tests read container rows, telemetry and the stack filter: the Docker details view
    // (without it, a stack is one app row, Apps decision 2)
    localStorage.setItem('kiboto_apps_details', '1');
    document.body.innerHTML = `
      <div id="os-dock-container">
        <div id="os-dock"></div>
      </div>
      <div class="desktop-icons-container" id="desktop-icons-container">
        <div class="chassis-hero-box chassis-desktop-icon containers-desktop-icon" id="containers-desktop-icon" role="button" tabindex="0" title="Click to open Containers">
          <div class="console-hero-box"><svg class="console-hero-icon"></svg></div>
          <div class="desktop-icon-label">
            <span class="icon-dot-status icon-dot-containers"></span>
            <span class="icon-text">Containers</span>
          </div>
        </div>
      </div>
      <div id="mgmt-pane-docker">
        <button class="btn-pill-toggle" id="btn-mgmt-docker-launch-window">Open Window</button>
      </div>
    `;
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    _resetCwAutoRefreshForTesting();
  });

  afterEach(() => {
    stopCwAutoRefresh();
    _resetCwAutoRefreshForTesting();
    vi.restoreAllMocks();
  });

  it('initContainersManager injects #containers-manager-window and attaches desktop icon listeners', () => {
    initContainersManager();
    const win = document.getElementById('containers-manager-window');
    expect(win).not.toBeNull();
    expect(win.classList.contains('containers-manager-window')).toBe(true);
    expect(win.style.display).toBe('none');

    // Desktop icon click launches window
    const openSpy = vi.fn();
    KibotoEventBus.on('window:open', (data) => openSpy(data));

    const icon = document.getElementById('containers-desktop-icon');
    icon.click();

    expect(win.style.display).toBe('flex');
    expect(openSpy).toHaveBeenCalledWith(expect.objectContaining({ id: 'containers-manager-window' }));
  });

  it('registers "containers" in DockManager on open and allows minimize/restore', () => {
    initContainersManager();
    const win = document.getElementById('containers-manager-window');

    openContainersManager();
    expect(win.style.display).toBe('flex');
    expect(DockManager.windows['containers']).toBeDefined();

    // Minimize via header button
    const minBtn = document.getElementById('containers-min');
    expect(minBtn).not.toBeNull();
    minBtn.click();

    expect(win.style.display).toBe('none');
    expect(win.classList.contains('window-minimized')).toBe(true);

    // Restore via DockManager
    DockManager.restore('containers');
    expect(win.style.display).not.toBe('none');
    expect(win.classList.contains('window-minimized')).toBe(false);
  });

  it('window close button closes window and hides it', () => {
    initContainersManager();
    const win = document.getElementById('containers-manager-window');

    openContainersManager();
    expect(win.style.display).toBe('flex');

    const closeBtn = document.getElementById('containers-close');
    expect(closeBtn).not.toBeNull();
    closeBtn.click();

    expect(win.style.display).toBe('none');
    expect(win.classList.contains('window-minimized')).toBe(true);
  });

  it('window maximize button toggles full screen bounds', () => {
    initContainersManager();
    const win = document.getElementById('containers-manager-window');
    openContainersManager();
    win.style.left = '80px';
    win.style.top = '90px';
    win.style.width = '900px';
    win.style.height = '580px';

    const maxBtn = document.getElementById('containers-max');
    expect(maxBtn).not.toBeNull();

    maxBtn.click();
    expect(win.dataset.snapped).toBe('maximize');
    expect(parseInt(win.style.top, 10)).toBeGreaterThanOrEqual(48);

    maxBtn.click();
    expect(win.dataset.snapped).toBe('');
    expect([win.style.left, win.style.top, win.style.width, win.style.height]).toEqual([
      '80px',
      '90px',
      '900px',
      '580px',
    ]);
  });

  it('renders container telemetry badges and container table rows correctly', () => {
    initContainersManager();
    const sampleContainers = [
      {
        id: 'c123456789012',
        name: 'plex',
        image: 'lscr.io/linuxserver/plex:latest',
        state: 'running',
        status: 'Up 4 days',
        cpu_pct: 1.5,
        mem_used: 512 * 1024 * 1024,
        primary_port: 32400,
        webui_url: 'http://[HOST]:32400/web',
        managed_by: 'standalone',
        hardware_badges: [{ id: 'gpu', label: 'Intel QSV' }],
        ports: [{ public_port: 32400, private_port: 32400 }],
      },
      {
        id: 'c987654321098',
        name: 'nextcloud',
        image: 'nextcloud:apache',
        state: 'exited',
        status: 'Exited (0) 2 hours ago',
        cpu_pct: 0,
        mem_used: 0,
        primary_port: 8080,
        managed_by: 'compose',
        stack: 'cloud-suite',
        ports: [{ public_port: 8080, private_port: 80 }],
      },
    ];

    renderContainersWindowTable(sampleContainers);

    // the counts are said once, in the status line (appui-b)
    expect(document.getElementById('cw-count-all')).toBeNull();
    expect(document.getElementById('cw-stat-daemon').textContent).toContain('1 running · 1 stopped');

    const tbody = document.getElementById('cw-docker-containers-tbody');
    expect(tbody.querySelectorAll('tr:not(.cw-stack-head)').length).toBe(2);
    expect(tbody.textContent).toContain('plex');
    expect(tbody.textContent).toContain('nextcloud');
    expect(tbody.textContent).toContain('cloud-suite');
  });

  it('filters containers when filter pills are clicked', () => {
    initContainersManager();
    const sampleContainers = [
      { id: '1', name: 'app-running', state: 'running', status: 'Up 1 day', ports: [] },
      { id: '2', name: 'app-stopped', state: 'exited', status: 'Exited', ports: [] },
      {
        id: '3',
        name: 'app-compose',
        state: 'running',
        status: 'Up',
        managed_by: 'compose',
        stack: 'my-stack',
        ports: [],
      },
    ];

    renderContainersWindowTable(sampleContainers);
    const tbody = document.getElementById('cw-docker-containers-tbody');
    expect(tbody.querySelectorAll('tr:not(.cw-stack-head)').length).toBe(3);

    // Click 'Running' filter
    const runBtn = document.querySelector('.cw-filter-btn[data-filter="running"]');
    runBtn.click();
    expect(tbody.querySelectorAll('tr:not(.cw-stack-head)').length).toBe(2);
    expect(tbody.textContent).not.toContain('app-stopped');

    // Click 'Stopped' filter
    const stopBtn = document.querySelector('.cw-filter-btn[data-filter="stopped"]');
    stopBtn.click();
    expect(tbody.querySelectorAll('tr:not(.cw-stack-head)').length).toBe(1);
    expect(tbody.textContent).toContain('app-stopped');

    // Click 'Stacks' filter
    const stackBtn = document.querySelector('.cw-filter-btn[data-filter="compose"]');
    stackBtn.click();
    expect(tbody.querySelectorAll('tr:not(.cw-stack-head)').length).toBe(1);
    expect(tbody.textContent).toContain('app-compose');

    // Click 'All'
    const allBtn = document.querySelector('.cw-filter-btn[data-filter="all"]');
    allBtn.click();
    expect(tbody.querySelectorAll('tr:not(.cw-stack-head)').length).toBe(3);
  });

  it('searches containers via search input', async () => {
    initContainersManager();
    const sampleContainers = [
      {
        id: '1',
        name: 'vaultwarden',
        image: 'vaultwarden/server:latest',
        state: 'running',
        ports: [{ public_port: 8000 }],
      },
      { id: '2', name: 'heimdall', image: 'linuxserver/heimdall', state: 'running', ports: [{ public_port: 8081 }] },
    ];

    renderContainersWindowTable(sampleContainers);
    const tbody = document.getElementById('cw-docker-containers-tbody');
    const searchInput = document.getElementById('cw-docker-search-input');

    searchInput.value = 'vault';
    searchInput.dispatchEvent(new Event('input'));

    await vi.waitFor(() => expect(tbody.querySelectorAll('tr:not(.cw-stack-head)').length).toBe(1));
    expect(tbody.textContent).toContain('vaultwarden');
    expect(tbody.textContent).not.toContain('heimdall');

    // Clear search
    searchInput.value = '';
    searchInput.dispatchEvent(new Event('input'));
    expect(tbody.querySelectorAll('tr:not(.cw-stack-head)').length).toBe(2);
  });

  it('loadContainersData fetches containers from /api/docker/containers', async () => {
    initContainersManager();
    const mockContainers = [{ id: '101', name: 'nginx-proxy', state: 'running', status: 'Up 3 days', ports: [] }];
    vi.spyOn(api, 'get').mockResolvedValueOnce(mockContainers);

    await loadContainersData();
    expect(api.get).toHaveBeenCalledWith('/api/docker/containers');

    const tbody = document.getElementById('cw-docker-containers-tbody');
    expect(tbody.textContent).toContain('nginx-proxy');
  });

  it('keyboard Enter / Space on desktop icon opens dedicated window', () => {
    initContainersManager();
    const win = document.getElementById('containers-manager-window');
    const icon = document.getElementById('containers-desktop-icon');

    expect(win.style.display).toBe('none');

    icon.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    expect(win.style.display).toBe('flex');

    win.style.display = 'none';
    icon.dispatchEvent(new KeyboardEvent('keydown', { key: ' ' }));
    expect(win.style.display).toBe('flex');
  });

  it('btn-mgmt-docker-launch-window opens dedicated containers window', () => {
    initContainersManager();
    const win = document.getElementById('containers-manager-window');
    expect(win.style.display).toBe('none');

    const launchBtn = document.getElementById('btn-mgmt-docker-launch-window');
    launchBtn.addEventListener('click', () => {
      if (typeof window.openContainersManager === 'function') window.openContainersManager();
    });

    launchBtn.click();
    expect(win.style.display).toBe('flex');
  });

  it('Discover, Installed, Updates and Settings are places in the sidebar: the catalog toggle is gone and the header is Installed’s (appcv-a)', () => {
    initContainersManager();
    expect(document.getElementById('btn-cw-catalog')).toBeNull();
    expect(document.getElementById('cw-docker-catalog-wrap')).toBeNull();
    const installed = document.getElementById('aps-installed');
    expect(installed.querySelector('.containers-telemetry-header')).not.toBeNull();
    expect(installed.querySelector('.cw-docker-table-wrap')).not.toBeNull();
    const place = (id) => /** @type {HTMLElement} */ (document.querySelector(`.aps-side [data-aps-tab="${id}"]`));
    place('discover').click();
    expect(installed.hidden).toBe(true);
    expect(document.getElementById('aps-discover').hidden).toBe(false);
    expect(place('discover').getAttribute('aria-current')).toBe('page');
    place('installed').click();
    expect(installed.hidden).toBe(false);
    expect(document.getElementById('aps-discover').hidden).toBe(true);
  });

  it('renders live sync status chip and has no manual refresh button in toolbar', () => {
    initContainersManager();
    const refreshBtn = document.getElementById('btn-cw-refresh');
    expect(refreshBtn).toBeNull();

    const statusChip = document.querySelector('.cw-docker-status-chip');
    expect(statusChip).not.toBeNull();
    // the chip says how the apps are once the list is read (set14_app_condition.test.js); it was
    // the fixed text "Docker Socket Active • Live Sync"
    expect(statusChip.textContent).not.toContain('Docker Socket Active');
    // the words are the live region, not the chip with its "Show them" button
    expect(document.getElementById('cw-stat-daemon').getAttribute('role')).toBe('status');
  });

  it('btn-cw-stacks handles direct array response from /api/docker/stacks and opens picker modal', async () => {
    initContainersManager();
    const mockStacks = [
      {
        name: 'arr',
        origin: 'compose',
        working_dir: '/mnt/user/appdata/arr',
        total_count: 5,
        running_count: 5,
        services: ['radarr', 'sonarr'],
      },
      {
        name: 'immich',
        origin: 'compose',
        working_dir: '/mnt/user/appdata/immich',
        total_count: 2,
        running_count: 2,
        services: ['web', 'db'],
      },
    ];

    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/docker/stacks') return mockStacks;
      return [];
    });

    // Compose stacks live in App Center's Settings, under Upkeep (appui-b)
    openContainersManager({ view: 'settings' });
    const btnStacks = document.getElementById('btn-cw-stacks');
    expect(btnStacks).not.toBeNull();

    btnStacks.click();
    await vi.waitFor(() => expect(document.getElementById('stack-picker-overlay')).not.toBeNull());

    const overlay = document.getElementById('stack-picker-overlay');
    expect(overlay).not.toBeNull();
    expect(overlay.style.display).toBe('flex');
    expect(overlay.querySelector('#stack-picker-badge').textContent).toBe('2 Stacks');
    const cards = overlay.querySelectorAll('.stack-picker-card');
    expect(cards.length).toBe(2);
    expect(cards[0].textContent).toContain('arr');
    expect(cards[1].textContent).toContain('immich');
  });

  it('does not poll /api/docker/containers while the SSE stream is live', async () => {
    vi.useFakeTimers();
    _resetCwAutoRefreshForTesting();
    initContainersManager();
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue([]);
    openContainersManager();
    const containerCalls = () => getSpy.mock.calls.filter((c) => c[0] === '/api/docker/containers').length;
    const afterOpen = containerCalls();

    // Real SSE ticks every 1-2 s; simulate a minute of live stream.
    for (let i = 0; i < 30; i++) {
      KibotoEventBus.emit('stats:updated', { docker: [] });
      await vi.advanceTimersByTimeAsync(2000);
    }
    expect(containerCalls()).toBe(afterOpen);

    stopCwAutoRefresh();
    vi.useRealTimers();
  });

  it('falls back to HTTP when the SSE stream goes quiet, and pauses on minimize', async () => {
    vi.useFakeTimers();
    _resetCwAutoRefreshForTesting();
    initContainersManager();
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue([]);
    openContainersManager();
    const containerCalls = () => getSpy.mock.calls.filter((c) => c[0] === '/api/docker/containers').length;
    const afterOpen = containerCalls();

    await vi.advanceTimersByTimeAsync(CW_WATCHDOG_MS);
    expect(containerCalls()).toBe(afterOpen + 1);

    document.getElementById('containers-min').click();
    const beforeMin = containerCalls();
    await vi.advanceTimersByTimeAsync(CW_WATCHDOG_MS * 3);
    expect(containerCalls()).toBe(beforeMin);

    stopCwAutoRefresh();
    vi.useRealTimers();
  });

  it('the sentence above the list follows the live stats, not only the full reloads', async () => {
    _resetCwAutoRefreshForTesting();
    initContainersManager();
    vi.spyOn(api, 'get').mockResolvedValue([]);
    openContainersManager();
    await Promise.resolve();
    const app = (id, state) => ({ id, name: id, image: `example/${id}`, state, status: state, ports: [] });
    // stats events arrive on the next animation frame (event-bus.js)
    const frame = () => new Promise((r) => requestAnimationFrame(() => r(undefined)));
    KibotoEventBus.emit('stats:updated', { docker: [app('a', 'running'), app('b', 'running')] });
    await frame();
    const before = document.getElementById('cw-stat-daemon')?.textContent;
    KibotoEventBus.emit('stats:updated', { docker: [app('a', 'running'), app('b', 'exited')] });
    await frame();
    const after = document.getElementById('cw-stat-daemon')?.textContent;
    expect(before).not.toBe('Loading…');
    expect(after).not.toBe(before);
    stopCwAutoRefresh();
  });

  it('fetches update status on open and then about once a minute', async () => {
    vi.useFakeTimers();
    _resetCwAutoRefreshForTesting();
    initContainersManager();
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ updates_available_count: 0 });
    openContainersManager();
    const statusCalls = () => getSpy.mock.calls.filter((c) => c[0] === '/api/docker/updates/status').length;
    expect(statusCalls()).toBe(1);

    for (let i = 0; i < 4; i++) {
      KibotoEventBus.emit('stats:updated', { docker: [] });
      await vi.advanceTimersByTimeAsync(CW_WATCHDOG_MS);
    }
    expect(statusCalls()).toBe(2);

    stopCwAutoRefresh();
    vi.useRealTimers();
  });
});

describe('Apps window update badges', () => {
  it('drops an updated container from the Updates list at once', async () => {
    const mod = await import('../components/containers-manager.js');
    document.body.innerHTML = `<button id="btn-cw-filter-updates"></button>
      <button id="btn-cw-update-all"><span id="cw-updates-count-badge">2</span></button>`;
    const dozzle = { name: 'dozzle', id: '8b7b', has_update: true };
    mod._setCwUpdatesCacheForTesting({
      updates_available_count: 2,
      containers: { dozzle, '8b7b': dozzle, other: { has_update: true } },
    });
    mod.markCwContainerUpdated('dozzle', '8b7b');
    expect(dozzle.has_update).toBe(false);
    expect(document.getElementById('cw-updates-count-badge').textContent).toBe('1');
    mod.markCwContainerUpdated('dozzle', '8b7b'); // already up to date: no change
    expect(document.getElementById('cw-updates-count-badge').textContent).toBe('1');
    mod.markCwContainerUpdated('other');
    expect(document.getElementById('btn-cw-filter-updates').hidden).toBe(true);
    mod._setCwUpdatesCacheForTesting(null);
    expect(() => mod.markCwContainerUpdated('x')).not.toThrow();
  });
});
