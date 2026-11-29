import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { buildHardeningRows, openClocksourceDialog } from '../components/management/clocksource-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('clocksource-dialog', () => {
  it('builds hardening rows for populated and null payloads', () => {
    expect(buildHardeningRows({ aslr_level: 2 })[0].val).toBe('2');
    expect(buildHardeningRows(null)[0].val).toBe('N/A');
  });

  it('renders attention & healthy clocksource payloads, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      current_clocksource: 'hpet',
      available_clocksources: ['tsc', 'hpet'],
      aslr_level: 2,
      kptr_restrict: 1,
      dmesg_restrict: 1,
      unprivileged_bpf_disabled: 1,
      ptrace_scope: 1,
      status: 'attention',
      hint: 'Fallback from TSC',
    });

    const dlg = await openClocksourceDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/clocksource');
    expect(dlg.textContent).toContain('hpet');
    expect(dlg.textContent).toContain('Fallback from TSC');

    api.get.mockResolvedValue({
      available: true,
      current_clocksource: '',
      available_clocksources: [],
      status: 'ok',
      hint: '',
    });
    dlg.querySelector('#hclk-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('Healthy');

    dlg.querySelector('[data-hclk-close]').click();
    expect(document.getElementById('machine-clocksource-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false });
      const dlgUnavail = await openClocksourceDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-clocksource-dialog')).toBeNull();

      api.get.mockRejectedValue('raw clk err');
      const dlgStr = await openClocksourceDialog();
      expect(dlgStr.querySelector('#hclk-error').textContent).toContain('raw clk err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-clocksource-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Clocksource API error'));
      const dlgErr = await openClocksourceDialog();
      expect(dlgErr.querySelector('#hclk-error').textContent).toContain('Clocksource API error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
