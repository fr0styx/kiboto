/** vmfixh: the processor count in a machine's settings said "1 vCPUs". */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { openVmEditModal } from '../components/vm-manager.js';
import { vmState } from '../components/vm/state.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));

beforeEach(() => {
  document.body.innerHTML = '';
  vmState.list = [];
  vmState.telemetry = { memory_budget: { safe_slider_max_gb: 16 }, cpu_capacity: { host_threads: 8 } };
  api.get.mockReset();
  api.get.mockImplementation(async (url) =>
    url === '/api/vms/vm-p' ? { id: 'vm-p', name: 'Den', state: 'stopped', ram_gb: 2, vcpus: 1 } : {}
  );
});

describe('the processor count', () => {
  it('says 1 vCPU, and 2 vCPUs as the slider moves', async () => {
    await openVmEditModal('vm-p', { id: 'vm-p', name: 'Den' });
    const shown = /** @type {HTMLElement} */ (document.getElementById('vm-edit-vcpu-display'));
    expect(shown.textContent).toBe('1 vCPU');
    const slider = /** @type {HTMLInputElement} */ (document.getElementById('vm-edit-vcpu-slider'));
    slider.value = '2';
    slider.dispatchEvent(new Event('input'));
    expect(shown.textContent).toBe('2 vCPUs');
    slider.value = '1';
    slider.dispatchEvent(new Event('input'));
    expect(shown.textContent).toBe('1 vCPU');
  });
});
