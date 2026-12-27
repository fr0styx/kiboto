// @vitest-environment jsdom
// Mobile 2.0 Wave 5 regression suite: Notes, Docs, Papers, Calendar, Contacts, Sync, Phone Backup & Editor.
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
  auth: { user: { username: 'alex', role: 'admin' } },
  pageHeaders: () => ({}),
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn((_t, _m, onOk) => onOk?.()),
}));

vi.mock('../route-access.js', () => ({
  canOpen: () => true,
  currentUser: () => ({ username: 'alex', role: 'admin' }),
  hasScope: () => true,
  hideUnusable: () => {},
}));

vi.mock('../signed-url.js', () => ({
  SHORT_URL_SECS: 60,
  signedUrl: (p) => p,
}));

vi.mock('qrcode', () => ({
  default: { toString: vi.fn(async (text) => `<svg data-qr="${text}"></svg>`) },
}));

const { api } = await import('../api.js');
const { openNotesApp, closeNotesApp, WIN_ID: NOTES_WIN } = await import('../components/notes-app/notes-app.js');
const { openDocsApp, closeDocsApp, WIN_ID: DOCS_WIN } = await import('../components/docs-app/docs-app.js');
const { openPapersApp, closePapersApp, WIN_ID: PAPERS_WIN } = await import('../components/papers-app/papers-app.js');
const {
  openCalendarApp,
  closeCalendarApp,
  WIN_ID: CAL_WIN,
} = await import('../components/calendar-app/calendar-app.js');
const {
  openContactsApp,
  closeContactsApp,
  WIN_ID: CONTACTS_WIN,
} = await import('../components/contacts-app/contacts-app.js');
const { openSyncApp, closeSyncApp, WIN_ID: SYNC_WIN } = await import('../components/sync-app/sync-app.js');
const {
  openEditorApp,
  closeEditorApp,
  _resetEditorForTesting,
  WIN_ID: EDITOR_WIN,
} = await import('../components/editor-app/editor-app.js');
const { installPhoneBackup } = await import('../components/phone-backup.js');

const ROOT = path.resolve(__dirname, '..');
const readCss = (name) => fs.readFileSync(path.join(ROOT, 'styles', name), 'utf8');
const flush = () => new Promise((r) => setTimeout(r, 0));

let setHeader;
let clearHeader;

beforeEach(() => {
  document.body.innerHTML = '';
  document.body.className = 'phone-shell';
  sheetCalls.length = 0;
  setHeader = vi.fn();
  clearHeader = vi.fn();
  /** @type {any} */ (globalThis).kibotoPhoneShell = { setHeader, clearHeader };
  vi.clearAllMocks();
});

afterEach(() => {
  closeNotesApp({ skipFlush: true });
  closeDocsApp(true);
  closePapersApp();
  closeCalendarApp();
  closeContactsApp();
  closeSyncApp();
  closeEditorApp(true);
  _resetEditorForTesting();
  document.body.className = '';
  document.body.innerHTML = '';
  delete (/** @type {any} */ (globalThis).kibotoPhoneShell);
  try {
    window.localStorage?.clear?.();
  } catch {
    /* ignore */
  }
});

describe('Mobile 2.0 Wave 5 — Productivity & Personal Apps', () => {
  it('Notes: opens directly to list (no nav trap), wires pageBack & setHeader/clearHeader, inserts from 44px keyboard bar & opens More sheet', async () => {
    api.get.mockResolvedValue({
      notebooks: [{ id: 'nb1', name: 'Recipes', scope: 'personal', can_edit: true, note_count: 1, locked: false }],
      notes: [
        {
          id: 'n1',
          notebook_id: 'nb1',
          notebook_name: 'Recipes',
          scope: 'personal',
          title: 'Lasagne',
          body: 'Bake 45 min',
          tags: ['cooking'],
          pinned: true,
          can_edit: true,
          etag: 'e1',
          updated_at: 1700000000,
        },
      ],
      tags: [{ name: 'cooking', count: 1 }],
      counts: { all: 1, pinned: 1, deleted: 0 },
      can_edit_household: true,
    });

    await openNotesApp();
    const win = /** @type {any} */ (document.getElementById(NOTES_WIN));
    expect(document.getElementById('nt-shell')?.dataset.ntStep).toBe('list');
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: NOTES_WIN }));

    // Open notebook switcher via header onTitleClick
    const listHdr = setHeader.mock.calls.at(-1)?.[0];
    expect(typeof listHdr?.onTitleClick).toBe('function');
    listHdr.onTitleClick();
    await flush();
    expect(sheetCalls.length).toBeGreaterThanOrEqual(1);

    // Manage notebooks/tags path reachable from switcher sheet
    const navItem = sheetCalls.at(-1).items.find((i) => i.id === 'nt-manage-nav');
    expect(navItem).toBeTruthy();
    navItem.onClick();
    expect(document.getElementById('nt-shell')?.dataset.ntStep).toBe('nav');
    expect(win.pageBack()).toBe(true);
    expect(document.getElementById('nt-shell')?.dataset.ntStep).toBe('list');

    // Drill into note detail: detail pane MUST NOT be inert and phoneActivePane must sync to 'detail'
    win.querySelector('[data-nt-select="n1"]').click();
    const ntShell = document.getElementById('nt-shell');
    const ntDetail = /** @type {HTMLElement} */ (win.querySelector('[data-phone-pane="detail"]'));
    expect(ntShell?.dataset.ntStep).toBe('detail');
    expect(ntShell?.dataset.phoneActivePane).toBe('detail');
    expect(Boolean(ntDetail?.inert)).toBe(false);
    expect(ntDetail?.hasAttribute('inert')).toBe(false);
    expect(win.querySelector('[data-phone-pane="list"]')?.hasAttribute('inert')).toBe(true);
    win.querySelector('[data-nt-view="edit"]').click();
    const kbdBar = win.querySelector('.nt-kbd-bar');
    expect(kbdBar).not.toBeNull();
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
    ta.setSelectionRange(ta.value.length, ta.value.length);
    win.querySelector('[data-nt-fmt="wikilink"]').click();
    expect(ta.value).toContain('[[]]');

    // Open More sheet from Top App Bar action and confirm destructive: true on Delete
    const detailHdr = setHeader.mock.calls.at(-1)?.[0];
    const moreAct = detailHdr?.actions?.find((a) => a.id === 'nt-more');
    expect(moreAct).toBeTruthy();
    moreAct.onClick();
    await flush();
    const moreSheet = sheetCalls.at(-1);
    expect(moreSheet.items.some((i) => i.id === 'nt-delete' && i.destructive === true)).toBe(true);
    // Verify Pin actually persists via togglePinCurrent()
    api.put.mockResolvedValueOnce({ note: { id: 'n1', pinned: false, etag: 'e2' } });
    const pinItem = moreSheet.items.find((i) => i.id === 'nt-pin');
    expect(pinItem).toBeTruthy();
    pinItem.onClick();
    await flush();
    expect(api.put).toHaveBeenCalled();

    // pageBack steps detail -> list -> false
    expect(win.pageBack()).toBe(true);
    expect(document.getElementById('nt-shell')?.dataset.ntStep).toBe('list');
    expect(win.pageBack()).toBe(false);

    closeNotesApp({ skipFlush: true });
    expect(clearHeader).toHaveBeenCalledWith(NOTES_WIN);
  });

  it('Docs: wires pageBack stack (Presenter -> Studio -> Library), fullscreen Presenter cleanup, and + New sheet', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/docs/recent') {
        return {
          items: [{ path: '/share/Q4.kdeck.md', name: 'Q4.kdeck.md', kind: 'deck', size: 220, updated_at: 1700000000 }],
        };
      }
      if (url === '/api/docs/engine') return { installed: false, running: false, engine: null };
      if (String(url).startsWith('/api/docs/open')) {
        return {
          path: '/share/Q4.kdeck.md',
          name: 'Q4.kdeck.md',
          kind: 'deck',
          content: '# Cover\n\n---\n\n## Storage\n<!-- notes: quiet cooling -->',
          writable: true,
          etag: 'd1',
        };
      }
      return {};
    });

    await openDocsApp();
    const win = /** @type {any} */ (document.getElementById(DOCS_WIN));
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: DOCS_WIN }));

    // Primary "+ New" opens openMobileSheet
    const homeHdr = setHeader.mock.calls.at(-1)?.[0];
    homeHdr.primaryAction.onClick();
    await flush();
    expect(sheetCalls.at(-1).items.length).toBe(3);

    // Open deck -> enter fullscreen Presenter
    win.querySelector('[data-docapp-open="/share/Q4.kdeck.md"]').click();
    await vi.waitFor(() => expect(win.querySelector('[data-docapp-deck="present"]')).not.toBeNull());
    win.querySelector('[data-docapp-deck="present"]').click();
    const pres = document.getElementById('docapp-presenter');
    expect(pres?.classList.contains('kb-phone-fullscreen')).toBe(true);
    expect(document.body.classList.contains('kb-phone-fs-open')).toBe(true);

    // pageBack exits Presenter and cleans up kb-phone-fs-open, then exits Studio -> Library -> false
    expect(win.pageBack()).toBe(true);
    expect(document.getElementById('docapp-presenter')).toBeNull();
    expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);
    expect(win.pageBack()).toBe(true);
    expect(win.pageBack()).toBe(false);

    closeDocsApp(true);
    expect(clearHeader).toHaveBeenCalledWith(DOCS_WIN);
  });

  it('Papers: wires pageBack (Sidebar -> Inspector -> List), setHeader/clearHeader, and Views & Mailboxes sheet', async () => {
    api.get.mockImplementation(async (url) => {
      if (String(url).startsWith('/api/papers?')) {
        return {
          items: [
            {
              id: 'p1',
              title: 'Car Insurance 2026',
              original_filename: 'insurance.pdf',
              category: 'insurance',
              scope: 'personal',
              sender: 'SafeDrive',
              updated_at: 1700000000,
              status: 'inbox',
            },
          ],
          total: 1,
          counts: { all: 1, inbox: 1, filed: 0, expiring: 0, duplicates: 0 },
          facets: { years: [2026], tags: [], senders: ['SafeDrive'] },
          categories: ['insurance', 'bills'],
          saved_views: [],
          settings: { auto_file_enabled: false, can_write_household: true },
        };
      }
      return {
        paper: {
          id: 'p1',
          title: 'Car Insurance 2026',
          original_filename: 'insurance.pdf',
          category: 'insurance',
          scope: 'personal',
          sender: 'SafeDrive',
          can_edit: true,
        },
      };
    });

    await openPapersApp();
    const win = /** @type {any} */ (document.getElementById(PAPERS_WIN));
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: PAPERS_WIN }));

    // Views & Mailboxes sheet via header title click
    const hdr = setHeader.mock.calls.at(-1)?.[0];
    hdr.onTitleClick();
    await flush();
    expect(sheetCalls.at(-1).items.some((i) => i.id === 'ppr-inbox')).toBe(true);

    // Inspector opens and pageBack closes it cleanly
    win.querySelector('[data-ppr-select="p1"]').click();
    expect(win.classList.contains('is-inspector-open')).toBe(true);
    expect(win.pageBack()).toBe(true);
    expect(win.classList.contains('is-inspector-open')).toBe(false);
    expect(win.pageBack()).toBe(false);

    closePapersApp();
    expect(clearHeader).toHaveBeenCalledWith(PAPERS_WIN);
  });

  it('Calendar: pushes month + Search/Settings to setHeader, dismisses CalDAV banner persistently, and clears header on close', async () => {
    api.get.mockResolvedValue({
      calendars: [{ id: 'c1', name: 'Family', colour: 'teal', can_change: true }],
      events: [],
      tasks: [],
      notes: [],
      prefs: { week_start: 'mon', view: 'week' },
    });

    openCalendarApp({ day: '2026-12-10' });
    await vi.waitFor(() => expect(document.querySelector('.calx-ph')).not.toBeNull());
    expect(setHeader).toHaveBeenCalledWith(
      expect.objectContaining({
        pageId: CAL_WIN,
        actions: expect.arrayContaining([
          expect.objectContaining({ id: 'cal-search' }),
          expect.objectContaining({ id: 'cal-settings' }),
        ]),
      })
    );

    // Dismiss CalDAV phone sync banner
    expect(document.querySelector('.calx-phbanner')).not.toBeNull();
    /** @type {HTMLElement} */ (document.querySelector('[data-calx="dismiss-phbanner"]')).click();
    expect(document.querySelector('.calx-phbanner')).toBeNull();
    expect(window.localStorage.getItem('kb_cal_phbanner_dismissed')).toBe('1');

    closeCalendarApp();
    expect(clearHeader).toHaveBeenCalledWith(CAL_WIN);
  });

  it('Contacts: pushes single header, renders span.mp-scrub-letter A-Z rail, routes <details> menus to openMobileSheet, and wires pageBack', async () => {
    const many = Array.from({ length: 16 }, (_, i) => ({
      uid: `u${i}`,
      book: 'personal',
      fn: `${String.fromCharCode(65 + i)}na Silva`,
      phones: [{ value: '+15550148821', type: 'cell' }],
      emails: [{ value: `ana${i}@example.com`, type: 'home' }],
      groups: ['Family'],
    }));
    api.get.mockResolvedValue({
      books: [{ id: 'personal', label: 'Mine', can_edit: true, count: many.length }],
      contacts: many,
      groups: ['Family'],
      favorites: [],
    });

    await openContactsApp();
    const win = /** @type {any} */ (document.getElementById(CONTACTS_WIN));
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: CONTACTS_WIN }));

    // A-Z rail uses <span class="mp-scrub-letter"> (never <button>) with keyboard support on phone-shell
    const azLetters = win.querySelectorAll('#ct-az-rail span.mp-scrub-letter');
    expect(azLetters.length).toBeGreaterThan(10);
    expect(win.querySelectorAll('#ct-az-rail button').length).toBe(0);
    const activeA = win.querySelector('#ct-az-rail span.mp-scrub-letter[data-ct-az="A"]');
    expect(activeA?.getAttribute('tabindex')).toBe('0');
    activeA?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));

    // Header More opens openMobileSheet
    const listHdr = setHeader.mock.calls.at(-1)?.[0];
    listHdr.actions.find((a) => a.id === 'ct-more').onClick();
    await flush();
    expect(sheetCalls.at(-1).items.some((i) => i.id === 'ct-sync')).toBe(true);

    // Selecting a contact opens detail: detail pane MUST NOT be inert and phoneActivePane === 'detail'
    win.querySelector('[data-ct-select]').click();
    const ctShell = document.getElementById('ct-shell');
    const ctDetail = /** @type {HTMLElement} */ (win.querySelector('[data-phone-pane="detail"]'));
    expect(ctShell?.dataset.phoneActivePane).toBe('detail');
    expect(Boolean(ctDetail?.inert)).toBe(false);
    expect(ctDetail?.hasAttribute('inert')).toBe(false);
    expect(win.querySelector('[data-phone-pane="list"]')?.hasAttribute('inert')).toBe(true);
    expect(win.querySelector('a[href^="sms:"]')).not.toBeNull();
    expect(win.pageBack()).toBe(true);
    expect(win.pageBack()).toBe(false);

    closeContactsApp();
    expect(clearHeader).toHaveBeenCalledWith(CONTACTS_WIN);
  });

  it('Sync: wires pageBack for .sy-sheet, routes .sy-more-menu to openMobileSheet with destructive Remove, and syncs setHeader/clearHeader', async () => {
    api.get.mockResolvedValue({
      cloud_pairs: [
        {
          id: 'p1',
          name: 'Family Photos',
          provider: 'Google Drive',
          remote_type: 'drive',
          direction: 'two_way',
          local_path: '/mnt/user/Photos',
          remote_path: 'drive:Photos',
          status: 'idle',
          state: 'active',
          can_run: true,
          paused: false,
          running: false,
          every_hours: 6,
          ignore_filters: [],
        },
      ],
      configured_remotes: [
        { name: 'drive', type: 'drive', provider: 'Google Drive', state: 'connected', is_mounted: true },
      ],
      bandwidth: { enabled: false },
      devices: {
        syncthing: { installed: false, running: false, connected: false, computers: [], folders: [] },
        webdav: { url: 'https://nas.local/dav' },
      },
      conflicts: [],
      capabilities: { can_manage_cloud: true, can_manage_devices: true, is_admin: true },
    });

    await openSyncApp();
    const win = /** @type {any} */ (document.getElementById(SYNC_WIN));
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: SYNC_WIN }));

    // Intercepting .sy-more-menu > summary on phone-shell opens openMobileSheet with destructive: true on Remove
    const summary = win.querySelector('[data-pair-id="p1"] .sy-more-menu > summary');
    summary.click();
    await flush();
    const pairSheet = sheetCalls.at(-1);
    const forgetItem = pairSheet.items.find((i) => i.id === 'pair-forget' && i.destructive === true);
    expect(forgetItem).toBeTruthy();
    api.delete.mockResolvedValueOnce({ ok: true });
    forgetItem.onClick();
    expect(win.querySelector('#sy-sheet-host')?.hidden).toBe(true);

    // Opening Add pair sheet -> pageBack closes .sy-sheet cleanly instead of exiting Sync
    const hdr = setHeader.mock.calls.at(-1)?.[0];
    hdr.primaryAction.onClick();
    expect(win.querySelector('#sy-sheet-host')?.hidden).toBe(false);
    expect(win.pageBack()).toBe(true);
    expect(win.querySelector('#sy-sheet-host')?.hidden).toBe(true);
    expect(win.pageBack()).toBe(false);

    closeSyncApp();
    expect(clearHeader).toHaveBeenCalledWith(SYNC_WIN);
  });

  it('Phone Backup: prioritizes 1-tap Copy server URL above collapsible QR toggle on phone-shell', async () => {
    document.body.innerHTML = '<div id="immich-settings-mount"></div>';
    api.get.mockResolvedValue({ url: 'http://192.168.1.50:2283', sso: true, phone_done: false });
    await installPhoneBackup(document.getElementById('immich-settings-mount'));
    const card = document.getElementById('phone-backup-card');
    expect(card?.querySelector('[data-phone-copy]')?.getAttribute('data-phone-copy')).toBe('http://192.168.1.50:2283');
    expect(card?.querySelector('[data-phone-qr-toggle]')?.getAttribute('aria-expanded')).toBe('false');
  });

  it('Editor: pushes tappable open-tabs pill, wires pageBack (Find/Inspector), opens tabs & more sheets, and inserts symbols from 44px Code Accessory Bar', async () => {
    await openEditorApp({ newFile: true });
    const win = /** @type {any} */ (document.getElementById(EDITOR_WIN));
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: EDITOR_WIN }));

    // Tappable title opens open-tabs sheet
    const hdr = setHeader.mock.calls.at(-1)?.[0];
    expect(typeof hdr?.onTitleClick).toBe('function');
    hdr.onTitleClick();
    await flush();
    expect(sheetCalls.at(-1).items.some((i) => i.id === 'ed-new-tab')).toBe(true);

    // Code Accessory Bar inserts paired braces and moves cursor inside
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('ed-textarea'));
    expect(ta).not.toBeNull();
    ta.value = 'key: ';
    ta.setSelectionRange(5, 5);
    win.querySelector('[data-ed-kbd="{}"]').click();
    expect(ta.value).toBe('key: {}');
    expect(ta.selectionStart).toBe(6);

    // Search orb opens Find bar -> pageBack closes Find bar -> false
    hdr.actions.find((a) => a.id === 'ed-find').onClick();
    expect(win.querySelector('#ed-find-input')).not.toBeNull();
    expect(win.pageBack()).toBe(true);
    expect(win.querySelector('#ed-find-input')).toBeNull();
    expect(win.pageBack()).toBe(false);

    // More orb opens Inspector & tools sheet; Go to line updates header onBack and pageBack dismisses it
    hdr.actions.find((a) => a.id === 'ed-more').onClick();
    await flush();
    const gotoItem = sheetCalls.at(-1).items.find((i) => i.id === 'ed-goto');
    expect(gotoItem).toBeTruthy();
    gotoItem.onClick();
    expect(document.getElementById('ed-path-input')).not.toBeNull();
    expect(typeof setHeader.mock.calls.at(-1)?.[0]?.onBack).toBe('function');
    expect(win.pageBack()).toBe(true);
    expect(document.getElementById('ed-path-input')).toBeNull();

    closeEditorApp(true);
    expect(clearHeader).toHaveBeenCalledWith(EDITOR_WIN);
  });

  it('CSS invariants: zero mobile backdrop-filter blur, zero literal 100vh, and full Light 2.0 + OLED parity across all Wave 5 stylesheets', () => {
    const files = [
      'notes-lazy.css',
      'docs-lazy.css',
      'papers-lazy.css',
      'papers-mail-lazy.css',
      'calendar-app-lazy.css',
      'contacts-lazy.css',
      'sync-lazy.css',
      'phone-backup-lazy.css',
      'editor-lazy.css',
    ];
    for (const file of files) {
      const css = readCss(file);
      expect(css, `${file} must not contain literal 100vh`).not.toMatch(/\b100vh\b/);
      expect(css, `${file} must include Light Mode 2.0 rules`).toContain('body.theme-light');
      expect(css, `${file} must include OLED pure-black rules`).toContain('body.theme-oled:not(.theme-light)');
      // Ensure no mobile blur rule remains
      expect(css, `${file} must not apply backdrop-filter: blur on mobile`).not.toMatch(
        /(?:phone-shell|mobile-mode)[^}]*backdrop-filter:\s*blur/i
      );
    }
    // Verify Calendar is included in 61-touch.css virtual keyboard management and FAB clears CalDAV banner
    expect(readCss('61-touch.css')).toContain('body.phone-shell.kb-keyboard-open .calendar-window');
    expect(readCss('calendar-app-lazy.css')).toContain('body.phone-shell .calx-ph:has(.calx-phbanner) .calx-fab');
  });

  it('Notes deep branches: exercises all notebook switcher items, More sheet tools, kbd accessory keys, and drawer/outline/focus pageBack', async () => {
    const ov = {
      notebooks: [
        { id: 'nb1', name: 'Recipes', scope: 'personal', can_edit: true, note_count: 1, locked: false },
        { id: 'nb2', name: 'Vault', scope: 'personal', can_edit: true, note_count: 0, locked: true },
        { id: 'nb3', name: 'Home', scope: 'household', can_edit: true, note_count: 0, locked: false },
      ],
      notes: [
        {
          id: 'n1',
          notebook_id: 'nb1',
          notebook_name: 'Recipes',
          scope: 'personal',
          title: 'Lasagne',
          body: '# Heading\nLine 1',
          tags: ['cooking'],
          pinned: false,
          can_edit: true,
          etag: 'e1',
          updated_at: 1700000000,
        },
      ],
      tags: [{ name: 'cooking', count: 1 }],
      counts: { all: 1, pinned: 0, deleted: 0 },
      can_edit_household: true,
    };
    api.get.mockImplementation(async (url) => {
      if (String(url).includes('/deleted')) return { items: [] };
      if (String(url).includes('/revisions')) return { revisions: [] };
      if (String(url).includes('/links')) return { outgoing: [], backlinks: [] };
      return ov;
    });
    api.post.mockResolvedValue({
      note: {
        id: 'n2',
        notebook_id: 'nb1',
        notebook_name: 'Recipes',
        scope: 'personal',
        title: '',
        body: '',
        tags: [],
        pinned: false,
        can_edit: true,
        etag: 'e2',
        updated_at: 1700000100,
      },
    });
    api.put.mockResolvedValue({ note: { ...ov.notes[0], pinned: true, etag: 'e2' } });
    api.delete.mockResolvedValue({ ok: true });

    await openNotesApp();
    const win = /** @type {any} */ (document.getElementById(NOTES_WIN));

    // Exercise Notebooks sheet items (all, pinned, specific notebook, deleted) via header orb
    const listHdr = setHeader.mock.calls.at(-1)?.[0];
    listHdr.actions.find((a) => a.id === 'nt-notebooks')?.onClick();
    await flush();
    const nbSheet = sheetCalls.at(-1);
    for (const id of ['nt-all', 'nt-pinned', 'nt-nb-nb1', 'nt-deleted']) {
      nbSheet.items.find((i) => i.id === id)?.onClick();
      await flush();
    }
    nbSheet.items.find((i) => i.id === 'nt-nb-nb1')?.onClick();
    await flush();

    // Open note detail & switch to edit mode
    win.querySelector('[data-nt-select="n1"]').click();
    win.querySelector('[data-nt-view="edit"]').click();

    // Exercise all Markdown kbd accessory bar buttons + mousedown preventDefault
    const execCmd = vi.fn(() => true);
    /** @type {any} */ (document).execCommand = execCmd;
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
    const mdEv = new MouseEvent('mousedown', { bubbles: true, cancelable: true });
    win.querySelector('.nt-kbd-key')?.dispatchEvent(mdEv);
    expect(mdEv.defaultPrevented).toBe(true);
    ta.setSelectionRange(ta.value.length, ta.value.length);
    win.querySelector('[data-nt-fmt="heading"]')?.click();
    win.querySelector('[data-nt-fmt="bullet"]')?.click();
    expect(ta.value).toContain('- ');
    win.querySelector('[data-nt-fmt="code"]')?.click();
    win.querySelector('[data-nt-act="add-check"]')?.click();
    win.querySelector('[data-nt-kbd="undo"]')?.click();
    expect(execCmd).toHaveBeenCalledWith('undo');

    // Exercise openNoteMoreSheet() items: Outline, Links, History, Focus, Lock, Delete
    const openMore = async () => {
      const h = setHeader.mock.calls.at(-1)?.[0];
      h?.actions?.find((a) => a.id === 'nt-more')?.onClick();
      await flush();
      return sheetCalls.at(-1);
    };
    const ms1 = await openMore();
    ms1.items.find((i) => i.id === 'nt-outline')?.onClick();
    expect(win.pageBack()).toBe(true); // closes outline

    const ms2 = await openMore();
    ms2.items.find((i) => i.id === 'nt-links')?.onClick();
    await flush();
    expect(win.pageBack()).toBe(true); // closes links drawer

    const ms3 = await openMore();
    ms3.items.find((i) => i.id === 'nt-history')?.onClick();
    await flush();
    expect(win.pageBack()).toBe(true); // closes history drawer

    const ms4 = await openMore();
    ms4.items.find((i) => i.id === 'nt-focus')?.onClick();
    expect(win.pageBack()).toBe(true); // exits focus mode

    const ms5 = await openMore();
    ms5.items.find((i) => i.id === 'nt-lock')?.onClick();
    await flush();

    const ms6 = await openMore();
    ms6.items.find((i) => i.id === 'nt-delete')?.onClick();
    await flush();

    // Header + New note orb and minimize clearHeader
    win.querySelector('[data-ntw="min"]')?.click();
    expect(clearHeader).toHaveBeenCalledWith(NOTES_WIN);
  });

  it('Contacts deep branches: exercises all More sheet modes, Detail sheet actions, <details> interception, editing pageBack, and minimize', async () => {
    const contacts = Array.from({ length: 16 }, (_, i) => ({
      uid: `u${i}`,
      book: 'personal',
      fn: `${String.fromCharCode(65 + i)}na Silva`,
      phones: [{ value: '+15550148821', type: 'cell' }],
      emails: [{ value: `ana${i}@example.com`, type: 'home' }],
      groups: ['Family'],
    }));
    api.get.mockImplementation(async (url) => {
      if (String(url).includes('duplicates')) return { pairs: [] };
      if (String(url).includes('deleted')) return { items: [] };
      if (String(url).includes('phone')) return { on: false, url: 'https://nas.local/dav', passwords: [] };
      return {
        books: [{ id: 'personal', label: 'Mine', can_edit: true, count: contacts.length }],
        contacts,
        groups: ['Family'],
        favorites: [],
      };
    });
    api.put.mockResolvedValue({ ok: true });
    api.delete.mockResolvedValue({ ok: true });

    await openContactsApp();
    const win = /** @type {any} */ (document.getElementById(CONTACTS_WIN));

    // Space keydown on A-Z span
    const activeA = win.querySelector('#ct-az-rail span.mp-scrub-letter[data-ct-az="A"]');
    activeA?.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));

    // Intercept #ct-io-menu > summary to open openContactsMoreSheet
    win.querySelector('#ct-io-menu > summary')?.click();
    await flush();
    const moreSheet = sheetCalls.at(-1);
    for (const id of ['ct-sync', 'ct-birthdays', 'ct-duplicates', 'ct-deleted']) {
      moreSheet.items.find((i) => i.id === id)?.onClick();
      await flush();
      expect(win.pageBack()).toBe(true);
    }
    moreSheet.items.find((i) => i.id === 'ct-books')?.onClick();
    expect(win.pageBack()).toBe(true); // closes _navOpen
    moreSheet.items.find((i) => i.id === 'ct-import')?.onClick();
    moreSheet.items.find((i) => i.id === 'ct-export')?.onClick();

    // Header + New contact -> pageBack cancels editing
    const listHdr = setHeader.mock.calls.at(-1)?.[0];
    listHdr.actions.find((a) => a.id === 'ct-new')?.onClick();
    expect(win.pageBack()).toBe(true);

    // Select contact -> detail header Edit + More sheet + #ct-more-menu interception
    win.querySelector('[data-ct-select]').click();
    win.querySelector('#ct-more-menu > summary')?.click();
    await flush();
    const detSheet = sheetCalls.at(-1);
    detSheet.items.find((i) => i.id === 'ct-fav')?.onClick();
    await flush();
    detSheet.items.find((i) => i.id === 'ct-export-one')?.onClick();
    detSheet.items.find((i) => i.id === 'ct-delete')?.onClick();
    await flush();

    // Detail header primaryAction Edit
    win.querySelector('[data-ct-select]')?.click();
    const detHdr = setHeader.mock.calls.at(-1)?.[0];
    detHdr?.primaryAction?.onClick?.();
    detHdr?.actions?.find((a) => a.id === 'ct-detail-more')?.onClick?.();
    await flush();

    win.querySelector('[data-ctw="min"]')?.click();
    expect(clearHeader).toHaveBeenCalledWith(CONTACTS_WIN);
  });

  it('Papers deep branches: exercises all Views & Mailboxes sheet tabs, sidebar pageBack, inspector Preview action, and minimize', async () => {
    api.get.mockImplementation(async (url) => {
      if (String(url).startsWith('/api/papers/rules')) return { rules: [] };
      if (String(url).startsWith('/api/papers/summary')) return { total_docs: 1, by_category: [], years: [2026] };
      if (String(url).startsWith('/api/papers/mail')) return { accounts: [] };
      if (String(url).startsWith('/api/papers?')) {
        return {
          items: [
            {
              id: 'p1',
              title: 'Car Insurance 2026',
              original_filename: 'insurance.pdf',
              category: 'insurance',
              scope: 'personal',
              sender: 'SafeDrive',
              updated_at: 1700000000,
              status: 'inbox',
            },
          ],
          total: 1,
          counts: { all: 1, inbox: 1, filed: 2, expiring: 1, duplicates: 0 },
          facets: { years: [2026], tags: [], senders: ['SafeDrive'] },
          categories: ['insurance', 'bills'],
          saved_views: [],
          settings: { auto_file_enabled: false, can_write_household: true },
        };
      }
      return {
        paper: {
          id: 'p1',
          title: 'Car Insurance 2026',
          original_filename: 'insurance.pdf',
          category: 'insurance',
          scope: 'personal',
          sender: 'SafeDrive',
          can_edit: true,
        },
      };
    });

    await openPapersApp();
    const win = /** @type {any} */ (document.getElementById(PAPERS_WIN));

    // Open Views sheet via header orb and select every view
    const listHdr = setHeader.mock.calls.at(-1)?.[0];
    listHdr.actions.find((a) => a.id === 'ppr-views')?.onClick();
    listHdr.actions.find((a) => a.id === 'ppr-upload')?.onClick();
    await flush();
    const viewsSheet = sheetCalls.at(-1);
    for (const id of ['ppr-filed', 'ppr-expiring', 'ppr-summary', 'ppr-rules', 'ppr-mail', 'ppr-inbox']) {
      viewsSheet.items.find((i) => i.id === id)?.onClick();
      await flush();
    }

    // Sidebar toggle -> pageBack closes sidebar
    win.querySelector('[data-ppr-act="toggle-sidebar"]')?.click();
    expect(win.classList.contains('is-sidebar-open')).toBe(true);
    expect(win.pageBack()).toBe(true);
    expect(win.classList.contains('is-sidebar-open')).toBe(false);

    // Inspector -> header Preview primaryAction + minimize clearHeader
    win.querySelector('[data-ppr-select="p1"]')?.click();
    const inspHdr = setHeader.mock.calls.at(-1)?.[0];
    inspHdr?.primaryAction?.onClick?.();
    win.querySelector('[data-pprw="min"]')?.click();
    expect(clearHeader).toHaveBeenCalledWith(PAPERS_WIN);
  });

  it('Editor deep branches: exercises Tabs sheet switch/new/close, More sheet Save/Format/Wrap/Inspector/Reveal/Revert, all kbd keys, and minimize', async () => {
    api.get.mockImplementation(async (url) => {
      if (String(url).includes('/api/fs/editor/read')) {
        return {
          path: '/share/compose.yml',
          name: 'compose.yml',
          content: 'services:\n  app:\n',
          size: 18,
          encoding: 'utf-8',
          eol: 'lf',
          writable: true,
          etag: 'et1',
        };
      }
      if (String(url).includes('/api/editor/validate')) return { valid: true };
      return {};
    });
    api.post.mockResolvedValue({ valid: true, formatted: 'services:\n  app:\n' });
    api.put.mockResolvedValue({ ok: true, etag: 'et2', size: 24 });

    await openEditorApp({ path: '/share/compose.yml' });
    await vi.waitFor(() => expect(document.getElementById('ed-textarea')).not.toBeNull());
    const win = /** @type {any} */ (document.getElementById(EDITOR_WIN));

    // Exercise all Code Accessory Bar keys (left, right, tab, :, ", {}, [], /, -, =, undo) + mousedown preventDefault
    const execCmd = vi.fn(() => true);
    /** @type {any} */ (document).execCommand = execCmd;
    const mdEv = new MouseEvent('mousedown', { bubbles: true, cancelable: true });
    win.querySelector('.ed-kbd-key')?.dispatchEvent(mdEv);
    expect(mdEv.defaultPrevented).toBe(true);
    for (const k of ['tab', ':', '"', '[]', '/', '-', '=', 'left', 'right', 'undo']) {
      win.querySelector(`[data-ed-kbd="${CSS.escape(k)}"]`)?.click();
    }
    expect(execCmd).toHaveBeenCalledWith('undo');

    // Open Tabs sheet -> create new tab, switch back to first tab, close current tab
    const hdr1 = setHeader.mock.calls.at(-1)?.[0];
    hdr1.onTitleClick();
    await flush();
    sheetCalls
      .at(-1)
      .items.find((i) => i.id === 'ed-new-tab')
      ?.onClick();
    const hdr2 = setHeader.mock.calls.at(-1)?.[0];
    hdr2.onTitleClick();
    await flush();
    const tabsSheet = sheetCalls.at(-1);
    const firstTabItem = tabsSheet.items.find((i) => i.id.startsWith('ed-tab-'));
    firstTabItem?.onClick();

    // Open More sheet -> Save, Format, Wrap, Inspector (+ pageBack), Reveal, Revert
    const hdr3 = setHeader.mock.calls.at(-1)?.[0];
    hdr3.actions.find((a) => a.id === 'ed-more')?.onClick();
    await flush();
    const moreSheet = sheetCalls.at(-1);
    moreSheet.items.find((i) => i.id === 'ed-wrap')?.onClick();
    moreSheet.items.find((i) => i.id === 'ed-inspector')?.onClick();
    expect(win.pageBack()).toBe(true); // closes inspector
    moreSheet.items.find((i) => i.id === 'ed-reveal')?.onClick();
    moreSheet.items.find((i) => i.id === 'ed-revert')?.onClick();
    moreSheet.items.find((i) => i.id === 'ed-format')?.onClick();
    moreSheet.items.find((i) => i.id === 'ed-save')?.onClick();
    await flush();

    // Close tab from Tabs sheet & minimize clearHeader
    tabsSheet.items.find((i) => i.id === 'ed-close-cur')?.onClick();
    win.querySelector('[data-edw="min"]')?.click();
    expect(clearHeader).toHaveBeenCalledWith(EDITOR_WIN);
  });

  it('Sync & Docs deep branches: exercises Sync More/Pair sheet actions + row tap + minimize, and Docs overlays/Escape/minimize cleanup', async () => {
    api.get.mockResolvedValue({
      cloud_pairs: [
        {
          id: 'p1',
          name: 'Family Photos',
          provider: 'Google Drive',
          remote_type: 'drive',
          direction: 'two_way',
          local_path: '/mnt/user/Photos',
          remote_path: 'drive:Photos',
          status: 'idle',
          state: 'active',
          can_run: true,
          paused: false,
          running: false,
          every_hours: 6,
          ignore_filters: [],
        },
      ],
      configured_remotes: [
        { name: 'drive', type: 'drive', provider: 'Google Drive', state: 'connected', is_mounted: true },
      ],
      bandwidth: { enabled: false },
      devices: {
        syncthing: { installed: false, running: false, connected: false, computers: [], folders: [] },
        webdav: { url: 'https://nas.local/dav' },
      },
      conflicts: [],
      capabilities: { can_manage_cloud: true, can_manage_devices: true, is_admin: true },
    });
    api.post.mockResolvedValue({ ok: true });
    api.put.mockResolvedValue({ ok: true });

    await openSyncApp();
    const syWin = /** @type {any} */ (document.getElementById(SYNC_WIN));

    // Sync More sheet from Top App Bar orb (bandwidth -> pageBack, pause-all, refresh)
    const syHdr = setHeader.mock.calls.at(-1)?.[0];
    syHdr.actions.find((a) => a.id === 'sync-more')?.onClick();
    await flush();
    const syMore = sheetCalls.at(-1);
    syMore.items.find((i) => i.id === 'sync-bw')?.onClick();
    expect(syWin.pageBack()).toBe(true); // closes bandwidth sheet
    syMore.items.find((i) => i.id === 'sync-pause-all')?.onClick();
    syMore.items.find((i) => i.id === 'sync-refresh')?.onClick();
    await flush();

    // Tapping a pair row body on phone-shell opens Pair quick sheet; exercise Sync now, Pause, Preview, History, Edit
    syWin.querySelector('.sy-pair-row[data-pair-id="p1"] .sy-pair-main')?.click();
    await flush();
    const pairSheet = sheetCalls.at(-1);
    for (const id of ['pair-run', 'pair-pause', 'pair-preview', 'pair-history', 'pair-edit']) {
      pairSheet.items.find((i) => i.id === id)?.onClick();
      await flush();
    }
    expect(syWin.pageBack()).toBe(true); // closes Edit sheet
    syWin.querySelector('[data-syw="min"]')?.click();
    expect(clearHeader).toHaveBeenCalledWith(SYNC_WIN);

    // Docs overlays + Escape fullscreen presenter cleanup + minimize
    api.get.mockImplementation(async (url) => {
      if (url === '/api/docs/recent') {
        return {
          items: [{ path: '/share/Q4.kdeck.md', name: 'Q4.kdeck.md', kind: 'deck', size: 220, updated_at: 1700000000 }],
        };
      }
      if (url === '/api/docs/engine') return { installed: false, running: false, engine: null };
      if (String(url).startsWith('/api/docs/open')) {
        return {
          path: '/share/Q4.kdeck.md',
          name: 'Q4.kdeck.md',
          kind: 'deck',
          content: '# Cover\n\n---\n\n## Slide 2',
          writable: true,
          etag: 'd1',
        };
      }
      return { templates: [] };
    });

    await openDocsApp();
    const docWin = /** @type {any} */ (document.getElementById(DOCS_WIN));
    docWin.querySelector('[data-docapp-act="toggle-drawer"]')?.click();
    expect(docWin.pageBack()).toBe(true); // closes drawer
    const docHomeHdr = setHeader.mock.calls.at(-1)?.[0];
    docHomeHdr.primaryAction.onClick();
    await flush();
    sheetCalls
      .at(-1)
      .items.find((i) => i.id === 'doc-new-doc')
      ?.onClick();
    await flush();
    expect(docWin.pageBack()).toBe(true); // closes create form

    docWin.querySelector('[data-docapp-open="/share/Q4.kdeck.md"]')?.click();
    await vi.waitFor(() => expect(docWin.querySelector('[data-docapp-deck="present"]')).not.toBeNull());
    const docEdHdr = setHeader.mock.calls.at(-1)?.[0];
    docEdHdr.actions.find((a) => a.id === 'doc-inspector')?.onClick();
    expect(docWin.pageBack()).toBe(true); // closes inspector
    docEdHdr.primaryAction.onClick(); // Present via Top Bar primaryAction
    expect(document.body.classList.contains('kb-phone-fs-open')).toBe(true);
    docWin.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);
    docWin.querySelector('[data-docapp-win="min"]')?.click();
    expect(clearHeader).toHaveBeenCalledWith(DOCS_WIN);
  });
});
