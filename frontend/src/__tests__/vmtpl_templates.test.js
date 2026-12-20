/** vmtpl: machine templates. "Make this a template…" on a stopped machine (asks first, the template
 *  copy picked), the Template badge and the Templates section, and "New machine from this
 *  template…" (a linked clone picked, or a full copy), driven as a person would. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { initVmManager, loadVmDashboard, runCardAction } from '../components/vm-manager.js';
import { vmState } from '../components/vm/state.js';
import { mainActions, moreItems, roomProblem } from '../components/vm/card.js';
import { sheetItems } from '../components/vm/phone-sheet.js';
import { stateBadge } from '../components/vm/words.js';
import { closeMachinePage } from '../components/vm/page.js';
import { clearHistoryForTesting } from '../components/vm/live.js';
import { freeName, identityWords, openFromTemplateDialog, openMakeTemplateDialog } from '../components/vm/templates.js';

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

const MACHINE = { id: 'vm-g', name: 'golden', state: 'stopped', os_family: 'linux', vcpus: 1, ram_gb: 2 };
const TEMPLATE = { ...MACHINE, id: 'vm-t', name: 'golden template', template: true };
const MEM = { safe_headroom_gb: 1 };
const ADMIN = { scopes: ['*'] };
const LOOKER = { scopes: ['vms:read'] };

const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const go = (m) => /** @type {HTMLButtonElement} */ (m.querySelector('[data-x="go"]'));
const pick = (m, name, value) => {
  const r = /** @type {HTMLInputElement} */ (m.querySelector(`input[name="${name}"][value="${value}"]`));
  r.checked = true;
  r.dispatchEvent(new Event('change'));
};

let list = [];
function routes(url) {
  if (url === '/api/vms/telemetry') return Promise.resolve({ kvm: { state: 'active' }, memory_budget: MEM });
  if (url === '/api/vms' || url === '/api/vms?light=1') return Promise.resolve(list);
  if (url === '/api/jobs') return Promise.resolve({ active: [], history: [{ id: 'job:1', status: 'done' }] });
  return Promise.resolve([]);
}

beforeEach(() => {
  vi.clearAllMocks();
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockImplementation(routes);
  document.body.innerHTML = '';
  vmState.list = [MACHINE, TEMPLATE];
  vmState.reload = vi.fn();
  /** @type {any} */ (globalThis).kibotoUser = ADMIN;
});

afterEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('what a template offers', () => {
  it('a stopped machine offers "Make this a template…"; a running one does not', () => {
    expect(moreItems(MACHINE, true).map((i) => i.cmd)).toContain('make-template');
    expect(moreItems({ ...MACHINE, state: 'running' }, true).map((i) => i.cmd)).not.toContain('make-template');
    expect(moreItems(MACHINE, false).map((i) => i.cmd)).not.toContain('make-template');
  });

  it('a template has a Template badge, no Start, and makes new machines', () => {
    expect(stateBadge(TEMPLATE)).toEqual({ text: 'Template', tone: 'plain' });
    expect(moreItems(TEMPLATE, true).map((i) => i.cmd)).toEqual(['from-template', 'export', 'delete']);
    expect(moreItems(TEMPLATE, false)).toEqual([]);
    const held = moreItems(
      { ...TEMPLATE, held: 'Linked machines made from this template use its disk: kid-pc.' },
      true
    );
    expect(held.find((i) => i.cmd === 'delete')).toMatchObject({
      disabled: true,
      hint: expect.stringContaining('kid-pc'),
    });
    const main = String(mainActions(TEMPLATE, true));
    expect(main).toContain('data-act="from-template"');
    expect(main).not.toContain('data-act="start"');
    expect(String(mainActions(TEMPLATE, false))).toBe('');
    expect(roomProblem({ ...TEMPLATE, ram_gb: 8 }, MEM)).toBe(''); // it never starts: no memory to find
    expect(roomProblem({ ...MACHINE, ram_gb: 8 }, MEM)).not.toBe('');
  });

  it('on a phone its sheet offers a new machine and no snapshot', () => {
    const sheet = sheetItems(TEMPLATE, true, true);
    expect(sheet.tiles.find((x) => x.k === 'start')).toMatchObject({ act: 'from-template' });
    expect(sheet.rows.map((r) => r.k)).not.toContain('take');
    expect(sheetItems(MACHINE, true, true).tiles.find((x) => x.k === 'start')).toMatchObject({ act: 'start' });
  });

  it('finds a free name and says what happens to the identity inside', () => {
    expect(freeName('golden template', [{ name: 'Golden Template' }, { name: 'golden template 2' }])).toBe(
      'golden template 3'
    );
    expect(identityWords({ os_family: 'windows' }, true)).toContain('run sysprep');
    expect(identityWords({ os_family: 'windows' })).toContain('prepared with sysprep');
    expect(identityWords({ os_family: 'linux', cloud_init_user: 'sam' })).toContain('cloud-init identity');
    expect(identityWords({ os_family: 'linux' })).toContain('keeps the identity');
  });
});

describe('the Templates section', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
    window._vmManagerInitialized = false;
    vmState.loaded = false;
    closeMachinePage();
    clearHistoryForTesting();
  });

  it('lists templates under their own heading, out of the machines and their counts', async () => {
    list = [MACHINE, TEMPLATE];
    initVmManager();
    await loadVmDashboard();
    expect($('#vm-grid [data-vm-id="vm-g"]')).not.toBeNull();
    expect($('#vm-grid [data-vm-id="vm-t"]')).toBeNull();
    const tile = $('#vm-tpl-grid [data-vm-id="vm-t"]');
    expect(tile.querySelector('.vmx-state').textContent).toBe('Template');
    expect($('#vm-tpl-head').hidden).toBe(false);
    expect($('#vm-tpl-head').textContent).toBe('Templates');
    expect($('#vm-summary').textContent).toContain('1 off');
    list = [MACHINE];
    await loadVmDashboard();
    expect($('#vm-tpl-head').hidden).toBe(true);
    expect($('#vm-tpl-grid').children).toHaveLength(0);
  });

  it('opens the dialogs from the menu items', async () => {
    list = [MACHINE, TEMPLATE];
    initVmManager();
    await loadVmDashboard();
    runCardAction('vm-g', 'make-template');
    await vi.waitFor(() => expect(document.getElementById('modal-vm-template')).not.toBeNull());
    runCardAction('vm-t', 'from-template');
    await vi.waitFor(() => expect(document.getElementById('modal-vm-from-template')).not.toBeNull());
  });
});

describe('making a template', () => {
  it('asks first with the template copy picked, and makes the copy as a job', async () => {
    api.post.mockResolvedValue({ status: 'started', vm_id: 'vm-new', job_id: 'job:1' });
    const m = openMakeTemplateDialog(MACHINE);
    expect(m.querySelector('.smart-modal-title').textContent).toContain('Make golden a template');
    expect(/** @type {HTMLInputElement} */ (m.querySelector('input[value="copy"]')).checked).toBe(true);
    expect(/** @type {HTMLInputElement} */ (m.querySelector('#vmx-tpl-name')).value).toBe('golden template 2');
    expect(m.textContent).toContain('keeps the identity');
    go(m).click();
    await vi.waitFor(() => expect(vmState.reload).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-g/template', { keep_original: true, name: 'golden template 2' });
    expect(showToast).toHaveBeenCalledWith('golden template 2 is a template now.', 'success');
  });

  it('turns the machine itself into the template when that is chosen', async () => {
    api.post.mockResolvedValue({ status: 'ok', vm_id: 'vm-g', job_id: null });
    const m = openMakeTemplateDialog({ ...MACHINE, os_family: 'windows' });
    expect(m.textContent).toContain('run sysprep in it first');
    pick(m, 'vmx-tpl-kind', 'convert');
    expect(/** @type {HTMLElement} */ (m.querySelector('.vmx-tpl-name')).hidden).toBe(true);
    go(m).click();
    await vi.waitFor(() => expect(vmState.reload).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-g/template', { keep_original: false });
    expect(showToast).toHaveBeenCalledWith('golden is a template now.', 'success');
  });

  it('says why when it is refused, and Go works again', async () => {
    const err = Object.assign(new Error('409'), {
      body: { text_key: 'srv.vmx_must_be_off', params: {} },
    });
    api.post.mockRejectedValue(err);
    const m = openMakeTemplateDialog(MACHINE);
    go(m).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(showToast.mock.calls[0][0]).toContain('The template was not made: Shut the machine down first');
    expect(go(m).disabled).toBe(false);
  });

  it('keeps a bad name from being sent', () => {
    const m = openMakeTemplateDialog(MACHINE);
    /** @type {HTMLInputElement} */ (m.querySelector('#vmx-tpl-name')).value = 'a/b';
    go(m).click();
    expect(api.post).not.toHaveBeenCalled();
  });
});

describe('a new machine from a template', () => {
  it('makes a linked clone by default, with a name of its own', async () => {
    api.post.mockResolvedValue({ status: 'ok', vm_id: 'vm-n', job_id: null, fresh: 'cloud-init', warning: '' });
    const m = openFromTemplateDialog({ ...TEMPLATE, cloud_init_user: 'sam' });
    expect(m.querySelector('.smart-modal-title').textContent).toContain('New machine from golden template');
    expect(/** @type {HTMLInputElement} */ (m.querySelector('input[value="linked"]')).checked).toBe(true);
    expect(/** @type {HTMLInputElement} */ (m.querySelector('#vmx-from-name')).value).toBe('golden 1');
    expect(m.textContent).toContain('own network address');
    expect(m.textContent).toContain('cloud-init identity');
    go(m).click();
    await vi.waitFor(() => expect(vmState.reload).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-t/clone', { name: 'golden 1', linked: true });
    expect(showToast).toHaveBeenCalledWith('golden 1 is ready.', 'success');
  });

  it('makes a full copy when that is chosen, and says when its seed disc was not made', async () => {
    api.post.mockResolvedValue({ status: 'started', vm_id: 'vm-n', job_id: 'job:1', warning: 'disk full' });
    const m = openFromTemplateDialog(TEMPLATE);
    pick(m, 'vmx-from-kind', 'full');
    go(m).click();
    await vi.waitFor(() => expect(vmState.reload).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-t/clone', { name: 'golden 1', linked: false });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('cloud-init disc was not made'), 'warning');
  });

  it('says why when the machine was not made', async () => {
    api.post.mockRejectedValue(Object.assign(new Error('A linked clone needs a qcow2 system disk.'), { body: {} }));
    const m = openFromTemplateDialog(TEMPLATE);
    go(m).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(showToast.mock.calls[0][0]).toBe('The machine was not made: A linked clone needs a qcow2 system disk.');
  });

  it('a person who may only look sees no template button', () => {
    /** @type {any} */ (globalThis).kibotoUser = LOOKER;
    expect(String(mainActions(TEMPLATE))).toBe('');
    expect(moreItems(TEMPLATE)).toEqual([]);
  });
});
