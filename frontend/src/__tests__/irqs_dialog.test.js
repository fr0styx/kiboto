import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterIrqRows, openIrqsDialog } from '../components/management/irqs-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('irqs-dialog', () => {
  it('filters IRQ rows by number, description, and null rows', () => {
    const rows = [{ irq: '42', description: 'eth0-rx-0' }, { irq: '43', description: 'nvme0q1' }, {}];
    expect(filterIrqRows(rows, '')).toHaveLength(3);
    expect(filterIrqRows(null, '')).toEqual([]);
    expect(filterIrqRows(null, '42')).toEqual([]);
    expect(filterIrqRows(rows, '42')).toEqual([rows[0]]);
    expect(filterIrqRows(rows, 'nvme')).toEqual([rows[1]]);
    expect(filterIrqRows(rows, 'zzz')).toEqual([]);
  });

  it('renders balanced & imbalanced IRQs, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      cpu_count: 4,
      total_irqs: 350000,
      imbalanced_count: 1,
      irqs: [
        { irq: '42', description: 'eth0-rx-0', total: 250000, top_cpu: 0, top_cpu_pct: 99.2, imbalanced: true },
        { irq: '43', description: 'nvme0q1', total: 0, top_cpu: 0, top_cpu_pct: 25.0, imbalanced: false },
      ],
    });

    const dlg = await openIrqsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/interrupts?limit=30');
    expect(dlg.textContent).toContain('IRQ 42');
    expect(dlg.textContent).toContain('Single-CPU hotspot');

    const input = dlg.querySelector('#hirq-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hirq-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({ available: true, cpu_count: 0, total_irqs: 0, imbalanced_count: 0, irqs: [] });
    dlg.querySelector('#hirq-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hirq-close]').click();
    expect(document.getElementById('machine-irqs-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, irqs: [] });
      const dlgUnavail = await openIrqsDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-irqs-dialog')).toBeNull();

      api.get.mockRejectedValue('raw irq err');
      const dlgStr = await openIrqsDialog();
      expect(dlgStr.querySelector('#hirq-error').textContent).toContain('raw irq err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-irqs-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('IRQ API error'));
      const dlgErr = await openIrqsDialog();
      expect(dlgErr.querySelector('#hirq-error').textContent).toContain('IRQ API error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
