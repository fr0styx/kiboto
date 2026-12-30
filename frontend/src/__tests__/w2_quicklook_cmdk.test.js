import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
let _user = { id: 'u1', username: 'alex', role_id: 'admin', scopes: ['*'] };

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showPromptToast: vi.fn((_title, _msg, _val, cb) => cb('renamed.md')),
  showConfirmToast: vi.fn(),
}));
vi.mock('../route-access.js', () => ({
  currentUser: () => _user,
  canOpen: () => true,
}));
vi.mock('../utils.js', async (orig) => {
  const actual = await orig();
  return { ...actual, copyText: vi.fn(async () => true) };
});

const vk = await import('../components/viewer-kit.js');
const fpm = await import('../components/file-preview-modal.js');
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('Wave 2 Quick Look Raycast-style Cmd+K Quick Action Menu', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    _user = { id: 'u1', username: 'alex', role_id: 'admin', scopes: ['*'] };
    apiGet.mockReset();
    apiPost.mockReset();
    apiGet.mockResolvedValue({
      status: 'ok',
      type: 'text',
      size: 42,
      lines_count: 2,
      content: '# Hello\nWorld\n',
      ocr_text: 'Detected OCR text',
    });
    apiPost.mockResolvedValue({ status: 'ok', trash_id: 't1' });
  });

  afterEach(() => {
    fpm.closeFilePreviewModal({ immediate: true });
    delete window.askKibAbout;
    delete window.openFileManager;
    delete window.openShareLinkModal;
  });

  it('filters and safely escapes Quick Actions markup', () => {
    const acts = [
      { id: 'edit', label: 'Open in <Editor>', hint: 'Code', keywords: 'text' },
      { id: 'trash', label: 'Move to Trash', danger: true },
    ];
    expect(vk.filterQuickActions(acts, 'code')).toHaveLength(1);
    const markup = vk.renderQuickActionsHtml(acts, 0, '<script>', { emptyText: 'None' });
    expect(markup).not.toContain('<script>');
    expect(markup).toContain('&lt;script&gt;');
  });

  it('intercepts Cmd/Ctrl+K without leaking to Spotlight, filters actions, and executes Ask Kib / Show in Files / Rename', async () => {
    const spotlightSpy = vi.fn();
    window.addEventListener('keydown', spotlightSpy);
    const askKibSpy = vi.fn();
    const openFmSpy = vi.fn();
    const shareSpy = vi.fn();
    window.askKibAbout = askKibSpy;
    window.openFileManager = openFmSpy;
    window.openShareLinkModal = shareSpy;

    try {
      await fpm.openInViewer('/mnt/docs/notes.md', 'notes.md', null, [
        { path: '/mnt/docs/notes.md', name: 'notes.md' },
      ]);
      await flush();

      expect(document.getElementById('ql-actions-btn')).toBeTruthy();

      // Press Cmd+K — must open palette and stop propagation before bubble-phase Spotlight
      const ev = new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true, cancelable: true });
      window.dispatchEvent(ev);
      expect(ev.defaultPrevented).toBe(true);
      expect(spotlightSpy).not.toHaveBeenCalled();

      const backdrop = document.getElementById('ql-cmd-backdrop');
      expect(backdrop).toBeTruthy();
      const ids = [...document.querySelectorAll('[data-ql-cmd-id]')].map((el) => el.getAttribute('data-ql-cmd-id'));
      expect(ids).toEqual(
        expect.arrayContaining([
          'edit',
          'copy-ocr',
          'copy-path',
          'ask-kib',
          'show-in-files',
          'download',
          'share',
          'rename',
          'trash',
        ])
      );

      // Escape closes ONLY the palette, keeping Quick Look open
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      expect(document.getElementById('ql-cmd-backdrop')).toBeNull();
      expect(document.getElementById('quicklook-modal-overlay')).toBeTruthy();

      // Re-open via button, filter to "rename", and press Enter
      /** @type {HTMLButtonElement} */ (document.getElementById('ql-actions-btn')).click();
      const inp = /** @type {HTMLInputElement} */ (document.getElementById('ql-cmd-input'));
      inp.value = 'rename';
      inp.dispatchEvent(new Event('input', { bubbles: true }));
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
      await flush();
      expect(apiPost).toHaveBeenCalledWith('/api/fs/rename', { path: '/mnt/docs/notes.md', new_name: 'renamed.md' });

      // Open again and click Ask Kib
      /** @type {HTMLButtonElement} */ (document.getElementById('ql-actions-btn')).click();
      /** @type {HTMLButtonElement} */ (document.querySelector('[data-ql-cmd-id="ask-kib"]')).click();
      expect(askKibSpy).toHaveBeenCalledWith('/mnt/docs/renamed.md', 'renamed.md');
    } finally {
      window.removeEventListener('keydown', spotlightSpy);
    }
  });

  it('hides write actions (share, rename, trash) for read-only users', async () => {
    _user = { id: 'u2', username: 'viewer', role_id: 'share_user', scopes: ['shares:read'] };
    await fpm.openInViewer('/mnt/docs/notes.md', 'notes.md', null, [{ path: '/mnt/docs/notes.md', name: 'notes.md' }]);
    await flush();
    fpm.openQuickActions();
    const ids = [...document.querySelectorAll('[data-ql-cmd-id]')].map((el) => el.getAttribute('data-ql-cmd-id'));
    expect(ids).toContain('copy-path');
    expect(ids).toContain('download');
    expect(ids).not.toContain('share');
    expect(ids).not.toContain('rename');
    expect(ids).not.toContain('trash');
  });

  it('restores focus to #ql-actions-btn on Escape and tears down Cmd+K listener on auth:logout', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    const spotlightSpy = vi.fn();
    window.addEventListener('keydown', spotlightSpy);
    try {
      await fpm.openInViewer('/mnt/docs/notes.md', 'notes.md', null, [
        { path: '/mnt/docs/notes.md', name: 'notes.md' },
      ]);
      await flush();

      const btn = /** @type {HTMLButtonElement} */ (document.getElementById('ql-actions-btn'));
      btn.focus();
      btn.click();
      expect(document.getElementById('ql-cmd-backdrop')).toBeTruthy();

      // Escape closes palette and restores focus to #ql-actions-btn
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      expect(document.getElementById('ql-cmd-backdrop')).toBeNull();
      expect(document.activeElement).toBe(btn);

      // auth:logout closes Quick Look immediately and unbinds capture Cmd+K listener
      KibotoEventBus.emit('auth:logout');
      expect(document.getElementById('quicklook-modal-overlay')).toBeNull();
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true, cancelable: true }));
      expect(spotlightSpy).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener('keydown', spotlightSpy);
    }
  });
});
