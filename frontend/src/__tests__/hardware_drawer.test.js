import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

// The top-bar Hardware button and its panel (owner, 25 Nov): one set of controls, the Hardware
// page's own sections moved into the panel; a tab only for hardware the machine has.
vi.mock('../management-dom.js', async (importOriginal) => ({
  ...(await importOriginal()),
  ensureManagementDom: () => Promise.resolve(),
}));

import { hardwareSections, mayChangeHardware, showHardwareButton } from '../components/dashboard.js';
import { openHardwareDrawer, closeHardwareDrawer, isOpen } from '../components/hardware-drawer.js';
import { showSystemFans, prepareHardwarePage, updateManagementTelemetry } from '../components/management.js';
import { state } from '../state.js';

const ZETTLAB = {
  fans: [0, 0, 3100],
  fan_control: { driver_mode: 'mmio' },
  peripherals: { led_ready: true, led_port: '/dev/ttyACM0', fb_active: true },
  media_slots: { sd: { dev: 'sdb', size: 0 }, tf: { dev: 'sdc', size: 0 } },
};
const OWNER = { scopes: ['*'] };

function page() {
  document.body.innerHTML = `
    <button id="hw-drawer-btn" hidden>Hardware</button>
    <button id="elsewhere">elsewhere</button>
    <div id="mgmt-sec-hardware">
      <div id="mgmt-pane-unraid" class="mgmt-tab-pane" style="display: block;">
        <p id="hw-fans-system-note" hidden></p>
        <div class="profile-switcher-row"><button class="profile-btn">Quiet</button></div>
        <section id="quiet-night-card"></section>
      </div>
      <div id="mgmt-pane-hardware-fans" class="mgmt-tab-pane" style="display: block;"><div id="mgmt-pane-hardware-fans-slot"><input id="fan-x"></div></div>
      <div id="mgmt-pane-hardware-led" class="mgmt-tab-pane" style="display: none;"><button id="led-on">On</button></div>
      <div id="mgmt-pane-hardware-lcd" class="mgmt-tab-pane hw-absent" style="display: block;"></div>
      <div id="mgmt-pane-hardware-copy" class="mgmt-tab-pane" style="display: block;"></div>
      <div id="mgmt-pane-copy" class="mgmt-tab-pane" style="display: block;"></div>
    </div>`;
}

const order = () => [...document.querySelectorAll('#mgmt-sec-hardware > .mgmt-tab-pane')].map((n) => n.id);

describe('Which tabs and who sees the button', () => {
  afterEach(() => {
    delete globalThis.kibotoUser;
  });

  it('lists only the hardware the machine has', () => {
    // with a front screen Kiboto drives, the Front panel app holds the light, the screen and the copy
    // button, and the panel shows them too (frontcv-c: the owner missed them there)
    expect(hardwareSections(ZETTLAB)).toEqual(['cooling', 'lights', 'screen', 'copies']);
    const noScreen = { ...ZETTLAB, peripherals: { led_ready: true, led_port: '/dev/ttyACM0' } };
    expect(hardwareSections(noScreen)).toEqual(['cooling', 'lights', 'copies']);
    expect(hardwareSections({ ...noScreen, hardware: { has_lcd: true } })).toEqual([
      'cooling',
      'lights',
      'screen',
      'copies',
    ]);
    expect(hardwareSections({ fans: [1200], fan_control: { driver_mode: 'hwmon' } })).toEqual(['cooling']);
    // the D4: fans the kernel drives, readings only, still a Cooling tab
    expect(hardwareSections({ fans: [2500, 3000], fan_control: { driver_mode: 'none' } })).toEqual(['cooling']);
    expect(hardwareSections({ fans: [0], fan_control: { driver_mode: 'none' } })).toEqual([]);
    expect(hardwareSections({})).toEqual([]);
    expect(hardwareSections(null)).toEqual([]);
  });

  it('is for people who may change the fans or the light', () => {
    expect(mayChangeHardware(OWNER)).toBe(true);
    expect(mayChangeHardware({ scopes: ['hardware:fans'] })).toBe(true);
    expect(mayChangeHardware({ scopes: ['hardware:rgb'] })).toBe(true);
    expect(mayChangeHardware({ scopes: ['hardware:read', 'system:view'] })).toBe(false);
    expect(mayChangeHardware(undefined)).toBe(false);
  });

  it('shows the button only with some hardware and the right', () => {
    page();
    const btn = document.getElementById('hw-drawer-btn');
    globalThis.kibotoUser = OWNER;
    showHardwareButton(ZETTLAB);
    expect(btn.hidden).toBe(false);
    showHardwareButton({});
    expect(btn.hidden).toBe(true);
    globalThis.kibotoUser = { scopes: ['hardware:read'] };
    showHardwareButton(ZETTLAB);
    expect(btn.hidden).toBe(true);
  });

  it('stays as the last visit left it until the account is known, then says how it is (instant refresh)', async () => {
    page();
    const { KibotoEventBus } = await import('../event-bus.js');
    const said = vi.fn();
    const off = KibotoEventBus.on('boot:shown', said);
    const btn = document.getElementById('hw-drawer-btn');
    btn.hidden = false; // the head script showed it
    showHardwareButton(ZETTLAB);
    expect(btn.hidden).toBe(false);
    expect(said).not.toHaveBeenCalled();
    globalThis.kibotoUser = { scopes: ['hardware:read'] };
    showHardwareButton(ZETTLAB);
    expect(btn.hidden).toBe(true);
    expect(said.mock.lastCall[0]).toEqual({ name: 'hw', shown: false });
    off();
  });

  it('is decided when the account arrives after the first numbers', async () => {
    page();
    const { KibotoEventBus } = await import('../event-bus.js');
    const btn = document.getElementById('hw-drawer-btn');
    state.latestStats = ZETTLAB;
    globalThis.kibotoUser = OWNER;
    KibotoEventBus.emit('session:user', OWNER);
    expect(btn.hidden).toBe(false);
    state.latestStats = null;
    btn.hidden = true;
    KibotoEventBus.emit('session:user', OWNER); // no numbers yet: nothing to decide from
    expect(btn.hidden).toBe(true);
  });
});

describe('The panel', () => {
  beforeEach(page);
  afterEach(() => closeHardwareDrawer());

  it('opens with a tab per section and moves the page sections into it', async () => {
    const before = order();
    document.getElementById('elsewhere').focus();
    expect(await openHardwareDrawer(['cooling', 'lights', 'copies'])).toBe(true);
    const tabs = [...document.querySelectorAll('.hwd-tab')].map((b) => b.textContent);
    expect(tabs).toEqual(['Cooling and fans', 'Front light', 'Copy button']); // the Front panel app's words
    const drawer = document.getElementById('hw-drawer');
    expect(drawer.hidden).toBe(false);
    expect(drawer.getAttribute('role')).toBe('dialog');
    expect(drawer.contains(document.getElementById('mgmt-pane-unraid'))).toBe(true);
    expect(drawer.contains(document.getElementById('mgmt-pane-copy'))).toBe(true);
    expect(drawer.contains(document.getElementById('mgmt-pane-hardware-lcd'))).toBe(false); // no screen tab
    expect(document.getElementById('hwd-page-note')).not.toBeNull();
    expect(document.activeElement.id).toBe('hwd-tab-cooling');
    // only the active tab's sections show
    // a section the page hides inline shows in the panel
    expect(document.getElementById('mgmt-pane-hardware-led').style.display).toBe('');
    // the header names the tab, as the old drawer did
    expect(document.getElementById('hwd-title').textContent).toBe('Cooling and fans');
    expect(document.getElementById('hwd-nas').textContent).toBe('NAS');
    const groups = [...drawer.querySelectorAll('.hwd-group')];
    expect(groups.map((g) => g.hidden)).toEqual([false, true, true]);

    closeHardwareDrawer();
    expect(isOpen()).toBe(false);
    expect(order()).toEqual(before); // every section back in its place
    expect(document.getElementById('mgmt-pane-unraid').style.display).toBe('block');
    expect(document.getElementById('mgmt-pane-hardware-led').style.display).toBe('none'); // as the page had it
    expect(document.getElementById('hwd-page-note')).toBeNull();
    expect(document.getElementById('hw-drawer').hidden).toBe(true);
    expect(document.activeElement.id).toBe('elsewhere');
  });

  it('opens on a named tab, and switches tabs by click and arrow keys', async () => {
    await openHardwareDrawer(['cooling', 'lights', 'copies'], 'lights');
    const sel = () => document.querySelector('.hwd-tab[aria-selected="true"]').dataset.tab;
    expect(sel()).toBe('lights');
    expect(document.getElementById('hwd-title').textContent).toBe('Front light');
    document.getElementById('hwd-tab-copies').click();
    expect(sel()).toBe('copies');
    const list = document.querySelector('.hwd-tabs');
    list.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(sel()).toBe('cooling');
    list.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(sel()).toBe('copies');
    list.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    expect(sel()).toBe('cooling');
    list.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    expect(sel()).toBe('copies');
  });

  it('closes on Escape without letting it reach what is behind', async () => {
    const behind = vi.fn();
    document.addEventListener('keydown', behind);
    await openHardwareDrawer(['cooling']);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(isOpen()).toBe(false);
    expect(behind).not.toHaveBeenCalled();
    document.removeEventListener('keydown', behind);
  });

  it('leaves Escape to a pop-up its own sections opened over it (Save preset)', async () => {
    await openHardwareDrawer(['cooling']);
    const preset = document.createElement('div');
    preset.className = 'smart-modal-backdrop open';
    preset.style.display = 'flex';
    document.body.append(preset);
    // Settings, the page the panel may lie over, is no pop-up above it
    const settings = document.createElement('div');
    settings.id = 'management-modal-overlay';
    settings.className = 'smart-modal-backdrop';
    document.body.append(settings);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(isOpen()).toBe(true);
    preset.remove();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(isOpen()).toBe(false);
    settings.remove();
  });

  it('keeps Tab inside the panel, but leaves it to a pop-up opened over the panel', async () => {
    const rects = vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue(/** @type {any} */ ([{}]));
    try {
      await openHardwareDrawer(['cooling']);
      const outside = document.getElementById('elsewhere');
      outside.focus();
      const tab = () => {
        const e = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
        document.activeElement.dispatchEvent(e);
        return e;
      };
      expect(tab().defaultPrevented).toBe(true); // pulled back into the panel
      expect(document.getElementById('hw-drawer').contains(document.activeElement)).toBe(true);
      const preset = document.createElement('div');
      preset.className = 'smart-modal-backdrop open';
      preset.innerHTML = '<input id="preset-name"><button id="preset-save">Save</button>';
      document.body.append(preset);
      const name = /** @type {HTMLElement} */ (preset.querySelector('#preset-name'));
      name.focus();
      expect(tab().defaultPrevented).toBe(false); // the pop-up's own Tab order
      expect(document.activeElement).toBe(name);
      preset.remove();
    } finally {
      rects.mockRestore();
      closeHardwareDrawer();
    }
  });

  it('closes from the close button, the backdrop and the page note', async () => {
    await openHardwareDrawer(['cooling']);
    document.querySelector('.hwd-close').click();
    expect(isOpen()).toBe(false);
    await openHardwareDrawer(['cooling']);
    document.getElementById('hw-drawer-backdrop').click();
    expect(isOpen()).toBe(false);
    await openHardwareDrawer(['cooling']);
    document.querySelector('#hwd-page-note button').click();
    expect(isOpen()).toBe(false);
  });

  it('fills the sections as the Hardware page does when it opens', async () => {
    // the fan controls live in the old drawer's markup until the page (or now the panel) places them
    const fans = document.createElement('div');
    fans.id = 'tab-fans';
    document.body.append(fans);
    await openHardwareDrawer(['cooling']);
    expect(document.getElementById('mgmt-pane-hardware-fans-slot').contains(fans)).toBe(true);
    expect(document.getElementById('hw-drawer').contains(fans)).toBe(true);
  });

  it('lists the Front panel sections in its order, each with a button to the app on such a machine', async () => {
    const opened = vi.fn();
    vi.doMock('../components/front-screen-app.js', () => ({ openFrontScreenApp: opened }));
    await openHardwareDrawer(['copies', 'screen', 'lights', 'cooling'], 'copies', true);
    expect([...document.querySelectorAll('.hwd-tab')].map((b) => b.dataset.tab)).toEqual([
      'cooling',
      'screen',
      'lights',
      'copies',
    ]);
    const links = [...document.querySelectorAll('.hwd-app-link')];
    expect(links.map((b) => b.closest('.hwd-group').dataset.tab)).toEqual(['screen', 'lights', 'copies']);
    expect(links[0].textContent).toBe('Open Front panel');
    const lcd = document.getElementById('mgmt-pane-hardware-lcd');
    expect(lcd.closest('#hw-drawer')).not.toBeNull(); // the same section the app shows, not a copy
    links[2].click();
    expect(isOpen()).toBe(false); // the sections go back first, then the app opens on the same tab
    expect(lcd.closest('#hw-drawer')).toBeNull();
    await vi.waitFor(() => expect(opened).toHaveBeenCalledWith({ tab: 'copy' }));
    vi.doUnmock('../components/front-screen-app.js');
  });

  it('has no button to the app on a machine without one', async () => {
    await openHardwareDrawer(['cooling', 'lights', 'copies']);
    expect(document.querySelectorAll('.hwd-app-link')).toHaveLength(0);
  });

  it('opens nothing without hardware', async () => {
    expect(await openHardwareDrawer([])).toBe(false);
    expect(isOpen()).toBe(false);
  });
});

describe('Fans the system drives', () => {
  beforeEach(page);

  it('says so and rests the controls; Kiboto-driven fans keep them', () => {
    showSystemFans({ fans: [2500, 3000], fan_control: { driver_mode: 'none' } });
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(false);
    expect(document.querySelector('.profile-switcher-row').inert).toBe(true);
    expect(document.getElementById('mgmt-pane-hardware-fans-slot').inert).toBe(true);
    showSystemFans({ fans: [0, 0, 3100], fan_control: { driver_mode: 'mmio' } });
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(true);
    expect(document.querySelector('.profile-switcher-row').inert).toBe(false);
  });
});

describe('The Hardware page opening (page and panel)', () => {
  beforeEach(page);
  afterEach(() => {
    state.lastStats = null;
    state.latestStats = null;
  });

  it('places the controls and draws the live status from the last readings', () => {
    const fans = document.createElement('div');
    fans.id = 'tab-fans';
    document.body.append(fans);
    state.lastStats = { fans: [2500, 3000], fan_control: { driver_mode: 'none' } };
    prepareHardwarePage();
    expect(document.getElementById('mgmt-pane-hardware-fans-slot').contains(fans)).toBe(true);
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(false); // the D4's fans
  });

  it('falls back to the latest readings, and draws nothing without any', () => {
    state.lastStats = null;
    state.latestStats = { fans: [2500], fan_control: { driver_mode: 'none' } };
    prepareHardwarePage();
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(false);
    page();
    state.latestStats = null;
    prepareHardwarePage();
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(true); // left as the page has it
  });
});

describe('Live readings in the panel', () => {
  beforeEach(() => {
    page();
    const overlay = document.createElement('div');
    overlay.id = 'management-modal-overlay'; // the Settings window, closed
    document.body.prepend(overlay);
  });
  afterEach(() => document.body.classList.remove('hwd-is-open'));

  it('follow the readings while the panel is open, though the Settings window is closed', () => {
    const d4 = { fans: [2500, 3000], fan_control: { driver_mode: 'none' } };
    updateManagementTelemetry(d4);
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(true); // nothing open: left alone
    document.body.classList.add('hwd-is-open');
    updateManagementTelemetry(d4);
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(false);
  });

  it('leave a minimised or hidden Settings window alone when the panel is closed', () => {
    const d4 = { fans: [2500, 3000], fan_control: { driver_mode: 'none' } };
    const overlay = document.getElementById('management-modal-overlay');
    overlay.className = 'open window-minimized';
    updateManagementTelemetry(d4);
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(true);
    overlay.className = 'open';
    overlay.style.display = 'none';
    updateManagementTelemetry(d4);
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(true);
    overlay.style.display = '';
    updateManagementTelemetry(d4); // open and shown: the page follows the readings
    expect(document.getElementById('hw-fans-system-note').hidden).toBe(false);
  });
});

describe('The panel header', () => {
  beforeEach(page);
  afterEach(() => closeHardwareDrawer());

  it('shows the server name, and each tab in the words of its first section', async () => {
    const name = document.createElement('span');
    name.id = 'drawer-nas-name';
    name.textContent = 'Basement';
    document.body.append(name);
    const intro = document.createElement('div');
    intro.className = 'mgmt-card-intro';
    intro.innerHTML = '<div class="mgmt-card-intro-desc"> The light bar on the front. </div>';
    document.getElementById('mgmt-pane-hardware-led').prepend(intro);
    await openHardwareDrawer(['cooling', 'lights', 'screen'], 'lights');
    expect(document.getElementById('hwd-nas').textContent).toBe('Basement');
    expect(document.getElementById('hwd-desc').textContent).toBe('The light bar on the front.');
    document.getElementById('hwd-tab-cooling').click();
    expect(document.getElementById('hwd-desc').textContent).toBe(''); // a section without words
  });

  it('copes with a section that is not on the page', async () => {
    document.getElementById('mgmt-pane-hardware-lcd').remove();
    await openHardwareDrawer(['screen']);
    expect(document.getElementById('hwd-title').textContent).toBe('Front screen');
    expect(document.getElementById('hwd-desc').textContent).toBe('');
  });
});

describe('One title per tab', () => {
  beforeEach(page);
  afterEach(() => closeHardwareDrawer());

  it('rests the first section heading while in the panel, even one shown inline, and gives it back', async () => {
    const intro = document.createElement('div');
    intro.className = 'mgmt-card-intro';
    intro.style.display = 'flex';
    intro.innerHTML = '<div class="mgmt-card-intro-desc">The light bar.</div>';
    document.getElementById('mgmt-pane-hardware-led').prepend(intro);
    const second = document.createElement('div');
    second.className = 'mgmt-card-intro';
    document.getElementById('mgmt-pane-copy').prepend(second); // a later section keeps its heading
    await openHardwareDrawer(['lights', 'copies']);
    expect(intro.style.display).toBe('none');
    expect(second.style.display).toBe('');
    closeHardwareDrawer();
    expect(intro.style.display).toBe('flex');
  });
});
