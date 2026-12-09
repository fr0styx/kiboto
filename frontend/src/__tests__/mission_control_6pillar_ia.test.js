import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { SUBPANE_MAP, updateManagementTelemetry } from '../components/management.js';
import { openDrawer } from '../components/settings.js';
import { DockManager } from '../components/dock.js';

describe('Mission Control 6-Pillar Information Architecture & Hardware Agnosticism', () => {
  beforeEach(() => {
    localStorage.clear();
    document.body.innerHTML = `
      <div id="os-dock-container"><div id="os-dock"></div></div>
      <div id="management-modal-overlay" class="open" style="display: flex;">
        <div id="management-modal-window">
          <div class="mgmt-inner-tab" data-tab-target="mgmt-pane-hardware-fans">Fans</div>
          <div class="mgmt-inner-tab" data-tab-target="mgmt-pane-hardware-led">LED Strip</div>
          <div class="mgmt-inner-tab" data-tab-target="mgmt-pane-hardware-lcd">LCD Framebuffer</div>
          <div id="mgmt-pane-wallpaper">Wallpaper Content</div>
          <div id="mgmt-pane-theme">Theme Content</div>
          <div id="mgmt-pane-glass">Glass Content</div>
          <div id="mgmt-pane-dock">Dock Content</div>
          <div id="mgmt-pane-screensaver">Screensaver Content</div>
          <div id="mgmt-pane-widgets">Widgets Content</div>
        </div>
      </div>
      <div id="led-drawer" class="slide-drawer">
        <button class="drawer-tab-btn active" data-tab="tab-layout">Dashboard Layout</button>
        <button class="drawer-tab-btn" data-tab="tab-led">LED Strip bar</button>
        <button class="drawer-tab-btn" data-tab="tab-fans">Fans</button>
        <button class="drawer-tab-btn" data-tab="tab-buttons">Copy Button</button>
        <div id="tab-layout" class="drawer-tab-content active">Console Content</div>
        <div id="tab-led" class="drawer-tab-content">LED Content</div>
        <div id="tab-fans" class="drawer-tab-content">Fans Content</div>
        <div id="tab-buttons" class="drawer-tab-content">Buttons Content</div>
      </div>
      <div id="drawer-overlay" class="drawer-backdrop"></div>
    `;
    window.DockManager = DockManager;
    DockManager.windows = {};
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('SUBPANE_MAP has at least 35 entries resolving in <= 2 clicks with valid target sections', () => {
    const keys = Object.keys(SUBPANE_MAP);
    expect(keys.length).toBeGreaterThanOrEqual(35);

    const validSections = new Set([
      'mgmt-sec-activity',
      'mgmt-sec-overview',
      'mgmt-sec-storage',
      'mgmt-sec-docker',
      'mgmt-sec-vms',
      'mgmt-sec-network',
      'mgmt-sec-away', // Away from home, its own page (SET-24)
      'mgmt-sec-shares', // Shared folders, its own section (SET-22)
      'mgmt-sec-hardware',
      'mgmt-sec-ups',
      'mgmt-sec-system-group',
      'mgmt-sec-wallpaper',
      'mgmt-sec-ai',
      'mgmt-sec-system', // System's own pages (setui-b)
    ]);

    for (const id of ['mgmt-sec-calendar', 'mgmt-pane-calendar', 'calendar']) expect(SUBPANE_MAP[id]).toBeUndefined(); // an app since D2

    keys.forEach((key) => {
      const mapping = SUBPANE_MAP[key];
      expect(mapping).toBeDefined();
      expect(typeof mapping.section).toBe('string');
      expect(validSections.has(mapping.section)).toBe(true);
      // Ensure pane target is either null or string
      if (mapping.pane !== null) {
        expect(typeof mapping.pane).toBe('string');
      }
    });
  });

  it('openDrawer opens the matching Hardware section, never the old drawer (Hardware 2)', () => {
    const drawer = document.getElementById('led-drawer');
    window.openManagementWindow = vi.fn();
    openDrawer('tab-fans');
    expect(drawer.classList.contains('open')).toBe(false);
    expect(window.openManagementWindow).toHaveBeenCalledWith('mgmt-pane-hardware-fans');
    openDrawer('tab-led');
    expect(window.openManagementWindow).toHaveBeenCalledWith('mgmt-pane-hardware-led');
    openDrawer('tab-buttons');
    expect(window.openManagementWindow).toHaveBeenCalledWith('mgmt-pane-copy');
    openDrawer('tab-layout'); // the front screen's own section (the Personalization window never existed)
    expect(window.openManagementWindow).toHaveBeenCalledWith('mgmt-pane-hardware-lcd');
  });

  it('hides the light and screen sections on a machine without them (AGENTS.md §1.1)', async () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="mgmt-pane-hardware-led" class="mgmt-tab-pane"></div><div id="mgmt-pane-hardware-lcd" class="mgmt-tab-pane"></div>'
    );
    const led = document.getElementById('mgmt-pane-hardware-led');
    const lcd = document.getElementById('mgmt-pane-hardware-lcd');
    updateManagementTelemetry({
      peripherals: { fb_active: false, led_ready: false, led_port: null },
      hardware: { has_lcd: false, has_mcu: false },
    });
    await vi.waitFor(() =>
      expect(led.classList.contains('hw-absent') && lcd.classList.contains('hw-absent')).toBe(true)
    );
    updateManagementTelemetry({
      peripherals: { fb_active: true, led_ready: true, led_port: '/dev/ttyACM0' },
      hardware: { has_lcd: true, has_mcu: true },
    });
    await vi.waitFor(() =>
      expect(led.classList.contains('hw-absent') || lcd.classList.contains('hw-absent')).toBe(false)
    );
  });
});
