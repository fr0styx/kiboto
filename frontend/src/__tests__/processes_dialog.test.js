import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterProcesses, mountTool } from '../components/management/processes-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openProcessesDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('processes-dialog', () => {
  it('filters processes by name, command, state, or PID', () => {
    const rows = [
      { pid: 101, name: 'python3', command: 'python3 -m uvicorn', state: 'running' },
      { pid: 202, name: 'ffmpeg', command: 'ffmpeg -i a.mp4', state: 'sleeping' },
    ];
    expect(filterProcesses(rows, '')).toHaveLength(2);
    expect(filterProcesses(rows, 'uvicorn')).toEqual([rows[0]]);
    expect(filterProcesses(rows, '202')).toEqual([rows[1]]);
  });

  it('renders processes, switches sort mode, filters, refreshes', async () => {
    api.get.mockResolvedValue({
      available: true,
      total_processes: 2,
      running_count: 1,
      zombie_count: 1,
      sort_by: 'memory',
      processes: [
        {
          pid: 101,
          name: 'python3',
          command: 'python3 -m uvicorn',
          state: 'running',
          threads: 4,
          rss_bytes: 500_000_000,
          cpu_seconds: 12.5,
        },
        { pid: 303, name: 'defunct', command: 'defunct', state: 'zombie', threads: 1, rss_bytes: 0, cpu_seconds: 0 },
      ],
    });

    const dlg = await openProcessesDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/processes?sort_by=memory&limit=40');
    expect(dlg.textContent).toContain('python3');
    expect(dlg.textContent).toContain('Zombie');

    dlg.querySelector('[data-hpr-sort="cpu"]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/processes?sort_by=cpu&limit=40');

    const input = dlg.querySelector('#hpr-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hpr-list').textContent).toContain('No matching');
  });

  it('handles unavailable state and API failures cleanly', async () => {
    api.get.mockResolvedValue({
      available: false,
      total_processes: 0,
      running_count: 0,
      zombie_count: 0,
      sort_by: 'memory',
      processes: [],
    });
    const dlgUnavail = await openProcessesDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue(new Error('Could not read processes.'));
    const dlgErr = await openProcessesDialog();
    expect(dlgErr.querySelector('#hpr-error').textContent).toContain('Could not read processes.');
  });
});
