/**
 * Papers › From e-mail (later-papers): the tab, its mailbox list and form, the paused banner and the
 * "Came by e-mail" box on a paper. The server is mocked; tests/test_papers_mail.py tries a real IMAP talk.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const showToast = vi.fn();
const showDangerConfirm = vi.fn();

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete, request: vi.fn() },
}));
vi.mock('../signed-url.js', () => ({ SHORT_URL_SECS: 600, signedUrl: (u) => u }));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../route-access.js', () => ({
  canOpen: () => true,
  currentUser: () => ({ id: 'u-sam', username: 'sam', role_id: 'share_user', scopes: [] }),
}));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap: vi.fn(),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));

const PAPER = {
  id: 'ppr-1',
  owner_id: 'u-sam',
  scope: 'personal',
  status: 'inbox',
  title: 'Water bill',
  original_filename: 'bill.pdf',
  display_path: 'Inbox/bill.pdf',
  suggested_path: 'Papers/2026/Utilities/bill.pdf',
  mime_type: 'application/pdf',
  size_bytes: 2048,
  sender: 'City Water',
  doc_date: '2026-12-01',
  category: 'Utilities',
  tags: [],
  confidence: 0.6,
  is_pdf: true,
  can_edit: true,
};

const BOX = {
  id: 'mb-1',
  host: 'imap.example.com',
  port: 993,
  security: 'tls',
  username: 'sam@example.com',
  has_password: true,
  folder: 'INBOX',
  folder_name: 'INBOX',
  after: 'read',
  every_min: 15,
  max_mb: 20,
  paused: true,
  fails: 5,
  problem: 'signin',
  last_check_at: 1766400000,
  taken: 4,
  last_taken: 0,
};

const LIMITS = { max_mailboxes: 3, every_choices: [5, 15, 30, 60], size_choices: [5, 10, 20, 25], pause_after: 5 };

function listAnswer(overrides = {}) {
  return {
    items: [PAPER],
    counts: { all: 1, inbox: 1, filed: 0, expiring: 0 },
    categories: ['Utilities'],
    all_categories: ['Utilities'],
    settings: { auto_file_enabled: false, default_scope: 'personal', can_write_household: true },
    mail_paused: 0,
    ...overrides,
  };
}

describe('Papers › From e-mail', () => {
  let papers;

  beforeEach(async () => {
    vi.resetModules();
    document.body.innerHTML = '';
    for (const f of [apiGet, apiPost, apiPut, apiDelete, showToast, showDangerConfirm]) f.mockReset();
    /** @type {any} */ (window).DockManager = {
      windows: {},
      register: vi.fn(),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn(),
    };
    papers = await import('../components/papers-app/papers-app.js');
  });

  afterEach(() => {
    papers?.closePapersApp?.();
    delete (/** @type {any} */ (window).DockManager);
  });

  it('shows where a paper came from and a banner when a mailbox paused', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(listAnswer({ mail_paused: 1 }));
      if (url === '/api/papers/ppr-1')
        return Promise.resolve({
          paper: { ...PAPER, mail: { from: 'billing@example.com', subject: 'Your December bill', date: '2026-12-01' } },
        });
      return Promise.resolve({});
    });
    await papers.openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(papers.WIN_ID));
    await vi.waitFor(() => expect(win.textContent).toContain('Came by e-mail'));
    expect(win.textContent).toContain('Your December bill');
    expect(win.textContent).toContain('billing@example.com');
    const banner = /** @type {HTMLElement} */ (win.querySelector('.ppr-banner-slot [data-ppr-tab="mail"]'));
    expect(banner).not.toBeNull();
    expect(win.querySelector('.ppr-sidebar [data-ppr-tab="mail"]')).not.toBeNull();
  });

  it('opens From e-mail: the paused mailbox, its warning, Check now and the saved password never shown', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(listAnswer());
      if (url === '/api/papers/mail/accounts') return Promise.resolve({ mailboxes: [BOX], allowed: true, ...LIMITS });
      return Promise.resolve({ paper: PAPER });
    });
    apiPost.mockResolvedValue({ taken: 0, skipped: 0, found: 0 });
    await papers.openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(papers.WIN_ID));
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-tab="mail"]')).click();
    await vi.waitFor(() => expect(win.querySelector('[data-pml-select="mb-1"]')).not.toBeNull());
    expect(win.querySelector('#ppr-view-title')?.textContent).toContain('From e-mail');
    expect(win.querySelector('#ppr-head-count')?.textContent).toContain('Mailboxes: 1');
    expect(win.querySelector('.ppr-badge.is-warn')?.textContent).toContain('Paused');
    const status = /** @type {HTMLElement} */ (win.querySelector('.pml-status'));
    expect(status.classList.contains('is-warn')).toBe(true);
    expect(status.getAttribute('role')).toBe('alert');
    expect(status.textContent).toContain('The sign-in was refused');
    const pass = /** @type {HTMLInputElement} */ (win.querySelector('#pml-pass'));
    expect(pass.type).toBe('password');
    expect(pass.value).toBe('');
    expect(pass.placeholder).toContain('Saved');
    expect(win.textContent).toContain('app password');
    expect(win.textContent).toContain('never deletes mail');

    /** @type {HTMLButtonElement} */ (win.querySelector('[data-pml-act="check"]')).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/papers/mail/accounts/mb-1/check', {}));

    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('adds a mailbox: guesses the server, lists folders, sends the form and keeps typed words on an error', async () => {
    let boxes = [];
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(listAnswer());
      if (url === '/api/papers/mail/accounts') return Promise.resolve({ mailboxes: boxes, allowed: true, ...LIMITS });
      return Promise.resolve({ paper: PAPER });
    });
    await papers.openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(papers.WIN_ID));
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-tab="mail"]')).click();
    await vi.waitFor(() => expect(win.querySelector('#pml-form')).not.toBeNull());
    expect(win.textContent).toContain('No mailbox yet');

    const user = /** @type {HTMLInputElement} */ (win.querySelector('#pml-user'));
    user.value = 'sam@gmail.com';
    user.dispatchEvent(new Event('input', { bubbles: true }));
    expect(/** @type {HTMLInputElement} */ (win.querySelector('#pml-host')).value).toBe('imap.gmail.com');
    /** @type {HTMLInputElement} */ (win.querySelector('#pml-pass')).value = 'app-pass-1234';
    const sec = /** @type {HTMLSelectElement} */ (win.querySelector('#pml-security'));
    sec.value = 'starttls';
    sec.dispatchEvent(new Event('change', { bubbles: true }));
    expect(/** @type {HTMLInputElement} */ (win.querySelector('#pml-port')).value).toBe('143');
    sec.value = 'tls';
    sec.dispatchEvent(new Event('change', { bubbles: true }));

    apiPost.mockResolvedValueOnce({
      folders: [
        { folder: 'INBOX', name: 'INBOX' },
        { folder: 'Entw&APw-rfe', name: 'Entwürfe' },
      ],
    });
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-pml-act="folders"]')).click();
    await vi.waitFor(() => expect(win.querySelectorAll('#pml-folder option').length).toBe(2));
    expect(apiPost.mock.calls[0][0]).toBe('/api/papers/mail/folders');
    expect(apiPost.mock.calls[0][1]).toMatchObject({
      username: 'sam@gmail.com',
      password: 'app-pass-1234',
      mailbox_id: '',
    });
    // the typed password is still there after the redraw
    expect(/** @type {HTMLInputElement} */ (win.querySelector('#pml-pass')).value).toBe('app-pass-1234');

    /** @type {HTMLSelectElement} */ (win.querySelector('#pml-folder')).value = 'Entw&APw-rfe';
    /** @type {HTMLInputElement} */ (win.querySelector('#pml-after-move')).checked = true;

    const err = Object.assign(new Error('refused'), { status: 400, body: { error: 'mail_signin' } });
    apiPost.mockRejectedValueOnce(err);
    /** @type {HTMLFormElement} */ (win.querySelector('#pml-form')).dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    );
    await vi.waitFor(() => expect(win.querySelector('.pml-error')?.textContent).toContain('refused the sign-in'));
    expect(/** @type {HTMLInputElement} */ (win.querySelector('#pml-user')).value).toBe('sam@gmail.com');

    boxes = [{ ...BOX, id: 'mb-2', paused: false, fails: 0, problem: '', last_check_at: 0, username: 'sam@gmail.com' }];
    apiPost.mockResolvedValueOnce({ mailbox: boxes[0] });
    /** @type {HTMLFormElement} */ (win.querySelector('#pml-form')).dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    );
    await vi.waitFor(() => expect(win.querySelector('[data-pml-select="mb-2"]')).not.toBeNull());
    const sent = apiPost.mock.calls.at(-1);
    expect(sent[0]).toBe('/api/papers/mail/accounts');
    expect(sent[1]).toMatchObject({
      username: 'sam@gmail.com',
      host: 'imap.gmail.com',
      password: 'app-pass-1234',
      folder: 'Entw&APw-rfe',
      after: 'move',
      security: 'tls',
      port: 993,
      every_min: 15,
      max_mb: 20,
    });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Mailbox added'), 'success');
  });

  it('changes and removes a mailbox; a password left empty is not sent', async () => {
    const box = { ...BOX, paused: false, fails: 0, problem: '', last_taken: 2 };
    let boxes = [box];
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(listAnswer());
      if (url === '/api/papers/mail/accounts') return Promise.resolve({ mailboxes: boxes, allowed: true, ...LIMITS });
      return Promise.resolve({ paper: PAPER });
    });
    apiPut.mockResolvedValue({ mailbox: box });
    apiDelete.mockResolvedValue({ ok: true });
    showDangerConfirm.mockImplementation((_t, _m, ok) => ok());
    await papers.openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(papers.WIN_ID));
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-tab="mail"]')).click();
    await vi.waitFor(() => expect(win.querySelector('[data-pml-select="mb-1"]')).not.toBeNull());
    expect(win.querySelector('.ppr-badge.is-ok')?.textContent).toContain('Taking in');
    expect(win.querySelector('.pml-status')?.textContent).toContain('papers taken: 2');

    /** @type {HTMLSelectElement} */ (win.querySelector('#pml-every')).value = '60';
    /** @type {HTMLFormElement} */ (win.querySelector('#pml-form')).dispatchEvent(
      new Event('submit', { bubbles: true, cancelable: true })
    );
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalled());
    expect(apiPut.mock.calls[0][0]).toBe('/api/papers/mail/accounts/mb-1');
    expect(apiPut.mock.calls[0][1].every_min).toBe(60);
    expect('password' in apiPut.mock.calls[0][1]).toBe(false);

    await vi.waitFor(() =>
      expect(/** @type {HTMLButtonElement} */ (win.querySelector('[data-pml-act="remove"]')).disabled).toBe(false)
    );
    expect(showToast).toHaveBeenCalledWith('Mailbox saved', 'success');
    boxes = [];
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-pml-act="remove"]')).click();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/papers/mail/accounts/mb-1'));
    await vi.waitFor(() => expect(win.textContent).toContain('No mailbox yet'));
  });

  it('kids see no From e-mail; the module says why when the server refuses', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?'))
        return Promise.resolve(
          listAnswer({ settings: { auto_file_enabled: false, default_scope: 'personal', can_write_household: false } })
        );
      return Promise.resolve({ paper: PAPER });
    });
    await papers.openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(papers.WIN_ID));
    await vi.waitFor(() => expect(win.querySelector('.ppr-sidebar')).not.toBeNull());
    expect(win.querySelector('[data-ppr-tab="mail"]')).toBeNull();

    const mail = await import('../components/papers-app/papers-mail.js');
    mail.resetForTests();
    apiGet.mockResolvedValueOnce({ mailboxes: [], allowed: false, ...LIMITS });
    await mail.load();
    const el = document.createElement('div');
    mail.renderCanvas(el);
    expect(el.textContent).toContain('for adults');
    mail.renderInspector(el);
    expect(el.querySelector('#pml-form')).toBeNull();
  });

  it('guesses servers and words problems', async () => {
    const mail = await import('../components/papers-app/papers-mail.js');
    expect(mail.guessServer('jo@outlook.com')).toBe('outlook.office365.com');
    expect(mail.guessServer('alex@example.org')).toBe('imap.example.org');
    expect(mail.guessServer('nobody')).toBe('');
    expect(mail.problemText('mail_too_many')).toContain('at most 3');
    expect(mail.problemText('something_else', 'Plain words')).toBe('Plain words');
    expect(mail.lookProblem('full')).toBe('Papers is full');
    expect(mail.lookProblem('odd')).toBe('The mail server refused a request');
  });

  it('clears cached mailboxes on closePapersApp, auth:logout, and 401/403', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(listAnswer());
      if (url === '/api/papers/mail/accounts') return Promise.resolve({ mailboxes: [BOX], allowed: true, ...LIMITS });
      return Promise.resolve({ paper: PAPER });
    });
    await papers.openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(papers.WIN_ID));
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-tab="mail"]')).click();
    await vi.waitFor(() => expect(win.querySelector('[data-pml-select="mb-1"]')).not.toBeNull());

    const mail = await import('../components/papers-app/papers-mail.js');
    expect(mail.countText()).toContain('1');
    papers.closePapersApp();
    expect(mail.countText()).toContain('0');

    // Reload and test auth:logout
    await mail.load();
    expect(mail.countText()).toContain('1');
    KibotoEventBus.emit('auth:logout');
    expect(mail.countText()).toContain('0');

    // Reload and test 401/403 clearing stale boxes
    await mail.load();
    expect(mail.countText()).toContain('1');
    apiGet.mockRejectedValueOnce(Object.assign(new Error('denied'), { status: 403 }));
    await mail.load();
    expect(mail.countText()).toContain('0');
  });

  it('clears guessed flag when user manually edits mail server host', async () => {
    const root = document.createElement('div');
    root.innerHTML = '<input id="pml-user" value="" /><input id="pml-host" value="" />';
    const mail = await import('../components/papers-app/papers-mail.js');
    const user = /** @type {HTMLInputElement} */ (root.querySelector('#pml-user'));
    const host = /** @type {HTMLInputElement} */ (root.querySelector('#pml-host'));
    user.value = 'sam@gmail.com';
    mail.onInput(user, root);
    expect(host.value).toBe('imap.gmail.com');
    expect(host.dataset.guessed).toBe('1');
    host.value = 'mail.custom.example';
    mail.onInput(host, root);
    expect(host.dataset.guessed).toBeUndefined();
    user.value = 'sam@icloud.com';
    mail.onInput(user, root);
    expect(host.value).toBe('mail.custom.example');
  });
});
