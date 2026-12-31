/**
 * PR 3b frontend tests: hot-swap detach/rescan buttons in Replace Guide and Chassis Visualizer,
 * Btrfs live free-bay guidance, SSE disks_changed bus refresh, and offsite-backup USB auto_backup guard.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';

const apiMock = {
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  request: vi.fn(),
};

vi.mock('../api.js', () => ({ api: apiMock }));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn((_title, _msg, onConfirm) => onConfirm?.()),
  showPromptToast: vi.fn(),
}));

const { bodyHtml, openReplaceGuide, takeOutHtml } = await import('../components/drive-replace-guide.js');
const { renderChassisTwin } = await import('../components/chassis-visualizer.js');
const { usbCardHtml, usbSettingsHtml } = await import('../components/offsite-backup.js');
const { applyStats } = await import('../components/dashboard.js');
const { state } = await import('../state.js');

const baseGuide = (over = {}) => ({
  dev: 'sdb',
  serial: 'SER-HOT-1',
  model: 'IronWolf 8TB',
  size_bytes: 8_000_000_000_000,
  verdict: 'soon',
  system: false,
  bay: { kind: 'bay', slot: 2, label: 'Bay 2', mapped: true },
  take_out: { how: 'hot_swap', host_says: true },
  can_detach: true,
  btrfs_live_bay: false,
  managed: true,
  platform: 'generic_linux',
  pool: { id: 'tank', name: 'Tank', fs: 'zfs', profile: 'mirror', status: 'DEGRADED', members: 2, missing: 1 },
  replaceable: true,
  redundancy: { key: 'one_left', can_lose: 1, params: { n: 1, missing: 0 } },
  others: [{ dev: 'sda', verdict: 'ok', bay: { kind: 'bay', slot: 1, label: '', mapped: true } }],
  spares: [],
  used_drives: 0,
  progress: { running: false, percent: null },
  out: { out: true, since: 1700000000, can: false, why: '', may: true },
  checked_at: 1700000000,
  ...over,
});

describe('PR 3b drive hot-swap UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('renders Prepare to pull (spin down & detach) and Btrfs live free-bay guidance in takeOutHtml', () => {
    const zfsHtml = String(takeOutHtml(baseGuide()));
    expect(zfsHtml).toContain('data-rg-detach');
    expect(zfsHtml).toContain('Prepare to pull (spin down &amp; detach)');

    const detachedHtml = String(takeOutHtml(baseGuide(), true));
    expect(detachedHtml).toContain('data-rg-detached');
    expect(detachedHtml).not.toContain('data-rg-detach>');

    const btrfsHtml = String(
      takeOutHtml(
        baseGuide({
          can_detach: false,
          btrfs_live_bay: true,
          pool: { id: 'media', name: 'Media', fs: 'btrfs', profile: 'raid1', status: 'ONLINE', members: 2, missing: 0 },
        })
      )
    );
    expect(btrfsHtml).toContain('data-rg-btrfs-live');
    expect(btrfsHtml).toContain('free bay');
    expect(btrfsHtml).not.toContain('data-rg-detach');

    // Fixed SATA and M.2 NVMe must NEVER show live Btrfs free-bay guidance
    const fixedBtrfsHtml = String(
      takeOutHtml(
        baseGuide({
          take_out: { how: 'power_off', host_says: false },
          can_detach: false,
          btrfs_live_bay: true,
          pool: { id: 'media', name: 'Media', fs: 'btrfs', profile: 'raid1', status: 'ONLINE', members: 2, missing: 0 },
        })
      )
    );
    expect(fixedBtrfsHtml).not.toContain('data-rg-btrfs-live');

    const nvmeBtrfsHtml = String(
      takeOutHtml(
        baseGuide({
          dev: 'nvme0n1',
          can_detach: false,
          btrfs_live_bay: true,
          pool: { id: 'media', name: 'Media', fs: 'btrfs', profile: 'raid1', status: 'ONLINE', members: 2, missing: 0 },
        })
      )
    );
    expect(nvmeBtrfsHtml).not.toContain('data-rg-btrfs-live');
  });

  it('renders Scan for new drive on Pick step and wires detach, rescan, and disks:changed SSE refresh', async () => {
    const guide = baseGuide();
    apiMock.get.mockImplementation(async (url) => {
      if (url.includes('/replace-guide')) return guide;
      if (url.includes('/arrivals')) return { drives: [] };
      return {};
    });
    apiMock.post.mockResolvedValue({ detached: true, spun_down: true, hosts_scanned: ['host0'], added: ['sdc'] });

    const pickHtml = String(bodyHtml(guide, [], 5));
    expect(pickHtml).toContain('data-rg-rescan');

    const dlg = await openReplaceGuide('sdb');
    // Go to Swap step (index 4) and click Prepare to pull
    dlg.querySelector('[data-rg-step="4"]').click();
    const detachBtn = dlg.querySelector('[data-rg-detach]');
    expect(detachBtn).toBeTruthy();
    detachBtn.click();
    await vi.waitFor(() =>
      expect(apiMock.post).toHaveBeenCalledWith('/api/storage/disks/sdb/detach', { serial: 'SER-HOT-1' })
    );
    expect(dlg.querySelector('[data-rg-detached]')).toBeTruthy();

    // Go to Pick step (index 5) and click Scan for new drive
    dlg.querySelector('[data-rg-step="5"]').click();
    const rescanBtn = dlg.querySelector('[data-rg-rescan]');
    expect(rescanBtn).toBeTruthy();
    rescanBtn.click();
    await vi.waitFor(() => expect(apiMock.post).toHaveBeenCalledWith('/api/storage/disks/rescan', {}));

    // SSE disks:changed triggers immediate refresh while open
    const callsBefore = apiMock.get.mock.calls.length;
    KibotoEventBus.emit('disks:changed', { added: ['sdd'], removed: [], timestamp: 42 });
    await vi.waitFor(() => expect(apiMock.get.mock.calls.length).toBeGreaterThan(callsBefore));

    // Close unsubscribes from disks:changed
    dlg.querySelector('[data-rg-close]').click();
    const callsAfterClose = apiMock.get.mock.calls.length;
    KibotoEventBus.emit('disks:changed', { added: ['sde'], removed: [], timestamp: 43 });
    expect(apiMock.get.mock.calls.length).toBe(callsAfterClose);
  });

  it('renders Scan for drives and Safe remove on free hot-swap SATA bays in Chassis Visualizer', async () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const config = {
      managed: true,
      profile: 'tower_desktop',
      total_bays: 2,
      chassis_label: 'DESKTOP TOWER (2-BAY)',
      bays: [
        {
          slot_index: 1,
          is_populated: true,
          mapped: true,
          disk: {
            dev: 'sda',
            model: 'Pool Drive',
            serial: 'SER-POOL',
            transport: 'sata',
            size_formatted: '4.0 TB',
            role: 'data',
            health: 'ok',
            hot_swap: true,
            in_pool: true,
          },
        },
        {
          slot_index: 2,
          is_populated: true,
          mapped: true,
          disk: {
            dev: 'sdb',
            model: 'Free HotSwap',
            serial: 'SER-FREE',
            transport: 'sata',
            size_formatted: '4.0 TB',
            role: 'data',
            health: 'ok',
            hot_swap: true,
            in_pool: false,
          },
        },
      ],
      nvme_slots: [],
      available_drives: [],
    };
    apiMock.post.mockResolvedValue({ hosts_scanned: ['host0'], added: ['sdc'], detached: true });
    apiMock.request.mockResolvedValue({ ok: true, json: async () => config });

    renderChassisTwin(container, config.bays, { chassisConfig: config });

    const rescanBtn = container.querySelector('#chassis-rescan-drives-btn');
    expect(rescanBtn).toBeTruthy();
    // Only free bay 2 (sdb) has Safe remove; pool bay 1 (sda) does not
    const detachBtns = container.querySelectorAll('.bay-detach-btn');
    expect(detachBtns).toHaveLength(1);
    expect(detachBtns[0].dataset.detachDev).toBe('sdb');

    rescanBtn.click();
    await vi.waitFor(() => expect(apiMock.post).toHaveBeenCalledWith('/api/storage/disks/rescan', {}));

    container.querySelector('.bay-detach-btn').click();
    await vi.waitFor(() =>
      expect(apiMock.post).toHaveBeenCalledWith(
        '/api/storage/disks/sdb/detach',
        { serial: 'SER-FREE' },
        { confirmed: true }
      )
    );

    // showDangerConfirm receives plain unescaped text (toast.js escapes it)
    const { showDangerConfirm } = await import('../toast.js');
    expect(showDangerConfirm).toHaveBeenCalledWith(
      'Safe remove drive',
      'Spin down and detach /dev/sdb so it can be pulled safely?',
      expect.any(Function)
    );

    // SSE disks:changed refreshes connected chassis container
    const reqBefore = apiMock.request.mock.calls.length;
    KibotoEventBus.emit('disks:changed', { added: ['sdd'], removed: [], timestamp: 99 });
    await vi.waitFor(() => expect(apiMock.request.mock.calls.length).toBeGreaterThan(reqBefore));

    // Disconnecting container unsubscribes on next event without extra fetches
    container.remove();
    const reqAfterRemove = apiMock.request.mock.calls.length;
    KibotoEventBus.emit('disks:changed', { added: ['sde'], removed: [], timestamp: 100 });
    expect(apiMock.request.mock.calls.length).toBe(reqAfterRemove);
  });

  it('disables and annotates usb_auto_backup when auto_backup_supported is false on Kiboto OS', () => {
    const htmlOs = usbCardHtml(
      { offer: true, auto_backup: true },
      {
        opens_disks: true,
        auto_backup_supported: false,
        auto_backup_reason: 'Open the USB drive first, then start the backup.',
        disks: [],
        can_open: [],
      }
    );
    const wrap = document.createElement('div');
    wrap.innerHTML = htmlOs;
    const toggle = /** @type {HTMLInputElement} */ (wrap.querySelector('input[name="usb_auto_backup"]'));
    expect(toggle.disabled).toBe(true);
    expect(toggle.checked).toBe(false);
    expect(wrap.querySelector('[data-usb-auto-note]')?.textContent).toContain('Open the USB drive first');

    const htmlCompanion = usbSettingsHtml({ offer: true, auto_backup: true }, { auto_backup_supported: true });
    wrap.innerHTML = htmlCompanion;
    const compToggle = /** @type {HTMLInputElement} */ (wrap.querySelector('input[name="usb_auto_backup"]'));
    expect(compToggle.disabled).toBe(false);
    expect(compToggle.checked).toBe(true);
    expect(wrap.querySelector('[data-usb-auto-note]')).toBeNull();
  });

  it('dashboard applyStats emits disks:changed once without clobbering latestStats', () => {
    state.latestStats = { cpu: { temp: 40 } };
    const seen = [];
    const unsub = KibotoEventBus.on('disks:changed', (detail) => seen.push(detail));
    try {
      applyStats({ disks_changed: { added: ['sdc'], removed: [], timestamp: 12345 } });
      applyStats({ disks_changed: { added: ['sdc'], removed: [], timestamp: 12345 } });
      expect(seen).toHaveLength(1);
      expect(seen[0]).toEqual({ added: ['sdc'], removed: [], timestamp: 12345 });
      expect(state.latestStats).toEqual({ cpu: { temp: 40 } });
    } finally {
      unsub();
    }
  });
});
