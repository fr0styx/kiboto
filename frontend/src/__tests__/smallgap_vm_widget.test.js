/** smallgap: the desktop widget "Virtual machines": off until turned on, only for people who may see
 *  the machines, the running ones with the last hour's numbers, the stopped ones counted. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import {
  drawVmWidget,
  maySeeVms,
  newest,
  showVmWidgetChoice,
  sparkPath,
  stopVmWidget,
  vmWidgetHtml,
  SHOWN_MAX,
} from '../components/vm-widget.js';
import { loadWidgetConfig, removeWidget, syncWidgetSettingsUI } from '../components/widgets.js';

vi.mock('../api.js', async (orig) => {
  const real = /** @type {any} */ (await orig());
  return { ...real, api: { ...real.api, get: vi.fn(), put: vi.fn(async () => ({})) } };
});

const flush = async (n = 10) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const g = /** @type {any} */ (globalThis);
const MACHINES = [
  { id: 'a', name: 'printer', state: 'running' },
  { id: 'b', name: 'office', state: 'stopped' },
  { id: 'c', name: 'games', state: 'shutoff' },
];

beforeEach(() => {
  localStorage.clear();
  document.body.innerHTML =
    '<div id="desktop-widgets-container"><div class="desktop-widget" id="widget-clock"></div></div>';
  vi.mocked(api.get).mockImplementation(async (url) => {
    if (url === '/api/vms?launcher=1') return MACHINES;
    if (url === '/api/vms/a/usage?range=1h') return { cpu: [10, null, 30, 42], ram: [50, 51, null, 55] };
    throw new Error(`unexpected ${url}`);
  });
});
afterEach(() => {
  stopVmWidget();
  delete g.kibotoUser;
  vi.clearAllMocks();
});

describe('who sees it', () => {
  it('is for people who may see the machines, and nobody before the account is known', () => {
    expect(maySeeVms({ scopes: ['vms:read'] })).toBe(true);
    expect(maySeeVms({ scopes: ['system:config'] })).toBe(true);
    expect(maySeeVms({ scopes: ['*'] })).toBe(true);
    expect(maySeeVms({ scopes: ['files:read'] })).toBe(false);
    expect(maySeeVms(undefined)).toBe(false);
  });

  it('is off by default, for everyone (the other widgets keep their defaults)', () => {
    const cfg = loadWidgetConfig();
    expect(cfg.widgets.vms).toBe(false);
    expect(cfg.order).toContain('vms');
    expect(cfg.widgets.clock).toBe(true);
  });

  it('the Settings choice shows only for people who may see the machines', () => {
    document.body.innerHTML = '<div class="widget-sortable-item" data-widget-id="vms" hidden></div>';
    g.kibotoUser = { scopes: ['files:read'] };
    expect(showVmWidgetChoice()).toBe(false);
    g.kibotoUser = { scopes: ['vms:read'] };
    expect(showVmWidgetChoice()).toBe(true);
  });
});

describe('what it says', () => {
  it('reads the newest reading and draws the hour as a line with gaps', () => {
    expect(newest([1, 2, null])).toBe(2);
    expect(newest([])).toBeNull();
    expect(sparkPath([0, null, 50, 100])).toMatch(/^M0\.0 23\.0 M66\.7 12\.0 L100\.0 1\.0$/);
    expect(sparkPath([5])).toBe('');
  });

  it('lists the running ones with their numbers and counts the stopped ones', () => {
    const box = document.createElement('div');
    box.innerHTML = String(vmWidgetHtml(MACHINES, new Map([['a', { cpu: [42], ram: [55] }]])));
    expect(box.querySelector('.vmw-name')?.textContent).toBe('printer');
    expect(box.querySelector('.vmw-nums')?.textContent).toMatch(/CPU 42\s?% · Memory 55\s?%/);
    expect(box.textContent).toContain('Running: 1');
    expect(box.textContent).toContain('Stopped: 2');
  });

  it('says when none runs, when more run than it lists, and when the list could not be read', () => {
    const many = Array.from({ length: SHOWN_MAX + 2 }, (_, i) => ({ id: `m${i}`, name: `m${i}`, state: 'running' }));
    const box = document.createElement('div');
    box.innerHTML = String(vmWidgetHtml(many));
    expect(box.querySelectorAll('.vmw-row').length).toBe(SHOWN_MAX);
    expect(box.textContent).toContain('More running: 2');
    expect(box.querySelectorAll('.vmw-nums')[0].textContent).toContain('—');
    box.innerHTML = String(vmWidgetHtml([{ id: 'x', state: 'stopped' }]));
    expect(box.textContent).toContain('No machine is running.');
    box.innerHTML = String(vmWidgetHtml([], new Map(), true));
    expect(box.textContent).toContain('could not be read');
  });
});

describe('on the desktop', () => {
  it('draws nothing while it is off, or for someone who may not see the machines', async () => {
    g.kibotoUser = { scopes: ['vms:read'] };
    expect(await drawVmWidget({ widgets: { vms: false } })).toBe(false);
    g.kibotoUser = { scopes: ['files:read'] };
    expect(await drawVmWidget({ widgets: { vms: true } })).toBe(false);
    expect(document.getElementById('widget-vms')).toBeNull();
    expect(api.get).not.toHaveBeenCalled();
  });

  it('draws the card from the saved list and the hour of each running one; a click opens the VM window', async () => {
    g.kibotoUser = { scopes: ['vms:read'] };
    expect(await drawVmWidget({ widgets: { vms: true } })).toBe(true);
    const card = /** @type {HTMLElement} */ (document.getElementById('widget-vms'));
    expect(card.getAttribute('role')).toBe('button');
    expect(card.querySelector('button')).toBeNull();
    expect(card.textContent).toContain('printer');
    expect(card.querySelector('.vmw-spark path')).not.toBeNull();
    expect(vi.mocked(api.get).mock.calls.map((c) => c[0])).toEqual([
      '/api/vms?launcher=1',
      '/api/vms/a/usage?range=1h',
    ]);
    const opened = vi.fn();
    const off = KibotoEventBus.on('app:open', opened);
    card.click();
    card.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(opened).toHaveBeenCalledTimes(2);
    expect(opened.mock.calls[0][0]).toEqual({ id: 'vm' });
    if (typeof off === 'function') off();
  });

  it('refreshes every minute while shown and goes away when turned off', async () => {
    vi.useFakeTimers();
    try {
      g.kibotoUser = { scopes: ['vms:read'] };
      await drawVmWidget({ widgets: { vms: true } });
      const calls = vi.mocked(api.get).mock.calls.length;
      await vi.advanceTimersByTimeAsync(60_000);
      expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThan(calls);
      await drawVmWidget({ widgets: { vms: false } });
      expect(document.getElementById('widget-vms')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('the widget settings keep the choice, and removing the widget turns it off', async () => {
    g.kibotoUser = { scopes: ['vms:read'] };
    localStorage.setItem('kiboto_widgets_config', JSON.stringify({ enabled: true, widgets: { vms: true } }));
    const cfg = loadWidgetConfig();
    expect(cfg.widgets.vms).toBe(true);
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div class="widget-sortable-item" data-widget-id="vms" hidden><input type="checkbox" id="w-cfg-vms"></div>'
    );
    syncWidgetSettingsUI();
    await flush();
    expect(/** @type {HTMLInputElement} */ (document.getElementById('w-cfg-vms')).checked).toBe(true);
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-widget-id="vms"]')).hidden).toBe(false);
    removeWidget('vms');
    expect(loadWidgetConfig().widgets.vms).toBe(false);
  });
});
