import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { buildHardeningRows, mountTool } from '../components/management/clocksource-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openClocksourceDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('clocksource-dialog', () => {
  it('builds hardening rows for populated and null payloads', () => {
    expect(buildHardeningRows({ aslr_level: 2 })[0].val).toBe('2');
    expect(buildHardeningRows(null)[0].val).toBe('N/A');
  });

  it('renders attention & healthy clocksource payloads, refreshes', async () => {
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
    dlg.refresh();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('Healthy');
  });

  it('handles unavailable, and API errors', async () => {
    api.get.mockResolvedValue({ available: false });
    const dlgUnavail = await openClocksourceDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue('raw clk err');
    const dlgStr = await openClocksourceDialog();
    expect(dlgStr.querySelector('#hclk-error').textContent).toContain('raw clk err');

    api.get.mockRejectedValue(new Error('Clocksource API error'));
    const dlgErr = await openClocksourceDialog();
    expect(dlgErr.querySelector('#hclk-error').textContent).toContain('Clocksource API error');
  });
});
