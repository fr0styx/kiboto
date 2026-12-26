/**
 * The rest of one name per app (Start menu stage 1d): Kib's window and every launcher say "Kib"
 * ("Ask Kib" is the chat inside it), the phone's tab bar uses the Files app's short name, desktop
 * icons' tooltips and the Settings shortcuts say the place's name, the front screen's window says
 * Front screen, and the never-loaded Personalization window is gone: its entries open Settings,
 * Appearance.
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../management-dom.js', () => ({
  ensureManagementDom: vi.fn(async () => {}),
  onManagementDom: (fn) => fn(),
  isManagementDomReady: () => true,
}));

const { APPS, appById } = await import('../app-registry.js');
const { tabsHtml, TILES } = await import('../components/phone-shell.js');
const { ensureKibWindow } = await import('../components/kib-window.js');
const { initKibBuddy } = await import('../components/kib-buddy.js');
const { pageItems } = await import('../components/spotlight-pages.js');
const { SYSTEM_SHORTCUTS, createShortcutElement } = await import('../components/desktop-shortcuts.js');
const { executeContextAction } = await import('../components/desktop-context-menu.js');
const { openWidgetSettings, setupWidgetSettingsEvents } = await import('../components/widgets.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { t, setLanguage } = await import('../i18n.js');

const SRC = path.resolve(__dirname, '..');
const INDEX = fs.readFileSync(path.resolve(SRC, '../index.html'), 'utf8');
const SETTINGS = fs.readFileSync(path.join(SRC, 'windows/management-window.html'), 'utf8');
const w = /** @type {any} */ (window);

/** The label of each phone tab, by its id. */
function tabLabels() {
  const box = document.createElement('div');
  box.innerHTML = tabsHtml();
  return Object.fromEntries(
    [...box.querySelectorAll('[data-phone-tab]')].map((b) => [
      /** @type {HTMLElement} */ (b).dataset.phoneTab,
      b.textContent?.trim(),
    ])
  );
}

beforeEach(() => {
  document.body.innerHTML = '';
});

afterEach(async () => {
  delete w.openManagementSection;
  vi.restoreAllMocks();
  await setLanguage('en');
});

describe('Kib is "Kib" in every launcher and in its window', () => {
  it.each(['en', 'de', 'zh'])("the window's header, the phone tile and the registry agree (%s)", async (lang) => {
    await setLanguage(lang);
    const name = appById('kib')?.title();
    expect(name).toBe('Kib');
    const win = ensureKibWindow();
    expect(win.querySelector('#kib-window-title')?.textContent).toBe(name);
    expect(win.querySelector('#kib-window-title')?.getAttribute('data-i18n')).toBe('kibw.title');
    expect(TILES().find(([route]) => route === 'ask')?.[1]).toBe(name);
    // the first tab inside is the chat, "Ask" beside "Find photos and files" (kibcv-a, the KibChat board)
    expect(win.querySelector('[data-kib-tab="mgmt-pane-ai-chat"]')?.textContent?.trim()).toBe(t('kibc.tab_ask', 'Ask'));
  });

  it('the desktop Kib invites with "Ask Kib", in German without the du form', async () => {
    const face = () => {
      document.body.innerHTML = INDEX.match(/<button type="button" id="kib-buddy"[\s\S]*?<\/button>/)[0];
    };
    face();
    expect(initKibBuddy().getAttribute('aria-label')).toBe('Ask Kib');
    face();
    await setLanguage('de');
    const btn = initKibBuddy();
    expect(btn.title).toBe('Kib fragen');
    expect(btn.textContent).toContain('Kib fragen');
  });

  it("Spotlight tells Kib's settings page apart from the app", async () => {
    expect(pageItems().find((p) => p.id === 'page-kib')?.title).toBe('Kib Settings');
    await setLanguage('de');
    expect(pageItems().find((p) => p.id === 'page-kib')?.title).toBe('Kib-Einstellungen');
  });

  it("both copies of the installed app's manifest call the shortcut Kib", () => {
    for (const file of ['../public/manifest.json', '../../static/manifest.json']) {
      const m = JSON.parse(fs.readFileSync(path.resolve(SRC, file), 'utf8'));
      expect(m.shortcuts.find((s) => s.url === '/#/ask')?.name, file).toBe('Kib');
    }
  });
});

describe("the phone's tab bar", () => {
  it.each(['en', 'de', 'zh'])(
    "uses an app's short name where it has one, else its name, and the tile its full name (%s)",
    async (lang) => {
      await setLanguage(lang);
      const labels = tabLabels();
      const app = APPS.find((a) => a.route === 'files');
      expect(labels.files).toBe((app?.shortTitle || app?.title)?.());
      expect(labels.all).toBe(t('apv.title', 'Apps')); // concise Apps label on the 5-tab bar
      expect(TILES().find(([route]) => route === 'files')?.[1]).toBe(appById('fm')?.title());
    }
  );

  it('Files is "Files" on its tab and everywhere else (it was File Explorer until the redesign)', async () => {
    expect(appById('fm')?.shortTitle?.()).toBe('Files');
    await setLanguage('de');
    expect(appById('fm')?.title()).toBe('Dateien');
    expect(tabLabels().files).toBe('Dateien');
    await setLanguage('zh');
    expect(tabLabels().files).toBe('文件');
    // only where a name is too long: File Explorer, and Settings ("Einstellungen", start_phone.test.js)
    expect(APPS.filter((a) => a.shortTitle).map((a) => a.id)).toEqual(['fm', 'management']);
  });
});

describe('desktop icons and shortcuts say the name', () => {
  it("every static desktop icon's tooltip is its label", () => {
    const icons = [...INDEX.matchAll(/<div class="chassis-hero-box[^"]*"[^>]*id="([a-z-]+-desktop-icon)"[^>]*>/g)];
    expect(icons.length).toBeGreaterThanOrEqual(8); // the Front screen app has none (setui-c)
    for (const [tag, id] of icons) {
      const titleKey = /data-i18n-title="([a-z_.]+)"/.exec(tag)?.[1];
      const at = INDEX.indexOf(tag);
      const labelKey = /<span class="icon-text" data-i18n="([a-z_.]+)">/.exec(INDEX.slice(at))?.[1];
      expect(titleKey, id).toBe(labelKey);
    }
  });

  it.each(['en', 'de'])("a Settings shortcut is called by its page's name in the sidebar (%s)", async (lang) => {
    await setLanguage(lang);
    const pages = {
      'storage-desktop-icon': 'mgmt.sidebar_storage',
      'network-desktop-icon': 'mgmt.sidebar_network',
      'hardware-desktop-icon': 'mgmt.sidebar_hardware',
      'ups-desktop-icon': 'setb.page_power',
      'settings-desktop-icon': 'mgmt.sidebar_security',
    };
    for (const [id, key] of Object.entries(pages)) {
      expect(SETTINGS, key).toContain(`data-i18n="${key}"`);
      const shortcut = SYSTEM_SHORTCUTS.find((s) => s.id === id);
      expect(shortcut?.name, id).toBe(t(key));
      // one saved under its old name shows today's
      const el = createShortcutElement({ ...shortcut, name: 'Storage & Pools' });
      expect(el.querySelector('.icon-text')?.textContent, id).toBe(t(key));
    }
  });

  it('the front screen window says Front screen, not system console', () => {
    const CONSOLE_HTML = fs.readFileSync(path.resolve(SRC, 'windows/console-window.html'), 'utf8');
    expect(CONSOLE_HTML).toContain('data-i18n="console.engraved_title">KIBOTO • FRONT SCREEN<');
    expect(CONSOLE_HTML).toContain('id="console-close" title="Close" data-i18n-title="diagnostics.close_btn"');
  });
});

describe('the Personalization window is gone; its entries open Settings, Appearance', () => {
  it('its file and its globals are gone', () => {
    expect(fs.existsSync(path.join(SRC, 'components/personalization.js'))).toBe(false);
    expect(w.openPersonalizationWindow).toBeUndefined();
  });

  it.each([
    ['wallpaper', 'mgmt-pane-wallpaper'],
    ['theme', 'mgmt-pane-theme'],
    ['glass', 'mgmt-pane-glass'],
    ['dock', 'mgmt-pane-dock'],
    ['screensaver', 'mgmt-pane-screensaver'],
  ])("the desktop menu's %s entry opens its Appearance tab", (action, pane) => {
    w.openManagementSection = vi.fn();
    executeContextAction(action);
    expect(w.openManagementSection).toHaveBeenCalledWith('mgmt-sec-wallpaper', pane);
  });

  it('before Settings has loaded, the entry asks for the Settings window on that tab', () => {
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    executeContextAction('glass');
    expect(emit).toHaveBeenCalledWith('window:open', {
      id: 'management-window',
      section: 'mgmt-sec-wallpaper',
      pane: 'mgmt-pane-glass',
    });
  });

  it('widget settings and the calendar country badge open the Widgets tab', () => {
    w.openManagementSection = vi.fn();
    openWidgetSettings();
    expect(w.openManagementSection).toHaveBeenLastCalledWith('mgmt-sec-wallpaper', 'mgmt-pane-widgets');
    w.openManagementSection.mockClear();
    document.body.innerHTML = '<div id="widget-calendar"><span id="w-cal-country-badge">US</span></div>';
    setupWidgetSettingsEvents();
    document.getElementById('w-cal-country-badge')?.click();
    expect(w.openManagementSection).toHaveBeenCalledWith('mgmt-sec-wallpaper', 'mgmt-pane-widgets');
    delete w.openManagementSection;
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    openWidgetSettings();
    expect(emit).toHaveBeenCalledWith('window:open', {
      id: 'management-window',
      section: 'mgmt-sec-wallpaper',
      pane: 'mgmt-pane-widgets',
    });
  });
});
