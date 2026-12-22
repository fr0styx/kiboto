/** vmballoon-1: memory give-back. The setting sits in a machine's Processor & memory section, hidden
 *  for a machine with a PCI device; it is sent only when changed, so saving other settings never
 *  decides for a machine made before. Such a machine's Overview offers it in one click (or Not now).
 *  The Memory bar counts what machines that give memory back really hold. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { openVmEditModal, renderMemory, runCardAction } from '../components/vm-manager.js';
import {
  giveBackFieldHtml,
  giveBackPayload,
  givesBack,
  heldMemory,
  memoryFact,
  offerGiveBack,
  setGiveBack,
} from '../components/vm/give-back.js';
import { factGridHtml } from '../components/vm/page-overview.js';
import { EDIT_SECTIONS } from '../components/vm/edit-sections.js';
import { pendingWords } from '../components/vm/pending.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const PCI = [{ slot: '01:00.0', name: 'Graphics card' }];
const machine = (extra = {}) => ({ id: 'v1', name: 'web', state: 'stopped', os_family: 'linux', ram_gb: 8, ...extra });
const node = (markup) => {
  const div = document.createElement('div');
  div.innerHTML = String(markup);
  return div;
};

beforeEach(() => {
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset().mockResolvedValue([]);
  vi.mocked(showToast).mockReset();
  document.body.innerHTML = '';
  vmState.list = [];
  vmState.networks = [];
  vmState.reload = null;
  vmState.telemetry = { cpu_capacity: { host_threads: 4 }, memory_budget: { safe_slider_max_gb: 6 } };
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('who gives memory back', () => {
  it('is on only when set, never with a PCI device; a machine made before is offered it', () => {
    expect(givesBack(machine({ memory_give_back: true }))).toBe(true);
    expect(givesBack(machine())).toBe(false);
    expect(givesBack(machine({ memory_give_back: true, pci_passthrough: PCI }))).toBe(false);
    expect(offerGiveBack(machine())).toBe(true);
    expect(offerGiveBack(machine({ memory_give_back: false }))).toBe(false);
    expect(offerGiveBack(machine({ memory_give_back: true }))).toBe(false);
    expect(offerGiveBack(machine({ pci_passthrough: PCI }))).toBe(false);
    expect(offerGiveBack(null)).toBe(false);
  });
});

describe('the settings checkbox', () => {
  it('is drawn as the machine has it, with the Windows driver note for Windows', () => {
    const on = node(giveBackFieldHtml(machine({ memory_give_back: true })));
    expect(/** @type {HTMLInputElement} */ (on.querySelector('#vm-edit-give-back')).checked).toBe(true);
    expect(on.textContent).toContain('Give unused memory back to this Kiboto');
    expect(on.textContent).not.toContain('Balloon');
    const win = node(giveBackFieldHtml(machine({ os_family: 'windows' })));
    expect(/** @type {HTMLInputElement} */ (win.querySelector('#vm-edit-give-back')).checked).toBe(false);
    expect(win.textContent).toContain('Balloon driver and service');
  });

  it('is hidden for a machine with a PCI device', () => {
    expect(String(giveBackFieldHtml(machine({ memory_give_back: true, pci_passthrough: PCI })))).toBe('');
  });

  it('is sent only when changed', () => {
    const root = node(giveBackFieldHtml(machine()));
    const box = /** @type {HTMLInputElement} */ (root.querySelector('#vm-edit-give-back'));
    expect(giveBackPayload(root)).toEqual({});
    box.checked = true;
    expect(giveBackPayload(root)).toEqual({ memory_give_back: true });
    const was = node(giveBackFieldHtml(machine({ memory_give_back: true })));
    /** @type {HTMLInputElement} */ (was.querySelector('#vm-edit-give-back')).checked = false;
    expect(giveBackPayload(was)).toEqual({ memory_give_back: false });
    expect(giveBackPayload(node(''))).toEqual({});
  });

  it('belongs in Processor & memory and names its pending change', () => {
    expect(EDIT_SECTIONS.find((s) => s.id === 'size')?.fields).toContain('#vm-edit-give-back');
    expect(pendingWords([{ key: 'memory_give_back', was: null, now: true }])).toContain('giving unused memory back');
  });

  it('is saved from the settings dialog when ticked', async () => {
    const vm = machine();
    vmState.list = [vm];
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/v1') return { ...vm };
      if (url === '/api/vms/telemetry') return { memory_budget: {}, cpu_capacity: { host_threads: 8 } };
      return [];
    });
    api.put.mockResolvedValue({ id: 'v1' });
    expect(await openVmEditModal('v1')).not.toBeNull();
    const modal = /** @type {HTMLElement} */ (document.getElementById('modal-vm-edit'));
    const box = /** @type {HTMLInputElement} */ (modal.querySelector('#vm-edit-give-back'));
    expect(box.closest('section[data-sec="size"]')).not.toBeNull();
    box.checked = true;
    /** @type {HTMLButtonElement} */ (modal.querySelector('#vm-edit-submit')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put.mock.calls[0][1].memory_give_back).toBe(true);
  });

  it('is not sent from the settings dialog when left as it was', async () => {
    const vm = machine();
    vmState.list = [vm];
    api.get.mockImplementation(async (url) => (url === '/api/vms/v1' ? { ...vm } : []));
    api.put.mockResolvedValue({ id: 'v1' });
    expect(await openVmEditModal('v1')).not.toBeNull();
    /** @type {HTMLButtonElement} */ (document.querySelector('#vm-edit-submit')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect('memory_give_back' in api.put.mock.calls[0][1]).toBe(false);
  });
});

describe("the Overview's Memory fact", () => {
  it('offers it in one click for a machine made before, to those who may change machines', () => {
    const fact = memoryFact(machine(), true);
    expect(fact.v).toBe('8 GB · keeps all of it');
    const acts = node(fact.act);
    expect([...acts.querySelectorAll('[data-act]')].map((b) => /** @type {HTMLElement} */ (b).dataset.act)).toEqual([
      'give-back',
      'give-back-no',
    ]);
    expect(memoryFact(machine(), false).act).toBe('');
    expect(memoryFact(machine({ memory_give_back: false }), true).act).toBe('');
  });

  it('says when it gives memory back, and that Windows needs the service', () => {
    expect(memoryFact(machine({ memory_give_back: true }), true).v).toBe('8 GB · gives unused memory back');
    expect(memoryFact(machine({ memory_give_back: true, os_family: 'windows' }), true).v).toContain('Balloon service');
  });

  it('is one of the facts', () => {
    expect(node(factGridHtml(machine({ memory_give_back: true }))).textContent).toContain('gives unused memory back');
  });
});

describe('turning it on from the page', () => {
  it('saves it, says so and reads the list again', async () => {
    const reload = vi.fn();
    vmState.reload = reload;
    api.put.mockResolvedValue({});
    expect(await setGiveBack(machine(), true)).toBe(true);
    expect(api.put).toHaveBeenCalledWith('/api/vms/v1', { memory_give_back: true });
    expect(vi.mocked(showToast).mock.calls[0][0]).toBe('web gives unused memory back from its next start.');
    expect(reload).toHaveBeenCalled();
  });

  it('Not now keeps it off without a word', async () => {
    api.put.mockResolvedValue({});
    expect(await setGiveBack(machine(), false)).toBe(true);
    expect(api.put).toHaveBeenCalledWith('/api/vms/v1', { memory_give_back: false });
    expect(showToast).not.toHaveBeenCalled();
  });

  it('says why when this Kiboto refuses', async () => {
    api.put.mockRejectedValue(new Error('A machine with a PCI device passed through cannot give memory back.'));
    expect(await setGiveBack(machine(), true)).toBe(false);
    expect(vi.mocked(showToast).mock.calls[0]).toEqual([
      'A machine with a PCI device passed through cannot give memory back.',
      'error',
    ]);
    api.put.mockRejectedValue({});
    await setGiveBack(machine(), true);
    expect(vi.mocked(showToast).mock.calls[1][0]).toBe('This was not saved. Try again.');
  });

  it('runs from the page buttons', async () => {
    vmState.list = [machine()];
    api.put.mockResolvedValue({});
    runCardAction('v1', 'give-back');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/v1', { memory_give_back: true }));
    runCardAction('v1', 'give-back-no');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/v1', { memory_give_back: false }));
  });
});

describe('the Memory bar', () => {
  it('counts what machines really hold', () => {
    expect(heldMemory({ allocated_vm_ram_gb: 12, given_back_gb: 5.37 })).toEqual({ given: 12, back: 5.4, held: 6.6 });
    expect(heldMemory({ allocated_vm_ram_gb: 2.25 })).toEqual({ given: 2.25, back: 0, held: 2.25 });
    expect(heldMemory({ allocated_vm_ram_gb: 4, given_back_gb: 9 })).toEqual({ given: 4, back: 4, held: 0 });
    expect(heldMemory(null)).toEqual({ given: 0, back: 0, held: 0 });
  });

  it('draws the held part and says what was given back', () => {
    document.body.innerHTML = `<div id="vm-memory-segments"><span id="vm-seg-running"></span><span id="vm-seg-reserve"></span></div>
      <b id="vm-mem-used"></b><span id="vm-mem-back-row" hidden><b id="vm-mem-back"></b></span>`;
    const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
    renderMemory({ total_host_ram_gb: 32, host_reserve_gb: 3.2, allocated_vm_ram_gb: 12, given_back_gb: 4 });
    expect($('#vm-mem-used').textContent).toBe('8 GB');
    expect($('#vm-seg-running').style.width).toBe('25%');
    expect($('#vm-mem-back-row').hidden).toBe(false);
    expect($('#vm-mem-back').textContent).toBe('4 GB');
    expect($('#vm-memory-segments').getAttribute('aria-label')).toContain('Used by machines 8 GB');
    renderMemory({ total_host_ram_gb: 32, host_reserve_gb: 3.2, allocated_vm_ram_gb: 12 });
    expect($('#vm-mem-used').textContent).toBe('12 GB');
    expect($('#vm-mem-back-row').hidden).toBe(true);
  });
});
