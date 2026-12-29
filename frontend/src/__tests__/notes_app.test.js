/**
 * Unit + accessibility tests for the Wave 2 native Notes app.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const showToast = vi.fn();
const showDangerConfirm = vi.fn((_title, _msg, onConfirm) => onConfirm?.());
const signedUrl = vi.fn((u) => `${u}?kv=sig`);
const applyWindowSnap = vi.fn((win) => {
  win.dataset.snapped = 'maximize';
});
const restoreWindowSnap = vi.fn((win) => {
  delete win.dataset.snapped;
});
const bringToFront = vi.fn();
const makeDraggable = vi.fn();
let _mockUser = { user_id: 'u-alice', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete },
}));
vi.mock('../signed-url.js', () => ({
  SHORT_URL_SECS: 600,
  signedUrl,
}));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap,
  bringToFront,
  makeDraggable,
  restoreWindowSnap,
}));
vi.mock('../route-access.js', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    currentUser: () => _mockUser,
  };
});

function sampleOverview(overrides = {}) {
  return {
    notebooks: [
      {
        id: 'nb-p1',
        scope: 'personal',
        name: 'General',
        note_count: 1,
        can_edit: true,
        mirror_enabled: false,
        mirror_path: '',
      },
      {
        id: 'nb-p2',
        scope: 'personal',
        name: 'Recipes',
        note_count: 0,
        can_edit: true,
        mirror_enabled: true,
        mirror_path: '/mnt/user/Documents/Notes',
      },
      {
        id: 'nb-h1',
        scope: 'household',
        name: 'Household',
        note_count: 1,
        can_edit: true,
        mirror_enabled: false,
        mirror_path: '',
      },
    ],
    notes: [
      {
        id: 'n-1',
        notebook_id: 'nb-p1',
        notebook_name: 'General',
        scope: 'personal',
        title: 'Packing List',
        body: '# Trip\n- [ ] Tent\n- [x] Map\n[Safe](https://example.org) [Bad](javascript:alert(1))\n<script>alert(1)</script>',
        excerpt: 'Trip Tent Map',
        tags: ['travel'],
        pinned: true,
        etag: '"e1"',
        checklist_done: 1,
        checklist_total: 2,
        can_edit: true,
        updated_at: 1765000000,
      },
      {
        id: 'n-2',
        notebook_id: 'nb-h1',
        notebook_name: 'Household',
        scope: 'household',
        title: 'WiFi Info',
        body: 'Guest network details',
        excerpt: 'Guest network details',
        tags: ['home'],
        pinned: false,
        etag: '"e2"',
        checklist_done: 0,
        checklist_total: 0,
        can_edit: true,
        updated_at: 1764900000,
      },
    ],
    tags: [
      { name: 'travel', count: 1 },
      { name: 'home', count: 1 },
    ],
    counts: { all: 2, pinned: 1, deleted: 1 },
    me: { kind: 'adult', admin: false, can_edit_household: true },
    ...overrides,
  };
}

describe('notes-app', () => {
  let openNotesApp;
  let closeNotesApp;
  let WIN_ID;
  let renderNotePreviewHtml;
  let renderHighlightedSnippet;
  let computeWritingStats;
  let dockMock;

  beforeEach(async () => {
    document.body.innerHTML = '';
    _mockUser = { user_id: 'u-alice', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    showToast.mockReset();
    showDangerConfirm.mockClear();
    signedUrl.mockClear();
    applyWindowSnap.mockClear();
    restoreWindowSnap.mockClear();
    dockMock = {
      windows: {},
      register: vi.fn((id) => {
        dockMock.windows[id] = {};
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn((id) => {
        delete dockMock.windows[id];
      }),
    };
    /** @type {any} */ (window).DockManager = dockMock;
    vi.spyOn(window, 'open').mockImplementation(() => null);
    const mod = await import('../components/notes-app/notes-app.js');
    openNotesApp = mod.openNotesApp;
    closeNotesApp = mod.closeNotesApp;
    WIN_ID = mod.WIN_ID;
    renderNotePreviewHtml = mod.renderNotePreviewHtml;
    renderHighlightedSnippet = mod.renderHighlightedSnippet;
    computeWritingStats = mod.computeWritingStats;
  });

  afterEach(() => {
    closeNotesApp?.();
    delete (/** @type {any} */ (window).DockManager);
    vi.restoreAllMocks();
  });

  it('renders 3-pane UI, sanitizes Markdown, toggles checklists, signs .md exports, and passes axe-core', async () => {
    const ov = sampleOverview();
    apiGet.mockResolvedValue(ov);
    apiPost.mockImplementation((url) => {
      if (url === '/api/notes/n-1/checklist') {
        const updated = {
          ...ov.notes[0],
          body: ov.notes[0].body.replace('- [ ] Tent', '- [x] Tent'),
          checklist_done: 2,
        };
        ov.notes[0] = updated;
        return Promise.resolve({ note: updated });
      }
      return Promise.resolve({});
    });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    expect(win).toBeTruthy();
    expect(dockMock.register).toHaveBeenCalledWith('notes', win, '#i-notes', 'Notes', false);
    expect(dockMock.windows.notes.onClose).toBe(closeNotesApp);

    // XSS & link sanitization in preview
    const preview = document.getElementById('nt-preview-pane');
    expect(preview.querySelector('script')).toBeNull();
    const links = [...preview.querySelectorAll('a')];
    expect(links.length).toBe(1);
    expect(links[0].getAttribute('href')).toBe('https://example.org');

    // Interactive checklist toggle calls backend and updates textarea
    const box = /** @type {HTMLInputElement} */ (preview.querySelector('[data-nt-check-line="1"]'));
    expect(box.checked).toBe(false);
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/notes/n-1/checklist', { line_index: 1, checked: true })
    );

    // Export .md uses signedUrl
    win.querySelector('[data-nt-act="export-md"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(signedUrl).toHaveBeenCalledWith('/api/notes/n-1/export.md', 600);
    expect(window.open).toHaveBeenCalledWith('/api/notes/n-1/export.md?kv=sig', '_blank', 'noopener');

    // The title-bar buttons carry the classes the shared window styles colour (as every app's)
    for (const kind of ['min', 'max', 'close']) {
      const ctl = win.querySelector(`.os-window-controls [data-ntw="${kind}"]`);
      expect(ctl.classList.contains(`${kind}-btn`)).toBe(true);
    }

    // Window maximize toggle and minimize
    const maxBtn = win.querySelector('[data-ntw="max"]');
    maxBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(applyWindowSnap).toHaveBeenCalledWith(win, 'maximize', 'notes');
    maxBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(restoreWindowSnap).toHaveBeenCalledWith(win, 'notes');

    // Axe accessibility audit: 0 violations
    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('supports revision history restore, notebook mirror config, and 30-day Recently Deleted', async () => {
    const ov = sampleOverview();
    const revisions = [
      { id: 42, note_id: 'n-1', title: 'Old Packing', body: '- [ ] Boots', excerpt: 'Boots', saved_at: 1764800000 },
    ];
    let deletedItems = [{ id: 'n-del', title: 'Trashed Idea', notebook_name: 'General', deleted_at: 1764990000 }];

    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/n-1/revisions') return Promise.resolve({ revisions });
      if (url === '/api/notes/deleted') return Promise.resolve({ items: deletedItems });
      return Promise.resolve(ov);
    });
    apiPost.mockImplementation((url) => {
      if (url === '/api/notes/n-1/revisions/42/restore') {
        return Promise.resolve({ note: { ...ov.notes[0], title: 'Old Packing', body: '- [ ] Boots' } });
      }
      if (url === '/api/notes/deleted/n-del/restore') {
        deletedItems = [];
        return Promise.resolve({ note: { id: 'n-del', title: 'Trashed Idea' } });
      }
      if (url === '/api/notes/notebooks/nb-p1/mirror/sync') return Promise.resolve({ synced: 1 });
      return Promise.resolve({});
    });
    apiPut.mockImplementation((url) => {
      if (url === '/api/notes/notebooks/nb-p1/mirror') {
        ov.notebooks[0].mirror_enabled = true;
        ov.notebooks[0].mirror_path = '/mnt/user/Documents/Notes';
        return Promise.resolve({ notebook: { ...ov.notebooks[0], synced: 1 } });
      }
      return Promise.resolve({ note: ov.notes[0] });
    });
    apiDelete.mockImplementation(() => {
      deletedItems = [];
      return Promise.resolve({ status: 'ok', removed: 1 });
    });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);

    // Open history drawer & restore revision 42
    win.querySelector('[data-nt-act="toggle-history"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-restore-rev="42"]')).toBeTruthy());
    win.querySelector('[data-nt-restore-rev="42"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Revision restored', 'success'));

    // Open notebook .md mirror drawer, enable & save, then sync
    win.querySelector('[data-nt-act="open-note-mirror"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const chk = /** @type {HTMLInputElement} */ (document.getElementById('nt-mirror-enabled'));
    const pathInput = /** @type {HTMLInputElement} */ (document.getElementById('nt-mirror-path'));
    chk.checked = true;
    chk.dispatchEvent(new Event('change', { bubbles: true }));
    pathInput.value = '/mnt/user/Documents/Notes';
    pathInput.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('[data-nt-act="save-mirror"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/notes/notebooks/nb-p1/mirror', {
        enabled: true,
        folder_path: '/mnt/user/Documents/Notes',
      })
    );
    await vi.waitFor(() => {
      const syncBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-nt-act="sync-mirror"]'));
      expect(syncBtn && !syncBtn.disabled).toBe(true);
    });
    win.querySelector('[data-nt-act="sync-mirror"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/notes/notebooks/nb-p1/mirror/sync', {}));

    // Switch to Recently Deleted, purge with showDangerConfirm
    win.querySelector('[data-nt-nav="deleted"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-purge-del="n-del"]')).toBeTruthy());
    win.querySelector('[data-nt-purge-del="n-del"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(showDangerConfirm).toHaveBeenCalled();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/notes/deleted/n-del'));
  });

  it('blocks guests from opening and locks read-only Household notes for kids', async () => {
    _mockUser = { user_id: 'u-guest', role_id: 'guest', scopes: ['shares:read'] };
    await openNotesApp();
    expect(document.getElementById(WIN_ID)).toBeNull();

    _mockUser = { user_id: 'u-kid', role_id: 'kid', scopes: ['shares:read', 'shares:user_write'] };
    const kidOv = sampleOverview({
      notebooks: [
        {
          id: 'nb-h1',
          scope: 'household',
          name: 'Household',
          note_count: 1,
          can_edit: false,
          mirror_enabled: false,
          mirror_path: '',
        },
      ],
      notes: [
        {
          id: 'n-h1',
          notebook_id: 'nb-h1',
          notebook_name: 'Household',
          scope: 'household',
          title: 'House Rules',
          body: '- [ ] Tidy room',
          excerpt: 'Tidy room',
          tags: [],
          pinned: false,
          etag: '"eh1"',
          checklist_done: 0,
          checklist_total: 1,
          can_edit: false,
          updated_at: 1765000000,
        },
      ],
      me: { kind: 'kid', admin: false, can_edit_household: false },
    });
    apiGet.mockResolvedValue(kidOv);

    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    expect(win).toBeTruthy();
    expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-nt-new-nb="household"]')).disabled).toBe(true);
    expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-nt-act="delete-note"]')).disabled).toBe(true);
    expect(/** @type {HTMLInputElement} */ (win.querySelector('[data-nt-check-line="0"]')).disabled).toBe(true);
  });

  it('blocks null user, re-registers pinned dock on reopen without unconditional restoreWindowSnap, and preserves inline code/links', async () => {
    _mockUser = null;
    await openNotesApp();
    expect(document.getElementById(WIN_ID)).toBeNull();

    _mockUser = { user_id: 'u-alice', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };
    const ov = sampleOverview();
    ov.notes[0].body =
      'Code `a*b*c~~d~~` and [link](https://example.org/x*y*z~~w~~)\n   ```\n- [ ] Not a checkbox\n   ```\n- [ ] Real box';
    apiGet.mockResolvedValue(ov);

    // Simulate a pinned dock entry that remains registered across close + reopen
    dockMock.windows.notes = { el: null, pinned: true };
    await openNotesApp();
    const win1 = document.getElementById(WIN_ID);
    expect(dockMock.register).toHaveBeenCalledWith('notes', win1, '#i-notes', 'Notes', false);
    expect(restoreWindowSnap).not.toHaveBeenCalled();

    // Preview keeps inline code & URL asterisks/tildes intact and ignores indented fenced checkboxes
    const preview = document.getElementById('nt-preview-pane');
    expect(preview.querySelector('code')?.textContent).toBe('a*b*c~~d~~');
    expect(preview.querySelector('a')?.getAttribute('href')).toBe('https://example.org/x*y*z~~w~~');
    const boxes = preview.querySelectorAll('[data-nt-check-line]');
    expect(boxes.length).toBe(1);
    expect(boxes[0].getAttribute('data-nt-check-line')).toBe('4');

    // Close (pinned entry kept) and reopen -> register called again with the new DOM element
    dockMock.unregister.mockImplementationOnce(() => {
      // pinned dock keeps entry alive
    });
    closeNotesApp();
    await openNotesApp();
    const win2 = document.getElementById(WIN_ID);
    expect(win2).not.toBe(win1);
    expect(dockMock.register).toHaveBeenLastCalledWith('notes', win2, '#i-notes', 'Notes', false);
  });

  it('preserves focus & concurrent edits during autosave, checklist toggle in-flight, search debounce, and uses okText/allowHtml', async () => {
    vi.useFakeTimers();
    try {
      const ov = sampleOverview();
      apiGet.mockResolvedValue(ov);
      /** @type {Array<(v: any) => void>} */
      const putResolvers = [];
      apiPut.mockImplementation(
        (_url, body) =>
          new Promise((resolve) => {
            putResolvers.push(() => {
              ov.notes[0] = { ...ov.notes[0], title: body.title, body: body.body, etag: `"e-${putResolvers.length}"` };
              resolve({ note: ov.notes[0] });
            });
          })
      );

      await openNotesApp();
      const win = document.getElementById(WIN_ID);

      // Search input keeps exact DOM node & focus across debounced search
      const searchEl = /** @type {HTMLInputElement} */ (document.getElementById('nt-search-input'));
      searchEl.focus();
      searchEl.value = 'Pack';
      searchEl.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(260);
      expect(document.getElementById('nt-search-input')).toBe(searchEl);
      expect(document.activeElement).toBe(searchEl);

      // Focus textarea, type -> triggers autosave; type MORE + click checklist while PUT #1 is in flight
      const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
      ta.focus();
      ta.value = '# Trip\n- [ ] Tent\n- [x] Map\nFirst edit';
      ta.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(700);
      expect(apiPut).toHaveBeenCalledTimes(1);

      // While PUT #1 is still pending, user clicks checklist checkbox!
      const chk = /** @type {HTMLInputElement} */ (win.querySelector('[data-nt-check-line="1"]'));
      chk.checked = true;
      chk.dispatchEvent(new Event('change', { bubbles: true }));

      // Resolve PUT #1 -> must keep focus on textarea AND automatically flush PUT #2 with checked item!
      putResolvers[0](null);
      await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(2));
      expect(apiPut.mock.calls[1][1].body).toContain('- [x] Tent');
      expect(document.getElementById('nt-body-input')).toBe(ta);
      expect(document.activeElement).toBe(ta);
      putResolvers[1](null);

      // Notebook delete confirm uses okText & allowHtml: false
      win
        .querySelector('[data-nt-nav="notebook"][data-nt-nb="nb-p1"]')
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(win.querySelector('[data-nt-act="delete-nb"]')).toBeTruthy());
      apiDelete.mockResolvedValue({ status: 'ok', trashed_notes: 1 });
      win.querySelector('[data-nt-act="delete-nb"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(showDangerConfirm).toHaveBeenCalledWith(
        expect.any(String),
        expect.any(String),
        expect.any(Function),
        null,
        { okText: 'Delete', allowHtml: false }
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('supports revamped studio filters, sort, segmented modes, formatting strip, side sheets, and passes axe-core', async () => {
    const ov = sampleOverview();
    const revisions = [
      { id: 7, note_id: 'n-1', title: 'Draft', body: 'Older text', excerpt: 'Older text', saved_at: 1764700000 },
    ];
    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/n-1/revisions') return Promise.resolve({ revisions });
      return Promise.resolve(ov);
    });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    expect(win).toBeTruthy();

    // Sidebar primary CTA, privacy subtitles, and zero-wake reassurance
    const sidebar = document.getElementById('nt-sidebar');
    expect(sidebar.querySelector('#nt-new-note-btn')).toBeTruthy();
    expect(sidebar.textContent).toContain('Only you');
    expect(sidebar.textContent).toContain('Everyone at home');
    expect(sidebar.textContent).toContain('never wakes sleeping disks');

    // Middle rail filters (All / Pinned / Checklists) & sort toggle
    expect(win.querySelectorAll('[data-nt-select]').length).toBe(2);
    win.querySelector('[data-nt-filter="checklists"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelectorAll('[data-nt-select]').length).toBe(1);
    expect(win.querySelector('.nt-check-pill')?.textContent).toContain('1/2 done');
    win.querySelector('[data-nt-filter="all"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelectorAll('[data-nt-select]').length).toBe(2);

    win.querySelector('[data-nt-act="toggle-sort"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const titles = [...win.querySelectorAll('.nt-card-title')].map((el) => el.textContent);
    expect(titles).toEqual(['Packing List', 'WiFi Info']);

    // Segmented Write | Preview | Split switcher
    win.querySelector('[data-nt-view="edit"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('nt-body-input')).toBeTruthy();
    expect(document.getElementById('nt-preview-pane')).toBeNull();
    expect(win.querySelector('[data-nt-view="edit"]').getAttribute('aria-pressed')).toBe('true');

    // Formatting strip mutates textarea in place without destroying DOM node
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
    ta.focus();
    ta.selectionStart = ta.selectionEnd = ta.value.length;
    win.querySelector('[data-nt-fmt="bold"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('nt-body-input')).toBe(ta);
    expect(ta.value).toContain('**Bold**');
    win.querySelector('[data-nt-act="add-check"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(ta.value).toContain('- [ ] ');

    // Preview mode renders without editor textarea
    win.querySelector('[data-nt-view="preview"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('nt-body-input')).toBeNull();
    expect(document.getElementById('nt-preview-pane')).toBeTruthy();

    // History side sheet passes axe-core
    win.querySelector('[data-nt-act="toggle-history"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-restore-rev="7"]')).toBeTruthy());
    expect((await axe.run(win)).violations).toEqual([]);

    // Mirror side sheet passes axe-core
    win.querySelector('[data-nt-act="open-note-mirror"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(document.getElementById('nt-mirror-enabled')).toBeTruthy());
    expect((await axe.run(win)).violations).toEqual([]);
  });

  it('shows card snippets as plain words and keeps Template and Mirror in a More menu', async () => {
    const mod = await import('../components/notes-app/notes-app.js');
    expect(mod.plainExcerpt('| Phase | Owner |\n| --- | :---: |\n| Beds | Sam |')).toBe('Phase Owner Beds Sam');
    expect(mod.plainExcerpt('**Bold** and `code` with [a link](https://example.org) and [[Page|alias]]')).toBe(
      'Bold and code with a link and alias'
    );
    expect(mod.plainExcerpt('See [[Garden]]')).toBe('See Garden');
    expect(mod.plainExcerpt('')).toBe('');
    const ov = sampleOverview();
    apiGet.mockResolvedValue(ov);
    await mod.openNotesApp();
    const win = document.getElementById(mod.WIN_ID);
    win.querySelector('[data-nt-select="n-1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const more = /** @type {HTMLDetailsElement | null} */ (win.querySelector('#nt-more-menu'));
    expect(more?.querySelector('[data-nt-act="open-save-tpl"]')).toBeTruthy();
    expect(more?.querySelector('[data-nt-act="open-note-mirror"]')).toBeTruthy();
    if (more) {
      more.open = true;
      win.querySelector('#nt-detail-pane')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(/** @type {HTMLDetailsElement} */ (win.querySelector('#nt-more-menu')).open).toBe(false);
      const again = /** @type {HTMLDetailsElement} */ (win.querySelector('#nt-more-menu'));
      again.open = true;
      again.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(/** @type {HTMLDetailsElement} */ (win.querySelector('#nt-more-menu')).open).toBe(false);
    }
    expect(win.textContent).toContain('All notes');
  });

  it('opens directly on Notes list on phone (no 3-step nav trap), drills into Note editor with Back, and passes axe-core', async () => {
    document.body.classList.add('phone-shell');
    try {
      const ov = sampleOverview();
      apiGet.mockResolvedValue(ov);
      await openNotesApp();
      const win = document.getElementById(WIN_ID);
      const shell = document.getElementById('nt-shell');
      expect(shell?.dataset.ntStep).toBe('list');

      // Step 2 -> Step 3 (tap note)
      win.querySelector('[data-nt-select="n-1"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(shell?.dataset.ntStep).toBe('detail');
      // a phone opens a note to read first: checklists can be ticked straight away
      expect(win.querySelector('[data-nt-view="preview"]')?.getAttribute('aria-pressed')).toBe('true');

      // Axe audit on phone editor step
      expect((await axe.run(win)).violations).toEqual([]);

      // Back: detail -> list -> nav
      win
        .querySelector('#nt-detail-pane [data-nt-step-to="list"]')
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(shell?.dataset.ntStep).toBe('list');
      win
        .querySelector('#nt-list-pane [data-nt-step-to="nav"]')
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(shell?.dataset.ntStep).toBe('nav');
    } finally {
      document.body.classList.remove('phone-shell');
    }
  });

  it('focuses title after creating a note, keeps textarea focus when History refreshes during autosave, and cleans up draggable on close', async () => {
    vi.useFakeTimers();
    try {
      const ov = sampleOverview();
      let revCalls = 0;
      apiGet.mockImplementation((url) => {
        if (url === '/api/notes/n-1/revisions') {
          revCalls += 1;
          return Promise.resolve({
            revisions: [
              {
                id: 100 + revCalls,
                note_id: 'n-1',
                title: 'Packing List',
                body: `Rev ${revCalls}`,
                excerpt: `Rev ${revCalls}`,
                saved_at: 1765000000 + revCalls,
              },
            ],
          });
        }
        return Promise.resolve(ov);
      });
      apiPut.mockImplementation((_url, body) => {
        ov.notes[0] = { ...ov.notes[0], title: body.title, body: body.body, etag: '"e-hist"' };
        return Promise.resolve({ note: ov.notes[0] });
      });
      apiPost.mockImplementation((url) => {
        if (url === '/api/notes') {
          const created = {
            id: 'n-new',
            notebook_id: 'nb-p1',
            notebook_name: 'General',
            scope: 'personal',
            title: '',
            body: '',
            excerpt: '',
            tags: [],
            pinned: false,
            etag: '"e-new"',
            checklist_done: 0,
            checklist_total: 0,
            can_edit: true,
            updated_at: 1765000500,
          };
          ov.notes = [created, ...ov.notes];
          return Promise.resolve({ note: created });
        }
        return Promise.resolve({});
      });

      await openNotesApp();
      const win = document.getElementById(WIN_ID);
      const cleanupSpy = vi.fn();
      /** @type {any} */ (win)._cleanupDraggable = cleanupSpy;

      // Open History side sheet, then focus textarea and trigger autosave -> drawer updates without stealing focus
      win.querySelector('[data-nt-act="toggle-history"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(win.querySelector('[data-nt-restore-rev="101"]')).toBeTruthy());

      const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
      ta.focus();
      ta.value = `${ta.value}
More lines`;
      ta.dispatchEvent(new Event('input', { bubbles: true }));
      await vi.advanceTimersByTimeAsync(700);
      await vi.waitFor(() => expect(win.querySelector('[data-nt-restore-rev="102"]')).toBeTruthy());
      expect(document.getElementById('nt-body-input')).toBe(ta);
      expect(document.activeElement).toBe(ta);

      // Creating a new note focuses #nt-title-input AFTER the final renderAll()
      win.querySelector('#nt-new-note-btn').dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/notes', expect.any(Object)));
      await vi.waitFor(() => expect(document.activeElement).toBe(document.getElementById('nt-title-input')));

      // Closing cleans up makeDraggable ResizeObserver before removing window
      closeNotesApp();
      expect(cleanupSpy).toHaveBeenCalledTimes(1);
      expect(document.getElementById(WIN_ID)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('renders XSS-safe GFM tables, nested checklists, callouts, wikilinks, tags, search highlights, and CJK stats', () => {
    const md = [
      '# Top',
      '## Sub',
      '| Item | Qty | Price |',
      '| :--- | :---: | ---: |',
      '| Apples | 3 | $4 |',
      '',
      '> [!NOTE]',
      '> Remember [[WiFi Info|Main WiFi]] and [[Missing Note]] and `[[Code Link]]`',
      '> [!TIP]',
      '> Use #travel not `#codetag`',
      '> [!WARNING]',
      '> Beware [[<img src=x onerror=alert(1)>]]',
      '',
      '- [ ] Parent task',
      '  - [x] Nested task',
      '    - Bullet child',
    ].join('\n');

    const targets = [{ id: 'n-2', title: 'WiFi Info', scope: 'household' }];
    const htmlEdit = renderNotePreviewHtml(md, true, targets);
    expect(htmlEdit).toContain('<div class="nt-table-wrap"><table class="nt-table">');
    expect(htmlEdit).toContain('<th class="is-left">Item</th>');
    expect(htmlEdit).toContain('<th class="is-center">Qty</th>');
    expect(htmlEdit).toContain('<th class="is-right">Price</th>');
    expect(htmlEdit).not.toContain('style=');
    expect(htmlEdit).toContain('nt-callout is-note');
    expect(htmlEdit).toContain('nt-callout is-tip');
    expect(htmlEdit).toContain('nt-callout is-warning');
    expect(htmlEdit).toContain('data-nt-wiki-id="n-2"');
    expect(htmlEdit).toContain('>Main WiFi</button>');
    expect(htmlEdit).toContain('data-nt-wiki-create="Missing Note"');
    expect(htmlEdit).toContain('<code>[[Code Link]]</code>');
    expect(htmlEdit).toContain('data-nt-tag="travel"');
    expect(htmlEdit).toContain('<code>#codetag</code>');
    expect(htmlEdit).not.toContain('<img');
    expect(htmlEdit).toContain('data-nt-check-line="13"');
    expect(htmlEdit).toContain('nt-indent-1');
    expect(htmlEdit).toContain('data-nt-check-line="14"');

    // Read-only unresolved wikilink is disabled with title
    const htmlRo = renderNotePreviewHtml('See [[Missing Note]]', false, targets);
    expect(htmlRo).toContain('class="nt-wikilink is-missing" disabled title=');

    // Search match snippet escapes HTML BEFORE converting sentinels
    const hl = renderHighlightedSnippet('Water <script>x</script> \u0002tomatoes\u0003 daily');
    expect(hl).toContain('&lt;script&gt;x&lt;/script&gt;');
    expect(hl).toContain('<mark class="nt-hl">tomatoes</mark>');
    expect(hl).not.toContain('<script>');

    // CJK-aware writing stats
    const st = computeWritingStats('# H1\n## H2\n你好世界 hello world\n- [x] Done\n```\n- [ ] Fenced\n```');
    expect(computeWritingStats('你好世界 hello world').words).toBe(6);
    expect(st.words).toBeGreaterThan(6);
    expect(st.done).toBe(1);
    expect(st.total).toBe(1);
    expect(st.headings.length).toBe(2);
  });

  it('supports wiki autocomplete, Links drawer, templates, duplicate, move-notebook confirm, import/zip, diff, footer & keyboard', async () => {
    const ov = sampleOverview({
      link_targets: [
        { id: 'n-1', title: 'Packing List', scope: 'personal' },
        { id: 'n-2', title: 'WiFi Info', scope: 'household' },
      ],
    });
    ov.notes[0].backlink_count = 1;
    ov.notes[0].body = '# Heading One\n## Heading Two\n- [ ] Tent\n- [x] Map\nSee [[WiFi Info]] and [[Uncreated]]';
    const customTpls = [
      {
        id: 'tpl-1',
        scope: 'personal',
        name: 'Standup',
        title_template: 'Standup {{date}}',
        body: '- [ ] Yesterday',
        tags: ['work'],
        can_edit: true,
      },
    ];

    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/n-1/links') {
        return Promise.resolve({
          outgoing: [
            {
              target_title: 'WiFi Info',
              resolved: true,
              note_id: 'n-2',
              title: 'WiFi Info',
              scope: 'household',
              notebook_name: 'Household',
            },
            {
              target_title: 'Uncreated',
              resolved: false,
              note_id: null,
              title: 'Uncreated',
              scope: null,
              notebook_name: '',
            },
          ],
          backlinks: [
            {
              note_id: 'n-2',
              title: 'WiFi Info',
              scope: 'household',
              notebook_name: 'Household',
              excerpt: 'Refs [[Packing List]]',
              updated_at: 1765000000,
            },
          ],
        });
      }
      if (url === '/api/notes/templates') return Promise.resolve({ templates: customTpls });
      if (url === '/api/notes/n-1/revisions') {
        return Promise.resolve({
          revisions: [{ id: 42, note_id: 'n-1', title: 'Old Packing', excerpt: 'Old', saved_at: 1765000000 }],
        });
      }
      if (url === '/api/notes/n-1/revisions/42/diff') {
        return Promise.resolve({
          revision: { id: 42, title: 'Old Packing', saved_by: 'u-alice', saved_at: 1765000000 },
          title_changed: true,
          current_title: 'Packing List',
          tags_added: ['travel'],
          tags_removed: ['old'],
          stats: { added: 1, removed: 1 },
          hunks: [
            {
              old_start: 1,
              new_start: 1,
              rows: [
                { kind: 'del', old_line: 1, new_line: null, text: '<script>old</script>' },
                { kind: 'add', old_line: null, new_line: 1, text: 'new line' },
              ],
            },
          ],
          truncated: false,
        });
      }
      return Promise.resolve(ov);
    });
    apiPut.mockImplementation((url, body) => {
      if (url === '/api/notes/n-1' && body.notebook_id) {
        ov.notes[0] = { ...ov.notes[0], notebook_id: body.notebook_id, scope: 'household', notebook_name: 'Household' };
      }
      return Promise.resolve({ note: ov.notes[0] });
    });
    apiPost.mockImplementation((url, body) => {
      if (url === '/api/notes/n-1/duplicate') {
        const dup = { ...ov.notes[0], id: 'n-dup', title: 'Packing List (Copy)' };
        ov.notes.push(dup);
        return Promise.resolve({ note: dup });
      }
      if (url === '/api/notes/templates') {
        return Promise.resolve({ template: { id: 'tpl-2', ...body, can_edit: true } });
      }
      if (url === '/api/notes/n-1/checklist/bulk') {
        ov.notes[0] = {
          ...ov.notes[0],
          body: '# Heading One\n## Heading Two\n- [ ] Tent\n- [ ] Map',
          checklist_done: 0,
          checklist_total: 2,
        };
        return Promise.resolve({ note: ov.notes[0] });
      }
      if (url === '/api/notes/import') {
        return Promise.resolve({ imported: [{ id: 'n-imp', title: 'Imported', filename: 'a.md' }], skipped: [] });
      }
      if (url === '/api/notes') {
        const created = { ...ov.notes[0], id: 'n-created', title: body.title || '', body: body.body || '' };
        ov.notes.push(created);
        return Promise.resolve({ note: created });
      }
      return Promise.resolve({});
    });
    apiDelete.mockResolvedValue({ status: 'ok' });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);

    // 1. Links drawer + backlink badge
    expect(win.querySelector('.nt-link-badge')?.textContent?.trim()).toBe('1');
    win.querySelector('[data-nt-act="toggle-links"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith('/api/notes/n-1/links'));
    expect(win.textContent).toContain('Backlinks');
    expect(win.textContent).toContain('Uncreated');

    // 2. Wiki [[ autocomplete popover + keyboard accept
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
    ta.focus();
    ta.value = 'Check [[Wi';
    ta.selectionStart = ta.selectionEnd = ta.value.length;
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelector('.nt-wiki-ac')).toBeTruthy();
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    expect(ta.value).toBe('Check [[WiFi Info]]');
    expect(win.querySelector('.nt-wiki-ac')).toBeNull();

    // 3. Smart keyboard authoring: Enter list continue + empty exit, Tab indent on list only, Mod+B bold
    ta.value = '- [ ] First';
    ta.selectionStart = ta.selectionEnd = ta.value.length;
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    expect(ta.value).toBe('- [ ] First\n- [ ] ');
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    expect(ta.value).toBe('- [ ] First\n');
    ta.value = '- Item';
    ta.selectionStart = ta.selectionEnd = 6;
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    expect(ta.value).toBe('  - Item');
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }));
    expect(ta.value).toBe('- Item');
    ta.value = 'hello';
    ta.selectionStart = 0;
    ta.selectionEnd = 5;
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'b', ctrlKey: true, bubbles: true, cancelable: true }));
    expect(ta.value).toBe('**hello**');

    // 4. Templates picker (built-in + custom) + Save as template
    win.querySelector('#nt-templates-btn').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith('/api/notes/templates'));
    expect(win.querySelectorAll('[data-nt-use-builtin]').length).toBe(5);
    expect(win.querySelector('[data-nt-use-tpl="tpl-1"]')).toBeTruthy();

    win.querySelector('[data-nt-act="open-save-tpl"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const tplInput = /** @type {HTMLInputElement} */ (document.getElementById('nt-tpl-name-input'));
    expect(tplInput).toBeTruthy();
    tplInput.value = 'My Pack';
    tplInput.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('[data-nt-tpl-form]').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/notes/templates', expect.objectContaining({ name: 'My Pack' }))
    );
    await vi.waitFor(() => expect(document.getElementById('nt-tpl-name-input')).toBeNull());

    // 5. Move notebook personal -> household triggers confirm + PUT
    const nbSelect = /** @type {HTMLSelectElement} */ (document.getElementById('nt-nb-select'));
    nbSelect.value = 'nb-h1';
    nbSelect.dispatchEvent(new Event('change', { bubbles: true }));
    expect(showDangerConfirm).toHaveBeenCalled();
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/notes/n-1', expect.objectContaining({ notebook_id: 'nb-h1' }))
    );

    // 6. Revision Diff viewer (escaped + / - rows)
    win.querySelector('[data-nt-act="toggle-history"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-diff-rev="42"]')).toBeTruthy());
    win.querySelector('[data-nt-diff-rev="42"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith('/api/notes/n-1/revisions/42/diff'));
    const diffEl = win.querySelector('.nt-rev-diff');
    expect(diffEl).toBeTruthy();
    expect(diffEl.querySelector('script')).toBeNull();
    expect(diffEl.textContent).toContain('<script>old</script>');
    expect(diffEl.textContent).toContain('new line');

    // 7. Footer bar: Outline, Focus Mode + Esc exit, Bulk Checklist, Export .zip, Duplicate, Import .md
    win.querySelector('[data-nt-act="toggle-outline"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelectorAll('.nt-outline-item').length).toBe(2);

    win.querySelector('[data-nt-act="toggle-focus"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('nt-shell').classList.contains('is-focus')).toBe(true);
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    expect(document.getElementById('nt-shell').classList.contains('is-focus')).toBe(false);

    win.querySelector('[data-nt-bulk-check="uncheck_all"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/notes/n-1/checklist/bulk', { action: 'uncheck_all' })
    );
    await vi.waitFor(() =>
      expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-nt-bulk-check="uncheck_all"]')).disabled).toBe(
        true
      )
    );
    await vi.waitFor(() =>
      expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-nt-act="duplicate-note"]')).disabled).toBe(
        false
      )
    );

    win.querySelector('[data-nt-act="export-all-zip"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(signedUrl).toHaveBeenCalledWith('/api/notes/export.zip', 600);

    win.querySelector('[data-nt-act="duplicate-note"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/notes/n-1/duplicate', {}));
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ (document.getElementById('nt-title-input')).value).toBe(
        'Packing List (Copy)'
      )
    );

    // Import .md via hidden file input
    const fileInput = /** @type {HTMLInputElement} */ (document.getElementById('nt-import-input'));
    const mdFile = new File(['# Hello'], 'hello.md', { type: 'text/markdown' });
    Object.defineProperty(fileInput, 'files', { value: [mdFile], configurable: true });
    fileInput.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/notes/import', expect.any(FormData)));

    // Axe accessibility audit passes with 0 violations on upgraded UI
    const axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);
  });

  it('guards CJK IME, clears _wikiAc on switches/blur, clears search on wiki nav, and fixes nested/table edge cases', async () => {
    // 1. [[Target|Alias]] followed by horizontal rule `---` MUST NOT parse as a GFM table
    const hrHtml = renderNotePreviewHtml('See [[WiFi Info|Main WiFi]]\n---\nNext paragraph', true, [
      { id: 'n-2', title: 'WiFi Info', scope: 'household' },
    ]);
    expect(hrHtml).not.toContain('<table');
    expect(hrHtml).toContain('<hr />');

    // 2. Nested stash expansion: [[Target|`code`]] expands inline code inside wiki-link alias cleanly
    const nestedHtml = renderNotePreviewHtml('Check [[WiFi Info|`router`]]', true, [
      { id: 'n-2', title: 'WiFi Info', scope: 'household' },
    ]);
    expect(nestedHtml).toContain('<code>router</code>');
    expect(nestedHtml).not.toContain('NTMK');

    // 3. Interactive regressions: IME guard, _wikiAc lifecycle, openWikiNoteById clearing search, Mod+S in title
    const ov = sampleOverview({
      link_targets: [
        { id: 'n-1', title: 'Packing List', scope: 'personal' },
        { id: 'n-2', title: 'WiFi Info', scope: 'household' },
      ],
    });
    apiGet.mockImplementation((url) => {
      if (url.includes('q=Packing')) {
        return Promise.resolve({ ...ov, notes: [ov.notes[0]] });
      }
      return Promise.resolve(ov);
    });
    apiPut.mockImplementation((_url, body) => {
      ov.notes[0] = { ...ov.notes[0], title: body.title ?? ov.notes[0].title, body: body.body ?? ov.notes[0].body };
      return Promise.resolve({ note: ov.notes[0] });
    });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));

    // CJK IME composing Enter on list line and tag input MUST be ignored
    ta.value = '- Item';
    ta.selectionStart = ta.selectionEnd = ta.value.length;
    ta.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true, cancelable: true })
    );
    expect(ta.value).toBe('- Item');

    const tagIn = /** @type {HTMLInputElement} */ (document.getElementById('nt-tag-input'));
    tagIn.value = '日本語';
    tagIn.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true, cancelable: true })
    );
    expect(tagIn.value).toBe('日本語');

    // _wikiAc opens on [[Wi and dismisses on view-mode switch or blur
    ta.focus();
    ta.value = 'See [[Wi';
    ta.selectionStart = ta.selectionEnd = ta.value.length;
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelector('.nt-wiki-ac')).toBeTruthy();

    ta.dispatchEvent(
      new FocusEvent('focusout', { bubbles: true, relatedTarget: document.getElementById('nt-title-input') })
    );
    expect(win.querySelector('.nt-wiki-ac')).toBeNull();

    // Mod+S in #nt-title-input triggers saveDraftNow
    const titleIn = /** @type {HTMLInputElement} */ (document.getElementById('nt-title-input'));
    titleIn.value = 'Renamed Packing';
    titleIn.dispatchEvent(new Event('input', { bubbles: true }));
    titleIn.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/notes/n-1', expect.objectContaining({ title: 'Renamed Packing' }))
    );

    // Search active filtering out n-2, then clicking [[WiFi Info]] clears search & opens n-2!
    const searchIn = /** @type {HTMLInputElement} */ (document.getElementById('nt-search-input'));
    searchIn.value = 'Packing';
    searchIn.dispatchEvent(new Event('input', { bubbles: true }));
    // Simulate n-1 containing [[WiFi Info]] while n-2 is filtered out of current list
    ov.notes[0].body = 'See [[WiFi Info]]';
    const onlyN1 = { ...ov, notes: [ov.notes[0]] };
    let cleared = false;
    apiGet.mockImplementation((url) => {
      if (!url.includes('q=')) {
        cleared = true;
        return Promise.resolve(ov);
      }
      return Promise.resolve(onlyN1);
    });
    // Force filtered state by switching to pinned then searching
    ta.value = 'See [[WiFi Info]]';
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-wiki-id="n-2"]')).toBeTruthy());
    const wikiBtn = win.querySelector('[data-nt-wiki-id="n-2"]');
    // Simulate n-2 absent from current overview notes (filtered by search)
    ov.notes = [ov.notes[0]];
    apiGet.mockImplementation((url) => {
      if (!url.includes('q=')) {
        cleared = true;
        return Promise.resolve(sampleOverview());
      }
      return Promise.resolve(onlyN1);
    });
    wikiBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(cleared).toBe(true));
    expect(searchIn.value).toBe('');
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ (document.getElementById('nt-title-input')).value).toBe('WiFi Info')
    );
  });

  it('flushes dirty autosave on close, guards switch on save failure, supports deep-link opts, unicode tags, checklist revert, markdown preview, and Export to Docs', async () => {
    // 1. Markdown preview: images, H5/H6, ***bold italic***, __bold__, _italic_ without mangling snake_case
    const mdHtml = renderNotePreviewHtml(
      '##### H5\n###### H6\n![Chart](https://example.com/a.png)\n***both*** __strong__ _em_ snake_case_var #Übung #笔记',
      true
    );
    expect(mdHtml).toContain('<h5');
    expect(mdHtml).toContain('<h6');
    expect(mdHtml).toContain('<img class="nt-md-img" src="https://example.com/a.png" alt="Chart"');
    expect(mdHtml).toContain('<strong><em>both</em></strong>');
    expect(mdHtml).toContain('<strong>strong</strong>');
    expect(mdHtml).toContain('<em>em</em>');
    expect(mdHtml).toContain('snake_case_var');
    expect(mdHtml).toContain('data-nt-tag="übung"');
    expect(mdHtml).toContain('data-nt-tag="笔记"');

    // 2. Open Notes, verify save failure prevents note switch from discarding dirty edits
    const ov = sampleOverview();
    ov.notes[0].body = '- [ ] Buy milk #groceries';
    ov.notes[0].tags = ['groceries'];
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/status') return Promise.resolve({ default_folder: '/mnt/user/homes/alice/Documents' });
      return Promise.resolve(ov);
    });
    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    const bodyTa = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
    bodyTa.value = '- [ ] Buy oat milk #groceries';
    bodyTa.dispatchEvent(new Event('input', { bubbles: true }));

    // beforeunload warns while dirty
    const beforeEv = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(beforeEv);
    expect(beforeEv.defaultPrevented).toBe(true);

    // Save error (409) must abort switching to note n-2 so dirty draft is preserved
    apiPut.mockRejectedValueOnce(Object.assign(new Error('Conflict'), { status: 409 }));
    win.querySelector('[data-nt-select="n-2"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(1));
    expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input')).value).toBe(
      '- [ ] Buy oat milk #groceries'
    );

    // openNotesApp() when already open preserves dirty draft
    await openNotesApp();
    expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input')).value).toBe(
      '- [ ] Buy oat milk #groceries'
    );

    // Global Ctrl+S anywhere inside Notes window saves dirty draft
    apiPut.mockResolvedValueOnce({
      note: { ...ov.notes[0], body: '- [ ] Buy oat milk #groceries', etag: 'e2' },
    });
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(win.querySelector('#nt-save-status .nt-status-ok')).not.toBeNull());

    // Tag chip removal strips matching inline #tag from body and updates .nt-tag-bar
    apiPut.mockResolvedValueOnce({
      note: { ...ov.notes[0], body: '- [ ] Buy oat milk', tags: [], etag: 'e3' },
    });
    win.querySelector('[data-nt-rm-tag="groceries"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(3));
    await vi.waitFor(() => expect(win.querySelector('#nt-save-status .nt-status-ok')).not.toBeNull());
    expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input')).value).not.toContain(
      '#groceries'
    );
    expect(win.querySelector('[data-nt-rm-tag="groceries"]')).toBeNull();

    // Unicode tag input commits on blur
    apiPut.mockResolvedValueOnce({
      note: { ...ov.notes[0], body: '- [ ] Buy oat milk', tags: ['übung'], etag: 'e4' },
    });
    const tagIn = /** @type {HTMLInputElement} */ (document.getElementById('nt-tag-input'));
    tagIn.value = '#Übung';
    tagIn.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(4));
    await vi.waitFor(() => expect(win.querySelector('[data-nt-rm-tag="übung"]')).not.toBeNull());
    await vi.waitFor(() => expect(win.querySelector('#nt-save-status .nt-status-ok')).not.toBeNull());

    // Optimistic checklist toggle reverts on API error
    apiPost.mockRejectedValueOnce(new Error('Server down'));
    const cb = /** @type {HTMLInputElement} */ (win.querySelector('[data-nt-check-line="0"]'));
    cb.checked = true;
    cb.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.nt-banner-error')).not.toBeNull());
    expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input')).value).toContain('- [ ]');

    // Export to Docs creates .kdoc.md and emits app:open { id: 'docs', arg: { path } }
    const openedApps = [];
    const offAppOpen = KibotoEventBus.on('app:open', (ev) => openedApps.push(ev));
    apiPost.mockResolvedValueOnce({ path: '/mnt/user/homes/alice/Documents/Groceries.kdoc.md' });
    win.querySelector('[data-nt-act="export-to-docs"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(openedApps.length).toBe(1));
    expect(openedApps[0]).toEqual({ id: 'docs', arg: { path: '/mnt/user/homes/alice/Documents/Groceries.kdoc.md' } });
    offAppOpen();

    // Deep-link openNotesApp({ action: 'new', title, body }) creates note directly
    apiPost.mockResolvedValueOnce({
      note: {
        id: 'n-quick',
        notebook_id: 'nb-p1',
        notebook_name: 'General',
        scope: 'personal',
        title: 'Quick Capture',
        body: 'Hello world',
        tags: [],
        pinned: false,
        can_edit: true,
        etag: 'e-q',
        updated_at: 2000,
      },
    });
    await openNotesApp({ action: 'new', title: 'Quick Capture', body: 'Hello world' });
    expect(apiPost).toHaveBeenCalledWith(
      '/api/notes',
      expect.objectContaining({ title: 'Quick Capture', body: 'Hello world' })
    );

    // closeNotesApp() flushes pending 650ms autosave PUT
    const bodyNow = /** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input'));
    bodyNow.value = 'Unsaved before close';
    bodyNow.dispatchEvent(new Event('input', { bubbles: true }));
    const putsBeforeClose = apiPut.mock.calls.length;
    apiPut.mockResolvedValueOnce({ note: { id: 'n-quick', etag: 'e-q2' } });
    closeNotesApp();
    expect(apiPut.mock.calls.length).toBe(putsBeforeClose + 1);
  });

  it('switches phone viewMode from preview to edit on createNewNote and renders starter quick actions on empty canvas', async () => {
    document.body.classList.add('phone-shell');
    const emptyOv = sampleOverview({ notes: [] });
    apiGet.mockResolvedValue(emptyOv);
    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    expect(win.querySelector('.nt-empty-actions [data-nt-act="new-note"]')).not.toBeNull();
    expect(win.querySelector('.nt-empty-actions [data-nt-use-builtin="builtin-checklist"]')).not.toBeNull();
    expect(win.querySelector('.nt-empty-actions [data-nt-use-builtin="builtin-meeting"]')).not.toBeNull();
    expect(win.querySelector('.nt-empty-actions [data-nt-act="import-md"]')).not.toBeNull();

    const createdNote = {
      id: 'n-phone',
      notebook_id: 'nb-p1',
      notebook_name: 'General',
      scope: 'personal',
      title: '',
      body: '',
      tags: [],
      pinned: false,
      can_edit: true,
      etag: 'ep1',
      updated_at: 3000,
    };
    apiPost.mockResolvedValueOnce({ note: createdNote });
    apiGet.mockResolvedValueOnce(sampleOverview({ notes: [createdNote] }));
    win
      .querySelector('.nt-empty-actions [data-nt-act="new-note"]')
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(document.getElementById('nt-body-input')).not.toBeNull());
    document.body.classList.remove('phone-shell');
  });

  it('hydrates note body on demand via GET /api/notes/{id} when overview omits body', async () => {
    const ov = sampleOverview();
    const fullBody0 = ov.notes[0].body;
    const fullBody1 = ov.notes[1].body;
    delete ov.notes[0].body;
    delete ov.notes[1].body;
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/notes/overview')) return Promise.resolve(structuredClone(ov));
      if (url === `/api/notes/${ov.notes[0].id}`) return Promise.resolve({ note: { ...ov.notes[0], body: fullBody0 } });
      if (url === `/api/notes/${ov.notes[1].id}`) return Promise.resolve({ note: { ...ov.notes[1], body: fullBody1 } });
      return Promise.resolve({});
    });
    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(`/api/notes/${ov.notes[0].id}`));
    const ta = /** @type {HTMLTextAreaElement | null} */ (win.querySelector('textarea.nt-textarea'));
    expect(ta?.value).toBe(fullBody0);
    // Selecting second note fetches its body on demand
    const secondCard = /** @type {HTMLElement | null} */ (win.querySelector(`[data-nt-select="${ov.notes[1].id}"]`));
    secondCard?.click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(`/api/notes/${ov.notes[1].id}`));
    await vi.waitFor(() =>
      expect(/** @type {HTMLTextAreaElement | null} */ (win.querySelector('textarea.nt-textarea'))?.value).toBe(
        fullBody1
      )
    );
  });

  it('refuses to edit or PUT empty body when GET /api/notes/{id} fails, and recovers on Retry', async () => {
    const ov = sampleOverview();
    const realBody = ov.notes[0].body;
    delete ov.notes[0].body;
    let shouldFail = true;
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/notes/overview')) return Promise.resolve(structuredClone(ov));
      if (url === `/api/notes/${ov.notes[0].id}`) {
        if (shouldFail) return Promise.reject(new Error('Network offline'));
        return Promise.resolve({ note: { ...ov.notes[0], body: realBody } });
      }
      return Promise.resolve({});
    });
    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    await vi.waitFor(() => expect(win.querySelector('[data-nt-act="retry-note-body"]')).toBeTruthy());
    const ta = /** @type {HTMLTextAreaElement | null} */ (win.querySelector('textarea.nt-textarea'));
    expect(ta?.readOnly || ta?.disabled).toBe(true);
    expect(apiPut).not.toHaveBeenCalled();

    // Clicking Retry loads the real body and re-enables editing
    shouldFail = false;
    /** @type {HTMLElement} */ (win.querySelector('[data-nt-act="retry-note-body"]')).click();
    await vi.waitFor(() =>
      expect(/** @type {HTMLTextAreaElement | null} */ (win.querySelector('textarea.nt-textarea'))?.value).toBe(
        realBody
      )
    );
    expect(win.querySelector('[data-nt-act="retry-note-body"]')).toBeNull();
  });

  it('deduplicates concurrent hydration of the same note and prevents stale A from overwriting B on rapid switch', async () => {
    const ov = sampleOverview();
    const bodyA = ov.notes[0].body;
    const bodyB = ov.notes[1].body;
    delete ov.notes[0].body;
    delete ov.notes[1].body;
    /** @type {(v: any) => void} */
    let resolveA;
    let callsA = 0;
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/notes/overview')) return Promise.resolve(structuredClone(ov));
      if (url === `/api/notes/${ov.notes[0].id}`) {
        callsA += 1;
        return new Promise((r) => {
          resolveA = r;
        });
      }
      if (url === `/api/notes/${ov.notes[1].id}`) {
        return Promise.resolve({ note: { ...ov.notes[1], body: bodyB } });
      }
      return Promise.resolve({});
    });
    const openP = openNotesApp();
    // Concurrent open/overview while note A is still hydrating should reuse the same in-flight fetch
    await vi.waitFor(() => expect(callsA).toBe(1));
    const win = document.getElementById(WIN_ID);
    // Rapidly switch to note B while A is still pending
    /** @type {HTMLElement | null} */ (win.querySelector(`[data-nt-select="${ov.notes[1].id}"]`))?.click();
    await vi.waitFor(() =>
      expect(/** @type {HTMLTextAreaElement | null} */ (win.querySelector('textarea.nt-textarea'))?.value).toBe(bodyB)
    );
    // Now resolve slow A: must NOT overwrite B's editor
    resolveA({ note: { ...ov.notes[0], body: bodyA } });
    await openP;
    expect(/** @type {HTMLTextAreaElement | null} */ (win.querySelector('textarea.nt-textarea'))?.value).toBe(bodyB);
    expect(apiPut).not.toHaveBeenCalled();
  });

  it('deduplicates concurrent overview refresh while hydrating the same note', async () => {
    const ov = sampleOverview();
    const bodyA = ov.notes[0].body;
    delete ov.notes[0].body;
    /** @type {(v: any) => void} */
    let resolveA;
    let callsA = 0;
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/notes/overview')) return Promise.resolve(structuredClone(ov));
      if (url === `/api/notes/${ov.notes[0].id}`) {
        callsA += 1;
        return new Promise((r) => {
          resolveA = r;
        });
      }
      return Promise.resolve({});
    });
    const p1 = openNotesApp();
    await vi.waitFor(() => expect(callsA).toBe(1));
    // Trigger a concurrent overview refresh while note 0 is still hydrating
    const p2 = openNotesApp();
    await Promise.resolve();
    resolveA({ note: { ...ov.notes[0], body: bodyA } });
    await Promise.all([p1, p2]);
    const win = document.getElementById(WIN_ID);
    expect(callsA).toBe(1);
    expect(/** @type {HTMLTextAreaElement | null} */ (win.querySelector('textarea.nt-textarea'))?.value).toBe(bodyA);
  });

  it('renders plain and locked note inline image URLs safely and rejects unsafe URLs', () => {
    const plainUrl = '/api/notes/images/abcdef0123456789abcdef01';
    const lockedUrl = '/api/notes/locked/nb-lk_1/images/0123456789abcdef01234567';
    const md = [
      `![Plain](${plainUrl})`,
      `![Secret](${lockedUrl})`,
      '![Bad1](/api/notes/images/not-hex)',
      '![Bad2](data:image/svg+xml;base64,PHN2Zz4=)',
      '![Bad3](javascript:alert(1))',
    ].join('\n');
    const out = renderNotePreviewHtml(md, true);
    expect(out).toContain(`src="${plainUrl}?kv=sig"`);
    expect(out).toContain(`data-nt-locked-img="${lockedUrl}"`);
    expect(out).not.toContain('src="/api/notes/locked/');
    expect(out).not.toContain('not-hex');
    expect(out).not.toContain('data:image/svg');
    expect(out).not.toContain('javascript:');
  });

  it('supports Insert image (desktop + mobile), paste, drag-and-drop, strip delete, and lightbox', async () => {
    const ov = sampleOverview();
    const asset1 = {
      id: 'abcdef0123456789abcdef01',
      note_id: 'n-1',
      notebook_id: 'nb-p1',
      filename: 'diagram.webp',
      mime_type: 'image/webp',
      size_bytes: 2048,
      width: 640,
      height: 480,
      url: '/api/notes/images/abcdef0123456789abcdef01',
      markdown: '![diagram](/api/notes/images/abcdef0123456789abcdef01)',
    };
    const asset2 = {
      id: '11223344556677889900aabb',
      note_id: 'n-1',
      notebook_id: 'nb-p1',
      filename: 'paste.webp',
      mime_type: 'image/webp',
      size_bytes: 1024,
      width: 320,
      height: 240,
      url: '/api/notes/images/11223344556677889900aabb',
      markdown: '![paste](/api/notes/images/11223344556677889900aabb)',
    };
    apiGet.mockImplementation((url) => {
      if (url === '/api/notes/n-1/images') return Promise.resolve({ assets: [] });
      return Promise.resolve(structuredClone(ov));
    });
    apiPost.mockResolvedValueOnce({ asset: asset1 });
    apiPut.mockResolvedValue({ note: { ...ov.notes[0], etag: '"e2"' } });
    apiDelete.mockResolvedValue({ status: 'ok' });

    await openNotesApp();
    const win = document.getElementById(WIN_ID);
    expect(win.querySelector('.nt-fmt-bar [data-nt-act="insert-image"]')).not.toBeNull();
    expect(win.querySelector('.nt-kbd-bar [data-nt-act="insert-image"]')).not.toBeNull();

    // Click Insert image triggers hidden file input; uploading via change event inserts Markdown & strip chip
    const imgInput = /** @type {HTMLInputElement} */ (document.getElementById('nt-image-input'));
    const clickSpy = vi.spyOn(imgInput, 'click');
    win.querySelector('.nt-fmt-bar [data-nt-act="insert-image"]').click();
    expect(clickSpy).toHaveBeenCalledTimes(1);

    const pngFile = new File([new Uint8Array([137, 80, 78, 71])], 'diagram.png', { type: 'image/png' });
    Object.defineProperty(imgInput, 'files', { value: [pngFile], configurable: true });
    imgInput.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/notes/n-1/images', expect.any(FormData)));
    await vi.waitFor(() =>
      expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input')).value).toContain(
        asset1.markdown
      )
    );
    expect(win.querySelector(`[data-nt-asset-id="${asset1.id}"]`)).not.toBeNull();

    // Reject SVG and oversized (>10 MB) client-side with toast
    const svgFile = new File(['<svg/>'], 'evil.svg', { type: 'image/svg+xml' });
    Object.defineProperty(imgInput, 'files', { value: [svgFile], configurable: true });
    imgInput.dispatchEvent(new Event('change', { bubbles: true }));
    expect(showToast).toHaveBeenCalledWith('SVG images are not supported.');

    const hugeFile = { name: 'huge.png', type: 'image/png', size: 11 * 1024 * 1024 };
    Object.defineProperty(imgInput, 'files', { value: [hugeFile], configurable: true });
    imgInput.dispatchEvent(new Event('change', { bubbles: true }));
    expect(showToast).toHaveBeenCalledWith('Image must be 10 MB or smaller.');

    // Clipboard paste on #nt-editor uploads image
    apiPost.mockResolvedValueOnce({ asset: asset2 });
    const editor = document.getElementById('nt-editor');
    const pasteEv = new Event('paste', { bubbles: true, cancelable: true });
    const pasteFile = new File([new Uint8Array([1, 2, 3])], 'paste.png', { type: 'image/png' });
    Object.defineProperty(pasteEv, 'clipboardData', {
      value: { items: [{ kind: 'file', type: 'image/png', getAsFile: () => pasteFile }], files: [pasteFile] },
    });
    editor.dispatchEvent(pasteEv);
    expect(pasteEv.defaultPrevented).toBe(true);
    await vi.waitFor(() =>
      expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input')).value).toContain(
        asset2.markdown
      )
    );

    // Dragover / dragleave / drop on #nt-editor handles error rollback cleanly
    const dragOverEv = new Event('dragover', { bubbles: true, cancelable: true });
    Object.defineProperty(dragOverEv, 'dataTransfer', { value: { types: ['Files'], files: [pasteFile] } });
    editor.dispatchEvent(dragOverEv);
    expect(editor.classList.contains('is-drag-over')).toBe(true);
    editor.dispatchEvent(new Event('dragleave', { bubbles: true }));
    expect(editor.classList.contains('is-drag-over')).toBe(false);

    apiPost.mockRejectedValueOnce(new Error('Upload refused'));
    const dropEv = new Event('drop', { bubbles: true, cancelable: true });
    Object.defineProperty(dropEv, 'dataTransfer', { value: { types: ['Files'], files: [pasteFile] } });
    editor.dispatchEvent(dropEv);
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Upload refused'));
    expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input')).value).not.toContain(
      'uploading:'
    );

    // Lightbox opens from preview image & strip thumbnail, passes axe-core, and closes on Escape / button
    const prevImg = /** @type {HTMLImageElement} */ (win.querySelector('#nt-preview-pane img.nt-md-img'));
    expect(prevImg).not.toBeNull();
    prevImg.click();
    expect(document.getElementById('nt-lightbox')).not.toBeNull();
    const axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.getElementById('nt-lightbox')).toBeNull();

    // Open via strip thumb, close via close button
    win.querySelector(`[data-nt-asset-view="${asset1.id}"]`).click();
    expect(document.getElementById('nt-lightbox')).not.toBeNull();
    win.querySelector('[data-nt-act="close-lightbox"]').click();
    expect(document.getElementById('nt-lightbox')).toBeNull();

    // Delete asset from strip removes chip and strips its Markdown from the body
    win.querySelector(`[data-nt-asset-del="${asset1.id}"]`).click();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith(`/api/notes/n-1/images/${asset1.id}`));
    await vi.waitFor(() => expect(win.querySelector(`[data-nt-asset-id="${asset1.id}"]`)).toBeNull());
    expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('nt-body-input')).value).not.toContain(
      asset1.url
    );
  });
});
