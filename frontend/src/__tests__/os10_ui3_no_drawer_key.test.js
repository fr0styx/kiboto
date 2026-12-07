// OS10-UI-3 (a): the old T / D drawer key is gone. It opened Settings → Fans over a Remote desktop session
// while someone typed into the machine, and on any focused tile that is not a text field.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const FIXTURE = `<div class="window" id="rdp-win"><div class="vm-rdp-screen" tabindex="0"><canvas tabindex="0"></canvas></div></div>
  <div class="pa-grid"><div class="pa-tile" tabindex="0" role="button">sunset.jpg</div></div>`;

const press = (el, key) => el.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));

describe('no T / D drawer key (OS10-UI-3)', () => {
  let opened;
  beforeEach(async () => {
    document.body.innerHTML = FIXTURE;
    opened = vi.fn();
    /** @type {any} */ (window).openManagementWindow = opened;
    const settings = await import('../components/settings.js');
    settings.initSettings();
  });
  afterEach(() => {
    delete (/** @type {any} */ (window).openManagementWindow);
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('typing t or d in a Remote desktop canvas opens nothing', () => {
    const canvas = /** @type {HTMLElement} */ (document.querySelector('.vm-rdp-screen canvas'));
    canvas.focus();
    for (const key of ['t', 'o', 'd', 'a', 'y', 'T', 'D']) press(canvas, key);
    expect(opened).not.toHaveBeenCalled();
  });

  it('typing t or d on a focused photo tile opens nothing', () => {
    const tile = /** @type {HTMLElement} */ (document.querySelector('.pa-tile'));
    tile.focus();
    expect(document.activeElement).toBe(tile);
    for (const key of ['t', 'd', 'T', 'D']) press(tile, key);
    expect(opened).not.toHaveBeenCalled();
  });

  it('typing t or d on the bare desktop opens nothing', () => {
    /** @type {HTMLElement} */ (document.activeElement)?.blur?.();
    for (const key of ['t', 'd', 'T', 'D']) press(document.body, key);
    expect(opened).not.toHaveBeenCalled();
  });

  it('the Hardware page still opens from its links', async () => {
    const { openDrawer } = await import('../components/settings.js');
    openDrawer('tab-fans');
    expect(opened).toHaveBeenCalledWith('mgmt-pane-hardware-fans');
  });
});
