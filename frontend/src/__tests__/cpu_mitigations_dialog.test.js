import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterVulnerabilities, openCpuMitigationsDialog } from '../components/management/cpu-mitigations-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('cpu-mitigations-dialog', () => {
  it('filters vulnerabilities by state, query, and null/sparse rows', () => {
    const rows = [
      { name: 'mds', state: 'vulnerable', detail: 'Vulnerable: SMT' },
      { name: 'spectre_v2', state: 'mitigated', detail: 'Mitigation: IBRS' },
      {},
    ];
    expect(filterVulnerabilities(rows, 'all', '')).toHaveLength(3);
    expect(filterVulnerabilities(null, '', '')).toEqual([]);
    expect(filterVulnerabilities(rows, 'vulnerable', '')).toEqual([rows[0]]);
    expect(filterVulnerabilities(rows, 'all', 'IBRS')).toEqual([rows[1]]);
    expect(filterVulnerabilities(rows, 'all', 'zzz')).toEqual([]);
  });

  it('renders all states, filters by pill and search, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      model: 'Test CPU',
      microcode: '0x1e',
      smt: 'on',
      vulnerable_count: 1,
      mitigated_count: 1,
      not_affected_count: 1,
      vulnerabilities: [
        { name: 'mds', state: 'vulnerable', detail: 'Vulnerable' },
        { name: 'spectre_v2', state: 'mitigated', detail: 'Mitigation: IBRS' },
        { name: 'meltdown', state: 'not_affected', detail: 'Not affected' },
        { name: 'custom_x', state: 'unknown', detail: 'Unclassified' },
      ],
    });

    const dlg = await openCpuMitigationsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/cpu-mitigations');
    expect(dlg.textContent).toContain('0x1e');
    expect(dlg.textContent).toContain('Vulnerable');
    expect(dlg.textContent).toContain('Unknown');

    dlg.querySelector('[data-hcm-st="vulnerable"]').click();
    expect(dlg.querySelector('#hcm-list').textContent).toContain('mds');
    expect(dlg.querySelector('#hcm-list').textContent).not.toContain('meltdown');
    dlg.querySelector('[data-hcm-st="mitigated"]').click();
    dlg.querySelector('[data-hcm-st="not_affected"]').click();
    dlg.querySelector('[data-hcm-st="all"]').click();

    const input = dlg.querySelector('#hcm-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hcm-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({
      available: true,
      model: '',
      microcode: '',
      smt: '',
      vulnerable_count: 0,
      mitigated_count: 0,
      not_affected_count: 0,
      vulnerabilities: [],
    });
    dlg.querySelector('#hcm-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hcm-close]').click();
    expect(document.getElementById('machine-cpu-mitigations-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, vulnerabilities: [] });
      const dlgUnavail = await openCpuMitigationsDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-cpu-mitigations-dialog')).toBeNull();

      api.get.mockRejectedValue('raw cpu err');
      const dlgStr = await openCpuMitigationsDialog();
      expect(dlgStr.querySelector('#hcm-error').textContent).toContain('raw cpu err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-cpu-mitigations-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('CPU mitigations failed'));
      const dlgErr = await openCpuMitigationsDialog();
      expect(dlgErr.querySelector('#hcm-error').textContent).toContain('CPU mitigations failed');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
