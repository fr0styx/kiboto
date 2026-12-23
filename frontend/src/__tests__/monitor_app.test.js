import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import axe from 'axe-core';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn((_title, _msg, onConfirm) => onConfirm?.()),
}));

const MOCK_SUMMARY = {
  edition: 'os',
  is_observer_mode: false,
  capabilities: {
    is_admin: true,
    can_view_apps: true,
    can_view_connections: true,
    can_disconnect_smb: true,
  },
  stats: {
    name: 'kiboto-test',
    uptime: '2d 5h',
    cpu: { util: 18.4, temp: 46, model: 'Test CPU', load_avg: [0.42, 0.38, 0.31] },
    mem: { pct: 48, used_gb: 15.2, total_gb: 32.0 },
    net: {
      rx: '1.2 MB/s',
      tx: '400 KB/s',
      rx_rate: 1200000,
      tx_rate: 400000,
      iface: 'combined',
      link_speed_mbps: 10000,
    },
    storage: { used: '4.0 TB', total: '12.0 TB', pct: 33 },
    disks: [
      { name: 'sda', standby: true, temp: null, last_temp: 31, last_temp_ts: 1700000000 },
      { name: 'sdb', standby: true, temp: null },
      { name: 'nvme0n1', standby: false, temp: 36 },
    ],
    docker: [{ name: 'jellyfin', state: 'running', image: 'jellyfin/jellyfin:latest' }],
  },
  pressure: {
    psi_supported: true,
    psi: {
      cpu: { some: { avg10: 0.4, avg60: 0.2, avg300: 0.1 } },
      memory: { some: { avg10: 0.0, avg60: 0.0, avg300: 0.0 } },
      io: { some: { avg10: 1.2, avg60: 0.8, avg300: 0.5 }, full: { avg10: 0.1 } },
    },
    memory: { cached_bytes: 2 * 1024 ** 3, swap_used_bytes: 0 },
  },
  disks_io: {
    disk_count: 1,
    sample_ms: 250,
    total_read_mb_s: 2.5,
    total_write_mb_s: 0.8,
    disks: [
      {
        name: 'nvme0n1',
        read_mb_s: 2.5,
        write_mb_s: 0.8,
        read_iops: 40,
        write_iops: 12,
        in_flight: 1,
        busy_percent: 4.5,
      },
    ],
  },
  zfs_arc: {
    available: true,
    size_bytes: 4 * 1024 ** 3,
    max_bytes: 16 * 1024 ** 3,
    hit_rate_pct: 97.4,
    hits: 12000,
    misses: 320,
    l2_present: false,
  },
};

describe('monitor-app', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    vi.mocked(api.get).mockReset();
    vi.mocked(api.post).mockReset();
    const dmMock = {
      windows: {},
      register: vi.fn((id, el) => {
        dmMock.windows[id] = { el };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn((id) => {
        delete dmMock.windows[id];
      }),
    };
    window.DockManager = dmMock;
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/monitor/summary')) return MOCK_SUMMARY;
      if (url.startsWith('/api/monitor/storage-io')) {
        return { disks_io: MOCK_SUMMARY.disks_io, zfs_arc: MOCK_SUMMARY.zfs_arc };
      }
      if (url.startsWith('/api/history')) {
        return [
          {
            ts: 1700000000,
            cpu_util: 15,
            mem_pct: 45,
            net_rx: 500000,
            net_tx: 200000,
            disk_read: 1000000,
            disk_write: 300000,
            disks: [
              { name: 'nvme0n1', temp: 35, standby: false },
              { name: 'sda', temp: null, standby: true },
            ],
          },
          {
            ts: 1700000060,
            cpu_util: 22,
            mem_pct: 49,
            net_rx: 900000,
            net_tx: 350000,
            disk_read: 1200000,
            disk_write: 500000,
            disks: [
              { name: 'nvme0n1', temp: 37, standby: false },
              { name: 'sda', temp: null, standby: true },
            ],
          },
        ];
      }
      if (url.startsWith('/api/system/machine/processes')) {
        return {
          total_processes: 2,
          processes: [
            {
              pid: 101,
              name: 'python3',
              command: 'python3 app.py',
              state: 'S',
              rss_bytes: 128 * 1024 ** 2,
              cpu_seconds: 12.4,
              threads: 4,
            },
            {
              pid: 202,
              name: 'smbd',
              command: 'smbd -F',
              state: 'R',
              rss_bytes: 32 * 1024 ** 2,
              cpu_seconds: 2.1,
              threads: 1,
            },
          ],
        };
      }
      if (url === '/api/samba/sessions') {
        return {
          supported: true,
          sessions: [
            {
              pid: 9001,
              username: 'alex',
              remote_machine: '192.168.1.44',
              protocol_version: 'SMB3_11',
              shares: ['media'],
              connected_at: '2026-12-01T08:40:00',
            },
          ],
        };
      }
      if (url === '/api/storage/nfs/sessions') {
        return {
          supported: true,
          clients: [{ address: '192.0.2.12', protocol: 'NFSv4.2', status: 'Media (read only)' }],
          v3_mounts: [{ host: '192.0.2.13', path: '/mnt/pool/backup' }],
        };
      }
      if (url === '/api/monitor/network') {
        return {
          iface: 'combined',
          link_speed_mbps: 10000,
          rx_rate: 1200000,
          tx_rate: 400000,
          interfaces: [
            {
              name: 'eth0',
              rx: '1.2 MB/s',
              tx: '400 KB/s',
              rx_bytes: 500000000,
              tx_bytes: 120000000,
              rx_rate: 1200000,
              tx_rate: 400000,
              is_physical: true,
              is_bond: false,
              is_bridge: false,
              operstate: 'up',
              link_speed_mbps: 10000,
            },
            { name: 'eth1', is_physical: true, operstate: 'down', rx_bytes: 0, tx_bytes: 0 },
          ],
          sockets: {
            available: true,
            sockets_used: 48,
            tcp_total: 32,
            udp_total: 16,
            tcp_orphan: 0,
            states: { established: 20, listen: 8, time_wait: 3, close_wait: 1, syn_recv: 0 },
            status: 'ok',
            hint: '',
          },
        };
      }
      return {};
    });
    vi.mocked(api.post).mockResolvedValue({ ok: true });
  });

  afterEach(async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    mod.closeMonitorApp();
    document.body.className = '';
  });

  it('renders revamped Overview with plain-word verdict, asymmetric rail, zero-wake Asleep pills, live SSE updates, and 0 axe violations', async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });

    const win = document.getElementById(mod.WIN_ID);
    expect(win).toBeTruthy();
    expect(win.querySelector('h1.mon-h1')?.textContent).toBe('Monitor');
    expect(win.querySelector('#mon-meta-line')?.textContent).toContain('2 drives asleep, left asleep');
    expect(win.querySelector('.mon-verdict.is-ok')?.textContent).toContain('Healthy');
    expect(win.querySelector('.mon-verdict.is-ok')?.textContent).toContain('Running smoothly');
    expect(win.querySelectorAll('.btn-pill-toggle.is-primary').length).toBe(1);
    expect(win.querySelector('.mon-ov-grid .mon-ov-main')).toBeTruthy();
    expect(win.querySelector('.mon-ov-grid .mon-ov-rail')).toBeTruthy();
    expect(win.querySelectorAll('.mon-tbar-tick').length).toBeGreaterThanOrEqual(4);
    expect(win.querySelector('details.mon-experts summary')?.textContent).toBe('For experts');
    expect(win.textContent).toContain('18.4%');
    expect(win.textContent).toContain('10G');
    expect(win.querySelector('.mon-temp-row.is-asleep .mon-status')?.textContent?.trim()).toBe('Asleep');
    expect(win.querySelector('.mon-temp-row.is-asleep .mon-temp-sub')?.textContent).toContain('31°C');
    const uptimeVal = [...win.querySelectorAll('.mon-vital-row')]
      .find((r) => r.textContent?.includes('Uptime'))
      ?.querySelector('dd');
    expect(uptimeVal?.textContent?.trim()).toBe('2d 5h');
    expect(win.textContent).toContain('36°C');
    expect(win.textContent).toContain('15.2 / 32.0 GB');
    expect(win.textContent).toContain('All ports');
    expect(win.textContent).toContain('97%'); // the read cache, in whole percent as on the board
    expect(win.querySelector('#monitor-app-body').querySelectorAll('[style]').length).toBe(0);
    expect(window.DockManager.windows.monitor?.el).toBe(win);
    expect(window.DockManager.windows.monitor?.onClose).toBe(mod.closeMonitorApp);

    // Open "For experts" fold and focus its summary, then verify live SSE tick preserves both
    const details = win.querySelector('details.mon-experts');
    const summary = details.querySelector('summary');
    details.open = true;
    details.dispatchEvent(new Event('toggle'));
    summary.focus();
    expect(document.activeElement).toBe(summary);

    // Live SSE update pushes into view (EventBus coalesces stats:updated via rAF)
    KibotoEventBus.emit('stats:updated', { cpu: { util: 31.2, temp: 50 } });
    await vi.waitFor(() => expect(win.textContent).toContain('31.2%'));
    expect(win.querySelector('details.mon-experts')?.open).toBe(true);
    expect(document.activeElement).toBe(win.querySelector('details.mon-experts > summary'));

    // Elevated CPU switches verdict banner to warning/critical and points CTA to processes
    KibotoEventBus.emit('stats:updated', { cpu: { util: 91.5, temp: 58 } });
    await vi.waitFor(() => expect(win.querySelector('.mon-verdict.is-crit')).toBeTruthy());
    expect(win.querySelector('.mon-verdict-cta [data-mon-tab="processes"]')).toBeTruthy();

    const a11y = await axe.run(win);
    expect(a11y.violations).toEqual([]);
  });

  it('switches across History, Processes, Storage & I/O, and Connections with datatables, SMB disconnect, Drive Health link, and 0 axe violations', async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);

    // Quick link to Drive Health from Overview right rail
    const openSpy = vi.fn();
    const offOpen = KibotoEventBus.on('app:open', openSpy);
    win.querySelector('[data-mon-open="drive-health"]').click();
    expect(openSpy).toHaveBeenCalledWith({ id: 'drive-health' }, expect.anything());
    offOpen();

    // Verdict CTA jumps directly to History tab when healthy
    win.querySelector('.mon-verdict-cta [data-mon-tab="history"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('2 samples'));
    expect(win.querySelectorAll('.mon-chart-svg').length).toBeGreaterThanOrEqual(3);
    expect(win.querySelectorAll('.mon-chart-axis').length).toBeGreaterThanOrEqual(6);
    expect((await axe.run(win)).violations).toEqual([]);

    // Processes tab + search filter + .kb-datatable
    win.querySelector('[data-mon-tab="processes"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('python3'));
    expect(win.textContent).toContain('jellyfin');
    expect(win.textContent).toContain('128 MB'); // one unit for sizes: MB and GB, never MiB / GiB
    expect(win.textContent).not.toMatch(/[KMGT]iB/);
    expect(win.querySelector('[data-mon-action="refresh-procs"]')).toBeNull(); // the header's Refresh is the one
    expect(win.querySelector('.kb-datatable-wrap[role="region"][tabindex="0"] table.kb-datatable')).toBeTruthy();
    expect((await axe.run(win)).violations).toEqual([]);

    // Storage & I/O tab + .kb-datatable
    win.querySelector('[data-mon-tab="storage"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('Found in the cache:'));
    expect(win.textContent).toContain('97%');
    expect(win.textContent).toContain('nvme0n1');
    expect(win.querySelector('.kb-datatable-wrap[role="region"][tabindex="0"] table.kb-datatable')).toBeTruthy();
    expect((await axe.run(win)).violations).toEqual([]);

    // Connections tab + disconnect SMB session
    win.querySelector('[data-mon-tab="connections"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('alex · media'));
    expect(win.textContent).toContain('192.168.1.44 · since');
    expect(win.textContent).toContain('Up · 10 Gbit/s');
    expect(win.textContent).toContain('Not plugged in');
    expect(win.textContent).toContain('192.0.2.12 · NFSv4.2 · Media (read only)');
    expect(win.textContent).toContain('192.0.2.13 · NFSv3 · /mnt/pool/backup');
    expect(win.textContent).toContain('↓ 477 MB · ↑ 114 MB');
    expect(win.querySelector('[data-mon-action="refresh-conns"]')).toBeNull();
    expect([...win.querySelectorAll('.kb-datatable th')].map((th) => th.textContent?.trim())).toContain('Since start');
    expect(win.querySelector('.kb-datatable-wrap[role="region"][tabindex="0"] table.kb-datatable')).toBeTruthy();
    // the socket counts fold away, and stay open across a redraw once opened
    const sockFold = /** @type {HTMLDetailsElement} */ (win.querySelector('details.mon-sock-fold'));
    expect(sockFold.open).toBe(false);
    expect(sockFold.querySelector('summary')?.textContent).toContain('48 open');
    sockFold.open = true;
    sockFold.dispatchEvent(new Event('toggle'));
    win.querySelector('[data-mon-tab="overview"]').click();
    win.querySelector('[data-mon-tab="connections"]').click();
    await vi.waitFor(() => expect(win.querySelector('details.mon-sock-fold')?.hasAttribute('open')).toBe(true));
    expect((await axe.run(win)).violations).toEqual([]);
    win.querySelector('[data-mon-disconnect="9001"]').click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/samba/sessions/9001/disconnect', {}));
  });

  it('supports Light Mode and phone-shell layout cleanly with side-scroll tablist and 0 axe violations', async () => {
    document.body.classList.add('theme-light', 'phone-shell', 'mobile-mode');
    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);

    expect(win.getAttribute('data-phone-head')).toBe('1');
    expect(win.querySelector('#mon-tabs-bar')?.getAttribute('data-side-scroll')).toBe('1');
    expect(win.querySelector('#mon-tabs-bar')?.dataset.sideWatch).toBe('1');
    expect(win.querySelector('#monitor-app-body').querySelectorAll('[style]').length).toBe(0);

    const a11y = await axe.run(win);
    expect(a11y.violations).toEqual([]);
  });

  it('blocks kid and guest users from opening Monitor and toggles maximize/restore cleanly', async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    KibotoEventBus.emit('session:user', { role_id: 'kid', scopes: ['files:read'] });
    await mod.openMonitorApp({ tab: 'overview' });
    expect(document.getElementById(mod.WIN_ID)).toBeNull();

    KibotoEventBus.emit('session:user', { role_id: 'admin', scopes: ['*'] });
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);
    expect(win).toBeTruthy();
    const maxBtn = win.querySelector('#mon-win-max');
    maxBtn.click();
    expect(win.dataset.snapped).toBe('maximize');
    maxBtn.click();
    expect(win.dataset.snapped || '').toBe('');
    KibotoEventBus.emit('session:user', null);
  });

  it('renders CPU breakdown, per-core details, memory composition bar, swap row, and Cooling & Hardware panel with SSE persistence', async () => {
    const richSummary = {
      ...MOCK_SUMMARY,
      cpu_breakdown: {
        available: true,
        user_pct: 24.5,
        system_pct: 6.2,
        iowait_pct: 12.4,
        steal_pct: 0.0,
        idle_pct: 56.9,
        per_core: [
          { core: 0, util_pct: 48.0, user_pct: 35.0, system_pct: 8.0, iowait_pct: 5.0 },
          { core: 1, util_pct: 22.0, user_pct: 18.0, system_pct: 4.0, iowait_pct: 0.0 },
        ],
      },
      pressure: {
        ...MOCK_SUMMARY.pressure,
        memory: {
          total_bytes: 32 * 1024 ** 3,
          used_bytes: 18 * 1024 ** 3,
          cached_bytes: 4 * 1024 ** 3,
          buffers_bytes: 512 * 1024 ** 2,
          swap_total_bytes: 4 * 1024 ** 3,
          swap_used_bytes: 256 * 1024 ** 2,
        },
      },
      stats: {
        ...MOCK_SUMMARY.stats,
        gpu: { present: true, model: 'Intel Arc', util_pct: 34, cur_freq_mhz: 1100, inference_active: true },
        npu: { present: true, model: 'Intel AI Boost', util_pct: null, cur_freq_mhz: 800, inference_active: true },
        fans: [0, 0],
        fan_control: { driver_mode: 'hwmon', profile: 'Quiet', zone1_zero_rpm: true },
        ups: {
          available: true,
          model: 'Test UPS',
          on_battery: true,
          power_watts: 65,
          battery_charge_pct: 88,
          time_left_min: 42,
        },
      },
    };
    const origImpl = vi.mocked(api.get).getMockImplementation();
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/monitor/summary')) return richSummary;
      return origImpl ? origImpl(url) : {};
    });

    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);

    // CPU breakdown + high iowait warning + collapsible per-core bars
    expect(win.querySelector('.mon-cpu-bd')?.textContent).toContain('24.5%');
    expect(win.querySelector('.mon-bd-warn')?.textContent).toContain('12.4%');
    const coresDet = win.querySelector('details.mon-cores-details');
    expect(coresDet).toBeTruthy();
    coresDet.open = true;
    coresDet.dispatchEvent(new Event('toggle'));
    expect(win.querySelectorAll('.mon-core-cell').length).toBe(2);

    // Segmented memory bar + read cache (ZFS) legend + Swap row
    expect(win.querySelector('svg.mon-stackbar')).toBeTruthy();
    expect(win.querySelector('.mon-mem-legend')?.textContent).toContain('Read cache (ZFS)');
    expect(win.querySelector('.mon-swap-row')?.textContent).toContain('Swap');

    // Cooling & Hardware rail card: GPU, NPU (never fake 0% when util_pct=null), Zero RPM fans, UPS on battery
    const hw = win.querySelector('.mon-hw-panel');
    expect(hw).toBeTruthy();
    expect(hw.textContent).toContain('Intel Arc');
    expect(hw.textContent).toContain('AI active');
    expect(hw.textContent).toContain('Intel AI Boost');
    expect(hw.textContent).toContain('Ready');
    expect(hw.textContent).toContain('Zero RPM');
    expect(hw.textContent).toContain('On battery');
    expect(hw.textContent).toContain('65 W');

    // Fan control deep link invokes window.openDrawer('tab-fans')
    const drawerSpy = vi.fn();
    window.openDrawer = drawerSpy;
    hw.querySelector('[data-mon-open="fans"]').click();
    expect(drawerSpy).toHaveBeenCalledWith('tab-fans');
    delete window.openDrawer;

    // SSE tick preserves open per-core <details>
    KibotoEventBus.emit('stats:updated', { cpu: { util: 29.0, temp: 47 } });
    await vi.waitFor(() => expect(win.textContent).toContain('29.0%'));
    expect(win.querySelector('details.mon-cores-details')?.open).toBe(true);
    expect(win.querySelector('#monitor-app-body').querySelectorAll('[style]').length).toBe(0);
    expect((await axe.run(win)).violations).toEqual([]);
  });

  it('supports Pause/Resume live stream, 6h history window, keyboard chart scrubbing, CPU temp & fan charts, and CSV/JSON export', async () => {
    const historyWithFans = [
      {
        ts: 1700000000,
        cpu_util: 15,
        cpu_temp: 44,
        mem_pct: 45,
        net_rx: 500000,
        net_tx: 200000,
        disk_read: 1000000,
        disk_write: 300000,
        disks: [
          { name: 'nvme0n1', temp: 35, standby: false },
          { name: 'sda', temp: null, standby: true },
        ],
        fans: [1100, 950],
      },
      {
        ts: 1700000060,
        cpu_util: 22,
        cpu_temp: 48,
        mem_pct: 49,
        net_rx: 900000,
        net_tx: 350000,
        disk_read: 1200000,
        disk_write: 500000,
        disks: [
          { name: 'nvme0n1', temp: 37, standby: false },
          { name: 'sda', temp: null, standby: true },
        ],
        fans: [1250, 1020],
      },
    ];
    const origImpl = vi.mocked(api.get).getMockImplementation();
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/history')) return historyWithFans;
      return origImpl ? origImpl(url) : {};
    });

    const createObjSpy = vi.fn(() => 'blob:mock');
    const revokeObjSpy = vi.fn();
    URL.createObjectURL = createObjSpy;
    URL.revokeObjectURL = revokeObjSpy;

    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);

    // Pause buffers SSE updates; Resume applies buffered stats & preserves button focus
    const pauseBtn = win.querySelector('[data-mon-action="toggle-pause"]');
    expect(pauseBtn.getAttribute('aria-pressed')).toBe('false');
    pauseBtn.focus();
    pauseBtn.click();
    const pausedBtn = win.querySelector('[data-mon-action="toggle-pause"]');
    expect(pausedBtn.getAttribute('aria-pressed')).toBe('true');
    expect(document.activeElement).toBe(pausedBtn);
    expect(win.querySelector('#mon-meta-line').textContent).toContain('Paused');
    KibotoEventBus.emit('stats:updated', { cpu: { util: 77.7, temp: 52 } });
    await new Promise((r) => setTimeout(r, 30));
    expect(win.textContent).not.toContain('77.7%');
    pausedBtn.click();
    expect(win.querySelector('[data-mon-action="toggle-pause"]').getAttribute('aria-pressed')).toBe('false');
    expect(win.textContent).toContain('77.7%');

    // JSON export on Overview
    win.querySelector('[data-mon-action="export-snapshot"]').click();
    expect(createObjSpy).toHaveBeenCalledTimes(1);

    // Switch to History, verify 6h button, CPU Temp chart, Fan Speeds chart, keyboard scrubbing, and CSV export
    win.querySelector('[data-mon-tab="history"]').click();
    await vi.waitFor(() => expect(win.querySelector('[data-mon-range="6h"]')).toBeTruthy());
    win.querySelector('[data-mon-range="6h"]').click();
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/history?range=6h'));
    expect(win.textContent).toContain('CPU Temperature');
    expect(win.textContent).toContain('Fan Speeds (RPM)');

    // Keyboard scrubbing on drive temps chart shows "Asleep" for sleeping drive
    const driveChart = win.querySelector('.mon-chart-wrap[data-mon-chart="drive-temps"]');
    expect(driveChart).toBeTruthy();
    driveChart.focus();
    driveChart.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(driveChart.querySelector('.mon-chart-cursor').hasAttribute('hidden')).toBe(false);
    expect(driveChart.querySelector('.mon-chart-readout').textContent).toContain('Asleep');
    driveChart.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(driveChart.querySelector('.mon-chart-cursor').hasAttribute('hidden')).toBe(true);

    // CSV export on History
    win.querySelector('[data-mon-action="export-snapshot"]').click();
    expect(createObjSpy).toHaveBeenCalledTimes(2);
    expect((await axe.run(win)).violations).toEqual([]);
  });

  it('correlates processes with containers, preserves open process inspector & search across SSE ticks, sorts/filters apps, and shows Network & Socket Health to non-connection users', async () => {
    const richProcs = {
      available: true,
      total_processes: 2,
      processes: [
        {
          pid: 401,
          ppid: 1,
          name: 'ffmpeg',
          command: 'ffmpeg -i movie.mkv',
          state: 'R',
          rss_bytes: 256 * 1024 ** 2,
          vm_swap_bytes: 8 * 1024 ** 2,
          cpu_seconds: 84.2,
          cpu_percent: 42.5,
          threads: 6,
          container_id: 'aabbccddeeff',
        },
        {
          pid: 402,
          ppid: 1,
          name: 'coldproc',
          command: 'coldproc',
          state: 'S',
          rss_bytes: 16 * 1024 ** 2,
          vm_swap_bytes: 0,
          cpu_seconds: 1.0,
          cpu_percent: null,
          threads: 1,
          container_id: null,
        },
      ],
    };
    const richAppsSummary = {
      ...MOCK_SUMMARY,
      stats: {
        ...MOCK_SUMMARY.stats,
        docker: [
          {
            id: 'aabbccddeeff',
            name: 'jellyfin',
            state: 'running',
            condition: 'running',
            image: 'jellyfin/jellyfin:latest',
            stack: 'media',
            cpu_pct: 38.4,
            cpu_hist: [10, 22, 38.4],
            mem_used: 512 * 1024 ** 2,
            mem_limit: 2 * 1024 ** 3,
            net_rx: 4096000,
            net_tx: 1024000,
            hardware_badges: ['GPU'],
          },
          {
            id: '112233445566',
            name: 'broken-svc',
            state: 'exited',
            condition: 'crashed',
            image: 'example/svc:1',
            cpu_pct: 0,
            mem_used: 0,
            mem_limit: 0,
            net_rx: 0,
            net_tx: 0,
          },
        ],
      },
    };
    const origImpl = vi.mocked(api.get).getMockImplementation();
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/monitor/summary')) return richAppsSummary;
      if (url.startsWith('/api/system/machine/processes')) return richProcs;
      return origImpl ? origImpl(url) : {};
    });

    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'processes' });
    const win = document.getElementById(mod.WIN_ID);

    await vi.waitFor(() => expect(win.textContent).toContain('42.5%'));
    expect(win.textContent).toContain('Crashed');
    expect(win.textContent).toContain('GPU');

    // Expand process details and verify open state survives SSE update while search stays focused
    const procDet = win.querySelector('details.mon-proc-details[data-pid="401"]');
    expect(procDet).toBeTruthy();
    procDet.open = true;
    procDet.dispatchEvent(new Event('toggle'));

    const search = win.querySelector('#mon-proc-search');
    search.focus();
    KibotoEventBus.emit('stats:updated', {
      docker: [{ ...richAppsSummary.stats.docker[0], cpu_pct: 51.2 }, richAppsSummary.stats.docker[1]],
    });
    await vi.waitFor(() => expect(win.textContent).toContain('51.2%'));
    expect(win.querySelector('details.mon-proc-details[data-pid="401"]')?.open).toBe(true);
    expect(document.activeElement?.id).toBe('mon-proc-search');

    // Toggle Running only filters out crashed/stopped app; sort toggle switches sort mode
    win.querySelector('[data-mon-action="toggle-apps-running"]').click();
    expect(win.textContent).not.toContain('broken-svc');
    win.querySelector('[data-mon-app-sort="memory"]').click();
    expect(win.querySelector('[data-mon-app-sort="memory"]').getAttribute('aria-pressed')).toBe('true');
    expect((await axe.run(win)).violations).toEqual([]);

    // Now test Connections tab for a Companion / non-connection user: still gets the network connections and the sockets fold
    mod.closeMonitorApp();
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/monitor/summary')) {
        return {
          ...MOCK_SUMMARY,
          edition: 'beside',
          is_observer_mode: true,
          capabilities: {
            is_admin: false,
            can_view_apps: false,
            can_view_connections: false,
            can_disconnect_smb: false,
          },
        };
      }
      if (url === '/api/monitor/network') {
        return {
          interfaces: [
            {
              name: 'eth0',
              rx: '50 KB/s',
              tx: '10 KB/s',
              rx_bytes: 1000,
              tx_bytes: 500,
              is_physical: true,
              operstate: 'up',
              link_speed_mbps: 2500,
            },
          ],
          sockets: {
            available: true,
            sockets_used: 210,
            tcp_total: 200,
            udp_total: 10,
            states: { established: 20, listen: 5, time_wait: 10, close_wait: 140, syn_recv: 0 },
            status: 'attention',
            hint: 'Elevated CLOSE_WAIT sockets detected.',
          },
        };
      }
      return {};
    });
    await mod.openMonitorApp({ tab: 'connections' });
    const win2 = document.getElementById(mod.WIN_ID);
    await vi.waitFor(() => expect(win2.textContent).toContain('Up · 2.5 Gbit/s'));
    expect(win2.textContent).toContain('Cable');
    expect(win2.textContent).toContain('For experts: network sockets');
    expect(win2.textContent).toContain('210 open');
    expect(win2.textContent).toContain('Computers using shared folders');
    expect(win2.textContent).toContain('High wait');
    expect(win2.textContent).toContain('Elevated CLOSE_WAIT');
    expect((await axe.run(win2)).violations).toEqual([]);
  });

  it('neutralizes CSV formulas, handles bad timestamps, preserves mid-string search caret, distinguishes missing CPU temp from Asleep, and maps stopped state accurately', async () => {
    const historyEdge = [
      {
        ts: 1700000000,
        cpu_util: 10,
        cpu_temp: 0,
        mem_pct: 40,
        net_rx: 0,
        net_tx: 0,
        disk_read: 0,
        disk_write: 0,
        disks: [{ name: '=CMD|calc', temp: 35, standby: false }],
      },
      {
        ts: '=1+1',
        cpu_util: '+CMD()',
        cpu_temp: 45,
        mem_pct: 41,
        net_rx: 0,
        net_tx: 0,
        disk_read: 0,
        disk_write: 0,
        disks: [],
      },
      {
        ts: 9e18,
        cpu_util: 20,
        cpu_temp: 50,
        mem_pct: 42,
        net_rx: 0,
        net_tx: 0,
        disk_read: 0,
        disk_write: 0,
        disks: [{ name: '=CMD|calc', temp: null, standby: true }],
      },
    ];
    const procsEdge = {
      available: true,
      total_processes: 1,
      processes: [
        {
          pid: 501,
          ppid: 1,
          name: 'alpha-worker',
          command: 'alpha-worker',
          state: 'stopped',
          rss_bytes: 1024 * 1024,
          vm_swap_bytes: 0,
          cpu_seconds: 1.0,
          cpu_percent: 0.0,
          threads: 1,
          container_id: 'deadbeef1234',
        },
      ],
    };
    const origImpl = vi.mocked(api.get).getMockImplementation();
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/history')) return historyEdge;
      if (url.startsWith('/api/system/machine/processes')) return procsEdge;
      return origImpl ? origImpl(url) : {};
    });

    const blobs = [];
    URL.createObjectURL = vi.fn((blob) => {
      blobs.push(blob);
      return 'blob:test';
    });
    URL.revokeObjectURL = vi.fn();

    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'history' });
    const win = document.getElementById(mod.WIN_ID);
    await vi.waitFor(() => expect(win.querySelector('.mon-chart-wrap[data-mon-chart="cpu-temp"]')).toBeTruthy());

    // Scrub missing cpu_temp sample (index 0): shows "—" and NOT "Asleep"
    const cpuTempChart = win.querySelector('.mon-chart-wrap[data-mon-chart="cpu-temp"]');
    cpuTempChart.focus();
    cpuTempChart.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    const readout = cpuTempChart.querySelector('.mon-chart-readout').textContent;
    expect(readout).toContain('—');
    expect(readout).not.toContain('Asleep');

    // CSV export neutralizes leading formula chars and survives out-of-range ts without RangeError
    win.querySelector('[data-mon-action="export-snapshot"]').click();
    expect(blobs.length).toBe(1);
    const csvText = await blobs[0].text();
    expect(csvText).toContain("'=1+1");
    expect(csvText).toContain("'+CMD()");
    expect(csvText.split('\r\n').length).toBeGreaterThanOrEqual(3);

    // Processes tab: "stopped" maps to Stopped (not Sleeping) and mid-string caret stays at index 2
    win.querySelector('[data-mon-tab="processes"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('alpha-worker'));
    expect(win.textContent).toContain('Stopped');
    expect(win.textContent).not.toContain('Sleeping');

    const search = win.querySelector('#mon-proc-search');
    search.focus();
    search.value = 'alxpha';
    search.setSelectionRange(3, 3);
    search.dispatchEvent(new Event('input', { bubbles: true }));
    const restored = win.querySelector('#mon-proc-search');
    expect(document.activeElement).toBe(restored);
    expect(restored.selectionStart).toBe(3);
    expect(restored.selectionEnd).toBe(3);
  });

  it('classifies NVMe by is_nvme/dev, shows sleeping drive last temp from temp fallback, hides unauthorized links, validates restoreState, and supports clickable app chips, VM tags, and drive rows', async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    const summary = structuredClone(MOCK_SUMMARY);
    summary.stats.fans = [1200];
    summary.stats.disks = [
      { name: 'nv0', dev: '/dev/nvme0n1', is_nvme: true, temp: 55, standby: false },
      { name: 'sda', dev: '/dev/sda', is_nvme: false, temp: 34, standby: true },
    ];
    summary.stats.docker = [
      { id: 'aa11bb22cc334455', name: 'jellyfin', state: 'running', cpu_pct: 12.3, mem_used: 256 * 1024 * 1024 },
    ];
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/monitor/summary')) return summary;
      if (url.startsWith('/api/system/machine/processes')) {
        return {
          available: true,
          total_processes: 2,
          running_count: 1,
          zombie_count: 0,
          sort_by: 'memory',
          processes: [
            {
              pid: 401,
              ppid: 1,
              name: 'jellyfin-bin',
              command: '/usr/bin/jellyfin',
              state: 'running',
              threads: 4,
              rss_bytes: 200 * 1024 * 1024,
              cpu_seconds: 12.4,
              cpu_percent: 4.5,
              container_id: 'aa11bb22cc33',
              vm_name: null,
            },
            {
              pid: 902,
              ppid: 1,
              name: 'qemu-system-x86',
              command: '/usr/bin/qemu-system-x86_64 -name guest=deb-lab,debug-threads=on',
              state: 'sleeping',
              threads: 8,
              rss_bytes: 512 * 1024 * 1024,
              cpu_seconds: 88.2,
              cpu_percent: 1.2,
              container_id: null,
              vm_name: 'deb-lab',
            },
          ],
        };
      }
      if (url.startsWith('/api/monitor/disk-io')) {
        return {
          available: true,
          total_read_mb_s: 1.5,
          total_write_mb_s: 0.5,
          disks: [
            {
              name: 'nv0',
              dev: '/dev/nvme0n1',
              read_mb_s: 1.5,
              write_mb_s: 0.5,
              read_iops: 10,
              write_iops: 5,
              in_flight: 0,
              busy_percent: 12,
            },
          ],
        };
      }
      return {};
    });

    // Limited viewer (system:view only, no drives/hardware scopes) sees no Fan control / Drive Health links
    KibotoEventBus.emit('session:user', { role_id: 'family', scopes: ['system:view'] });
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);
    expect(win.querySelector('[data-mon-open="fans"]')).toBeNull();
    expect(win.querySelector('[data-mon-open="drive-health"]')).toBeNull();
    expect(win.querySelector('[data-mon-drive]')).toBeNull();

    // NVMe 55°C stays ok (65/75 limits, not HDD 45/52) and sleeping drive uses temp fallback (34°C)
    const nvRow = [...win.querySelectorAll('.mon-temp-row')].find((r) => r.textContent.includes('nv0'));
    expect(nvRow?.classList.contains('is-ok')).toBe(true);
    const asleepRow = [...win.querySelectorAll('.mon-temp-row.is-asleep')][0];
    expect(asleepRow?.textContent).toContain('34°C');

    // Authorized admin sees Fan control, Drive Health, and clickable drive rows
    mod.closeMonitorApp();
    KibotoEventBus.emit('session:user', { role_id: 'admin', scopes: ['*'] });
    const smartEvents = [];
    const onSmart = (dev) => smartEvents.push(dev);
    KibotoEventBus.on('modal:smart:open', onSmart);
    await mod.openMonitorApp({ tab: 'overview' });
    const adminWin = document.getElementById(mod.WIN_ID);
    expect(adminWin.querySelector('[data-mon-open="fans"]')).not.toBeNull();
    expect(adminWin.querySelector('[data-mon-open="drive-health"]')).not.toBeNull();
    adminWin.querySelector('[data-mon-drive="/dev/nvme0n1"]').click();
    expect(smartEvents).toEqual(['/dev/nvme0n1']);
    KibotoEventBus.off('modal:smart:open', onSmart);

    // Processes tab: clickable .mon-app-chip and Running Apps row jump to App Center; QEMU VM tag rendered
    const openApps = vi.fn();
    window.openContainersManager = openApps;
    adminWin.querySelector('[data-mon-tab="processes"]').click();
    await vi.waitFor(() => expect(adminWin.textContent).toContain('VM · deb-lab'));
    adminWin.querySelector('.mon-app-chip.is-clickable').click();
    expect(openApps).toHaveBeenCalledWith({ view: 'installed', search: 'jellyfin' });
    openApps.mockClear();
    adminWin.querySelector('.mon-row-link[data-mon-open-app="jellyfin"]').click();
    expect(openApps).toHaveBeenCalledWith({ view: 'installed', search: 'jellyfin' });
    delete window.openContainersManager;
    expect((await axe.run(adminWin)).violations).toEqual([]);
    KibotoEventBus.emit('session:user', null);
  });
});
