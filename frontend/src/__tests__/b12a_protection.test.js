import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn() } }));
const { api } = await import('../api.js');
const { jobsHtml, installProtectionJobs, renderScrubCard } = await import('../components/management/protection.js');

const JOBS = [
  { kind: 'backup', id: 'b1', name: 'Photos to USB', status: 'ok', why: '', last_ok: 1700000000 },
  { kind: 'scrub', id: 'tank', name: 'tank', status: 'off', why: 'off: a scrub spins up the pool', enabled: false },
  { kind: 'scrub', id: 'array', name: 'Array', status: 'host_owned', why: 'Unraid runs its own checks' },
];

describe('B12a (REL-12): what protects your data', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="m"></div><section id="storage-scrub-card" hidden></section>';
  });

  it('lists every job with its state, and a switch only where Kiboto runs the check', () => {
    const div = document.createElement('div');
    div.innerHTML = String(jobsHtml(JOBS));
    expect(div.textContent).toContain('Photos to USB');
    expect(div.textContent).toContain('Run by the host');
    expect(div.querySelectorAll('[data-scrub-pool]')).toHaveLength(0); // Backup's list: no switch (setui-b)
    div.innerHTML = String(jobsHtml(JOBS, { switches: true })); // Storage › Drive care
    expect(div.querySelectorAll('[data-scrub-pool]')).toHaveLength(1);
    expect(div.querySelector('[data-scrub-pool="tank"]').checked).toBe(false);
  });

  it('switching the check on asks the server, which asks to confirm', async () => {
    api.get.mockResolvedValue({ jobs: JOBS });
    api.put.mockResolvedValue({});
    await renderScrubCard();
    const sw = document.querySelector('[data-scrub-pool="tank"]');
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/protection/scrub/tank', { enabled: true }));
  });

  it('a cancelled confirmation puts the switch back quietly', async () => {
    api.get.mockResolvedValue({ jobs: JOBS });
    api.put.mockRejectedValue(Object.assign(new Error('cancelled'), { error: 'cancelled' }));
    await renderScrubCard();
    const sw = document.querySelector('[data-scrub-pool="tank"]');
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(sw.checked).toBe(false));
  });

  it('the switch is on Storage › Drive care only; Backup’s list says so and opens it (setui-b)', async () => {
    api.get.mockResolvedValue({ jobs: JOBS });
    await installProtectionJobs(document.getElementById('m'));
    const m = /** @type {HTMLElement} */ (document.getElementById('m'));
    expect(m.querySelector('[data-scrub-pool]')).toBeNull();
    expect(m.textContent).toContain('Storage › Drive care');
    window.openManagementSection = vi.fn();
    /** @type {HTMLElement} */ (m.querySelector('[data-settings-open="storage/care"]')).click();
    expect(window.openManagementSection).toHaveBeenCalledWith('settings/storage/care');
    delete window.openManagementSection;
    const card = /** @type {HTMLElement} */ (document.getElementById('storage-scrub-card'));
    expect(await renderScrubCard()).toBe(true);
    expect(card.hidden).toBe(false);
    expect(card.querySelectorAll('tbody tr')).toHaveLength(2); // the checks only, no backup row
    api.get.mockResolvedValue({ jobs: JOBS.slice(0, 1) });
    expect(await renderScrubCard()).toBe(false); // no pool to check: no card
    expect(card.hidden).toBe(true);
    api.get.mockRejectedValue(new Error('403'));
    expect(await renderScrubCard()).toBe(false);
    expect(await renderScrubCard(null)).toBe(false);
  });
});
