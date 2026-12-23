// later-shortcuts: Add a desktop shortcut describes each place in the reader's language (its own locale part,
// dskdesc, loaded when the dialog first opens), and key names follow the reader's keyboard: ⌘ on a Mac, else
// Ctrl in the reader's language (Strg in German) in the desktop's menu and Files' keys, Entf for Delete.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

// the reader's language: every key these screens translate comes back marked, so English left in shows
const MARKED = /^(dskdesc|kbkeys|fm\.kbd_|ui\.on_desktop|ui\.add_to_desktop|snap\.done)/;
vi.mock('../i18n.js', async (importOriginal) => ({
  ...(await importOriginal()),
  loadTexts: vi.fn(() => Promise.resolve()),
  t: (key, fallback, params = {}) =>
    MARKED.test(key)
      ? `de:${key}${params.zone ? ` ${params.zone}` : ''}`
      : String(fallback ?? key).replace(/\{(\w+)\}/g, (_m, k) => String(params[k] ?? '')),
}));

const { loadTexts } = await import('../i18n.js');
const {
  openAddDesktopShortcutModal,
  closeAddDesktopShortcutModal,
  _resetShortcutsForTesting,
  SYSTEM_SHORTCUTS,
  allShortcuts,
} = await import('../components/desktop-shortcuts.js');
const { initDesktopContextMenu, showDesktopContextMenu, _resetDesktopContextMenuForTesting } =
  await import('../components/desktop-context-menu.js');
const { keysListHtml } = await import('../components/fm-keys.js');

const onPlatform = (p) => Object.defineProperty(navigator, 'platform', { configurable: true, get: () => p });
const cards = () =>
  [...document.querySelectorAll('#pane-system-shortcuts .asd-card')].map((c) => ({
    id: /** @type {HTMLElement} */ (c.querySelector('.shortcut-toggle-btn')).dataset.shortcutId,
    desc: c.querySelector('.asd-card-desc')?.textContent || '',
    tag: c.querySelector('.asd-card-row span:not(.asd-card-name)')?.textContent || '',
    button: c.querySelector('.shortcut-toggle-btn')?.textContent?.trim(),
  }));

beforeEach(() => {
  localStorage.clear();
  _resetShortcutsForTesting();
});

afterEach(() => {
  delete (/** @type {any} */ (navigator).platform);
});

describe('Add a desktop shortcut in the reader’s language', () => {
  it('waits for its own words, then describes every place, with names kept as names', async () => {
    openAddDesktopShortcutModal();
    const pane = /** @type {HTMLElement} */ (document.getElementById('pane-system-shortcuts'));
    expect(pane.style.visibility).toBe('hidden'); // no card without its description
    await vi.waitFor(() => expect(pane.style.visibility).toBe(''));
    expect(loadTexts).toHaveBeenCalledWith('dskdesc');
    const shown = cards();
    expect(shown.map((c) => c.id)).toEqual(allShortcuts().map((s) => s.id));
    for (const c of shown) {
      expect(c.desc).not.toBe('');
      expect(c.button).toBe('de:ui.add_to_desktop');
      expect(c.desc).toMatch(/^de:dskdesc\./);
    }
    const tag = Object.fromEntries(shown.map((c) => [c.id, c.tag]));
    expect(tag).toMatchObject({
      'containers-desktop-icon': 'Docker',
      'storage-desktop-icon': 'ZFS/Btrfs',
      'network-desktop-icon': 'LAN',
      'activity-desktop-icon': 'de:dskdesc.b_performance',
      'hardware-desktop-icon': 'de:dskdesc.b_hardware',
      'ups-desktop-icon': 'NUT',
      'settings-desktop-icon': 'de:dskdesc.b_security',
      'notifications-desktop-icon': 'de:dskdesc.b_alerts',
    });
    expect(document.body.textContent).not.toMatch(/Telemetry|RBAC|Docker containers|On Desktop|Add to Desktop/);
    const url = /** @type {HTMLInputElement} */ (document.getElementById('input-custom-shortcut-url'));
    expect(url.placeholder).toBe('de:dskdesc.url_hint');

    // a place added from the list says so in the same words; the next opening draws at once
    /** @type {HTMLElement} */ (document.querySelector('[data-shortcut-id="hardware-desktop-icon"]')).click();
    closeAddDesktopShortcutModal();
    openAddDesktopShortcutModal();
    const again = /** @type {HTMLElement} */ (document.getElementById('pane-system-shortcuts'));
    expect(again.style.visibility).toBe('');
    expect(cards().find((c) => c.id === 'hardware-desktop-icon')?.button).toBe('de:ui.on_desktop');
    expect(cards().find((c) => c.id === 'storage-desktop-icon')?.desc).toBe('de:dskdesc.storage');
  });

  it('a place the list does not hold has no words of its own', async () => {
    const { shortcutWords } = await import('../components/desktop-shortcut-words.js');
    expect(shortcutWords('nothing-here')).toBeNull();
    expect(shortcutWords('ups-desktop-icon')).toEqual({ desc: 'de:dskdesc.power', badge: '' });
  });
});

describe('key names as the reader’s keyboard shows them', () => {
  it('the desktop menu’s Search: ⌘K on a Mac, Ctrl K in the reader’s language elsewhere', () => {
    document.body.innerHTML =
      '<div id="desktop-context-menu" style="display:none"><div class="context-menu-item" data-action="spotlight" tabindex="0"><kbd class="dcm-xs-box">⌘K</kbd></div></div>';
    _resetDesktopContextMenuForTesting();
    initDesktopContextMenu();
    const keys = () => document.querySelector('.dcm-xs-box')?.textContent;
    onPlatform('Win32');
    showDesktopContextMenu(10, 10);
    expect(keys()).toBe('de:kbkeys.ctrl K');
    onPlatform('MacIntel');
    showDesktopContextMenu(10, 10);
    expect(keys()).toBe('⌘K');
  });

  it('Files’ keyboard shortcuts name Ctrl, Delete and Enter as the reader’s keyboard prints them', () => {
    const pc = String(keysListHtml(false));
    expect(pc).toContain('<kbd class="fm-key">de:kbkeys.ctrl</kbd>');
    expect(pc).toContain('<kbd class="fm-key">de:fm.kbd_delete</kbd>');
    expect(pc).toContain('<kbd class="fm-key">de:fm.kbd_enter</kbd>');
    expect(pc).not.toMatch(/>(Ctrl|Delete|Enter)</);
    const mac = String(keysListHtml(true));
    expect(mac).toContain('⌘');
    expect(mac).not.toContain('de:kbkeys.ctrl');
  });
});
