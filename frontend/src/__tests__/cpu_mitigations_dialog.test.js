import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterVulnerabilities, mountTool } from '../components/management/cpu-mitigations-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openCpuMitigationsDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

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

  it('renders all states, filters by pill and search, refreshes', async () => {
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
    dlg.refresh();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('handles unavailable, and API errors', async () => {
    api.get.mockResolvedValue({ available: false, vulnerabilities: [] });
    const dlgUnavail = await openCpuMitigationsDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue('raw cpu err');
    const dlgStr = await openCpuMitigationsDialog();
    expect(dlgStr.querySelector('#hcm-error').textContent).toContain('raw cpu err');

    api.get.mockRejectedValue(new Error('CPU mitigations failed'));
    const dlgErr = await openCpuMitigationsDialog();
    expect(dlgErr.querySelector('#hcm-error').textContent).toContain('CPU mitigations failed');
  });
});
