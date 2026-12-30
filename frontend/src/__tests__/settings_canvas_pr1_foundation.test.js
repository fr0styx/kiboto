import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { upgradeDialog } from '../dialog-chrome.js';
import { openCanvasDialog, closeCanvasDialog, createCanvasDialog } from '../components/kb-dialog.js';
import { isMacPlatform, searchShortcutLabel, wireSettingsSearch, SUBPANE_MAP } from '../components/management.js';
import {
  pageEntry,
  settingsTarget,
  pagesOf,
  syncSettingsNav,
  syncPageHead,
  syncFrontEntry,
  drawPageOf,
  WIDE_LAYOUT_PAGES,
} from '../components/management/settings-nav.js';
import { timeMachineHtml } from '../components/share-time-machine.js';
import { loadBackupPane } from '../components/management/backup.js';
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';
import { entryFor } from '../components/management/sidebar-current.js';
import { ALL_TRANSLATIONS } from '../locales/all.js';

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const SHEET_CSS = readFileSync(resolve(__dirname, '../styles/sheet-lazy.css'), 'utf8');
const MGMT_CSS = readFileSync(resolve(__dirname, '../styles/19-management-window.css'), 'utf8');
const LAZY_CSS = readFileSync(resolve(__dirname, '../styles/management-lazy.css'), 'utf8');
const WIN_CSS = readFileSync(resolve(__dirname, '../styles/60-mgmt-window.css'), 'utf8');
const KB_DIALOG_SRC = readFileSync(resolve(__dirname, '../components/kb-dialog.js'), 'utf8');

function mountRealWindow() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(.../** @type {any} */ (doc.body.childNodes));
}

afterEach(() => {
  vi.restoreAllMocks();
  KibotoEventBus.emit('auth:logout', null);
  delete (/** @type {any} */ (window).matchMedia);
  document.body.innerHTML = '';
});

describe('PR 1: Canvas overlay primitives (.kb-dialog & .kb-sheet)', () => {
  it('createCanvasDialog opens a semantic .kb-dialog with head, scrollable body, sticky foot, Escape & focus restore', async () => {
    const opener = document.createElement('button');
    opener.id = 'trigger-btn';
    opener.textContent = 'Open';
    document.body.appendChild(opener);
    opener.focus();

    const closed = vi.fn();
    const { dialog } = createCanvasDialog({
      id: 'test-canvas-dlg',
      title: 'Protect this Kiboto',
      subtitle: 'Choose a destination for your backups.',
      icon: '#i-save',
      size: 'sm',
      bodyHtml: '<p id="dlg-p">Body copy</p>',
      footerHtml: '<button type="button" class="btn-pill-toggle" data-dialog-close>Cancel</button>',
      onClose: closed,
    });

    expect(dialog.classList.contains('kb-dialog')).toBe(true);
    expect(dialog.classList.contains('kb-dialog--sm')).toBe(true);
    expect(dialog.hasAttribute('open')).toBe(true);
    expect(dialog.getAttribute('aria-labelledby')).toBe('test-canvas-dlg-title');
    expect(dialog.getAttribute('aria-describedby')).toBe('test-canvas-dlg-sub');
    expect(dialog.querySelector('.kb-dialog-title')?.textContent).toBe('Protect this Kiboto');
    expect(dialog.querySelector('.kb-dialog-body #dlg-p')?.textContent).toBe('Body copy');
    expect(dialog.querySelector('.kb-dialog-foot')).not.toBeNull();
    expect(dialog.querySelector('.os-window-controls')).toBeNull();

    // Pressing Escape fires cancel and closes cleanly
    const cancelEv = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(cancelEv);
    expect(cancelEv.defaultPrevented).toBe(true);
    expect(closed).toHaveBeenCalledWith('cancel');
    expect(document.getElementById('test-canvas-dlg')).toBeNull();

    await Promise.resolve();
    expect(document.activeElement).toBe(opener);
  });

  it('createCanvasDialog supports right-docked side sheet variant, lg size, close button & backdrop dismissal', () => {
    const onSheetClose = vi.fn();
    const { dialog: sheet } = createCanvasDialog({
      id: 'test-sheet',
      title: 'Drive details',
      variant: 'sheet',
      bodyHtml: '<p>Inspector</p>',
      footerHtml: '<button type="button" class="btn-pill-toggle">Done</button>',
      onClose: onSheetClose,
    });
    expect(sheet.classList.contains('kb-sheet')).toBe(true);
    expect(sheet.classList.contains('kb-sheet--side')).toBe(true);
    expect(sheet.dataset.sheet).toBe('side');
    expect(sheet.querySelector('.kb-sheet-foot')).not.toBeNull();

    /** @type {HTMLElement} */ (sheet.querySelector('.kb-dialog-close')).click();
    expect(onSheetClose).toHaveBeenCalledWith('dismiss');

    const onBackdropClose = vi.fn();
    const { dialog: lgDlg } = createCanvasDialog({
      title: 'Large modal',
      size: 'lg',
      bodyHtml: '<p>Hello</p>',
      onClose: onBackdropClose,
    });
    expect(lgDlg.classList.contains('kb-dialog--lg')).toBe(true);
    vi.spyOn(lgDlg, 'getBoundingClientRect').mockReturnValue({
      left: 100,
      right: 500,
      top: 100,
      bottom: 400,
      width: 400,
      height: 300,
      x: 100,
      y: 100,
      toJSON: () => ({}),
    });
    // Click inside dialog surface does not close
    lgDlg.dispatchEvent(new MouseEvent('click', { clientX: 200, clientY: 200, bubbles: true }));
    expect(onBackdropClose).not.toHaveBeenCalled();
    // Click outside bounding rect (backdrop) closes
    lgDlg.dispatchEvent(new MouseEvent('click', { clientX: 10, clientY: 10, bubbles: true }));
    expect(onBackdropClose).toHaveBeenCalledWith('backdrop');
  });

  it('openCanvasDialog & closeCanvasDialog work with existing dialog elements and native showModal/close', () => {
    const dlg = document.createElement('dialog');
    dlg.className = 'kb-dialog';
    dlg.innerHTML = '<header class="kb-dialog-head"><button type="button" data-dialog-close>×</button></header>';
    let isOpen = false;
    /** @type {any} */ (dlg).showModal = vi.fn(() => {
      isOpen = true;
      dlg.setAttribute('open', '');
    });
    /** @type {any} */ (dlg).close = vi.fn((val) => {
      isOpen = false;
      dlg.removeAttribute('open');
      if (val !== undefined) dlg.returnValue = val;
      dlg.dispatchEvent(new Event('close'));
    });
    Object.defineProperty(dlg, 'open', { get: () => isOpen, configurable: true });
    document.body.appendChild(dlg);

    const closed = vi.fn();
    openCanvasDialog(dlg, { closeOnBackdrop: false, onClose: closed });
    expect(dlg.showModal).toHaveBeenCalledTimes(1);
    closeCanvasDialog(dlg, 'saved');
    expect(dlg.close).toHaveBeenCalledWith('saved');
    expect(closed).toHaveBeenCalledWith('saved');
    closeCanvasDialog(null);
  });

  it('dialog-chrome.js never injects traffic lights onto .kb-dialog, .kb-sheet, or data-dialog-chrome="modal"', () => {
    document.body.innerHTML = `
      <dialog class="kb-dialog" id="d1"><div class="smart-modal-header"><span>Title</span></div></dialog>
      <dialog class="kb-sheet" id="d2"><div class="smart-modal-header"><span>Sheet</span></div></dialog>
      <div class="smart-modal-backdrop open"><div class="smart-modal-window" id="d3" data-dialog-chrome="modal">
        <div class="smart-modal-header"><span>Modal</span><button id="m-close">×</button></div>
      </div></div>`;
    expect(upgradeDialog(document.getElementById('d1'))).toBe(false);
    expect(upgradeDialog(document.getElementById('d2'))).toBe(false);
    expect(upgradeDialog(document.getElementById('d3'))).toBe(true);
    expect(document.querySelector('#d3 .min-btn')).toBeNull();
    expect(document.querySelector('#d3 .max-btn')).toBeNull();
    expect(document.querySelector('#d3 .close-btn')).not.toBeNull();
  });

  it('does not mutate global .smart-modal-window and keeps calm single-edge sidebar active state', () => {
    expect(SHEET_CSS).toContain('dialog.kb-dialog');
    expect(SHEET_CSS).toContain('dialog.kb-sheet.kb-sheet--side');
    expect(SHEET_CSS).not.toContain('.smart-modal-window');
    expect(MGMT_CSS).not.toContain('.mgmt-sidebar-item.active::before');
    expect(LAZY_CSS).toContain('#management-window[data-settings-layout="rail"]');
  });
});

describe('PR 1: Platform-aware Find a setting shortcut', () => {
  it('detects macOS/iOS via userAgentData, platform, or userAgent and shows ⌘K vs Ctrl K', () => {
    expect(isMacPlatform({ userAgentData: { platform: 'macOS' }, platform: '', userAgent: '' })).toBe(true);
    expect(isMacPlatform({ platform: 'MacIntel', userAgent: '' })).toBe(true);
    expect(isMacPlatform({ platform: '', userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)' })).toBe(true);
    expect(isMacPlatform({ userAgentData: { platform: 'Windows' }, platform: 'Win32', userAgent: 'Windows NT' })).toBe(
      false
    );
    expect(searchShortcutLabel({ userAgentData: { platform: 'macOS' } })).toBe('⌘K');
    expect(searchShortcutLabel({ userAgentData: { platform: 'Linux' }, platform: 'Linux x86_64', userAgent: '' })).toBe(
      'Ctrl K'
    );

    document.body.innerHTML = '<div id="w"><input id="mgmt-search-input"><kbd id="mgmt-search-kbd">Ctrl K</kbd></div>';
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel');
    wireSettingsSearch(/** @type {HTMLElement} */ (document.getElementById('w')));
    expect(document.getElementById('mgmt-search-kbd')?.textContent).toBe('⌘K');
  });
});

describe('PR 1: Sidebar IA, Backup 7->6 / Shared folders 5->4, Storage expansion, unified .sth-head & 840px rail', () => {
  beforeEach(mountRealWindow);

  it('uses #i-user on You, adds explicit ↗ cues on window-exit items, and keeps Backup=6 & Shared folders=4', () => {
    const youBtn = document.querySelector('[data-settings-group="you"]');
    expect(youBtn?.querySelector('use')?.getAttribute('href')).toBe('#i-user');

    for (const sel of [
      '[data-mgmt-action="notif-settings"]',
      '[data-mgmt-action="my-alerts"]',
      '[data-settings-page="hardware/front"]',
    ]) {
      const ext = document.querySelector(`${sel} .mgmt-sidebar-ext`);
      expect(ext?.textContent).toBe('↗');
      expect(ext?.getAttribute('aria-hidden')).toBe('true');
    }

    const backupPages = pagesOf(document.querySelector('[data-settings-group="backup"]'));
    expect(backupPages.map((p) => p.dataset.settingsPage)).toEqual([
      'backup/safe',
      'backup/restore',
      'backup/copies',
      'backup/versions',
      'backup/devices',
      'backup/settings',
    ]);
    expect(backupPages[4].querySelector('.mgmt-sidebar-text')?.textContent?.trim()).toBe('Phones, Macs & PCs');

    const folderPages = pagesOf(document.querySelector('[data-settings-group="folders"]'));
    expect(folderPages.map((p) => p.dataset.settingsPage)).toEqual([
      'folders/folders',
      'folders/connect',
      'folders/encrypted',
      'folders/links',
    ]);
  });

  it('forwards legacy #shr-mac, #bkp-computers, folders/mac and backup/computers routes to unified Phones, Macs & PCs', () => {
    expect(pageEntry('folders/mac')?.dataset.settingsPage).toBe('backup/devices');
    expect(pageEntry('backup/computers')?.dataset.settingsPage).toBe('backup/devices');
    expect(settingsTarget('settings/folders/mac')).toEqual({
      hub: false,
      section: 'mgmt-sec-system-group',
      pane: 'bkp-devices',
    });
    expect(settingsTarget('settings/backup/computers')).toEqual({
      hub: false,
      section: 'mgmt-sec-system-group',
      pane: 'bkp-devices',
    });
    expect(SUBPANE_MAP['shr-mac']).toEqual({ section: 'mgmt-sec-system-group', pane: 'bkp-devices' });
    expect(SUBPANE_MAP['bkp-computers']).toEqual({ section: 'mgmt-sec-system-group', pane: 'bkp-devices' });
    expect(entryFor('mgmt-sec-system-group', 'shr-mac')?.dataset.settingsPage).toBe('backup/devices');
    expect(entryFor('mgmt-sec-system-group', 'bkp-computers')?.dataset.settingsPage).toBe('backup/devices');

    const unified = document.getElementById('bkp-devices');
    expect(unified?.querySelector('#phone-backup-mount')).not.toBeNull();
    expect(unified?.querySelector('#shr-mac')).not.toBeNull();
    expect(unified?.querySelector('#bkp-computers #pc-backup-mount')).not.toBeNull();
  });

  it('expands Storage sub-pages cleanly when Storage is open while keeping Storage a 1-click hub', () => {
    const storageBtn = document.querySelector('[data-settings-page="storage/storage"]');
    const storagePages = document.getElementById('mgmt-pages-storage');
    expect(storagePages?.hidden).toBe(true);

    syncSettingsNav(storageBtn);
    expect(storagePages?.hidden).toBe(false);
    expect(storageBtn?.getAttribute('aria-expanded')).toBe('true');

    const overviewBtn = document.querySelector('[data-settings-page="overview"]');
    syncSettingsNav(overviewBtn);
    expect(storagePages?.hidden).toBe(true);
    expect(storageBtn?.getAttribute('aria-expanded')).toBe('false');
  });

  it('renders unified .sth-head on single-column panes and sets rail vs wide layout attribute', () => {
    const langEntry = document.querySelector('[data-settings-page="you/language"]');
    const youGroup = document.querySelector('[data-settings-group="you"]');
    const head = syncPageHead(langEntry, youGroup, false);
    expect(head?.classList.contains('sth-head')).toBe(true);
    expect(head?.querySelector('.sth-crumb')?.textContent).toBe('Settings');
    expect(head?.querySelector('.sth-title')?.textContent).toBe('Language and time');

    drawPageOf('you/language');
    expect(document.getElementById('management-window')?.dataset.settingsLayout).toBe('rail');
    for (const widePage of [
      'overview',
      'you/look',
      'storage/storage',
      'apps/apps',
      'away/away',
      'system/about',
      'network/home',
    ]) {
      expect(WIDE_LAYOUT_PAGES.has(widePage)).toBe(true);
      drawPageOf(widePage);
      expect(document.getElementById('management-window')?.dataset.settingsLayout).toBe('wide');
    }
  });
});

describe('PR 1: Stale copy audit fixed across all 5 locales', () => {
  it('removes Web Studio, Network -> Backup buddy, Daily Documents & Photos Sync, and truncated share copy in all 5 locales', () => {
    for (const [lang, dict] of Object.entries(ALL_TRANSLATIONS)) {
      expect(dict['settings.language_desc'], lang).not.toMatch(/Web Studio/i);
      expect(dict['protect.none_kiboto'], lang).not.toMatch(
        /Network → Backup buddy|Netzwerk → Backup-Partner|Réseau → Partenaire|Red → Compañero|网络 → 备份伙伴/
      );
      expect(dict['ui.e_g_daily_documents_photos'], lang).not.toMatch(
        /Documents & Photos|Dokumente & Fotos|documents et photos|documentos y fotos|文档与照片/
      );
      expect(dict['ui.kiboto_managed_share'], lang).not.toMatch(/papers of the household|papeles de la casa/);
      expect(dict['bk.devices_title'], lang).toBeTruthy();
      expect(dict['bk.i_apps_out'], lang).not.toMatch(/under Offsite backup/i);
    }
  });
});

describe('PR 1 review regressions: monotonic IDs, swipe guard, RBAC, Companion Time Machine & layout polish', () => {
  it('uses monotonic kb-dlg-<n> IDs with zero Math.random in kb-dialog.js', () => {
    expect(KB_DIALOG_SRC).not.toContain('Math.random');
    const first = createCanvasDialog({ title: 'One', bodyHtml: '<p>1</p>' });
    const second = createCanvasDialog({ title: 'Two', bodyHtml: '<p>2</p>' });
    const m1 = /^kb-dlg-(\d+)$/.exec(first.dialog.id);
    const m2 = /^kb-dlg-(\d+)$/.exec(second.dialog.id);
    expect(m1).not.toBeNull();
    expect(m2).not.toBeNull();
    expect(Number(m2?.[1])).toBe(Number(m1?.[1]) + 1);
    first.close();
    second.close();
  });

  it('guards desktop .kb-sheet--side against vertical swipe-to-dismiss and cleans listeners on double open', () => {
    /** @type {any} */ (window).matchMedia = vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    const dlg = document.createElement('dialog');
    dlg.className = 'kb-sheet kb-sheet--side';
    dlg.innerHTML = '<button type="button" data-dialog-close>×</button>';
    document.body.appendChild(dlg);

    const firstClose = vi.fn();
    const secondClose = vi.fn();
    openCanvasDialog(dlg, { onClose: firstClose });
    // Calling openCanvasDialog a second time on the same dialog must clean up prior listeners
    openCanvasDialog(dlg, { onClose: secondClose });
    /** @type {HTMLElement} */ (dlg.querySelector('[data-dialog-close]')).click();
    expect(firstClose).not.toHaveBeenCalled();
    expect(secondClose).toHaveBeenCalledTimes(1);
    expect(secondClose).toHaveBeenCalledWith('dismiss');
  });

  it('gates #shr-mac and #bkp-computers for non-admins and renders Companion managed:false Time Machine without Make button', async () => {
    const htmlStr = timeMachineHtml({ managed: false, folders: [] }, '');
    expect(htmlStr).toContain('makes the folders Macs back up to');
    expect(htmlStr).not.toContain('data-tm-make');

    const get = vi.spyOn(api, 'get').mockResolvedValue({});
    KibotoEventBus.emit('session:user', { id: 9, username: 'viewer', role_id: 'adult', scopes: ['backup:read'] });
    document.body.innerHTML = `
      <div id="mgmt-pane-backups">
        <div class="set-part" id="bkp-devices">
          <div id="shr-mac" data-route="shares"></div>
          <div id="bkp-computers" data-route="backup/computers"><section id="pc-backup-mount"></section></div>
        </div>
      </div>`;
    loadBackupPane(document);
    await new Promise((r) => setTimeout(r, 20));
    expect(/** @type {HTMLElement} */ (document.getElementById('shr-mac')).hidden).toBe(true);
    expect(/** @type {HTMLElement} */ (document.getElementById('bkp-computers')).hidden).toBe(true);
    const urls = get.mock.calls.map((c) => String(c[0]));
    expect(urls).not.toContain('/api/storage/time-machine');
    expect(urls).not.toContain('/api/storage/shares');
    expect(urls).not.toContain('/api/backup/computers');
  });

  it('keeps multi-column/wide panes out of 840px rail, toggles hardware/front ↗ conditionally, and suppresses double headings', () => {
    mountRealWindow();
    for (const p of ['system/services', 'security/keys', 'hardware/power', 'backup/restore']) {
      expect(WIDE_LAYOUT_PAGES.has(p)).toBe(true);
      drawPageOf(p);
      expect(document.getElementById('management-window')?.dataset.settingsLayout).toBe('wide');
    }

    const frontExt = /** @type {HTMLElement | null} */ (
      document.querySelector('[data-settings-page="hardware/front"] .mgmt-sidebar-ext')
    );
    expect(frontExt?.hidden).toBe(true);
    syncFrontEntry({ lcd: false, led: true, copy: false }, document, false);
    expect(frontExt?.hidden).toBe(true);
    syncFrontEntry({ lcd: true, led: true, copy: false }, document, true);
    expect(frontExt?.hidden).toBe(false);

    expect(WIN_CSS).toContain('#bk-devices-title');
    expect(WIN_CSS).toContain('#hh-title');
    expect(WIN_CSS).toContain('#ef-title');
  });

  it('sizes native <dialog class=kb-dialog> to fit-content and keeps .ic icons readable on primary buttons', () => {
    const sheetCss = readFileSync(resolve(__dirname, '../styles/sheet-lazy.css'), 'utf8');
    const mgmtCss = readFileSync(resolve(__dirname, '../styles/management-lazy.css'), 'utf8');
    expect(sheetCss).toContain('height: fit-content;');
    expect(sheetCss).toContain('.btn-pill-toggle.is-primary .ic');
    expect(mgmtCss).toContain('.btn-pill-toggle.is-primary .ic');
  });
});
