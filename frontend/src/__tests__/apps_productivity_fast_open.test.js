/**
 * Milestone 4 tests: SWR instant paint, async reconciliation, locked-note exclusion,
 * parallel fetches, and active-edit preservation across Productivity & Personal apps
 * (notes, contacts, papers, docs, calendar, editor).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiPatch = vi.fn();
const apiDelete = vi.fn();
const apiDownloadBlob = vi.fn();
const showToast = vi.fn();
const showDangerConfirm = vi.fn((_title, _msg, onConfirm) => onConfirm?.());
const signedUrl = vi.fn((u) => `${u}${u.includes('?') ? '&' : '?'}kv=sig`);
const canOpen = vi.fn(() => true);
let _mockUser = {
  id: 'u-alice',
  user_id: 'u-alice',
  username: 'alice',
  role_id: 'share_user',
  scopes: ['shares:read', 'shares:user_write'],
};

vi.mock('../api.js', async () => {
  const actual = await vi.importActual('../api.js');
  return {
    ...actual,
    api: {
      get: apiGet,
      post: apiPost,
      put: apiPut,
      patch: apiPatch,
      delete: apiDelete,
      downloadBlob: apiDownloadBlob,
    },
  };
});
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../signed-url.js', () => ({ SHORT_URL_SECS: 600, signedUrl }));
vi.mock('../route-access.js', async () => {
  const actual = await vi.importActual('../route-access.js');
  return { ...actual, canOpen: (...a) => canOpen(...a), currentUser: () => _mockUser };
});
vi.mock('../components/dock.js', () => ({
  applyWindowSnap: vi.fn(),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));

function deferred() {
  /** @type {(v: any) => void} */
  let resolve;
  /** @type {(e: any) => void} */
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function flushMicrotasks() {
  return new Promise((r) => setTimeout(r, 0));
}

describe('Productivity apps fast open (M4)', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    document.documentElement.className = 'has-auth-session';
    document.body.className = '';
    document.body.innerHTML = '';
    _mockUser = {
      id: 'u-alice',
      user_id: 'u-alice',
      username: 'alice',
      role_id: 'share_user',
      scopes: ['shares:read', 'shares:user_write'],
    };
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiPatch.mockReset();
    apiDelete.mockReset();
    apiDownloadBlob.mockReset();
    showToast.mockReset();
    canOpen.mockReturnValue(true);
    localStorage.setItem('kiboto_desktop_owner', 'u-alice');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('notes: paints SWR unlocked notes immediately, excludes locked entries, reconciles additions/deletions, and preserves active edits', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const notes = await import('../components/notes-app/notes-app.js');
    swr._resetSwrForTesting();
    auth.setToken('tok-alice', { memory: true });
    notes.closeNotesApp({ skipFlush: true });

    swr.writeSwr('notes:overview', {
      notebooks: [
        { id: 'nb-1', scope: 'personal', name: 'General', can_edit: true, note_count: 1 },
        { id: 'nb-lock', scope: 'personal', name: 'Vault', locked: true, secret: 'leak', count: 1 },
      ],
      notes: [
        {
          id: 'n-1',
          notebook_id: 'nb-1',
          notebook_name: 'General',
          scope: 'personal',
          title: 'Cached Note',
          body: 'Cached body text',
          excerpt: 'Cached body text',
          tags: ['work'],
          pinned: false,
          etag: 'e1',
          can_edit: true,
          updated_at: 1700000000,
        },
        {
          id: 'n-locked',
          notebook_id: 'nb-lock',
          notebook_name: 'Vault',
          scope: 'personal',
          title: 'Secret Locked Title',
          body: 'TOP SECRET',
          locked: true,
        },
      ],
      tags: ['work'],
    });

    const rawLs = localStorage.getItem(`${swr.SWR_STORAGE_PREFIX}u-alice:notes:overview`) || '';
    expect(rawLs).not.toContain('TOP SECRET');
    expect(rawLs).not.toContain('Secret Locked Title');
    expect(rawLs).not.toContain('leak');

    const ovDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/notes/overview')) return ovDef.promise;
      return Promise.resolve({});
    });

    const openP = notes.openNotesApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(notes.WIN_ID));
    expect(win).toBeTruthy();
    expect(win.querySelector('#nt-list-items')?.textContent).toContain('Cached Note');
    expect(win.querySelector('#nt-list-items')?.textContent).not.toContain('Secret Locked Title');
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('textarea.nt-textarea'));
    expect(ta.value).toBe('Cached body text');

    // User immediately starts editing while revalidation is still in flight
    ta.value = 'User live edit';
    ta.dispatchEvent(new Event('input', { bubbles: true }));

    ovDef.resolve({
      notebooks: [{ id: 'nb-1', scope: 'personal', name: 'General', can_edit: true, note_count: 2 }],
      notes: [
        {
          id: 'n-1',
          notebook_id: 'nb-1',
          notebook_name: 'General',
          scope: 'personal',
          title: 'Cached Note',
          body: 'Server stale-to-draft body',
          excerpt: 'Updated',
          tags: ['work'],
          pinned: false,
          etag: 'e2',
          can_edit: true,
          updated_at: 1700000010,
        },
        {
          id: 'n-2',
          notebook_id: 'nb-1',
          notebook_name: 'General',
          scope: 'personal',
          title: 'Fresh Second Note',
          body: 'Body 2',
          excerpt: 'Body 2',
          tags: [],
          pinned: false,
          etag: 'e3',
          can_edit: true,
          updated_at: 1700000020,
        },
        { id: 'n-sec', notebook_id: 'nb-lock', title: 'Locked2', body: 'Secret2', locked: true },
      ],
      tags: ['work'],
    });
    await openP;

    expect(win.querySelector('#nt-list-items')?.textContent).toContain('Fresh Second Note');
    expect(/** @type {HTMLTextAreaElement} */ (win.querySelector('textarea.nt-textarea')).value).toBe('User live edit');
    const updatedLs = localStorage.getItem(`${swr.SWR_STORAGE_PREFIX}u-alice:notes:overview`) || '';
    expect(updatedLs).not.toContain('Secret2');

    // Error state keeps cached list visible and surfaces banner
    notes.closeNotesApp({ skipFlush: true });
    const errDef = deferred();
    apiGet.mockImplementation(() => errDef.promise);
    const errP = notes.openNotesApp();
    expect(document.getElementById(notes.WIN_ID)?.querySelector('#nt-list-items')?.textContent).toContain(
      'Cached Note'
    );
    errDef.reject(new Error('Network down'));
    await errP;
    expect(document.getElementById(notes.WIN_ID)?.querySelector('#nt-list-items')?.textContent).toContain(
      'Cached Note'
    );
    expect(document.getElementById(notes.WIN_ID)?.querySelector('.nt-banner-error')?.textContent).toContain(
      'Network down'
    );

    notes.closeNotesApp({ skipFlush: true });
  });

  it('contacts: paints SWR overview immediately, skips unchanged rebuild, and reconciles updates/errors', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const contacts = await import('../components/contacts-app/contacts-app.js');
    swr._resetSwrForTesting();
    auth.setToken('tok-alice', { memory: true });
    contacts.closeContactsApp();

    const cachedPayload = {
      books: {
        contacts: { count: 1, can_edit: true, deleted_count: 0 },
        household: { count: 0, can_edit: true, deleted_count: 0 },
      },
      contacts: [
        {
          book: 'contacts',
          name: 'ada.vcf',
          fn: 'Ada Lovelace',
          emails: [{ type: 'work', value: 'ada@example.org' }],
          phones: [],
          urls: [],
          groups: [],
        },
      ],
      groups: [],
      upcoming_birthdays: [],
      carddav_enabled: false,
    };
    swr.writeSwr('contacts:overview', cachedPayload);

    const def1 = deferred();
    apiGet.mockImplementation(() => def1.promise);

    const p1 = contacts.openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(contacts.WIN_ID));
    expect(win.querySelector('#ct-list')?.textContent).toContain('Ada Lovelace');
    expect(win.querySelector('#ct-detail')?.textContent).toContain('ada@example.org');

    const row = /** @type {HTMLElement} */ (win.querySelector('.ct-row'));
    row.dataset.swrKept = '1';
    def1.resolve(structuredClone(cachedPayload));
    await p1;
    expect(/** @type {HTMLElement | null} */ (win.querySelector('.ct-row'))?.dataset.swrKept).toBe('1');

    // Re-open with additions/deletions reconciles DOM cleanly
    contacts.closeContactsApp();
    const def2 = deferred();
    apiGet.mockImplementation(() => def2.promise);
    const p2 = contacts.openContactsApp();
    expect(document.getElementById(contacts.WIN_ID)?.querySelector('#ct-list')?.textContent).toContain('Ada Lovelace');
    def2.resolve({
      ...structuredClone(cachedPayload),
      books: { ...cachedPayload.books, contacts: { count: 1, can_edit: true, deleted_count: 0 } },
      contacts: [
        {
          book: 'contacts',
          name: 'grace.vcf',
          fn: 'Grace Hopper',
          emails: [{ type: 'work', value: 'grace@example.org' }],
          phones: [],
          urls: [],
          groups: [],
        },
      ],
    });
    await p2;
    const listText = document.getElementById(contacts.WIN_ID)?.querySelector('#ct-list')?.textContent || '';
    expect(listText).toContain('Grace Hopper');
    expect(listText).not.toContain('Ada Lovelace');

    // 401 clears stale view
    contacts.closeContactsApp();
    const def3 = deferred();
    apiGet.mockImplementation(() => def3.promise);
    const p3 = contacts.openContactsApp();
    def3.reject(Object.assign(new Error('Unauthorized'), { status: 401 }));
    await p3;
    expect(document.getElementById(contacts.WIN_ID)?.querySelector('#ct-list')?.textContent).not.toContain(
      'Grace Hopper'
    );

    contacts.closeContactsApp();
  });

  it('papers: paints SWR list + detail immediately, fires list and detail in parallel, and reconciles', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const papers = await import('../components/papers-app/papers-app.js');
    swr._resetSwrForTesting();
    auth.setToken('tok-alice', { memory: true });
    papers.closePapersApp();

    const paper1 = {
      id: 'ppr-1',
      owner_id: 'u-alice',
      scope: 'personal',
      status: 'inbox',
      title: 'Cached Policy',
      original_filename: 'policy.pdf',
      display_path: 'Inbox/policy.pdf',
      mime_type: 'application/pdf',
      size_bytes: 1024,
      category: 'Insurance',
      sender: 'Harbor Mutual',
      doc_date: '2026-03-01',
      amount: 500,
      currency: 'USD',
      tags: [],
      custom_fields: {},
      ocr_text: 'Cached OCR body',
      can_edit: true,
    };
    swr.writeSwr('papers:list', {
      items: [paper1],
      total: 1,
      counts: { all: 1, inbox: 1, filed: 0, expiring: 0, duplicates: 0 },
      facets: { years: ['2026'], tags: [], senders: ['Harbor Mutual'] },
      saved_views: [],
      all_categories: ['Insurance', 'General'],
      settings: { default_scope: 'personal', can_write_household: true },
    });
    swr.writeSwr('papers:detail:ppr-1', { paper: paper1 });

    const listDef = deferred();
    const detailDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return listDef.promise;
      if (url === '/api/papers/ppr-1') return detailDef.promise;
      return Promise.resolve({});
    });

    const openP = papers.openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(papers.WIN_ID));
    expect(win.querySelector('#ppr-list')?.textContent).toContain('Cached Policy');
    expect(win.querySelector('#ppr-detail')?.textContent).toContain('Cached OCR body');

    // Parallel verification: detail request MUST already be in-flight BEFORE list request resolves
    expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('/api/papers?'));
    expect(apiGet).toHaveBeenCalledWith('/api/papers/ppr-1');

    listDef.resolve({
      items: [{ ...paper1, title: 'Reconciled Policy' }],
      total: 1,
      counts: { all: 1, inbox: 1, filed: 0, expiring: 0, duplicates: 0 },
      facets: { years: ['2026'], tags: [], senders: ['Harbor Mutual'] },
      saved_views: [],
      all_categories: ['Insurance', 'General'],
    });
    detailDef.resolve({ paper: { ...paper1, title: 'Reconciled Policy', ocr_text: 'Fresh OCR body' } });
    await openP;

    expect(win.querySelector('#ppr-list')?.textContent).toContain('Reconciled Policy');
    expect(win.querySelector('#ppr-detail')?.textContent).toContain('Fresh OCR body');

    papers.closePapersApp();
  });

  it('docs: paints SWR docs:home immediately and renders cold recent docs as soon as /api/docs/recent resolves', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const docs = await import('../components/docs-app/docs-app.js');
    swr._resetSwrForTesting();
    docs._resetDocsForTesting();
    auth.setToken('tok-alice', { memory: true });

    swr.writeSwr('docs:home', {
      recent: { items: [{ path: '/share/Notes.kdoc.md', name: 'Notes.kdoc.md', kind: 'doc', size: 42 }] },
      status: {
        default_folder: '/share/Docs',
        engine: { installed: true, running: true, engine: 'collabora', label: 'Collabora Online' },
      },
      engine: { installed: true, running: true, engine: 'collabora', label: 'Collabora Online' },
    });

    const recentDef = deferred();
    const statusDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return recentDef.promise;
      if (url === '/api/docs/status') return statusDef.promise;
      return Promise.resolve({});
    });

    const warmP = docs.openDocsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(docs.WIN_ID));
    expect(win.textContent).not.toContain('Loading...');
    expect(win.textContent).toContain('Notes');
    expect(win.textContent).toContain('Collabora Online');

    recentDef.resolve({
      items: [{ path: '/share/Budget.ksheet.json', name: 'Budget.ksheet.json', kind: 'sheet', size: 120 }],
    });
    statusDef.resolve({
      default_folder: '/share/Docs',
      engine: { installed: false, running: false, engine: null },
    });
    await warmP;
    expect(win.textContent).toContain('Budget');

    // Cold open without SWR: recent renders as soon as /api/docs/recent resolves
    docs._resetDocsForTesting();
    swr._resetSwrForTesting();
    localStorage.clear();
    localStorage.setItem('kiboto_desktop_owner', 'u-alice');
    auth.setToken('tok-alice', { memory: true });

    const coldRecentDef = deferred();
    const coldStatusDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return coldRecentDef.promise;
      if (url === '/api/docs/status') return coldStatusDef.promise;
      return Promise.resolve({});
    });

    const coldP = docs.openDocsApp();
    expect(apiGet).toHaveBeenCalledWith('/api/docs/recent');
    expect(apiGet).toHaveBeenCalledWith('/api/docs/status');
    coldRecentDef.resolve({
      items: [{ path: '/share/ColdFast.kdoc.md', name: 'ColdFast.kdoc.md', kind: 'doc', size: 10 }],
    });
    await flushMicrotasks();
    expect(document.getElementById(docs.WIN_ID)?.textContent).toContain('ColdFast');
    coldStatusDef.resolve({
      default_folder: '/share/Docs',
      engine: { installed: false, running: false, engine: null },
    });
    await coldP;

    docs._resetDocsForTesting();
  });

  it('calendar: paints SWR calendar:overview:default immediately on month-covered range and reconciles updates', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const cal = await import('../components/calendar-app/calendar-app.js');
    swr._resetSwrForTesting();
    cal.closeCalendarApp();
    auth.setToken('tok-alice', { memory: true });

    const cachedCalOv = {
      calendars: [{ id: 'c-1', kind: 'personal', name: 'Personal', colour: 'teal', main: true, can_change: true }],
      events: [
        {
          id: 'ev-cached',
          calendar: 'c-1',
          title: 'Cached Dentist',
          date: '2026-12-10',
          time: '10:00',
          end_date: '2026-12-10',
          end_time: '11:00',
        },
      ],
      tasks: [],
      notes: [],
      prefs: { view: 'week', week_start: 'mon', day_start: '08:00', hidden: [] },
      phones: false,
    };
    swr.writeSwr('calendar:overview:default', {
      start: '2026-12-01',
      end: '2026-12-31',
      overview: cachedCalOv,
      events: { events: [] },
      feeds: { feeds: [] },
    });

    const ovDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/calendar/overview')) return ovDef.promise;
      if (url.startsWith('/api/calendar/events')) return Promise.resolve({ events: [] });
      if (url === '/api/calendar/feeds') return Promise.resolve({ feeds: [] });
      if (url === '/api/calendar/phones') return Promise.resolve({ on: false, passwords: [] });
      return Promise.resolve({});
    });

    cal.openCalendarApp({ day: '2026-12-10' });
    const win = /** @type {HTMLElement} */ (document.getElementById(cal.WIN_ID));
    expect(cal.state.data).toBeTruthy();
    expect(win.textContent).toContain('Cached Dentist');

    ovDef.resolve({
      ...structuredClone(cachedCalOv),
      events: [
        {
          id: 'ev-fresh',
          calendar: 'c-1',
          title: 'Fresh Team Sync',
          date: '2026-12-10',
          time: '14:00',
          end_date: '2026-12-10',
          end_time: '15:00',
        },
      ],
    });
    await vi.waitFor(() => {
      expect(win.textContent).toContain('Fresh Team Sync');
    });
    expect(win.textContent).not.toContain('Cached Dentist');

    // Reopen with identical response skips redundant render & keeps DOM node intact
    cal.closeCalendarApp();
    const sameDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/calendar/overview')) return sameDef.promise;
      if (url.startsWith('/api/calendar/events')) return Promise.resolve({ events: [] });
      if (url === '/api/calendar/feeds') return Promise.resolve({ feeds: [] });
      if (url === '/api/calendar/phones') return Promise.resolve({ on: false, passwords: [] });
      return Promise.resolve({});
    });
    cal.openCalendarApp({ day: '2026-12-10' });
    const w2 = /** @type {HTMLElement} */ (document.getElementById(cal.WIN_ID));
    const grid = /** @type {HTMLElement} */ (w2.querySelector('.calx-grid'));
    grid.dataset.calKept = '1';
    sameDef.resolve({
      ...structuredClone(cachedCalOv),
      events: [
        {
          id: 'ev-fresh',
          calendar: 'c-1',
          title: 'Fresh Team Sync',
          date: '2026-12-10',
          time: '14:00',
          end_date: '2026-12-10',
          end_time: '15:00',
        },
      ],
    });
    await flushMicrotasks();
    expect(/** @type {HTMLElement | null} */ (w2.querySelector('.calx-grid'))?.dataset.calKept).toBe('1');

    // Error state keeps cached events visible and toasts
    cal.closeCalendarApp();
    const errDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/calendar/overview')) return errDef.promise;
      if (url.startsWith('/api/calendar/events')) return Promise.resolve({ events: [] });
      if (url === '/api/calendar/feeds') return Promise.resolve({ feeds: [] });
      if (url === '/api/calendar/phones') return Promise.resolve({ on: false, passwords: [] });
      return Promise.resolve({});
    });
    cal.openCalendarApp({ day: '2026-12-10' });
    errDef.reject(new Error('cal offline'));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(document.getElementById(cal.WIN_ID)?.textContent).toContain('Fresh Team Sync');

    cal.closeCalendarApp();
  });

  it('editor: renders recent/empty synchronously without path, renders immediate frame on file open, and preserves dirty tab', async () => {
    const editor = await import('../components/editor-app/editor-app.js');
    editor._resetEditorForTesting();

    // 1. Open without path -> synchronous render, zero network calls
    await editor.openEditorApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(editor.WIN_ID));
    expect(win.querySelector('.ed-empty-card')).toBeTruthy();
    expect(apiGet).not.toHaveBeenCalled();

    // 2. Open specific file path -> immediate tab + loading header while /api/fs/editor/read is pending
    const readDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/fs/editor/read')) return readDef.promise;
      return Promise.resolve({});
    });

    const openFileP = editor.openEditorApp({ path: '/shares/docs/notes.md' });
    expect(win.querySelector('.ed-tab-name')?.textContent).toBe('notes.md');
    expect(win.querySelector('.ed-state-pill')?.textContent).toContain('Loading');

    readDef.resolve({
      path: '/shares/docs/notes.md',
      name: 'notes.md',
      content: '# Fresh server content',
      size: 22,
      mtime_ns: 1000,
      etag: 'etag-1',
      eol: 'lf',
      writable: true,
      language: 'markdown',
    });
    await openFileP;

    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(ta.value).toBe('# Fresh server content');

    // 3. Edit buffer so tab is dirty, then re-open same path -> preserves active edits without re-fetching
    ta.value = '# Unsaved local edits';
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    apiGet.mockClear();
    await editor.openEditorApp({ path: '/shares/docs/notes.md' });
    expect(apiGet).not.toHaveBeenCalled();
    expect(/** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea')).value).toBe('# Unsaved local edits');

    editor._resetEditorForTesting();
  });
  it('papers: preserves active _editingOcr textarea during loadList revalidation', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const papers = await import('../components/papers-app/papers-app.js');
    swr._resetSwrForTesting();
    auth.setToken('tok-alice', { memory: true });
    papers.closePapersApp();

    const paper1 = {
      id: 'ppr-ocr',
      owner_id: 'u-alice',
      scope: 'personal',
      status: 'inbox',
      title: 'Cached OCR Paper',
      original_filename: 'scan.pdf',
      display_path: 'Inbox/scan.pdf',
      mime_type: 'application/pdf',
      size_bytes: 512,
      category: 'General',
      sender: 'Lab',
      doc_date: '2026-03-01',
      tags: [],
      custom_fields: {},
      ocr_text: 'Initial OCR',
      can_edit: true,
    };
    swr.writeSwr('papers:list', {
      items: [paper1],
      total: 1,
      counts: { all: 1, inbox: 1, filed: 0, expiring: 0, duplicates: 0 },
      facets: { years: ['2026'], tags: [], senders: ['Lab'] },
      saved_views: [],
      all_categories: ['General'],
      settings: { default_scope: 'personal', can_write_household: true },
    });
    swr.writeSwr('papers:detail:ppr-ocr', { paper: paper1 });

    const listDef = deferred();
    const detailDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return listDef.promise;
      if (url === '/api/papers/ppr-ocr') return detailDef.promise;
      return Promise.resolve({});
    });

    const openP = papers.openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(papers.WIN_ID));
    const editBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="edit-ocr"]'));
    editBtn.click();
    const ocrTa = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ppr-ocr-edit'));
    expect(ocrTa).toBeTruthy();
    ocrTa.value = 'User edited OCR text';
    ocrTa.dispatchEvent(new Event('input', { bubbles: true }));

    listDef.resolve({
      items: [{ ...paper1, title: 'Updated List Title' }],
      total: 1,
      counts: { all: 1, inbox: 1, filed: 0, expiring: 0, duplicates: 0 },
      facets: { years: ['2026'], tags: [], senders: ['Lab'] },
      saved_views: [],
      all_categories: ['General'],
    });
    detailDef.resolve({ paper: { ...paper1, title: 'Updated List Title', ocr_text: 'Server OCR' } });
    await openP;

    expect(win.querySelector('#ppr-list')?.textContent).toContain('Updated List Title');
    const stillTa = /** @type {HTMLTextAreaElement | null} */ (win.querySelector('#ppr-ocr-edit'));
    expect(stillTa).toBeTruthy();
    expect(stillTa?.value).toBe('User edited OCR text');

    papers.closePapersApp();
  });

  it('docs: preserves cached recent docs on transient /api/docs/recent error and clears on 403', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const docs = await import('../components/docs-app/docs-app.js');
    swr._resetSwrForTesting();
    docs._resetDocsForTesting();
    auth.setToken('tok-alice', { memory: true });

    const cachedSnap = {
      recent: { items: [{ path: '/share/KeepMe.kdoc.md', name: 'KeepMe.kdoc.md', kind: 'doc', size: 88 }] },
      status: {
        default_folder: '/share/Docs',
        engine: { installed: true, running: true, engine: 'collabora', label: 'Collabora Online' },
      },
      engine: { installed: true, running: true, engine: 'collabora', label: 'Collabora Online' },
    };
    swr.writeSwr('docs:home', cachedSnap);

    // 1. Transient failure on /api/docs/recent preserves cached UI & SWR entry and shows banner
    const rDef1 = deferred();
    const sDef1 = deferred();
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return rDef1.promise;
      if (url === '/api/docs/status') return sDef1.promise;
      return Promise.resolve({});
    });

    const p1 = docs.openDocsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(docs.WIN_ID));
    expect(win.textContent).toContain('KeepMe');
    rDef1.reject(new Error('Temporary timeout'));
    sDef1.resolve(cachedSnap.status);
    await p1;

    expect(win.textContent).toContain('KeepMe');
    expect(win.textContent).toContain('Temporary timeout');
    expect(swr.readSwr('docs:home')?.data?.recent?.items?.[0]?.name).toBe('KeepMe.kdoc.md');

    // 2. 403 clears cached _recent and _engine
    docs._resetDocsForTesting();
    const rDef2 = deferred();
    const sDef2 = deferred();
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return rDef2.promise;
      if (url === '/api/docs/status') return sDef2.promise;
      return Promise.resolve({});
    });

    const p2 = docs.openDocsApp();
    const win2 = /** @type {HTMLElement} */ (document.getElementById(docs.WIN_ID));
    expect(win2.textContent).toContain('KeepMe');
    rDef2.reject(Object.assign(new Error('Forbidden'), { status: 403 }));
    sDef2.reject(Object.assign(new Error('Forbidden'), { status: 403 }));
    await p2;

    expect(win2.textContent).not.toContain('KeepMe');
    expect(win2.textContent).toContain('Forbidden');

    docs._resetDocsForTesting();
  });

  it('calendar: handles month-boundary SWR, preserves live search & editor inputs, keeps feeds on transient error, and clears on 403', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const cal = await import('../components/calendar-app/calendar-app.js');
    swr._resetSwrForTesting();
    cal.closeCalendarApp();
    auth.setToken('tok-alice', { memory: true });

    const calOv = {
      calendars: [{ id: 'c-1', kind: 'personal', name: 'Personal', colour: 'teal', main: true, can_change: true }],
      events: [
        {
          id: 'ev-dec1',
          calendar: 'c-1',
          title: 'Boundary Event',
          date: '2026-12-01',
          time: '09:00',
          end_date: '2026-12-01',
          end_time: '10:00',
        },
      ],
      tasks: [],
      notes: [],
      prefs: { view: 'week', week_start: 'mon', day_start: '08:00', hidden: [] },
      phones: false,
    };
    const syncedFeed = {
      id: 'feed-ev-1',
      calendar: 'f-1',
      source: 'synced',
      title: 'Synced Feed Event',
      date: '2026-12-01',
      time: '12:00',
      end_date: '2026-12-01',
      end_time: '13:00',
    };
    swr.writeSwr('calendar:overview:default', {
      start: '2026-12-01',
      end: '2026-12-31',
      overview: calOv,
      events: { events: [syncedFeed] },
      feeds: { feeds: [{ id: 'f-1', name: 'Holidays', colour: 'slate' }] },
    });

    // 1. Month-boundary week (2026-12-01 is Tuesday -> week starts 2026-11-30) still hits calendar:overview:default
    //    AND preserves typed [data-calx-q] + [data-calx-field="title"] when background revalidation finishes!
    const ovDef1 = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/calendar/overview')) return ovDef1.promise;
      if (url.startsWith('/api/calendar/events')) return Promise.resolve({ events: [syncedFeed] });
      if (url === '/api/calendar/feeds')
        return Promise.resolve({ feeds: [{ id: 'f-1', name: 'Holidays', colour: 'slate' }] });
      if (url === '/api/calendar/phones') return Promise.resolve({ on: false, passwords: [] });
      if (url === '/api/calendar/people') return Promise.resolve({ mail: 'ok', people: [] });
      return Promise.resolve({});
    });

    cal.openCalendarApp({ day: '2026-12-01' });
    const win = /** @type {HTMLElement} */ (document.getElementById(cal.WIN_ID));
    expect(win.textContent).toContain('Boundary Event');

    const qInp = /** @type {HTMLInputElement} */ (win.querySelector('[data-calx-q]'));
    qInp.value = 'my query';
    qInp.dispatchEvent(new Event('input', { bubbles: true }));

    await cal.openEditor('', '', '2026-12-01', '11:00');
    const titleInp = /** @type {HTMLInputElement} */ (win.querySelector('[data-calx-field="title"]'));
    expect(titleInp).toBeTruthy();
    titleInp.focus();
    titleInp.value = 'Unsaved Meeting';
    titleInp.dispatchEvent(new Event('input', { bubbles: true }));

    // Revalidate with a second event so render() runs
    ovDef1.resolve({
      ...structuredClone(calOv),
      events: [
        ...calOv.events,
        {
          id: 'ev-dec2',
          calendar: 'c-1',
          title: 'New Revalidated Event',
          date: '2026-12-02',
          time: '15:00',
          end_date: '2026-12-02',
          end_time: '16:00',
        },
      ],
    });
    await vi.waitFor(() => {
      expect(win.textContent).toContain('New Revalidated Event');
    });
    expect(/** @type {HTMLInputElement} */ (win.querySelector('[data-calx-q]')).value).toBe('my query');
    expect(/** @type {HTMLInputElement} */ (win.querySelector('[data-calx-field="title"]')).value).toBe(
      'Unsaved Meeting'
    );

    // 2. Transient error preserves existing SWR state.data AND state.feeds / state.feedList
    cal.closeCalendarApp();
    const ovDef2 = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/calendar/overview')) return ovDef2.promise;
      if (url.startsWith('/api/calendar/events')) return Promise.resolve(null);
      if (url === '/api/calendar/feeds') return Promise.resolve(null);
      if (url === '/api/calendar/phones') return Promise.resolve({ on: false, passwords: [] });
      return Promise.resolve({});
    });
    cal.openCalendarApp({ day: '2026-12-01' });
    expect(cal.state.feeds).toHaveLength(1);
    ovDef2.reject(new Error('transient failure'));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(cal.state.data).toBeTruthy();
    expect(cal.state.feeds).toHaveLength(1);
    expect(cal.state.feedList).toHaveLength(1);

    // 3. 403 clears stale SWR state.data, state.feeds, state.feedList, and removes cached events from DOM
    cal.closeCalendarApp();
    const ovDef3 = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/calendar/overview')) return ovDef3.promise;
      if (url.startsWith('/api/calendar/events')) return Promise.resolve({ events: [syncedFeed] });
      if (url === '/api/calendar/feeds') return Promise.resolve({ feeds: [{ id: 'f-1', name: 'Holidays' }] });
      if (url === '/api/calendar/phones') return Promise.resolve({ on: false, passwords: [] });
      return Promise.resolve({});
    });
    cal.openCalendarApp({ day: '2026-12-01' });
    const win3 = /** @type {HTMLElement} */ (document.getElementById(cal.WIN_ID));
    expect(win3.textContent).toContain('Boundary Event');
    ovDef3.reject(Object.assign(new Error('Forbidden'), { status: 403 }));
    await vi.waitFor(() => {
      expect(cal.state.data).toBeNull();
    });
    expect(cal.state.feeds).toEqual([]);
    expect(cal.state.feedList).toEqual([]);
    expect(win3.textContent).not.toContain('Boundary Event');

    cal.closeCalendarApp();
  });

  it('calendar-app: normalizes phoneCount in swrSnap so unchanged warm open skips redundant rebuild', async () => {
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    auth.setToken('tok-cal', { memory: true });
    localStorage.setItem('kiboto_desktop_owner', 'u-alice');

    const cal = await import('../components/calendar-app/calendar-app.js');
    // Simulate a previous open having left a stale/non-zero phoneCount
    cal.state.phoneCount = /** @type {any} */ (undefined);

    const overview = {
      calendars: [{ id: 'c1', name: 'Personal', color: '#3b82f6', can_edit: true }],
      events: [{ id: 'e1', calendar_id: 'c1', title: 'Standup', start: '2026-12-01T09:00', end: '2026-12-01T09:30' }],
      tasks: [],
      notes: [],
      prefs: { view: 'week', week_start: 'mon', day_start: '08:00', hidden: [] },
    };
    swr.writeSwr('calendar:overview:default', {
      overview,
      events: { events: [] },
      feeds: { feeds: [] },
      start: '2026-11-24',
      end: '2027-01-14',
    });

    const ovDef = deferred();
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/calendar/overview')) return ovDef.promise;
      if (url.startsWith('/api/calendar/events')) return Promise.resolve({ events: [] });
      if (url === '/api/calendar/feeds') return Promise.resolve({ feeds: [] });
      if (url === '/api/calendar/phones') return Promise.resolve({ on: false, passwords: [] });
      return Promise.resolve({});
    });

    cal.openCalendarApp({ day: '2026-12-01' });
    const win = /** @type {HTMLElement} */ (document.getElementById(cal.WIN_ID));
    const gridBefore = win.querySelector('[data-calx-scroll]');
    expect(gridBefore).not.toBeNull();
    // Mark DOM node so we can prove unchanged revalidation did NOT rebuild innerHTML
    gridBefore.setAttribute('data-preserved', 'yes');

    ovDef.resolve(overview);
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('/api/calendar/overview')));
    await new Promise((r) => setTimeout(r, 20));

    expect(win.querySelector('[data-calx-scroll]')?.getAttribute('data-preserved')).toBe('yes');
    cal.closeCalendarApp();
  });
});
