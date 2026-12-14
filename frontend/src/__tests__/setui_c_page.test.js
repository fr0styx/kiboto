// Settings pages (setui-c): a line under the page's name with how its group stands and "Changes save
// at once" where every switch saves as it changes; on a phone, a page opened from the Overview's list
// goes Back to the list, and the phone's Settings tab has a way to that list; the strip of page names
// in a narrow window says when more is beside it; the switch tracks are a class, not inline styles.
import { describe, it, expect, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ROUTES } from '../router.js';
import { TILES } from '../components/phone-shell.js';
import { clearAddress, settingsBack, syncSettingsNav } from '../components/management/settings-nav.js';

const read = (p) => readFileSync(resolve(__dirname, p), 'utf8');
const MW = read('../windows/management-window.html');

/** The real sidebar and an Overview row per group, as settings-home.js draws them. */
function settings() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = `<div id="management-window-header"><svg class="mgmt-title-ic"><use href="#i-management"></use></svg>
    <span id="management-header-title-text">Settings</span></div><section id="mgmt-content-pane"><div id="mgmt-home-rows">
    <button class="mgmt-home-row" data-home-group="storage"><span class="mgmt-home-row-line">62 % used · 1 drive to check</span></button>
    <button class="mgmt-home-row" data-home-group="network"><span class="mgmt-home-row-line">Wired</span></button></div></section>`;
  document.body.prepend(/** @type {Element} */ (doc.querySelector('.mgmt-sidebar-nav')));
}
const entry = (page) => /** @type {HTMLElement} */ (document.querySelector(`[data-settings-page="${page}"]`));
const hub = () => /** @type {HTMLElement} */ (document.querySelector('[data-mgmt-target="management-hub-view"]'));
const head = () => /** @type {HTMLElement} */ (document.getElementById('mgmt-page-head'));

beforeEach(() => {
  history.replaceState(null, '', '/');
  clearAddress();
  settings();
});

describe('the line under a page name', () => {
  it('says how the group stands and that changes save at once, on a page that does', () => {
    syncSettingsNav(entry('storage/care'));
    expect(head().hidden).toBe(false);
    expect(head().parentElement?.id).toBe('mgmt-content-pane');
    expect(head().querySelector('.mgmt-page-line').textContent).toBe('62 % used · 1 drive to check');
    const saves = /** @type {HTMLElement} */ (head().querySelector('.mgmt-page-saves'));
    expect(saves.hidden).toBe(false);
    expect(saves.textContent).toBe('Changes save at once.');
  });

  it('says nothing about saving on a page with forms, and goes on the Overview', () => {
    syncSettingsNav(entry('network/network'));
    expect(head().querySelector('.mgmt-page-line').textContent).toBe('Wired');
    expect(/** @type {HTMLElement} */ (head().querySelector('.mgmt-page-saves')).hidden).toBe(true);
    syncSettingsNav(hub());
    expect(head().hidden).toBe(true);
    expect(document.querySelectorAll('#mgmt-page-head')).toHaveLength(1);
  });

  it('marks the pages whose every switch saves as it changes, and Notifications drops its own line', () => {
    for (const p of ['you/look', 'storage/care']) expect(entry(p).hasAttribute('data-saves-now'), p).toBe(true);
    expect(entry('network/network').hasAttribute('data-saves-now')).toBe(false);
    expect(MW).not.toContain('class="nt-saved-note"'); // its own copy of the line is gone
    // the alerts' settings say it in the Notification Center's own bar (notifcv-a)
    expect(readFileSync(resolve(__dirname, '../components/notif-center/settings.js'), 'utf8')).toContain(
      'Changes save at once'
    );
  });
});

describe('Back on a phone', () => {
  it('returns from a page opened from the Overview to the list, then lets the phone close', () => {
    let opened = '';
    hub().addEventListener('click', () => {
      opened = 'overview';
      syncSettingsNav(hub());
    });
    syncSettingsNav(hub());
    syncSettingsNav(entry('storage/care'));
    syncSettingsNav(entry('storage/drives')); // a link on the page: still from the list
    expect(settingsBack()).toBe(true);
    expect(opened).toBe('overview');
    expect(settingsBack()).toBe(false); // on the list: Back closes Settings
  });

  it('lets the phone close a page opened straight from a tile', () => {
    syncSettingsNav(entry('storage/care'));
    expect(settingsBack()).toBe(false);
    syncSettingsNav(hub());
    syncSettingsNav(entry('storage/care'));
    clearAddress(); // Settings closed
    syncSettingsNav(entry('network/network'));
    expect(settingsBack()).toBe(false);
  });

  it('the Settings window hands its Back to the list', () => {
    expect(read('../components/management.js')).toMatch(/\.pageBack = \(\) => settingsBack\(\)/);
  });

  it("the phone's Settings tab opens the list of every group", () => {
    const tile = TILES().find(([route]) => route === 'overview');
    expect(tile?.[1]).toBe('All settings');
    expect(typeof ROUTES.overview).toBe('function');
  });
});

describe('a narrow window', () => {
  it('the strip of page names scrolls itself and says when more is beside it', () => {
    expect(MW).toMatch(/<nav class="mgmt-sidebar-nav"[^>]*data-side-scroll>/);
    for (const sheet of ['../styles/23-mobile-stacked.css', '../styles/24-tablet-bottom-sheet.css']) {
      const css = read(sheet);
      expect(css, sheet).toMatch(/\.mgmt-sidebar \{[^}]*overflow: hidden !important;/);
      expect(css, sheet).toMatch(/\.mgmt-sidebar-nav \{[^}]*overflow-x: auto !important;/);
    }
  });
});

describe('inline styles', () => {
  it('the switch tracks in Settings use the class, and the accent comes from the theme', () => {
    expect(MW).not.toContain(
      '<span class="slider-round" style="position:absolute; inset:0; background:var(--kb-glaze-15); border-radius:20px'
    );
    expect(read('../styles/26-desktop-widgets.css')).toMatch(
      /\.switch-toggle \.slider-round \{ position: absolute; inset: 0;/
    );
    expect(MW).not.toContain('linear-gradient(90deg, #33cdb8, #33cdb8)');
    expect(MW).not.toContain('background:#33cdb8');
  });
});
