import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { formatHugepagesLine, openHugepagesDialog } from '../components/management/hugepages-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('hugepages-dialog', () => {
  it('formats static hugepages summary for populated and null payloads', () => {
    expect(formatHugepagesLine({ hugepages_total: 64, hugepages_free: 20, hugepage_size_kb: 2048 })).toContain(
      '44 used / 64 total'
    );
    expect(formatHugepagesLine(null)).toContain('0 used / 0 total');
  });

  it('renders THP, static HugePages, and NUMA nodes with full & sparse payloads, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      thp_enabled: 'always',
      thp_defrag: 'madvise',
      hugepages_total: 64,
      hugepages_free: 32,
      hugepage_size_kb: 2048,
      anon_hugepages_bytes: 536870912,
      numa_node_count: 2,
      numa_nodes: [
        { node: 0, cpus: '0-7', mem_total_bytes: 16_000_000_000, mem_free_bytes: 8_000_000_000 },
        { node: 1, cpus: '', mem_total_bytes: 0, mem_free_bytes: 0 },
      ],
      hint: 'Consider madvise',
    });

    const dlg = await openHugepagesDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/hugepages');
    expect(dlg.textContent).toContain('always');
    expect(dlg.textContent).toContain('NUMA 0');
    expect(dlg.textContent).toContain('Consider madvise');

    api.get.mockResolvedValue({
      available: true,
      thp_enabled: '',
      thp_defrag: '',
      hugepages_total: 0,
      hugepages_free: 0,
      hugepage_size_kb: 0,
      anon_hugepages_bytes: 0,
      numa_nodes: [],
      hint: '',
    });
    dlg.querySelector('#hhpg-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('Single uniform memory domain');

    dlg.querySelector('[data-hhpg-close]').click();
    expect(document.getElementById('machine-hugepages-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, numa_nodes: [] });
      const dlgUnavail = await openHugepagesDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-hugepages-dialog')).toBeNull();

      api.get.mockRejectedValue('raw hp err');
      const dlgStr = await openHugepagesDialog();
      expect(dlgStr.querySelector('#hhpg-error').textContent).toContain('raw hp err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-hugepages-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('HugePages API error'));
      const dlgErr = await openHugepagesDialog();
      expect(dlgErr.querySelector('#hhpg-error').textContent).toContain('HugePages API error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
