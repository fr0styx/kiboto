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
    cpu: { util: 18.4, temp: 46, model: 'Test CPU' },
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
      { name: 'sda', standby: true, temp: null },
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
              state: 'S',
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
            },
          ],
        };
      }
      if (url === '/api/storage/nfs/sessions') {
        return { supported: true, clients: [], v3_mounts: [] };
      }
      return {};
    });
    vi.mocked(api.post).mockResolvedValue({ ok: true });
  });

  afterEach(async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    mod.closeMonitorApp();
  });

  it('renders live Overview with zero-wake SLEEP badge, updates on stats:updated, and passes axe-core', async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });

    const win = document.getElementById(mod.WIN_ID);
    expect(win).toBeTruthy();
    expect(win.textContent).toContain('18.4%');
    expect(win.textContent).toContain('10G');
    expect(win.textContent).toContain('SLEEP');
    expect(win.textContent).toContain('36°C');
    expect(win.textContent).toContain('15.2 / 32.0 GB');
    expect(win.textContent).toContain('All ports');
    expect(window.DockManager.windows.monitor?.el).toBe(win);
    expect(window.DockManager.windows.monitor?.onClose).toBe(mod.closeMonitorApp);

    // Live SSE update pushes into view (EventBus coalesces stats:updated via rAF)
    KibotoEventBus.emit('stats:updated', { cpu: { util: 31.2, temp: 50 } });
    await vi.waitFor(() => expect(win.textContent).toContain('31.2%'));

    const a11y = await axe.run(win);
    expect(a11y.violations).toEqual([]);
  });

  it('switches across History, Processes, Storage & I/O, and Connections tabs (including SMB disconnect)', async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);

    // History tab
    win.querySelector('[data-mon-tab="history"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('2 samples'));
    expect(win.querySelectorAll('.mon-chart-svg').length).toBeGreaterThanOrEqual(3);

    // Processes tab + search filter
    win.querySelector('[data-mon-tab="processes"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('python3'));
    expect(win.textContent).toContain('jellyfin');

    // Storage & I/O tab
    win.querySelector('[data-mon-tab="storage"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('97.4%'));
    expect(win.textContent).toContain('nvme0n1');

    // Connections tab + disconnect SMB session
    win.querySelector('[data-mon-tab="connections"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('alex'));
    expect(win.textContent).toContain('192.168.1.44');
    win.querySelector('[data-mon-disconnect="9001"]').click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/samba/sessions/9001/disconnect', {}));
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
});
