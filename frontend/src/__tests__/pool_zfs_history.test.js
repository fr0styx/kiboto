import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
  },
}));

import { zfsHistoryButtonHtml } from '../components/chassis-visualizer.js';
import { filterHistoryRows, openZfsHistoryDialog } from '../components/pool-zfs-history.js';

const SAMPLE = {
  pool_id: 'tank',
  command_count: 2,
  commands: [
    { timestamp: '2026-11-28.21:43:15', command: 'zfs set quota=none tank/doorshare' },
    { timestamp: '2026-11-28.21:00:00', command: 'zpool scrub tank' },
  ],
  event_count: 2,
  error_event_count: 1,
  events: [
    { timestamp: 'Nov 28 2026 21:44:00', event_class: 'ereport.fs.zfs.checksum', severity: 'warning' },
    { timestamp: 'Nov 28 2026 21:29:00', event_class: 'sysevent.fs.zfs.history_event', severity: 'info' },
  ],
};

describe('pool-zfs-history', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
  });

  it('filters rows case-insensitively and renders button only on unlocked ZFS pools', () => {
    expect(filterHistoryRows(SAMPLE.commands, 'scrub', 'command')).toHaveLength(1);
    expect(filterHistoryRows(SAMPLE.commands, '', 'command')).toHaveLength(2);
    expect(zfsHistoryButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs', locked: false })).toContain(
      'btn-pool-zfs-history'
    );
    expect(zfsHistoryButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs', locked: true })).toBe('');
    expect(zfsHistoryButtonHtml({ id: 'media', name: 'media', fs_type: 'btrfs' })).toBe('');
  });

  it('displays commands, switches to kernel events, filters live, and closes', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    const dlg = await openZfsHistoryDialog('tank', 'tank');
    expect(dlg.textContent).toContain('zfs set quota=none tank/doorshare');
    expect(dlg.textContent).toContain('1 error/fault event');

    const filter = /** @type {HTMLInputElement} */ (dlg.querySelector('#zh-filter'));
    filter.value = 'scrub';
    filter.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#zh-list')?.textContent).toContain('zpool scrub tank');
    expect(dlg.querySelector('#zh-list')?.textContent).not.toContain('doorshare');

    filter.value = '';
    filter.dispatchEvent(new Event('input'));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zh-tab="events"]')).click();
    expect(dlg.querySelector('#zh-list')?.textContent).toContain('ereport.fs.zfs.checksum');
    expect(dlg.querySelector('#zh-list')?.textContent).toContain('Attention');

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zh-close]')).click();
    expect(document.getElementById('pool-zfs-history-dialog')).toBeNull();
  });

  it('displays API errors cleanly', async () => {
    apiGet.mockRejectedValueOnce(new Error('pool exported'));
    const dlg = await openZfsHistoryDialog('tank');
    expect(dlg.querySelector('#zh-error')?.textContent).toContain('pool exported');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zh-close]')).click();
  });
});
