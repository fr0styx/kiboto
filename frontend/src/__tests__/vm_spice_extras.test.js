/** SPICE extras (ADR 0031 B3): how the SPICE guest agent goes in, in Screen with sound and the Desktop app dialog. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), downloadBlob: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../utils.js', async (importOriginal) => ({ ...(await importOriginal()), copyText: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { copyText } from '../utils.js';
import { agentHintHtml, agentLines, copyAgentLine } from '../components/vm/spice-extras.js';
import { closeSpiceView, loadSpice, openSpiceView } from '../components/vm/spice-view.js';
import { openDesktopAppDialog } from '../components/vm/desktop-app.js';

const APT = 'sudo apt install -y spice-vdagent';
const ONE = { system: 'linux', command: APT, commands: [], exe: '' };
const ANY = { system: 'linux', command: '', commands: [APT, 'apk add spice-vdagent'], exe: '' };
const WIN = { system: 'windows', command: '', commands: [], exe: 'virtio-win-guest-tools.exe' };

const box = (markup) => {
  const div = document.createElement('div');
  div.innerHTML = String(markup);
  return div;
};

beforeEach(() => {
  document.body.innerHTML = '';
});

afterEach(() => {
  closeSpiceView();
  vi.clearAllMocks();
  vi.useRealTimers();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('the SPICE agent lines', () => {
  it('shows the one line of a known family with its Copy', () => {
    const div = box(agentHintHtml(ONE));
    expect(div.textContent).toMatch(/Paste this line into its terminal/);
    expect([...div.querySelectorAll('code')].map((c) => c.textContent)).toEqual([APT]);
    expect(div.querySelector('[data-spice-copy="0"]').textContent).toMatch(/Copy the line/);
    expect(div.querySelector('details')).toBeNull();
  });

  it('folds every family’s line when the family is not known', () => {
    const div = box(agentHintHtml(ANY));
    expect(div.textContent).toMatch(/the line for its system/);
    expect(div.querySelectorAll('details code')).toHaveLength(2);
    expect(agentLines(ANY)).toEqual([APT, 'apk add spice-vdagent']);
  });

  it('points Windows to the guest tools disc, and says nothing for other systems', () => {
    const div = box(agentHintHtml(WIN));
    expect(div.textContent).toMatch(/guest tools disc/);
    expect(div.textContent).toContain('virtio-win-guest-tools.exe');
    expect(div.querySelector('code')).toBeNull();
    expect(String(agentHintHtml({ system: 'windows' }))).toContain('virtio-win-guest-tools.exe');
    expect(agentHintHtml({ system: 'bsd', commands: [] })).toBe('');
    expect(agentHintHtml(null)).toBe('');
    expect(agentLines({ commands: 'x' })).toEqual([]);
  });

  it('copies a line and says so, or says it could not', async () => {
    const btn = box(agentHintHtml(ONE)).querySelector('[data-spice-copy]');
    vi.mocked(copyText).mockResolvedValueOnce(undefined);
    expect(await copyAgentLine(btn, ONE)).toBe(true);
    expect(copyText).toHaveBeenCalledWith(APT);
    expect(showToast).toHaveBeenLastCalledWith('The line is copied.', 'success');
    vi.mocked(copyText).mockRejectedValueOnce(new Error('denied'));
    expect(await copyAgentLine(btn, ONE)).toBe(false);
    expect(vi.mocked(showToast).mock.lastCall[1]).toBe('error');
    expect(await copyAgentLine(btn, WIN)).toBe(false); // no line behind that button
  });
});

describe('Screen with sound', () => {
  const sc = [];
  class SpiceMainConn {
    constructor(o) {
      this.o = o;
      this.stop = vi.fn();
      this.resize_window = vi.fn();
      sc.push(this);
    }
  }

  it('shows the machine’s agent line when no agent answers, with a Copy that works', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await loadSpice(() => Promise.resolve({ SpiceMainConn, sendCtrlAltDel: vi.fn() }));
    vi.mocked(api.get).mockResolvedValue({ spice: true, spice_module: true });
    vi.mocked(api.post).mockResolvedValue({
      ws_path: '/api/vms/vm1/spice/ws?ticket=zsp_x',
      password: 'pw',
      agent: ONE,
    });
    await openSpiceView({ id: 'vm1', name: 'Den' });
    const win = document.getElementById('vm-spice-window');
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-spice="connect"]')).click();
    await vi.waitFor(() => expect(sc.length).toBe(1));
    sc[0].o.onsuccess();
    vi.advanceTimersByTime(10_001);
    const hint = win.querySelector('[data-spice-hint]');
    expect(hint.hidden).toBe(false);
    expect(hint.querySelector('code').textContent).toBe(APT);
    vi.mocked(copyText).mockResolvedValueOnce(undefined);
    /** @type {HTMLButtonElement} */ (hint.querySelector('[data-spice-copy]')).click();
    await vi.waitFor(() => expect(copyText).toHaveBeenCalledWith(APT));
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-spice="end"]')).click();
    expect(hint.hidden).toBe(true); // the panel again: the hint goes with the screen
  });
});

describe('the Desktop app dialog', () => {
  it('shows how the agent goes in while SPICE is on, and copies its line', async () => {
    vi.mocked(api.get).mockResolvedValue({ spice: false, spice_module: true, spice_agent: ONE });
    vi.mocked(api.put).mockResolvedValue({ spice: true, spice_module: true, spice_agent: ONE });
    const modal = await openDesktopAppDialog({ id: 'vm1', name: 'Den' });
    expect(modal.querySelector('#vmdesk-agent code')).toBeNull();
    expect(modal.textContent).toMatch(/on a Mac, use Screen with sound/);
    const toggle = /** @type {HTMLInputElement} */ (modal.querySelector('#vmdesk-spice'));
    toggle.checked = true;
    toggle.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(modal.querySelector('#vmdesk-agent code')?.textContent).toBe(APT));
    vi.mocked(copyText).mockResolvedValueOnce(undefined);
    /** @type {HTMLButtonElement} */ (modal.querySelector('[data-spice-copy]')).click();
    await vi.waitFor(() => expect(copyText).toHaveBeenCalledWith(APT));
  });
});
