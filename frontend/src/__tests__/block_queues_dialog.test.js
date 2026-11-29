import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterBlockQueues, openBlockQueuesDialog } from '../components/block-queues-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('block-queues-dialog', () => {
  it('filters block devices across name, model, scheduler, and null rows', () => {
    const rows = [
      { device: 'nvme0n1', model: 'SSD Pro', scheduler: 'none' },
      { device: 'sda', model: 'NAS HDD', scheduler: 'mq-deadline' },
      {},
    ];
    expect(filterBlockQueues(rows, '')).toHaveLength(3);
    expect(filterBlockQueues(null, '')).toEqual([]);
    expect(filterBlockQueues(null, 'sda')).toEqual([]);
    expect(filterBlockQueues(rows, 'Pro')).toEqual([rows[0]]);
    expect(filterBlockQueues(rows, 'mq-deadline')).toEqual([rows[1]]);
    expect(filterBlockQueues(rows, 'zzz')).toEqual([]);
  });

  it('renders SSD & HDD queues with and without hints, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      device_count: 2,
      devices: [
        {
          device: 'nvme0n1',
          model: 'SSD Pro',
          rotational: false,
          scheduler: 'none',
          read_ahead_kb: 128,
          nr_requests: 1023,
          logical_block_size: 512,
          physical_block_size: 512,
          trim_supported: true,
          write_cache: 'write back',
          hint: '',
        },
        {
          device: 'sda',
          model: '',
          rotational: true,
          scheduler: '',
          read_ahead_kb: 0,
          nr_requests: 0,
          logical_block_size: 0,
          physical_block_size: 0,
          trim_supported: false,
          write_cache: '',
          hint: 'Low read-ahead',
        },
      ],
    });

    const dlg = await openBlockQueuesDialog();
    expect(api.get).toHaveBeenCalledWith('/api/storage/disks/queues');
    expect(dlg.textContent).toContain('/dev/nvme0n1');
    expect(dlg.textContent).toContain('TRIM supported');
    expect(dlg.textContent).toContain('HDD');
    expect(dlg.textContent).toContain('Low read-ahead');

    const input = dlg.querySelector('#bque-filter');
    input.value = 'none-match';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#bque-list').textContent).toContain('No matching');

    dlg.querySelector('#bque-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-bque-close]').click();
    expect(document.getElementById('block-queues-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, device_count: 0, devices: [] });
      const dlgUnavail = await openBlockQueuesDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('block-queues-dialog')).toBeNull();

      api.get.mockRejectedValue('raw queue err');
      const dlgStr = await openBlockQueuesDialog();
      expect(dlgStr.querySelector('#bque-error').textContent).toContain('raw queue err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('block-queues-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Block queue failed'));
      const dlgErr = await openBlockQueuesDialog();
      expect(dlgErr.querySelector('#bque-error').textContent).toContain('Block queue failed');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
