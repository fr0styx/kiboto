// @vitest-environment jsdom
// Mobile 2.0 Live Visual Polish (PR #452): covers all 8 real-browser 390x844 visual fixes.
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const sheetCalls = [];
vi.mock('../mobile-sheet.js', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    openMobileSheet: vi.fn((opts) => {
      sheetCalls.push(opts);
      return actual.openMobileSheet(opts);
    }),
  };
});

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  },
  auth: { user: { username: 'alex', role: 'admin', role_id: 'admin' } },
  pageHeaders: () => ({}),
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showDangerConfirm: vi.fn((_t, _m, onOk) => onOk?.()),
}));

vi.mock('../route-access.js', () => ({
  canOpen: () => true,
  currentUser: () => ({ username: 'alex', role: 'admin', role_id: 'admin', scopes: ['system:view', 'apps:manage'] }),
  hasScope: () => true,
  hideUnusable: () => {},
}));

vi.mock('../signed-url.js', () => ({
  SHORT_URL_SECS: 60,
  signedUrl: (p) => p,
}));

const { api } = await import('../api.js');
const { enablePhoneShell, refreshHealth, setPhoneHeader, clearPhoneHeader, tabsHtml } =
  await import('../components/phone-shell.js');
const { listShown, setListShown, statusBoxHtml } = await import('../components/management/status-box.js');
const { showDockToast } = await import('../components/dock/notifications.js');
const { showPhoneApps, resetPhoneApps } = await import('../components/start/start-phone.js');
const { openEditorApp, closeEditorApp, _resetEditorForTesting } =
  await import('../components/editor-app/editor-app.js');
const { openTerminalApp, closeTerminalApp } = await import('../components/terminal-app/terminal-app.js');
const {
  openContactsApp,
  closeContactsApp,
  WIN_ID: CONTACTS_WIN,
} = await import('../components/contacts-app/contacts-app.js');
const { openPapersApp, closePapersApp, WIN_ID: PAPERS_WIN } = await import('../components/papers-app/papers-app.js');

const ROOT = path.resolve(__dirname, '..');
const REPO_FRONT = path.resolve(__dirname, '../..');
const readCss = (name) => fs.readFileSync(path.join(ROOT, 'styles', name), 'utf8');
const readSprite = () => fs.readFileSync(path.join(REPO_FRONT, 'public', 'zi-sprite.svg'), 'utf8');
const readIndex = () => fs.readFileSync(path.join(REPO_FRONT, 'index.html'), 'utf8');
const flush = () => new Promise((r) => setTimeout(r, 0));

function mountNavbar() {
  document.body.insertAdjacentHTML(
    'afterbegin',
    `<header class="suite-navbar">
      <div class="suite-brand"><span id="suite-brand-title">Kiboto</span></div>
      <div class="suite-telemetry-pills">
        <button id="topbar-user-pill" type="button"><span class="topbar-user-name">alex</span></button>
      </div>
    </header>`
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  sheetCalls.length = 0;
  document.body.innerHTML = '';
  document.body.className = '';
  setListShown(null);
});

afterEach(() => {
  enablePhoneShell(false);
  resetPhoneApps();
  closeEditorApp();
  _resetEditorForTesting();
  closeTerminalApp();
  closeContactsApp();
  closePapersApp();
  setListShown(null);
  document.body.className = '';
  document.body.innerHTML = '';
});

describe('Mobile 2.0 Live Visual Polish (PR #452)', () => {
  it('1. uses verified House, Folder, Grid, Kib, and Gear icons on the 5 bottom tabs', () => {
    const sprite = readSprite();
    const indexHtml = readIndex();
    const wrap = document.createElement('div');
    wrap.innerHTML = tabsHtml();
    const expected = {
      home: '/zi-sprite.svg#zi-house',
      files: '/zi-sprite.svg#zi-folder',
      all: '#i-grid',
      kib: '#i-kib',
      settings: '/zi-sprite.svg#zi-settings',
    };
    for (const [tabId, href] of Object.entries(expected)) {
      const use = wrap.querySelector(`[data-phone-tab="${tabId}"] svg.ic use`);
      expect(use?.getAttribute('href')).toBe(href);
      if (href.startsWith('/zi-sprite.svg#')) {
        expect(sprite).toContain(`id="${href.slice('/zi-sprite.svg#'.length)}"`);
      } else {
        expect(indexHtml).toContain(`id="${href.slice(1)}"`);
      }
    }
  });

  it('2. replaces Unicode chevron tofu boxes with a crisp inline SVG chevron in tappable title pills and strips ▾ in Editor & Terminal', async () => {
    mountNavbar();
    api.get.mockResolvedValue({ status: 'ok', items: [] });
    enablePhoneShell(true);

    const win = document.createElement('div');
    win.id = 'notes-window';
    win.className = 'os-window open';
    win.style.display = 'flex';
    win.style.zIndex = '500';
    document.body.appendChild(win);

    // Tappable title strips stray ▾ and renders crisp 14x14 inline SVG chevron
    setPhoneHeader({
      pageId: 'notes-window',
      title: 'All notes ▾',
      onTitleClick: vi.fn(),
    });
    const titleEl = document.getElementById('phone-page-title');
    expect(titleEl?.textContent).toBe('All notes');
    expect(titleEl?.textContent).not.toContain('▾');
    const chev = titleEl?.querySelector('svg.phone-title-chev');
    expect(chev).not.toBeNull();
    expect(chev?.getAttribute('width')).toBe('14');
    expect(chev?.getAttribute('height')).toBe('14');

    // Non-tappable title clears SVG chevron cleanly
    setPhoneHeader({ pageId: 'notes-window', title: 'Settings', onTitleClick: null });
    expect(titleEl?.querySelector('svg.phone-title-chev')).toBeNull();
    expect(titleEl?.textContent).toBe('Settings');

    clearPhoneHeader('notes-window');
    win.remove();

    // CSS has no Unicode ▾ pseudo-element
    const phoneCss = readCss('56-phone.css');
    expect(phoneCss).not.toContain('content: "▾"');
    expect(phoneCss).toContain('.phone-title-chev');

    // Editor & Terminal setHeader never pass literal ▾
    const hdrCalls = [];
    /** @type {any} */ (globalThis).kibotoPhoneShell = {
      setHeader: (opts) => hdrCalls.push(opts),
      clearHeader: vi.fn(),
    };
    api.get.mockResolvedValue({
      content: 'hello',
      mtime: 1,
      size: 5,
      host_shell_enabled: true,
      containers: [],
      light_machines: [],
    });
    await openEditorApp({ path: '/share/readme.md' });
    const edHdr = hdrCalls.at(-1);
    expect(edHdr?.title).toContain('readme.md');
    expect(edHdr?.title).not.toContain('▾');
    closeEditorApp();

    await openTerminalApp();
    const tmHdr = hdrCalls.at(-1);
    expect(tmHdr?.title).not.toContain('▾');
    expect(tmHdr?.onTitleClick).toEqual(expect.any(Function));
    closeTerminalApp();
  });

  it('3. keeps Health Hero collapsed by default on body.phone-shell even with critical problems, while leaving desktop expanded', async () => {
    // Desktop: critical problem defaults to expanded
    document.body.className = '';
    expect(listShown('problem')).toBe(true);

    // Phone shell: critical problem defaults to collapsed
    mountNavbar();
    api.get.mockResolvedValue({
      status: 'critical',
      items: [
        { kind: 'drive_failing', subject: 'sda', level: 'critical', open: 'drives' },
        { kind: 'backup_overdue', subject: 'Photos', level: 'warning', open: 'backup' },
      ],
    });
    enablePhoneShell(true);
    expect(listShown('problem')).toBe(false);

    const htmlStr = statusBoxHtml({
      level: 'problem',
      rows: [{ level: 'critical', text: 'Drive sda failing', open: 'drives' }],
      unchecked: 0,
      copies: null,
      reason: '',
    });
    expect(htmlStr).toContain('aria-expanded="false"');
    expect(htmlStr).toContain('<ul id="ov-list" hidden>');

    await refreshHealth(true);
    const health = document.querySelector('#phone-shell .phone-health');
    const toggle = /** @type {HTMLButtonElement | null} */ (health?.querySelector('[data-ov-toggle]'));
    const list = /** @type {HTMLElement | null} */ (health?.querySelector('#phone-ov-list'));
    expect(toggle?.getAttribute('aria-expanded')).toBe('false');
    expect(list?.hidden).toBe(true);

    // 1 tap expands and persists via setListShown(true)
    toggle?.click();
    expect(toggle?.getAttribute('aria-expanded')).toBe('true');
    expect(list?.hidden).toBe(false);
    await vi.waitFor(() => expect(listShown('problem')).toBe(true));
  });

  it('4. stacks Settings -> About and name to 1 outer column and 2 hardware spec columns on phone', () => {
    const mgmtCss = readCss('management-lazy.css');
    expect(mgmtCss).toMatch(
      /body\.phone-shell #management-window\[data-settings-at="system\/about"\] #mgmt-pane-about > \.mgmt-detail-body\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);/
    );
    expect(mgmtCss).toMatch(
      /body\.phone-shell #mgmt-pane-about \.about-tiles\s*\{\s*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);/
    );
  });

  it('5. renders Files FAB + icon in high-contrast --accent-contrast-fg instead of teal-on-teal', () => {
    const folderCss = readCss('26-file-explorer-folder.css');
    expect(folderCss).toMatch(
      /\.fm-mobile-fab \.ic\s*\{[^}]*color:\s*var\(--accent-contrast-fg,\s*var\(--kb-text-strong\)\);[^}]*stroke:\s*currentColor;/s
    );
    expect(readSprite()).toContain('id="zi-plus"');
  });

  it('6. suppresses desktop dock-pin-toast on phone, puts phone toasts below sheets (10040), and keeps close button top-right', () => {
    document.body.className = 'phone-shell';
    showDockToast('Photos: Pinned to Dock');
    expect(document.querySelector('.dock-pin-toast')).toBeNull();

    // Still works on desktop
    document.body.className = '';
    showDockToast('Photos: Pinned to Dock');
    expect(document.querySelector('.dock-pin-toast')).not.toBeNull();

    const phoneCss = readCss('56-phone.css');
    expect(phoneCss).toContain('body.phone-shell .dock-pin-toast');
    expect(phoneCss).toMatch(/:root body\.phone-shell #global-toast-container\s*\{\s*z-index:\s*10040;/);
    expect(phoneCss).toMatch(/:root body\.phone-shell #top-toast-container\s*\{[^}]*z-index:\s*10040 !important;/s);
    expect(phoneCss).toContain('backdrop-filter: none;');
    expect(phoneCss).toContain('body.theme-light.phone-shell #top-toast-container .top-toast-item');
    expect(phoneCss).toContain('body.theme-oled:not(.theme-light).phone-shell #top-toast-container .top-toast-item');

    const toastCss = readCss('18-toasts-dialogs.css');
    expect(toastCss).toContain('#top-toast-container .tst-body { flex: 1 1 0; min-width: 0; }');
    expect(toastCss).toContain(
      '#top-toast-container .tst-close { flex: 0 0 auto; align-self: flex-start; margin-inline-start: auto; }'
    );
  });

  it('7. hides #phone-bar-mascot on Apps tab via attribute + style and deduplicates containers ("Apps") row when Discover switcher is visible', async () => {
    mountNavbar();
    api.get.mockResolvedValue({ status: 'ok', items: [] });
    enablePhoneShell(true);

    const mascot = document.getElementById('phone-bar-mascot');
    expect(mascot).not.toBeNull();
    expect(mascot?.hasAttribute('hidden')).toBe(false);
    expect(mascot?.style.display).toBe('');

    // Switch to Apps tab -> mascot must have hidden attribute AND display:none for Chromium SVGElement
    /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-phone-tab="all"]'))?.click();
    await flush();
    expect(mascot?.hasAttribute('hidden')).toBe(true);
    expect(mascot?.style.display).toBe('none');

    // Return to Home -> mascot visible again
    /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-phone-tab="home"]'))?.click();
    await flush();
    expect(mascot?.hasAttribute('hidden')).toBe(false);
    expect(mascot?.style.display).toBe('');

    // start-phone.js hides duplicate containers ("Apps") store row when Discover switcher is shown
    const launcher = document.getElementById('phone-launcher');
    const sampleApps = [
      { id: 'fm', title: () => 'Files', icon: '#i-storage', group: 'files', listed: true },
      { id: 'containers', title: () => 'Apps', icon: '#i-chip', group: 'installed', listed: true },
      { id: 'notes', title: () => 'Notes', icon: '#i-notes', group: 'tools', listed: true },
    ];
    const baseCtx = {
      apps: sampleApps,
      views: [],
      aliases: [],
      groups: ['files', 'installed', 'tools'],
      user: () => ({ id: 'u1', role_id: 'admin', scopes: ['apps:manage'] }),
      hasScope: () => true,
      hasLcd: () => false,
      open: vi.fn(),
    };

    showPhoneApps(launcher, { ...baseCtx, canOpen: (r) => r === 'apps/catalog' || true });
    expect(launcher?.querySelector('[data-phone-apps-seg="discover"]')).not.toBeNull();
    expect(launcher?.querySelector('.phone-all-open[data-key="containers"]')).toBeNull();
    expect(launcher?.querySelector('.phone-all-open[data-key="fm"]')).not.toBeNull();

    // When Discover is NOT available, containers row stays listed if permitted
    resetPhoneApps();
    showPhoneApps(launcher, { ...baseCtx, canOpen: (r) => r !== 'apps/catalog' });
    expect(launcher?.querySelector('[data-phone-apps-seg="discover"]')).toBeNull();
    expect(launcher?.querySelector('.phone-all-open[data-key="containers"]')).not.toBeNull();
  });

  it('8. fixes Sync duplicate CTA CSS, Contacts chat icon + hidden 5th More tile, and Papers header + views sheet tools', async () => {
    document.body.className = 'phone-shell';
    const hdrCalls = [];
    /** @type {any} */ (globalThis).kibotoPhoneShell = {
      setHeader: (opts) => hdrCalls.push(opts),
      clearHeader: vi.fn(),
    };

    // 8a: Sync CSS hides redundant in-body Add cloud sync & Pause all buttons via .sy-top-row (never hiding #sy-tablist)
    const syncCss = readCss('sync-lazy.css');
    expect(syncCss).toContain('body.phone-shell .sync-window .sy-top-actions [data-sy-act="open-pair-sheet"]');
    expect(syncCss).toContain('body.phone-shell .sync-window .sy-top-actions [data-sy-act="toggle-pause-all"]');
    expect(syncCss).toContain('body.phone-shell .sync-window .sy-top-row:not(:has(');
    expect(syncCss).not.toContain('body.phone-shell .sync-window .sy-top:not(:has(');

    // 8b: Contacts Detail uses chat/message icon on sms: button, hides 5th orphan .ct-more-menu, and exposes Photos/Copy/Move/Delete in Detail sheet
    api.get.mockResolvedValue({
      photo_people: true,
      books: [
        { id: 'contacts', label: 'My contacts', can_edit: true, count: 1 },
        { id: 'household', label: 'Household', can_edit: true, count: 1 },
      ],
      contacts: [
        {
          uid: 'c1',
          book: 'contacts',
          fn: 'Elena Cruz',
          photos_person: 'elena',
          phones: [{ value: '+15550199', type: 'cell' }],
          emails: [{ value: 'elena@example.com', type: 'home' }],
          groups: [],
        },
        {
          uid: 'c2',
          book: 'household',
          fn: 'Marco Cruz',
          phones: [{ value: '+15550188', type: 'cell' }],
          emails: [],
          groups: [],
        },
      ],
    });
    await openContactsApp();
    const ctWin = document.getElementById(CONTACTS_WIN);
    const ctRows = /** @type {NodeListOf<HTMLElement>} */ (ctWin?.querySelectorAll('[data-ct-select]'));
    ctRows?.[0]?.click();
    const smsBtn = ctWin?.querySelector('.ct-detail-actions a[href^="sms:"]');
    expect(smsBtn).not.toBeNull();
    // Message bubble path, NOT the mail envelope polyline
    expect(smsBtn?.innerHTML).toContain('M21 15a2 2 0 0 1-2 2H7l-4 4V5');
    expect(smsBtn?.innerHTML).not.toContain('22 6 12 13 2 6');
    const ctDetailHdr = hdrCalls.at(-1);
    ctDetailHdr.actions.find((a) => a.id === 'ct-detail-more')?.onClick();
    await flush();
    const ctItems = sheetCalls.at(-1)?.items || [];
    expect(ctItems.map((i) => i.id)).toEqual(
      expect.arrayContaining(['ct-fav', 'ct-photos', 'ct-export-one', 'ct-copy-other', 'ct-move-other', 'ct-delete'])
    );
    const actHits = [];
    for (const [id, act] of [
      ['ct-photos', 'open-photos-person'],
      ['ct-copy-other', 'copy-other-book'],
      ['ct-move-other', 'move-other-book'],
      ['ct-delete', 'delete'],
    ]) {
      ctWin?.querySelector(`.ct-detail-actions [data-ct-act="${act}"]`)?.addEventListener(
        'click',
        (e) => {
          e.stopImmediatePropagation();
          actHits.push(act);
        },
        { once: true }
      );
      ctItems.find((i) => i.id === id)?.onClick();
    }
    expect(actHits).toEqual(['open-photos-person', 'copy-other-book', 'move-other-book', 'delete']);
    // Also exercise household -> My contacts labels branch
    ctWin?.querySelectorAll('[data-ct-select]')?.[1]?.click();
    hdrCalls
      .at(-1)
      .actions.find((a) => a.id === 'ct-detail-more')
      ?.onClick();
    await flush();
    const hhItems = sheetCalls.at(-1)?.items || [];
    expect(hhItems.find((i) => i.id === 'ct-copy-other')?.label).toContain('My contacts');
    expect(hhItems.find((i) => i.id === 'ct-move-other')?.label).toContain('My contacts');
    const ctCss = readCss('contacts-lazy.css');
    expect(ctCss).toContain('body.phone-shell .ct-detail-actions .ct-more-menu');
    closeContactsApp();

    // 8c: Papers hides redundant in-body menu & tools row, and exposes List/Grid, Export CSV, and Ask Kib in sheet
    api.get.mockResolvedValue({
      items: [
        {
          id: 'p1',
          title: 'Electricity Bill',
          original_filename: 'bill.pdf',
          category: 'bills',
          scope: 'personal',
          sender: 'GridCo',
          updated_at: 1700000000,
          status: 'inbox',
        },
      ],
      total: 1,
      counts: { all: 1, inbox: 1, filed: 0, expiring: 0, duplicates: 0 },
      facets: { years: [2026], tags: [], senders: ['GridCo'] },
      categories: ['bills'],
      saved_views: [],
      settings: { auto_file_enabled: false, can_write_household: true },
    });
    await openPapersApp();
    const pprWin = document.getElementById(PAPERS_WIN);
    const pprHdr = hdrCalls.at(-1);
    pprHdr.onTitleClick();
    await flush();
    const items = sheetCalls.at(-1)?.items || [];
    const allPapers = items.find((i) => i.id === 'ppr-all');
    const sidebarOpen = items.find((i) => i.id === 'ppr-sidebar-open');
    const toggleView = items.find((i) => i.id === 'ppr-toggle-view');
    const exportCsv = items.find((i) => i.id === 'ppr-export-csv');
    const askKib = items.find((i) => i.id === 'ppr-ask-kib');
    expect(allPapers).toBeTruthy();
    expect(sidebarOpen).toBeTruthy();
    expect(toggleView).toBeTruthy();
    expect(exportCsv).toBeTruthy();
    expect(askKib).toBeTruthy();

    // Exercise All papers and Folders & views sidebar (scopes + saved views)
    allPapers.onClick();
    await flush();
    expect(hdrCalls.at(-1)?.title).toBe('All papers');
    sidebarOpen.onClick();
    expect(pprWin?.classList.contains('is-sidebar-open')).toBe(true);
    expect(/** @type {any} */ (pprWin)?.pageBack()).toBe(true);
    expect(pprWin?.classList.contains('is-sidebar-open')).toBe(false);

    // Exercise view toggle -> switches to grid, then back to list
    toggleView.onClick();
    expect(pprWin?.querySelector('.ppr-seg-btn[data-ppr-view="grid"]')?.classList.contains('is-active')).toBe(true);
    pprHdr.onTitleClick();
    await flush();
    sheetCalls
      .at(-1)
      ?.items.find((i) => i.id === 'ppr-toggle-view')
      ?.onClick();
    expect(pprWin?.querySelector('.ppr-seg-btn[data-ppr-view="list"]')?.classList.contains('is-active')).toBe(true);

    // Exercise Export CSV and Ask Kib handlers cleanly
    const csvSpy = vi.fn((e) => e.preventDefault());
    document.getElementById('ppr-export-csv')?.addEventListener('click', csvSpy);
    exportCsv.onClick();
    expect(csvSpy).toHaveBeenCalledTimes(1);
    const kibSpy = vi.fn();
    document.querySelector('[data-ppr-act="ask-kib"]')?.addEventListener('click', kibSpy);
    askKib.onClick();
    expect(kibSpy).toHaveBeenCalledTimes(1);

    const pprCss = readCss('papers-lazy.css');
    expect(pprCss).toContain('body.phone-shell .papers-window .ppr-menu-btn');
    expect(pprCss).toContain('body.phone-shell .papers-window .ppr-head-tools');
    closePapersApp();
  });
});
