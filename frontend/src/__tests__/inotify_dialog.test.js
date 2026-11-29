import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterInotifyConsumers, openInotifyDialog } from '../components/management/inotify-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('inotify-dialog', () => {
  it('filters inotify consumers by name, PID, and null rows', () => {
    const rows = [
      { pid: 200, name: 'syncthing', instances: 2, watches: 500 },
      { pid: 300, name: 'immich', instances: 1, watches: 100 },
      {},
    ];
    expect(filterInotifyConsumers(rows, '')).toHaveLength(3);
    expect(filterInotifyConsumers(null, '')).toEqual([]);
    expect(filterInotifyConsumers(null, 'sync')).toEqual([]);
    expect(filterInotifyConsumers(rows, 'sync')).toEqual([rows[0]]);
    expect(filterInotifyConsumers(rows, '300')).toEqual([rows[1]]);
    expect(filterInotifyConsumers(rows, 'zzz')).toEqual([]);
  });

  it('renders full & sparse inotify payloads, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      max_user_watches: 524288,
      max_user_instances: 1024,
      aio_nr: 64,
      aio_max_nr: 65536,
      active_instances: 3,
      active_watches: 600,
      watch_usage_pct: 0.11,
      hint: 'Healthy headroom',
      consumers: [
        { pid: 200, name: 'syncthing', instances: 2, watches: 500 },
        { pid: 201, name: 'idle', instances: 0, watches: 0 },
      ],
    });

    const dlg = await openInotifyDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/inotify?limit=25');
    expect(dlg.textContent).toContain('syncthing');
    expect(dlg.textContent).toContain('500 watches');
    expect(dlg.textContent).toContain('Kernel AIO slots');

    const input = dlg.querySelector('#hino-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hino-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({
      available: true,
      max_user_watches: 0,
      max_user_instances: 0,
      aio_nr: 0,
      aio_max_nr: 0,
      active_instances: 0,
      active_watches: 0,
      watch_usage_pct: null,
      hint: '',
      consumers: [],
    });
    dlg.querySelector('#hino-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hino-close]').click();
    expect(document.getElementById('machine-inotify-dialog')).toBeNull();
  });

  it('handles showModal/close, backdrop click, cancel, unavailable, and API errors', async () => {
    const origShow = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
    try {
      api.get.mockResolvedValue({ available: false, consumers: [] });
      const dlgUnavail = await openInotifyDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-inotify-dialog')).toBeNull();

      api.get.mockRejectedValue('raw inotify err');
      const dlgStr = await openInotifyDialog();
      expect(dlgStr.querySelector('#hino-error').textContent).toContain('raw inotify err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-inotify-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Inotify API failed'));
      const dlgErr = await openInotifyDialog();
      expect(dlgErr.querySelector('#hino-error').textContent).toContain('Inotify API failed');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
