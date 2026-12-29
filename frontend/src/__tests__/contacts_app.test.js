/**
 * Unit + accessibility tests for the native Contacts app (board-revamped 3-pane canvas + phone).
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const apiDownloadBlob = vi.fn();
const showToast = vi.fn();
const showDangerConfirm = vi.fn((_title, _msg, onConfirm) => onConfirm?.());
const copyText = vi.fn();
const signedUrl = vi.fn((u) => `${u}?kv=sig`);
const openCalendarApp = vi.fn();
const currentUser = vi.fn(() => ({ id: 'u1', username: 'alice', role_id: 'admin', scopes: ['*'] }));
const canOpen = vi.fn(() => true);

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete, downloadBlob: apiDownloadBlob },
}));
vi.mock('../signed-url.js', () => ({
  SHORT_URL_SECS: 600,
  signedUrl,
}));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../route-access.js', () => ({ currentUser, canOpen }));
vi.mock('../utils.js', async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, copyText };
});
vi.mock('../components/dock.js', () => ({
  applyWindowSnap: vi.fn(),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../components/calendar-app/calendar-app.js', () => ({
  openCalendarApp,
}));

function makeSampleOverview() {
  return {
    books: [
      { id: 'contacts', count: 1, can_edit: true, deleted_count: 1 },
      { id: 'household', count: 1, can_edit: true, deleted_count: 1 },
    ],
    contacts: [
      {
        name: 'ada.vcf',
        book: 'contacts',
        uid: 'ada-1',
        etag: '"e1"',
        fn: 'Ada Lovelace',
        first_name: 'Ada',
        last_name: 'Lovelace',
        nickname: 'Ada',
        org: 'Analytical Engine',
        title: 'Mathematician',
        emails: [{ type: 'work', value: 'ada@example.com' }],
        phones: [{ type: 'cell', value: '+1 555-0100' }],
        addresses: [{ type: 'home', street: '12 St James', city: 'London', region: '', postal: 'SW1', country: 'UK' }],
        urls: [
          { type: 'work', value: 'https://example.org/ada' },
          { type: 'other', value: 'javascript:alert(1)' },
        ],
        birthday: '--12-28',
        notes: 'Notes here',
        groups: ['Friends'],
        has_photo: false,
        photo_data_url: 'data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=',
        favorite: false,
      },
      {
        name: 'doc.vcf',
        book: 'household',
        uid: 'doc-1',
        etag: '"e2"',
        fn: 'Family Doctor',
        first_name: 'Family',
        last_name: 'Doctor',
        nickname: '',
        org: 'Clinic',
        title: '',
        emails: [],
        phones: [{ type: 'work', value: '555-0199' }],
        addresses: [],
        urls: [],
        birthday: '',
        notes: '',
        groups: [],
        has_photo: false,
        photo_data_url: '',
        favorite: false,
      },
    ],
    groups: [{ name: 'Friends', count: 1, editable_count: 1 }],
    upcoming_birthdays: [
      {
        name: 'ada.vcf',
        book: 'contacts',
        fn: 'Ada Lovelace',
        next_date: '2026-12-28',
        days_until: 12,
        turning_age: null,
      },
    ],
    carddav_enabled: true,
    carddav_url: '/dav/addressbooks/u-alice/',
    carddav_user: 'alice',
    me: { kind: 'adult', admin: false },
  };
}

describe('contacts-app', () => {
  let openContactsApp;
  let closeContactsApp;
  let WIN_ID;

  beforeEach(async () => {
    document.body.innerHTML = '';
    document.body.className = '';
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    apiDownloadBlob.mockReset().mockResolvedValue('contact.vcf');
    showToast.mockReset();
    showDangerConfirm.mockReset().mockImplementation((_t, _m, onConfirm) => onConfirm?.());
    currentUser.mockReset().mockReturnValue({ id: 'u1', username: 'alice', role_id: 'admin', scopes: ['*'] });
    canOpen.mockReset().mockReturnValue(true);
    copyText.mockReset();
    signedUrl.mockClear();
    openCalendarApp.mockReset();
    vi.spyOn(window, 'open').mockImplementation(() => null);
    vi.spyOn(window, 'confirm').mockImplementation(() => true);
    const mod = await import('../components/contacts-app/contacts-app.js');
    openContactsApp = mod.openContactsApp;
    closeContactsApp = mod.closeContactsApp;
    WIN_ID = mod.WIN_ID;
  });

  afterEach(() => {
    closeContactsApp?.();
    document.body.className = '';
    vi.restoreAllMocks();
  });

  it('renders 3-pane board view, sanitizes URLs/photos, preserves yearless birthdays, signs exports, and passes axe-core', async () => {
    const sampleOverview = makeSampleOverview();
    const deletedByBook = {
      contacts: [
        { id: 7, book: 'contacts', name: 'old.vcf', fn: 'Old Friend', email: 'old@example.com', deleted_at: 200 },
      ],
      household: [{ id: 9, book: 'household', name: 'hh.vcf', fn: 'Old Plumber', email: '', deleted_at: 300 }],
    };
    const dupsByBook = {
      contacts: [
        {
          book: 'contacts',
          reason: 'same_email',
          contacts: [
            { name: 'a.vcf', fn: 'Ada', emails: [{ value: 'ada@example.com' }], phones: [] },
            { name: 'b.vcf', fn: 'Ada L.', emails: [{ value: 'ada@example.com' }], phones: [] },
          ],
        },
      ],
      household: [],
    };
    apiGet.mockImplementation((url) => {
      if (url === '/api/contacts/contacts/deleted') return Promise.resolve({ items: deletedByBook.contacts });
      if (url === '/api/contacts/household/deleted') return Promise.resolve({ items: deletedByBook.household });
      if (url === '/api/contacts/contacts/duplicates') return Promise.resolve({ clusters: dupsByBook.contacts });
      if (url === '/api/contacts/household/duplicates') return Promise.resolve({ clusters: dupsByBook.household });
      return Promise.resolve(sampleOverview);
    });

    await openContactsApp();

    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win).toBeTruthy();
    expect(win.querySelector('#ct-win-title')?.textContent).toBe('Contacts');
    expect(win.querySelector('.ct-detail-name')?.textContent).toBe('Ada Lovelace');

    // Board-authentic sidebar grouping & subtitles
    const sidebar = /** @type {HTMLElement} */ (win.querySelector('#ct-sidebar'));
    expect(sidebar.textContent).toContain('Mine');
    expect(sidebar.textContent).toContain('Only you');
    expect(sidebar.textContent).toContain('Shared');
    expect(sidebar.textContent).toContain('Everyone at home');
    expect(sidebar.textContent).toContain('Favorites');
    expect(sidebar.textContent).toContain('Sync on phones');
    expect(sidebar.textContent).toContain('CardDAV settings');
    expect(sidebar.querySelector('.ct-new-btn')).toBeTruthy();

    // Alphabetical section headers & coloured semantic avatars
    const alphaHeaders = [...win.querySelectorAll('.ct-alpha-head')].map((el) => el.textContent);
    expect(alphaHeaders).toEqual(['A', 'F']);
    const avatars = [...win.querySelectorAll('.ct-row .ct-avatar')];
    expect(avatars.length).toBe(2);
    expect(avatars.every((av) => /ct-av-[0-5]/.test(av.className))).toBe(true);

    // Quick profile actions (Call + Email links, Favorite, Export vCard)
    expect(win.querySelector('.ct-detail-actions a[href="tel:+1 555-0100"]')).toBeTruthy();
    expect(win.querySelector('.ct-detail-actions a[href="mailto:ada%40example.com"]')).toBeTruthy();

    // Unsafe javascript: URL and SVG data URL must NOT render as clickable link or <img>
    expect(win.querySelector('a[href^="javascript:"]')).toBeNull();
    expect(win.querySelector('img[src*="svg"]')).toBeNull();
    expect(win.querySelector('a[href="https://example.org/ada"]')).toBeTruthy();

    // Verify axe-core reports 0 accessibility violations on default 3-pane view
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);

    // Export uses signedUrl (ADR 0025)
    win.querySelector('[data-ct-act="export"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(signedUrl).toHaveBeenCalledWith('/api/contacts/contacts/export.vcf', 600);
    expect(window.open).toHaveBeenCalledWith('/api/contacts/contacts/export.vcf?kv=sig', '_blank', 'noopener');

    // Export CSV uses signedUrl (ADR 0025)
    win.querySelector('[data-ct-act="export-csv"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(signedUrl).toHaveBeenCalledWith('/api/contacts/contacts/export.csv', 600);
    expect(window.open).toHaveBeenCalledWith('/api/contacts/contacts/export.csv?kv=sig', '_blank', 'noopener');

    // Sidebar "Sync on phones" opens the in-app CardDAV setup sheet, with button to open Calendar settings
    win.querySelector('[data-ct-nav="sync"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.textContent).toContain('Sync contacts on phones & computers');
    expect(win.textContent).toContain('/dav/addressbooks/u-alice/');
    expect(win.textContent).toContain('alice');
    const syncA11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(syncA11y.violations).toEqual([]);
    win.querySelector('[data-ct-act="open-sync-settings"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(openCalendarApp).toHaveBeenCalledWith({ view: 'settings' }));
    // Return to Ada Lovelace detail view
    win.querySelector('[data-ct-select="contacts:ada.vcf"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    // a yearless birthday reads as a day and month, not --12-28
    expect(win.textContent).toContain('December 28');
    // New contact is the one main button; Edit is a plain one on a computer
    expect(win.querySelector('[data-ct-act="edit"]')?.classList.contains('is-primary')).toBe(false);
    // the phone's More menu holds the rarer actions and closes on a click elsewhere or Escape
    const more = /** @type {HTMLDetailsElement} */ (win.querySelector('#ct-more-menu'));
    expect(more.querySelector('[data-ct-act="export-one"]')).toBeTruthy();
    expect(more.querySelector('[data-ct-act="delete"]')).toBeTruthy();
    more.open = true;
    win.querySelector('.ct-detail, #ct-detail, main')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(/** @type {HTMLDetailsElement} */ (win.querySelector('#ct-more-menu')).open).toBe(false);
    const more2 = /** @type {HTMLDetailsElement} */ (win.querySelector('#ct-more-menu'));
    more2.open = true;
    more2.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(/** @type {HTMLDetailsElement} */ (win.querySelector('#ct-more-menu')).open).toBe(false);
    // copy buttons say what they copy
    expect(win.querySelector('.ct-copy-btn')?.getAttribute('aria-label')).toMatch(/^Copy /);

    // Edit contact with yearless --12-28 birthday: saving without touching date picker preserves --12-28!
    win.querySelector('[data-ct-act="edit"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-ct-act="clear-bday"]')).toBeTruthy();
    const editA11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(editA11y.violations).toEqual([]);
    win.querySelector('[data-ct-add="addresses"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    apiPut.mockResolvedValueOnce({ contact: sampleOverview.contacts[0] });
    win.querySelector('#ct-edit-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith(
        '/api/contacts/contacts/ada.vcf',
        expect.objectContaining({ birthday: '--12-28', if_match: '"e1"' })
      )
    );

    // Delete contact
    await vi.waitFor(() => expect(win.querySelector('[data-ct-act="delete"]')).toBeTruthy());
    apiDelete.mockResolvedValueOnce({ status: 'ok' });
    win.querySelector('[data-ct-act="delete"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/contacts/contacts/ada.vcf'));

    // Upcoming birthdays view renders and jumps back to contact
    win.querySelector('[data-ct-nav="birthdays"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.textContent).toContain('Ada Lovelace');
    win.querySelector('[data-ct-jump="contacts:ada.vcf"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('.ct-detail-name')?.textContent).toBe('Ada Lovelace');

    // Recently deleted aggregates BOTH My contacts AND Household when viewing All contacts!
    win.querySelector('[data-ct-nav="deleted"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ct-restore="9"][data-ct-book="household"]')).toBeTruthy());
    expect(win.querySelector('[data-ct-restore="7"][data-ct-book="contacts"]')).toBeTruthy();
    const deletedA11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(deletedA11y.violations).toEqual([]);

    apiPost.mockImplementationOnce(() => {
      deletedByBook.household = [];
      return Promise.resolve({ status: 'ok' });
    });
    win.querySelector('[data-ct-restore="9"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/contacts/household/deleted/9/restore', {}));

    // Purge remaining deleted item
    apiDelete.mockImplementationOnce(() => {
      deletedByBook.contacts = [];
      return Promise.resolve({ status: 'ok', removed: 1 });
    });
    await vi.waitFor(() => {
      expect(win.querySelector('[data-ct-restore="9"]')).toBeNull();
      expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-ct-purge="7"]')).disabled).toBe(false);
    });
    win.querySelector('[data-ct-purge="7"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/contacts/contacts/deleted/7'));

    // Duplicates -> calm inline card + merge flow + axe-core 0 violations
    win.querySelector('[data-ct-nav="duplicates"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ct-merge-a="a.vcf"]')).toBeTruthy());
    expect(win.textContent).toContain('Same email address');
    const dupA11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(dupA11y.violations).toEqual([]);

    apiPost.mockImplementationOnce(() => {
      dupsByBook.contacts = [];
      return Promise.resolve({ contact: { name: 'a.vcf', book: 'contacts', fn: 'Ada' } });
    });
    win.querySelector('[data-ct-merge-a="a.vcf"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/contacts/contacts/merge', {
        primary_name: 'a.vcf',
        secondary_name: 'b.vcf',
      })
    );
  });

  it('supports favorites, last-name sorting, single-contact vCard export, and phone list-to-page navigation', async () => {
    document.body.classList.add('phone-shell');
    const sampleOverview = makeSampleOverview();
    apiGet.mockResolvedValue(sampleOverview);

    const createObjUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-vcf');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    await openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const shell = /** @type {HTMLElement} */ (win.querySelector('#ct-shell'));

    // Phone starts on the list page (not cramped split)
    expect(shell.classList.contains('is-phone-detail')).toBe(false);

    // Toggle last-name sort: Doctor (D) sorts before Lovelace (L)
    win.querySelector('[data-ct-sort="toggle"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const sortedNames = [...win.querySelectorAll('.ct-row-name')].map((el) => el.textContent);
    expect(sortedNames).toEqual(['Family Doctor', 'Ada Lovelace']);
    const sortedLetters = [...win.querySelectorAll('.ct-alpha-head')].map((el) => el.textContent);
    expect(sortedLetters).toEqual(['D', 'L']);

    // Tapping a contact enters the full-page detail view
    win.querySelector('[data-ct-select="contacts:ada.vcf"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(shell.classList.contains('is-phone-detail')).toBe(true);
    expect(win.querySelector('.ct-detail-name')?.textContent).toBe('Ada Lovelace');

    // Star as favorite -> optimistic update + PUT /favorite API call (zero localStorage!)
    apiPut.mockResolvedValueOnce({ book: 'contacts', name: 'ada.vcf', favorite: true });
    const favBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ct-act="favorite"]'));
    expect(favBtn.getAttribute('aria-pressed')).toBe('false');
    favBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-ct-act="favorite"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(win.querySelector('.ct-row.is-active .ct-star-mark')).toBeTruthy();
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/contacts/contacts/ada.vcf/favorite', { favorite: true })
    );

    // Single-contact vCard export routes losslessly through /api/contacts/export-selected?raw=1 via api.downloadBlob
    win.querySelector('[data-ct-act="export-one"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiDownloadBlob).toHaveBeenCalledWith(
        '/api/contacts/export-selected?raw=1',
        'ada-lovelace.vcf',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ items: [{ book: 'contacts', name: 'ada.vcf' }] }),
        })
      )
    );
    expect(createObjUrl).not.toHaveBeenCalled();
    expect(anchorClick).not.toHaveBeenCalled();

    // Escape closes the Import/Export menu when open
    const ioMenu = /** @type {HTMLDetailsElement} */ (win.querySelector('#ct-io-menu'));
    ioMenu.open = true;
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(ioMenu.open).toBe(false);

    // Phone Back button returns cleanly to the list page
    win.querySelector('[data-ct-act="phone-back"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(shell.classList.contains('is-phone-detail')).toBe(false);

    // Phone sidebar drawer opens via menu button and closes via Escape
    win.querySelector('[data-ct-act="open-nav"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(shell.classList.contains('is-nav-open')).toBe(true);
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(shell.classList.contains('is-nav-open')).toBe(false);

    // Filter to Favorites shows only starred contact
    win.querySelector('[data-ct-nav="favorites"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const favNames = [...win.querySelectorAll('.ct-row-name')].map((el) => el.textContent);
    expect(favNames).toEqual(['Ada Lovelace']);

    // Verify axe-core passes in phone shell mode
    const phoneA11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(phoneA11y.violations).toEqual([]);
  });

  it('disables edit/delete controls for kids on read-only Household contacts', async () => {
    apiGet.mockResolvedValue({
      books: [
        { id: 'contacts', count: 0, can_edit: true, deleted_count: 0 },
        { id: 'household', count: 1, can_edit: false, deleted_count: 0 },
      ],
      contacts: [
        {
          name: 'doc.vcf',
          book: 'household',
          fn: 'Family Doctor',
          emails: [],
          phones: [{ type: 'work', value: '555-0199' }],
          addresses: [],
          urls: [],
          groups: [],
        },
      ],
      groups: [],
      upcoming_birthdays: [],
      carddav_enabled: false,
      me: { kind: 'kid', admin: false },
    });
    await openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-ct-act="edit"]')).disabled).toBe(true);
    expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-ct-act="delete"]')).disabled).toBe(true);
  });

  it('supports photo upload/remove, group chip picker, sidebar group rename/delete, and CSV import routing', async () => {
    const sampleOverview = makeSampleOverview();
    sampleOverview.contacts[0].has_photo = true;
    sampleOverview.contacts[0].photo_data_url = 'data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/';
    apiGet.mockResolvedValue(sampleOverview);

    await openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Edit contact -> remove photo + add new group chip -> submit sends photo_action: 'remove' and updated groups
    win.querySelector('[data-ct-act="edit"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-ct-act="pick-photo"]')).toBeTruthy();
    const rmPhotoBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ct-act="remove-photo"]'));
    expect(rmPhotoBtn.disabled).toBe(false);
    rmPhotoBtn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-ct-act="remove-photo"]')).disabled).toBe(true);

    // Add a new group via inline chip input
    const grpInput = /** @type {HTMLInputElement} */ (win.querySelector('#ct-f-group-add'));
    grpInput.value = 'Pioneers';
    win.querySelector('[data-ct-act="add-draft-group"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-ct-draft-group="Pioneers"]')?.getAttribute('aria-pressed')).toBe('true');

    apiPut.mockResolvedValueOnce({ contact: sampleOverview.contacts[0] });
    win.querySelector('#ct-edit-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith(
        '/api/contacts/contacts/ada.vcf',
        expect.objectContaining({
          photo_action: 'remove',
          photo_data_url: '',
          groups: ['Friends', 'Pioneers'],
        })
      )
    );

    // Sidebar group rename & delete
    win.querySelector('[data-ct-group-rename="Friends"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const renInput = /** @type {HTMLInputElement} */ (win.querySelector('#ct-group-rename-input'));
    expect(renInput).toBeTruthy();
    renInput.value = 'Close Friends';
    apiPost.mockResolvedValueOnce({ status: 'ok', updated: 1 });
    win.querySelector('#ct-group-rename-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/contacts/groups/rename', {
        old_name: 'Friends',
        new_name: 'Close Friends',
      })
    );
    await vi.waitFor(() =>
      expect(
        /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ct-group-delete="Friends"]'))?.disabled
      ).toBe(false)
    );

    apiPost.mockResolvedValueOnce({ status: 'ok', updated: 1 });
    win.querySelector('[data-ct-group-delete="Friends"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/contacts/groups/delete', { name: 'Friends' }));
    await vi.waitFor(() =>
      expect(
        /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ct-group-delete="Friends"]'))?.disabled
      ).toBe(false)
    );

    // CSV file routed to /import-csv
    const fileInput = /** @type {HTMLInputElement} */ (win.querySelector('#ct-import-file'));
    expect(fileInput.accept).toContain('.csv');
    const csvFile = { name: 'google.csv', type: 'text/csv', text: () => Promise.resolve('Name,Email\nGrace,g@e.co\n') };
    Object.defineProperty(fileInput, 'files', { value: [csvFile], configurable: true });
    apiPost.mockResolvedValueOnce({ imported: 1, skipped: 0, errors: 0, format: 'google' });
    fileInput.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/contacts/contacts/import-csv',
        expect.objectContaining({ csv: 'Name,Email\nGrace,g@e.co\n' })
      )
    );
  });

  it('supports bulk multi-select, Shift+click range select, batch actions, single copy/move, and axe-core', async () => {
    const sampleOverview = makeSampleOverview();
    sampleOverview.contacts.push({
      name: 'grace.vcf',
      book: 'contacts',
      uid: 'grace-1',
      etag: '"e3"',
      fn: 'Grace Hopper',
      first_name: 'Grace',
      last_name: 'Hopper',
      nickname: '',
      org: 'Navy',
      title: '',
      emails: [{ type: 'work', value: 'grace@example.org' }],
      phones: [],
      addresses: [],
      urls: [],
      birthday: '',
      notes: '',
      groups: [],
      has_photo: false,
      photo_data_url: '',
      favorite: false,
    });
    apiGet.mockResolvedValue(sampleOverview);

    const createObjUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:bulk-vcf');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    await openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Single-contact Copy to Household in detail view
    apiPost.mockResolvedValueOnce({ status: 'ok', succeeded: 1, created: [{ book: 'household', name: 'new.vcf' }] });
    win.querySelector('[data-ct-act="copy-other-book"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/contacts/bulk', {
        action: 'copy_to_book',
        items: [{ book: 'contacts', name: 'ada.vcf' }],
        target_book: 'household',
      })
    );

    // Enter Select mode -> Shift+click range selects Ada..Grace (all 3 rows!)
    win.querySelector('[data-ct-chip="select-mode"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ct-bulk-bar')?.hasAttribute('hidden')).toBe(false);
    win.querySelector('[data-ct-check="contacts:ada.vcf"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    win
      .querySelector('[data-ct-check="contacts:grace.vcf"]')
      ?.dispatchEvent(new MouseEvent('click', { bubbles: true, shiftKey: true }));
    expect(win.querySelector('.ct-bulk-count')?.textContent).toBe('3 selected');

    // Verify 0 axe-core violations in Select mode (no nested interactive checkbox inside button!)
    const selA11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(selA11y.violations).toEqual([]);

    // Bulk export selected
    apiPost.mockResolvedValueOnce({ vcf: 'BEGIN:VCARD\r\nEND:VCARD\r\n', filename: 'selected-contacts.vcf', count: 3 });
    win.querySelector('[data-ct-bulk="export"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/contacts/export-selected', expect.anything()));
    expect(createObjUrl).toHaveBeenCalled();

    // Bulk add group
    win.querySelector('[data-ct-bulk="panel-group"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const gInp = /** @type {HTMLInputElement} */ (win.querySelector('#ct-bulk-group-input'));
    gInp.value = 'Team';
    apiPost.mockResolvedValueOnce({ status: 'ok', succeeded: 3 });
    win.querySelector('[data-ct-bulk="add-group"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/contacts/bulk',
        expect.objectContaining({ action: 'add_group', group: 'Team' })
      )
    );
    await vi.waitFor(() =>
      expect(/** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ct-bulk="delete"]'))?.disabled).toBe(
        false
      )
    );

    // Bulk delete
    apiPost.mockResolvedValueOnce({ status: 'ok', succeeded: 3 });
    win.querySelector('[data-ct-bulk="delete"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/contacts/bulk', expect.objectContaining({ action: 'delete' }))
    );
  });

  it('supports A-Z rail (>=15 contacts), keyboard shortcuts, birthday range + Calendar bridge, and duplicates swap/merge-all', async () => {
    const manyContacts = Array.from({ length: 16 }, (_, idx) => {
      const letter = String.fromCharCode(65 + idx);
      return {
        name: `c${idx}.vcf`,
        book: 'contacts',
        uid: `u-${idx}`,
        etag: `"e${idx}"`,
        fn: `${letter} Contact`,
        first_name: letter,
        last_name: 'Contact',
        nickname: '',
        org: '',
        title: '',
        emails: [{ type: 'home', value: `${letter.toLowerCase()}@example.com` }],
        phones: [],
        addresses: [],
        urls: [],
        birthday: idx === 0 ? '1990-12-28' : '',
        notes: '',
        groups: [],
        has_photo: false,
        photo_data_url: '',
        favorite: false,
      };
    });
    const ov = {
      books: [
        { id: 'contacts', count: 16, can_edit: true, deleted_count: 0 },
        { id: 'household', count: 0, can_edit: true, deleted_count: 0 },
      ],
      contacts: manyContacts,
      groups: [],
      upcoming_birthdays: [
        { name: 'c0.vcf', book: 'contacts', fn: 'A Contact', next_date: '2026-12-28', days_until: 12, turning_age: 36 },
      ],
      carddav_enabled: true,
      carddav_url: '/dav/addressbooks/u-alice/',
      carddav_user: 'alice',
      me: { kind: 'adult', admin: false },
    };
    const dups = [
      {
        book: 'contacts',
        reason: 'same_name',
        contacts: [
          { name: 'c0.vcf', fn: 'A Contact', emails: [{ value: 'a@example.com' }], phones: [] },
          { name: 'c1.vcf', fn: 'B Contact', emails: [{ value: 'b@example.com' }], phones: [] },
        ],
      },
    ];
    apiGet.mockImplementation((url) => {
      if (url === '/api/contacts/contacts/duplicates') return Promise.resolve({ clusters: dups });
      if (url === '/api/contacts/household/duplicates') return Promise.resolve({ clusters: [] });
      return Promise.resolve(ov);
    });

    await openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // A-Z rail is visible with >=15 contacts; 'A' enabled, 'Z' disabled with title
    const rail = /** @type {HTMLElement} */ (win.querySelector('#ct-az-rail'));
    expect(rail.hidden).toBe(false);
    const btnA = /** @type {HTMLButtonElement} */ (rail.querySelector('[data-ct-az="A"]'));
    const btnZ = /** @type {HTMLButtonElement} */ (rail.querySelector('[data-ct-az="Z"]'));
    expect(btnA.disabled).toBe(false);
    expect(btnZ.disabled).toBe(true);
    expect(btnZ.title).toContain('Z');

    // Keyboard navigation: j moves down to B Contact, s stars B Contact, / focuses search
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }));
    expect(win.querySelector('.ct-detail-name')?.textContent).toBe('B Contact');
    apiPut.mockResolvedValueOnce({ book: 'contacts', name: 'c1.vcf', favorite: true });
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 's', bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/contacts/contacts/c1.vcf/favorite', { favorite: true })
    );
    win.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
    expect(document.activeElement?.id).toBe('ct-search');

    // Birthdays view: range chip 366 reloads with bday_days=366, Open in Calendar calls openCalendarApp({ day })
    win.querySelector('[data-ct-nav="birthdays"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    win.querySelector('[data-ct-bday-days="366"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith('/api/contacts/overview?bday_days=366'));
    win.querySelector('[data-ct-open-cal="2026-12-28"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(openCalendarApp).toHaveBeenCalledWith({ day: '2026-12-28' }));

    // Duplicates view: Swap primary flips order, then Merge all sends swapped primary/secondary
    win.querySelector('[data-ct-nav="duplicates"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ct-swap-dup="0:1"]')).toBeTruthy());
    win.querySelector('[data-ct-swap-dup="0:1"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-ct-merge-a]')?.getAttribute('data-ct-merge-a')).toBe('c1.vcf');

    apiPost.mockResolvedValueOnce({ contact: { name: 'c1.vcf', book: 'contacts', fn: 'B Contact' } });
    win.querySelector('[data-ct-act="merge-all"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/contacts/contacts/merge', {
        primary_name: 'c1.vcf',
        secondary_name: 'c0.vcf',
      })
    );
  });

  it('center-crops uploaded photos via resizePhotoToDataUrl and gates .mobileconfig download on HTTPS + sync on', async () => {
    const mod = await import('../components/contacts-app/contacts-app.js');
    const drawImage = vi.fn();
    const toDataURL = vi.fn(() => 'data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ==');
    const origCreate = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation((tag) => {
      if (tag === 'canvas') {
        return /** @type {any} */ ({
          width: 0,
          height: 0,
          getContext: () => ({ drawImage }),
          toDataURL,
        });
      }
      return origCreate(tag);
    });
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-photo');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const OrigImage = globalThis.Image;
    class MockImage {
      constructor() {
        this.naturalWidth = 400;
        this.naturalHeight = 200;
      }
      set src(_v) {
        queueMicrotask(() => this.onload?.());
      }
    }
    vi.stubGlobal('Image', MockImage);
    try {
      const out = await mod.resizePhotoToDataUrl(new Blob(['x'], { type: 'image/png' }));
      expect(out).toBe('data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ==');
      // Center-cropped 200x200 square from 400x200 starting at sx=100, sy=0
      expect(drawImage).toHaveBeenCalledWith(expect.anything(), 100, 0, 200, 200, 0, 0, 256, 256);
      expect(toDataURL).toHaveBeenCalledWith('image/jpeg', 0.82);
    } finally {
      vi.stubGlobal('Image', OrigImage);
    }

    // In jsdom default http:// origin, .mobileconfig download button is disabled with an explanatory title
    apiGet.mockResolvedValue(makeSampleOverview());
    await openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    win.querySelector('[data-ct-nav="sync"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const profileBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ct-act="download-mobileconfig"]'));
    expect(profileBtn.disabled).toBe(true);
    expect(profileBtn.title).toContain('HTTPS');
  });

  it('rejects >10 MB & SVG photos, re-enables buttons after delete/import, preserves Merge-all errors, and shows Clear when filtered empty', async () => {
    const mod = await import('../components/contacts-app/contacts-app.js');
    const hugeBlob = /** @type {any} */ ({ size: 11 * 1024 * 1024, type: 'image/jpeg' });
    await expect(mod.resizePhotoToDataUrl(hugeBlob)).rejects.toThrow(/10 MB/);
    const svgBlob = /** @type {any} */ ({ size: 128, type: 'image/svg+xml' });
    await expect(mod.resizePhotoToDataUrl(svgBlob)).rejects.toThrow(/SVG/);

    const sampleOverview = makeSampleOverview();
    const dups = [
      {
        book: 'contacts',
        reason: 'same_email',
        contacts: [
          { name: 'ada.vcf', fn: 'Ada', emails: [{ value: 'ada@example.com' }], phones: [] },
          { name: 'ada2.vcf', fn: 'Ada 2', emails: [{ value: 'ada@example.com' }], phones: [] },
        ],
      },
    ];
    apiGet.mockImplementation((url) => {
      if (url === '/api/contacts/contacts/duplicates') return Promise.resolve({ clusters: dups });
      if (url === '/api/contacts/household/duplicates') return Promise.resolve({ clusters: [] });
      return Promise.resolve(sampleOverview);
    });

    await openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // >10 MB photo in editor shows error banner without touching canvas
    win.querySelector('[data-ct-act="edit"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const photoInput = /** @type {HTMLInputElement} */ (win.querySelector('#ct-photo-file'));
    Object.defineProperty(photoInput, 'files', { value: [hugeBlob], configurable: true });
    photoInput.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.ct-banner')?.textContent).toContain('JPEG, PNG, WebP, or GIF'));
    win.querySelector('[data-ct-act="cancel-edit"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    // Single delete re-enables delete/action buttons on the remaining selected contact after completion
    apiDelete.mockResolvedValueOnce({ status: 'ok' });
    win.querySelector('[data-ct-act="delete"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/contacts/contacts/ada.vcf'));
    await vi.waitFor(() =>
      expect(/** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ct-act="delete"]'))?.disabled).toBe(
        false
      )
    );

    // Import re-enables buttons after completion
    const fileInput = /** @type {HTMLInputElement} */ (win.querySelector('#ct-import-file'));
    const csvFile = { name: 'c.csv', type: 'text/csv', text: () => Promise.resolve('Name,Email\nBob,b@e.co\n') };
    Object.defineProperty(fileInput, 'files', { value: [csvFile], configurable: true });
    apiPost.mockResolvedValueOnce({ imported: 1, skipped: 0, errors: 0, format: 'generic' });
    fileInput.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/contacts/contacts/import-csv', expect.anything())
    );
    await vi.waitFor(() =>
      expect(/** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ct-act="delete"]'))?.disabled).toBe(
        false
      )
    );

    // Bulk bar shows "Clear" when contacts are selected but search filters list to empty
    win.querySelector('[data-ct-chip="select-mode"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    win.querySelector('[data-ct-check="contacts:ada.vcf"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const searchEl = /** @type {HTMLInputElement} */ (win.querySelector('#ct-search'));
    searchEl.value = 'zzzz-no-match';
    searchEl.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ct-bulk="toggle-all"]')?.textContent).toBe('Clear'));
    win.querySelector('[data-ct-bulk="toggle-all"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('.ct-bulk-count')?.textContent).toBe('0 selected');

    // Merge all error banner is preserved even after loadOverview() + loadDuplicates() reload
    win.querySelector('[data-ct-nav="duplicates"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ct-act="merge-all"]')).toBeTruthy());
    apiPost.mockRejectedValueOnce(new Error('Conflict during merge'));
    win.querySelector('[data-ct-act="merge-all"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.ct-banner')?.textContent).toContain('Conflict during merge'));
    expect(/** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ct-act="merge-all"]'))?.disabled).toBe(
      false
    );
  });

  it('guards openContactsApp when unsigned/unauthorized, registers dock onClose, matches digit queries, and supports inline phone password + importPath', async () => {
    currentUser.mockReturnValueOnce(null);
    await openContactsApp();
    expect(document.getElementById(WIN_ID)).toBeNull();

    const dockMock = {
      windows: /** @type {Record<string, any>} */ ({}),
      register: vi.fn((id, el) => {
        dockMock.windows[id] = { el };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn(),
    };
    /** @type {any} */ (window).DockManager = dockMock;

    apiGet.mockImplementation((url) => {
      if (url === '/api/calendar/phones') {
        return Promise.resolve({ on: true, contacts: true, user: 'alice', passwords: [] });
      }
      return Promise.resolve(makeSampleOverview());
    });
    apiPost.mockImplementation((url) => {
      if (url === '/api/contacts/contacts/import-file') {
        return Promise.resolve({ imported: 2, skipped: 0, errors: 0, truncated: true, total_found: 505 });
      }
      if (url === '/api/calendar/phones') {
        return Promise.resolve({ password: 'secret-phone-pw', item: { id: 'p1', name: 'Pixel' } });
      }
      return Promise.resolve({});
    });

    await openContactsApp({ importPath: '/mnt/user/Documents/friends.vcf' });
    expect(dockMock.windows.contacts.onClose).toBe(closeContactsApp);
    expect(apiPost).toHaveBeenCalledWith(
      '/api/contacts/contacts/import-file',
      expect.objectContaining({ path: '/mnt/user/Documents/friends.vcf' })
    );

    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    // Truncated import banner + 1-click Review duplicates CTA
    expect(win.querySelector('[data-ct-act="review-import-dups"]')).toBeTruthy();

    // Unformatted digit search matches formatted phone number
    const searchEl = /** @type {HTMLInputElement} */ (win.querySelector('#ct-search'));
    searchEl.value = '5550100';
    searchEl.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelectorAll('#ct-list .ct-row').length).toBeGreaterThanOrEqual(1));

    // Sync view inline Make phone password
    win.querySelector('[data-ct-nav="sync"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith('/api/calendar/phones'));
    win.querySelector('[data-ct-act="phone-pass-add"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const form = /** @type {HTMLFormElement | null} */ (win.querySelector('#ct-phone-pass-form'));
    expect(form).toBeTruthy();
    /** @type {HTMLInputElement} */ (form.querySelector('input[name="name"]')).value = 'Pixel';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/calendar/phones', { name: 'Pixel' }));
    await vi.waitFor(() => expect(win.textContent).toContain('secret-phone-pw'));
    delete (/** @type {any} */ (window).DockManager);
  });

  it('renders binary photo_url with size buckets (96/256) when inline photo_data_url is omitted', async () => {
    const ov = makeSampleOverview();
    ov.contacts[0].has_photo = true;
    delete ov.contacts[0].photo_data_url;
    ov.contacts[0].photo_url = '/api/contacts/contacts/ada.vcf/photo?v=abc123';
    apiGet.mockResolvedValue(ov);
    await openContactsApp();
    const win = document.getElementById(WIN_ID);
    const listImg = win.querySelector('.ct-row .ct-avatar img');
    expect(listImg?.getAttribute('src')).toBe('/api/contacts/contacts/ada.vcf/photo?v=abc123&s=96?kv=sig');
    const detailImg = win.querySelector('.ct-detail-head .ct-avatar img');
    expect(detailImg?.getAttribute('src')).toBe('/api/contacts/contacts/ada.vcf/photo?v=abc123&s=256?kv=sig');
  });

  it('renders Open in Maps link, inline Copied feedback, and local QR vCard share card', async () => {
    const ov = makeSampleOverview();
    ov.contacts[0].addresses = [
      { type: 'home', street: '42 Maple St', city: 'Portland', region: 'OR', postal: '97201', country: 'US' },
    ];
    apiGet.mockResolvedValue(ov);
    await openContactsApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    const mapLink = /** @type {HTMLAnchorElement | null} */ (win.querySelector('.ct-map-link'));
    expect(mapLink).toBeTruthy();
    expect(mapLink?.getAttribute('href')).toContain('https://www.openstreetmap.org/search?query=');
    expect(mapLink?.getAttribute('href')).toContain('42%20Maple%20St');
    expect(mapLink?.getAttribute('rel')).toBe('noopener noreferrer');

    const copyBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('.ct-copy-btn'));
    expect(copyBtn).toBeTruthy();
    copyBtn?.click();
    await vi.waitFor(() => expect(copyBtn?.classList.contains('is-copied')).toBe(true));
    expect(copyBtn?.querySelector('span')?.textContent).toBe('Copied');

    const qrBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ct-act="toggle-qr"]'));
    expect(qrBtn).toBeTruthy();
    qrBtn?.click();
    expect(win.querySelector('.ct-vcard-qr-card')).toBeTruthy();
    expect(win.querySelector('[data-ct-vcard-qr]')).toBeTruthy();

    win.querySelector('[data-ct-act="close-qr"]')?.click();
    expect(win.querySelector('.ct-vcard-qr-card')).toBeNull();
  });
});
