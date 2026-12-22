import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { vmState } from '../components/vm/state.js';
import { drawContainers, lightItems, runLight } from '../components/vm/lxc-cards.js';
import { openLightTerminal } from '../components/vm/lxc-terminal.js';
import { askElevationPassword } from '../components/elevation-password.js';
import { createTerminalView } from '../components/terminal-view.js';
import { showToast } from '../toast.js';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() }, auth: { hasToken: vi.fn() } }));
vi.mock('../components/elevation-password.js', () => ({
  askElevationPassword: vi.fn(),
  needsPassword: (err) => err.error === 'elevation_needs_password',
}));
vi.mock('../components/terminal-view.js', () => ({ createTerminalView: vi.fn() }));
vi.mock('../toast.js', async (actual) => ({ ...(await actual()), showToast: vi.fn() }));

const $ = (sel) => document.querySelector(sel);
const lab = {
  name: 'lab',
  terminal: true,
  state: 'running',
  cpus: 2,
  memory_mb: 1024,
  stats: { cpu_pct: 5.3, memory_bytes: 64 * 2 ** 20, limit_bytes: 512 * 2 ** 20 },
};
const draw = (...containers) => drawContainers({ here: true, on: true, containers });
let ws, view;
beforeEach(() => {
  vi.resetAllMocks();
  document.body.innerHTML =
    '<div id="vm-grid"></div><div id="vm-ct-grid"></div><div id="vm-summary"></div><div id="vm-empty-state"></div><div id="vm-mem-used"></div><div id="vm-mem-free"></div><div id="vm-mem-split"></div><div id="vm-seg-running"></div>';
  vmState.list = [];
  vmState.telemetry = {
    memory_budget: { total_host_ram_gb: 32, allocated_vm_ram_gb: 0, safe_max_vm_ram_gb: 28, safe_headroom_gb: 13 },
  };
  api.post.mockImplementation(async (url) =>
    url.endsWith('/ticket') ? { ticket: 'zst_short' } : { permit: 'single' }
  );
  vi.stubGlobal(
    'WebSocket',
    class {
      static OPEN = 1;
      constructor(url) {
        ws = this;
        this.url = url;
        this.readyState = 1;
        this.send = vi.fn();
        this.close = vi.fn();
      }
    }
  );
  view = {
    ready: Promise.resolve(true),
    size: () => ({ cols: 88, rows: 24 }),
    focus: vi.fn(),
    write: vi.fn(),
    dispose: vi.fn(),
  };
  createTerminalView.mockReturnValue(view);
});

afterEach(() => {
  $('#vm-light-terminal .vmx-close')?.click();
  vi.unstubAllGlobals();
  vmState.lightMachines = [];
  vmState.list = [];
  vmState.telemetry = null;
});

it('counts only confirmed states, keeps the LXC-only library visible and counts actual bytes once', () => {
  draw(lab);
  expect($('#vm-empty-state').hidden).toBe(true);
  expect($('#vm-mem-used').textContent).toBe('64 MB');
  expect($('#vm-mem-free').textContent).toBe('13 GB');
  expect(parseFloat($('#vm-seg-running').style.width)).toBeGreaterThan(0);
  expect($('.vmlx-usage').textContent).toBe('CPU 5.3% · RAM 64 MB of 512 MB');
  const node = $('[data-ct="lab"]');
  vmState.list = [{ state: 'stopped' }, { state: 'running', ram_gb: 4 }, { template: true, state: 'stopped' }];
  Object.assign(vmState.telemetry.memory_budget, { allocated_vm_ram_gb: 4, given_back_gb: 1 });
  draw(
    { ...lab, stats: { ...lab.stats, memory_bytes: 256 * 2 ** 20 } },
    { name: 'off', state: 'stopped' },
    { name: 'new', state: 'creating' },
    { name: 'bad', state: 'unknown' }
  );
  expect($('#vm-summary').textContent).toBe('2 running2 off');
  expect($('[data-ct="lab"]')).toBe(node);
  expect($('.vmlx-usage').textContent).toContain('256 MB');
  expect($('#vm-mem-used').textContent).toBe('3.25 GB');
  expect($('#vm-mem-split').textContent).toContain('VMs hold 3 GB');
  draw({ ...lab, stats: {} });
  expect($('#vm-mem-used').textContent).toBe('—');
  expect($('.vmlx-usage').textContent).toContain('CPU —');
  vmState.list = [];
  draw();
  expect($('#vm-empty-state').hidden).toBe(false);
  expect($('#vm-summary').textContent).toBe('');
});

it('opens one terminal on double-click or the button, never on a menu or a stopped machine', async () => {
  draw({ ...lab, state: 'stopped' });
  runLight('lab', 'terminal');
  expect($('[data-ct-act="terminal"]')).toBeNull();
  draw(lab);
  expect(lightItems(lab).map((i) => i.cmd)).toContain('stop');
  const twice = (selector) => $(selector).dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
  twice('.vmx-menu-btn');
  expect(api.post).not.toHaveBeenCalled();
  twice('.vmx-screen');
  await vi.waitFor(() => expect(createTerminalView).toHaveBeenCalledTimes(1));
  await openLightTerminal('lab');
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(ws.url).toContain('/api/terminal/light/lab/ws?ticket=zst_short&permit=single');
  ws.onopen();
  expect(view.focus).toHaveBeenCalled();
  expect(JSON.parse(ws.send.mock.calls[0][0])).toEqual({ type: 'resize', cols: 88, rows: 24 });
  const io = createTerminalView.mock.calls[0][1];
  io.onData('hé');
  expect(new TextDecoder().decode(ws.send.mock.calls[1][0])).toBe('hé');
  ws.onmessage({ data: 'ok' });
  expect(view.write).toHaveBeenCalledWith('ok');
  ws.onclose({ code: 1000 });
  expect($('.vmlx-terminal-note').textContent).toContain('closed');
  $('.vmx-close').click();
  expect(view.dispose).toHaveBeenCalled();
  expect(ws.close).toHaveBeenCalled();
  $('[data-ct-act="terminal"]').click();
  await vi.waitFor(() => expect(createTerminalView).toHaveBeenCalledTimes(2));
  KibotoEventBus.emit('auth:session-locked');
  expect($('#vm-light-terminal')).toBeNull();
  expect(api.post.mock.calls.some(([url]) => url.includes('/stop'))).toBe(false);
});

it('handles cancellation, MFA, authorization and connection failures without a fallback shell', async () => {
  const challenge = { error: 'elevation_needs_password', body: { code_needed: true } };
  api.post.mockRejectedValueOnce(challenge);
  askElevationPassword.mockResolvedValueOnce(null);
  await openLightTerminal('lab');
  expect(createTerminalView).not.toHaveBeenCalled();
  api.post.mockRejectedValueOnce(new Error('refused'));
  await openLightTerminal('lab');
  expect(showToast).toHaveBeenCalled();
  api.post.mockRejectedValueOnce(challenge);
  askElevationPassword.mockImplementationOnce((body, request) =>
    request({ current_password: 'example', mfa_code: 'code' })
  );
  await openLightTerminal('lab');
  expect(api.post).toHaveBeenCalledWith('/api/terminal/light/lab/permit', {
    current_password: 'example',
    mfa_code: 'code',
  });
  ws.onclose({ code: 1011 });
  expect($('.vmlx-terminal-note').textContent).toContain('Could not open');
});
