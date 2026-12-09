/** vmui-b: a machine's settings in sections with a side nav, plain words first and the technical
 *  term second, Network near the top instead of last. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { openVmEditModal } from '../components/vm-manager.js';
import { vmState } from '../components/vm/state.js';
import { EDIT_SECTIONS, sectionize } from '../components/vm/edit-sections.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));

const VM = { id: 'vm-s', name: 'Den', state: 'stopped', ram_gb: 4, vcpus: 2, firmware: 'uefi' };

beforeEach(() => {
  document.body.innerHTML = '';
  vmState.list = [];
  vmState.telemetry = { memory_budget: { safe_slider_max_gb: 16 }, cpu_capacity: { host_threads: 8 } };
  api.get.mockReset();
  api.get.mockImplementation(async (url) => {
    if (url.includes('/budget')) return { safe_slider_max_gb: 16 };
    if (url === '/api/vms/vm-s') return { ...VM };
    return {};
  });
});

const ids = (m) => [...m.querySelectorAll('.vme-sec')].map((s) => /** @type {HTMLElement} */ (s).dataset.sec);

describe("a machine's settings (audit problem 3)", () => {
  it('puts every field in a titled section, Network right after the size, nothing left over', async () => {
    await openVmEditModal('vm-s', { ...VM });
    const m = /** @type {HTMLElement} */ (document.getElementById('modal-vm-edit'));
    const got = ids(m);
    expect(got.slice(0, 3)).toEqual(['general', 'size', 'network']);
    expect(got).toEqual(expect.arrayContaining(['disks', 'display', 'devices', 'startup', 'sharing', 'advanced']));
    expect(got.at(-1)).not.toBe('network');
    const where = (sel) => /** @type {HTMLElement} */ (m.querySelector(sel)?.closest('.vme-sec'))?.dataset.sec;
    expect(where('#vm-edit-name')).toBe('general');
    expect(where('#vm-edit-vcpu-slider')).toBe('size');
    expect(where('#vm-edit-network')).toBe('network');
    expect(where('#vm-edit-disk-bus')).toBe('disks');
    expect(where('#vm-edit-tpm')).toBe('startup');
    expect(where('input[name="vm-edit-firmware"]')).toBe('startup');
    expect(where('#vm-edit-clip-channel')).toBe('advanced');
    // the fields kept their ids and nothing sits loose beside the sections except the running note
    expect(m.querySelectorAll('.smart-modal-body > :not(.vme-layout):not(.kb-box)').length).toBe(0);
    expect(m.querySelector('.vmx-edit-extra')).toBeNull();
  });

  it('labels say it plainly first and give the technical term second', async () => {
    await openVmEditModal('vm-s', { ...VM });
    const text = /** @type {HTMLElement} */ (document.getElementById('modal-vm-edit')).textContent;
    expect(text).toContain('Modern start-up (UEFI): needed for Windows 11');
    expect(text).toContain('Security chip (TPM 2.0): needed for Windows 11');
    expect(text).toContain('Processors (vCPUs)');
    expect(text).toContain('Settings of Den');
    expect(text).not.toContain('OVMF / UEFI');
    expect(text).not.toContain('Appliance description');
  });

  it('the nav moves to a section and marks it; sectionizing twice changes nothing', async () => {
    await openVmEditModal('vm-s', { ...VM });
    const m = /** @type {HTMLElement} */ (document.getElementById('modal-vm-edit'));
    const nav = /** @type {HTMLElement} */ (m.querySelector('.vme-nav'));
    expect([...nav.querySelectorAll('[data-sec]')].length).toBe(ids(m).length);
    const scrolled = vi.fn();
    /** @type {any} */ (m.querySelector('#vme-sec-network')).scrollIntoView = scrolled;
    /** @type {HTMLElement} */ (nav.querySelector('[data-sec="network"]')).click();
    expect(scrolled).toHaveBeenCalled();
    expect(nav.querySelector('[aria-current="true"]')?.getAttribute('data-sec')).toBe('network');
    expect(document.activeElement?.id).toBe('vme-sec-network-h');
    const before = m.innerHTML;
    sectionize(m);
    expect(m.innerHTML).toBe(before);
    expect(EDIT_SECTIONS.map((s) => s.id)).toContain('sharing');
  });
});
