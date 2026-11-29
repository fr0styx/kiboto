import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterSoftnetCpus, openNetSoftnetDialog } from '../components/management/net-softnet-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('net-softnet-dialog', () => {
  it('filters CPUs with drops/squeezes and null inputs', () => {
    const rows = [
      { cpu: 0, processed: 1000, dropped: 0, time_squeeze: 0 },
      { cpu: 1, processed: 2000, dropped: 3, time_squeeze: 0 },
      { cpu: 2, processed: 3000, dropped: 0, time_squeeze: 5 },
      {},
    ];
    expect(filterSoftnetCpus(rows, false)).toHaveLength(4);
    expect(filterSoftnetCpus(null, true)).toEqual([]);
    expect(filterSoftnetCpus(rows, true)).toEqual([rows[1], rows[2]]);
  });

  it('renders conntrack & CPU stats, toggles issue filter, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      conntrack_count: 1200,
      conntrack_max: 65536,
      conntrack_pct: 1.83,
      total_dropped: 2,
      total_time_squeeze: 5,
      cpu_count: 2,
      cpus: [
        { cpu: 0, processed: 50000, dropped: 2, time_squeeze: 5 },
        { cpu: 1, processed: 40000, dropped: 0, time_squeeze: 0 },
      ],
      status: 'attention',
      hint: 'SoftIRQ drops detected',
    });

    const dlg = await openNetSoftnetDialog();
    expect(api.get).toHaveBeenCalledWith('/api/network/diagnostics/softnet');
    expect(dlg.textContent).toContain('1200 / 65536');
    expect(dlg.textContent).toContain('SoftIRQ drops detected');

    dlg.querySelector('[data-nsfn-mode="issues"]').click();
    expect(dlg.querySelector('#nsfn-list').textContent).toContain('CPU 0');
    expect(dlg.querySelector('#nsfn-list').textContent).not.toContain('CPU 1');
    dlg.querySelector('[data-nsfn-mode="all"]').click();

    api.get.mockResolvedValue({
      available: true,
      conntrack_count: null,
      conntrack_max: null,
      conntrack_pct: null,
      total_dropped: 0,
      total_time_squeeze: 0,
      cpu_count: 0,
      cpus: [],
      hint: '',
    });
    dlg.querySelector('#nsfn-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('No SoftIRQ packet drops');

    dlg.querySelector('[data-nsfn-close]').click();
    expect(document.getElementById('net-softnet-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, cpus: [] });
      const dlgUnavail = await openNetSoftnetDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('net-softnet-dialog')).toBeNull();

      api.get.mockRejectedValue('raw softnet err');
      const dlgStr = await openNetSoftnetDialog();
      expect(dlgStr.querySelector('#nsfn-error').textContent).toContain('raw softnet err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('net-softnet-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Softnet API error'));
      const dlgErr = await openNetSoftnetDialog();
      expect(dlgErr.querySelector('#nsfn-error').textContent).toContain('Softnet API error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
