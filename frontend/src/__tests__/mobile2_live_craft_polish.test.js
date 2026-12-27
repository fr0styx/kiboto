// @vitest-environment jsdom
// Mobile 2.0 Live Craft Polish (PR #453): covers all 7 second-pass 390x844 live craft & UX fixes.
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
  showDangerConfirm: vi.fn((_t, _m, onOk) => onOk?.()),
}));

vi.mock('../route-access.js', () => ({
  canOpen: () => true,
  currentUser: () => ({ username: 'alex', role: 'admin', role_id: 'admin' }),
  hasScope: () => true,
  hideUnusable: () => {},
}));

vi.mock('../signed-url.js', () => ({
  SHORT_URL_SECS: 60,
  signedUrl: (p) => p,
}));

const { api } = await import('../api.js');
const {
  openEditorApp,
  closeEditorApp,
  _resetEditorForTesting,
  WIN_ID: EDITOR_WIN,
} = await import('../components/editor-app/editor-app.js');
const { openNotesApp, closeNotesApp, WIN_ID: NOTES_WIN } = await import('../components/notes-app/notes-app.js');
const {
  openContactsApp,
  closeContactsApp,
  WIN_ID: CONTACTS_WIN,
} = await import('../components/contacts-app/contacts-app.js');
const { openSyncApp, closeSyncApp, WIN_ID: SYNC_WIN } = await import('../components/sync-app/sync-app.js');
const { openDocsApp, closeDocsApp, WIN_ID: DOCS_WIN } = await import('../components/docs-app/docs-app.js');
const {
  openCalendarApp,
  closeCalendarApp,
  WIN_ID: CAL_WIN,
} = await import('../components/calendar-app/calendar-app.js');

const ROOT = path.resolve(__dirname, '..');
const readCss = (name) => fs.readFileSync(path.join(ROOT, 'styles', name), 'utf8');
const flush = () => new Promise((r) => setTimeout(r, 0));

const THREE_DOTS_SVG_RE =
  /<svg[^>]*viewBox="0 0 24 24"[^>]*>.*<circle cx="5" cy="12" r="2"\/>.*<circle cx="12" cy="12" r="2"\/>.*<circle cx="19" cy="12" r="2"\/>.*<\/svg>/;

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
  closeEditorApp(true);
  _resetEditorForTesting();
  closeNotesApp({ skipFlush: true });
  closeContactsApp();
  closeSyncApp();
  closeDocsApp(true);
  closeCalendarApp();
  document.body.className = '';
  document.body.innerHTML = '';
  delete (/** @type {any} */ (globalThis).kibotoPhoneShell);
  try {
    window.localStorage?.clear?.();
  } catch {
    /* ignore */
  }
});

describe('Mobile 2.0 Live Craft Polish (PR #453)', () => {
  it('1. Calendar New Event drawer clears bottom tabs, raises FAB to 92px above banner, bumps filter chips to 40px, and rounds title focus ring', async () => {
    const css = readCss('calendar-app-lazy.css');
    expect(css).toMatch(/body\.phone-shell\s+\.calx-ph\s+\.calx-phcal\s*\{[^}]*min-height:\s*40px;/s);
    expect(css).toMatch(/body\.phone-shell\s+\.calx-ph:has\(\.calx-phbanner\)\s+\.calx-fab\s*\{[^}]*bottom:\s*92px;/s);
    expect(css).toMatch(
      /body\.phone-shell\s+\.calx-drawer\s*\{[^}]*position:\s*absolute;[^}]*inset:\s*auto 0 0 0;[^}]*max-height:\s*calc\(100% - 8px\);/s
    );
    expect(css).toMatch(/body\.phone-shell\s+\.calx-dfoot\s*\{[^}]*flex-shrink:\s*0;/s);
    expect(css).toMatch(/body\.phone-shell\s+\.calx-title-in\s*\{[^}]*border-radius:\s*10px;/s);
    expect(css).toMatch(/body\.phone-shell\.kb-keyboard-open\s+\.calx-drawer\s*\{[^}]*bottom:\s*0;/s);
    expect(css).not.toMatch(/\b100vh\b/);

    // Verify New Event drawer mounts inside .calx-layer with title input & Cancel/Save footer
    api.get.mockResolvedValue({
      me: { id: 'u1', name: 'Alex', role: 'admin' },
      calendars: [{ id: 'c1', name: 'My calendar', kind: 'personal', colour: 'teal', can_change: true }],
      events: [],
      tasks: [],
      prefs: { week_start: 'mon', day_start: '08:00' },
    });
    await openCalendarApp();
    await flush();
    const calWin = document.getElementById(CAL_WIN);
    /** @type {HTMLButtonElement | null} */ (calWin?.querySelector('.calx-fab[data-calx="new"]'))?.click();
    await flush();
    const drawer = calWin?.querySelector('.calx-layer .calx-drawer');
    expect(drawer).not.toBeNull();
    expect(drawer?.querySelector('.calx-title-in')).not.toBeNull();
    expect(drawer?.querySelector('.calx-dfoot [data-calx="close-editor"]')).not.toBeNull();
    expect(drawer?.querySelector('.calx-dfoot [data-calx="save"]')).not.toBeNull();
  });

  it('2. Editor & Notes accessory bars use monochrome typography & inline SVG with zero tofu (⇥) or color emoji (↩/☑)', async () => {
    api.get.mockImplementation(async (url) => {
      if (String(url).includes('/api/fs/editor/read')) {
        return {
          path: '/share/app.js',
          name: 'app.js',
          content: 'const x = 1;\n',
          size: 13,
          encoding: 'utf-8',
          eol: 'lf',
          writable: true,
          etag: 'e1',
        };
      }
      if (String(url).includes('/api/editor/validate')) return { valid: true };
      return {};
    });

    await openEditorApp({ path: '/share/app.js' });
    await vi.waitFor(() => expect(document.getElementById('ed-textarea')).not.toBeNull());
    const edBar = document.getElementById('ed-kbd-bar');
    expect(edBar).not.toBeNull();
    const edLabels = [...(edBar?.querySelectorAll('.ed-kbd-key') || [])].map((b) => b.textContent?.trim());
    expect(edLabels).toEqual(['←', '→', 'Tab', ':', '"', '{ }', '[ ]', '/', '-', '=', 'Undo']);
    expect(edBar?.textContent || '').not.toMatch(/[\u21e5\u21a9\u2611]/);
    expect(edBar?.querySelector('[data-ed-kbd="tab"]')?.getAttribute('aria-label')).toBe('Tab');
    expect(edBar?.querySelector('[data-ed-kbd="undo"]')?.getAttribute('aria-label')).toBe('Undo');

    // Editor Top App Bar More orb uses crisp 3-dots inline SVG
    const edHdr = setHeader.mock.calls.at(-1)?.[0];
    const edMore = edHdr?.actions?.find((a) => a.id === 'ed-more');
    expect(edMore?.iconHref).toBeUndefined();
    expect(edMore?.iconHtml).toMatch(THREE_DOTS_SVG_RE);
    closeEditorApp(true);

    // Notes accessory bar uses inline SVG check-square, List, and Undo
    api.get.mockResolvedValue({
      notebooks: [{ id: 'nb1', name: 'Work', scope: 'personal', can_edit: true, note_count: 1, locked: false }],
      notes: [
        {
          id: 'n1',
          notebook_id: 'nb1',
          notebook_name: 'Work',
          scope: 'personal',
          title: 'Sprint checklist',
          body: '- [ ] Ship mobile craft\n- [x] Verify themes',
          tags: [],
          pinned: false,
          can_edit: true,
          etag: 'e1',
          updated_at: 1700000000,
        },
      ],
      tags: [],
      counts: { all: 1, pinned: 0, deleted: 0 },
      can_edit_household: true,
    });
    await openNotesApp();
    await flush();
    const ntWin = document.getElementById(NOTES_WIN);
    /** @type {HTMLElement | null} */ (ntWin?.querySelector('[data-nt-select="n1"]'))?.click();
    await flush();
    /** @type {HTMLElement | null} */ (ntWin?.querySelector('[data-nt-view="edit"]'))?.click();
    await flush();

    const ntBar = ntWin?.querySelector('.nt-kbd-bar');
    expect(ntBar).not.toBeNull();
    expect(ntBar?.textContent || '').not.toMatch(/[\u21e5\u21a9\u2611]|• —/);
    const checkBtn = ntBar?.querySelector('[data-nt-act="add-check"]');
    expect(checkBtn?.querySelector('svg rect')).not.toBeNull();
    expect(checkBtn?.querySelector('svg path')).not.toBeNull();
    const listBtn = ntBar?.querySelector('[data-nt-fmt="bullet"]');
    const undoBtn = ntBar?.querySelector('[data-nt-kbd="undo"]');
    const boldBtn = /** @type {HTMLButtonElement | null} */ (ntBar?.querySelector('[data-nt-fmt="bold"]'));
    const italicBtn = /** @type {HTMLButtonElement | null} */ (ntBar?.querySelector('[data-nt-fmt="italic"]'));
    const linkBtn = /** @type {HTMLButtonElement | null} */ (ntBar?.querySelector('[data-nt-fmt="link"]'));
    const tableBtn = /** @type {HTMLButtonElement | null} */ (ntBar?.querySelector('[data-nt-fmt="table"]'));
    expect(listBtn?.textContent?.trim()).toBe('List');
    expect(listBtn?.getAttribute('aria-label')).toBe('List');
    expect(undoBtn?.textContent?.trim()).toBe('Undo');
    expect(undoBtn?.getAttribute('aria-label')).toBe('Undo');
    expect(boldBtn?.textContent?.trim()).toBe('B');
    expect(italicBtn?.textContent?.trim()).toBe('I');
    expect(linkBtn?.textContent?.trim()).toBe('Link');
    expect(linkBtn?.getAttribute('aria-label')).toBe('Link');
    expect(tableBtn?.textContent?.trim()).toBe('Table');
    expect(tableBtn?.getAttribute('aria-label')).toBe('Table');

    // Exercise bold, italic, link, and table formatting insertions on the mobile accessory bar
    const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
    expect(ta).not.toBeNull();
    boldBtn?.click();
    italicBtn?.click();
    linkBtn?.click();
    tableBtn?.click();
    expect(ta?.value).toContain('**');
    expect(ta?.value).toContain('*');
    expect(ta?.value).toContain('](');
    expect(ta?.value).toContain('|');

    // Notes More sheet exposes all 5 mobile-overflow toolbar actions (Duplicate, Export .md, Template, Mirror, Export to Docs)
    const ntMoreOrb = setHeader.mock.calls.at(-1)?.[0]?.actions?.find((a) => a.id === 'nt-more');
    ntMoreOrb?.onClick?.();
    await flush();
    const moreItems = sheetCalls.at(-1)?.items || [];
    const moreIds = moreItems.map((i) => i.id);
    expect(moreIds).toEqual(
      expect.arrayContaining(['nt-duplicate', 'nt-export-md', 'nt-save-tpl', 'nt-mirror', 'nt-export-docs'])
    );
    const actHits = [];
    for (const [id, act] of [
      ['nt-duplicate', 'duplicate-note'],
      ['nt-export-md', 'export-md'],
      ['nt-save-tpl', 'open-save-tpl'],
      ['nt-mirror', 'open-note-mirror'],
      ['nt-export-docs', 'export-to-docs'],
    ]) {
      ntWin?.querySelector(`[data-nt-act="${act}"]`)?.addEventListener(
        'click',
        (e) => {
          e.stopImmediatePropagation();
          actHits.push(act);
        },
        { once: true }
      );
      moreItems.find((i) => i.id === id)?.onClick?.();
    }
    expect(actHits).toEqual(['duplicate-note', 'export-md', 'open-save-tpl', 'open-note-mirror', 'export-to-docs']);
  });

  it('3. Notes hides redundant desktop fmt bar & duplicate in-body More trigger on phone-shell and styles 44px checklist rows with 22px checkboxes', async () => {
    const ntCss = readCss('notes-lazy.css');
    expect(ntCss).toMatch(/body\.phone-shell\s+\.notes-window\s+\.nt-fmt-bar[\s\S]*?display:\s*none;/);
    expect(ntCss).toMatch(
      /body\.phone-shell\s+\.notes-window\s+\.nt-toolbar\s+\.mp-overflow-trigger[\s\S]*?display:\s*none;/
    );
    expect(ntCss).toMatch(/body\.phone-shell\s+\.notes-window\s+\.nt-check-row\s*\{[^}]*min-height:\s*44px;/s);
    expect(ntCss).toMatch(
      /body\.phone-shell\s+\.notes-window\s+\.nt-check-label\s*\{[^}]*display:\s*flex;[^}]*width:\s*100%;[^}]*min-height:\s*44px;/s
    );
    expect(ntCss).toMatch(
      /body\.phone-shell\s+\.notes-window\s+\.nt-check-box\s*\{[^}]*width:\s*22px;[^}]*height:\s*22px;/s
    );

    // Preview mode renders interactive .nt-check-row / .nt-check-label / .nt-check-box elements
    api.get.mockResolvedValue({
      notebooks: [{ id: 'nb1', name: 'Work', scope: 'personal', can_edit: true, note_count: 1, locked: false }],
      notes: [
        {
          id: 'n1',
          notebook_id: 'nb1',
          notebook_name: 'Work',
          scope: 'personal',
          title: 'Tasks',
          body: '- [ ] First item\n- [x] Second item',
          tags: [],
          pinned: false,
          can_edit: true,
          etag: 'e1',
          updated_at: 1700000000,
        },
      ],
      tags: [],
      counts: { all: 1, pinned: 0, deleted: 0 },
      can_edit_household: true,
    });
    await openNotesApp();
    await flush();
    const ntWin = document.getElementById(NOTES_WIN);
    /** @type {HTMLElement | null} */ (ntWin?.querySelector('[data-nt-select="n1"]'))?.click();
    await flush();
    /** @type {HTMLElement | null} */ (ntWin?.querySelector('[data-nt-view="preview"]'))?.click();
    await flush();
    expect(ntWin?.querySelectorAll('.nt-checklist .nt-check-row .nt-check-label .nt-check-box').length).toBe(2);
  });

  it('4. Top App Bar More orb uses unified crisp 3-dots SVG across Notes, Contacts (list & detail), Sync, and Editor', async () => {
    // Notes detail More orb
    api.get.mockResolvedValue({
      notebooks: [{ id: 'nb1', name: 'Work', scope: 'personal', can_edit: true, note_count: 1, locked: false }],
      notes: [
        {
          id: 'n1',
          notebook_id: 'nb1',
          notebook_name: 'Work',
          scope: 'personal',
          title: 'Hello',
          body: 'World',
          tags: [],
          pinned: false,
          can_edit: true,
          etag: 'e1',
          updated_at: 1700000000,
        },
      ],
      tags: [],
      counts: { all: 1, pinned: 0, deleted: 0 },
      can_edit_household: true,
    });
    await openNotesApp();
    await flush();
    /** @type {HTMLElement | null} */ (document.querySelector('[data-nt-select="n1"]'))?.click();
    await flush();
    const ntMore = setHeader.mock.calls.at(-1)?.[0]?.actions?.find((a) => a.id === 'nt-more');
    expect(ntMore?.iconHref).toBeUndefined();
    expect(ntMore?.iconHtml).toMatch(THREE_DOTS_SVG_RE);
    closeNotesApp({ skipFlush: true });

    // Contacts list & detail More orbs
    api.get.mockResolvedValue({
      books: [{ id: 'contacts', label: 'My contacts', can_edit: true, count: 1 }],
      contacts: [
        {
          uid: 'c1',
          book: 'contacts',
          fn: 'Maya Patel',
          phones: [{ value: '+15551234', type: 'cell' }],
          emails: [],
          groups: [],
        },
      ],
    });
    await openContactsApp();
    await flush();
    const ctListMore = setHeader.mock.calls.at(-1)?.[0]?.actions?.find((a) => a.id === 'ct-more');
    expect(ctListMore?.iconHref).toBeUndefined();
    expect(ctListMore?.iconHtml).toMatch(THREE_DOTS_SVG_RE);

    const ctWin = document.getElementById(CONTACTS_WIN);
    /** @type {HTMLElement | null} */ (ctWin?.querySelector('[data-ct-select]'))?.click();
    await flush();
    const ctDetailMore = setHeader.mock.calls.at(-1)?.[0]?.actions?.find((a) => a.id === 'ct-detail-more');
    expect(ctDetailMore?.iconHref).toBeUndefined();
    expect(ctDetailMore?.iconHtml).toMatch(THREE_DOTS_SVG_RE);
    closeContactsApp();

    // Sync More orb
    api.get.mockResolvedValue({
      cloud_pairs: [],
      configured_remotes: [],
      bandwidth: { enabled: false },
      devices: { syncthing: { installed: false, running: false, connected: false, computers: [], folders: [] } },
      conflicts: [],
      capabilities: { can_manage_cloud: true, can_manage_devices: true, is_admin: true },
    });
    await openSyncApp();
    await flush();
    expect(document.getElementById(SYNC_WIN)).not.toBeNull();
    const syMore = setHeader.mock.calls.at(-1)?.[0]?.actions?.find((a) => a.id === 'sync-more');
    expect(syMore?.iconHref).toBeUndefined();
    expect(syMore?.iconHtml).toMatch(THREE_DOTS_SVG_RE);
    closeSyncApp();
  });

  it('5. Docs New Document form enforces 44px controls and full-width Create CTA on phone-shell with OLED parity', async () => {
    const docsCss = readCss('docs-lazy.css');
    expect(docsCss).toMatch(
      /body\.phone-shell\s+\.docs-window\s+\.docapp-panel\s+:is\(\.docapp-btn,\s*\.docapp-input,\s*\.docapp-select\)\s*\{[^}]*min-height:\s*44px;/s
    );
    expect(docsCss).toMatch(
      /body\.phone-shell\s+\.docs-window\s+#docapp-create-form\s+\.docapp-btn\.is-primary\s*\{[^}]*width:\s*100%;/s
    );
    expect(docsCss).toContain('.docapp-panel)');

    api.get.mockImplementation(async (url) => {
      if (url === '/api/docs/recent') return { items: [] };
      if (url === '/api/docs/engine') return { installed: false, running: false, engine: null };
      return { templates: [] };
    });
    await openDocsApp();
    await flush();
    const docHomeHdr = setHeader.mock.calls.at(-1)?.[0];
    docHomeHdr?.primaryAction?.onClick?.();
    await flush();
    sheetCalls
      .at(-1)
      ?.items?.find((i) => i.id === 'doc-new-doc')
      ?.onClick?.();
    await flush();
    const docWin = document.getElementById(DOCS_WIN);
    expect(docWin?.querySelector('.docapp-panel [data-docapp-act="cancel-create"]')).not.toBeNull();
    expect(docWin?.querySelector('#docapp-create-form [data-docapp-act="pick-folder"]')).not.toBeNull();
    expect(docWin?.querySelector('#docapp-create-form .docapp-btn.is-primary[type="submit"]')).not.toBeNull();
  });

  it('6. Top Toast (#top-toast-container) matches mobile cleanliness rules across Dark, Light 2.0, and OLED themes', () => {
    const toastCss = readCss('18-toasts-dialogs.css');
    const phoneCss = readCss('56-phone.css');

    for (const css of [toastCss, phoneCss]) {
      expect(css).toContain('body.phone-shell #top-toast-container .top-toast-item');
      expect(css).toContain('padding: 8px 12px;');
      expect(css).toContain('backdrop-filter: none;');
      expect(css).toContain('body.theme-light.phone-shell #top-toast-container .tst-msg');
      expect(css).toContain('body.theme-oled:not(.theme-light).phone-shell #top-toast-container .top-toast-item');
    }
    expect(phoneCss).toMatch(
      /:root body\.phone-shell #top-toast-container\s*\{[^}]*z-index:\s*10040 !important;[^}]*width:\s*min\(calc\(100vw - 24px\),\s*420px\);/s
    );
    expect(phoneCss).toMatch(
      /:root body\.phone-shell #top-toast-container \.top-toast-item,[\s\S]*?width:\s*100%;[\s\S]*?max-width:\s*100%;[\s\S]*?box-sizing:\s*border-box;[\s\S]*?padding:\s*8px 12px;/
    );
    expect(phoneCss).toMatch(
      /:root body\.phone-shell #top-toast-container \.tst-close\s*\{[^}]*margin-inline-start:\s*auto;[^}]*min-width:\s*32px;[^}]*min-height:\s*32px;/s
    );
    const stackedCss = readCss('23-mobile-stacked.css');
    expect(stackedCss).toContain('body:not(.phone-shell) #top-toast-container {');
    expect(stackedCss).toContain('body:not(.phone-shell) #top-toast-container .top-toast-item,');
    expect(stackedCss).toContain('body:not(.phone-shell) #top-toast-container #top-notification-toast {');
  });

  it('7. photos_settings.test.js waits deterministically for [data-pref="group"] instead of single-tick flush()', () => {
    const src = fs.readFileSync(path.join(ROOT, '__tests__', 'photos_settings.test.js'), 'utf8');
    expect(src).toContain(
      `await vi.waitFor(() => expect(panel().querySelector('[data-pref="group"]')).not.toBeNull());`
    );
  });
});
