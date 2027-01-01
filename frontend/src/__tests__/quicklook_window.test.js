/** Quick Look's window around the picture viewer: other file types, its keys, copy, full screen and closing. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const { api } = await import('../api.js');
const { t } = await import('../i18n.js');
const toast = await import('../toast.js');
const { openFilePreviewModal, closeFilePreviewModal, triggerCopy, copyKind, isArchiveName } =
  await import('../components/file-preview-modal.js');
const { resetPhotoApi } = await import('../components/image-viewer/photo-api.js');

const q = (/** @type {string} */ s) => /** @type {HTMLElement} */ (document.querySelector(s));
const key = (/** @type {string} */ k, extra = {}) =>
  window.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));
const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));
const file = (/** @type {string} */ name) => ({ name, path: `/mnt/user/Docs/${name}`, is_dir: false, size: 10 });
const notFound = () => Object.assign(new Error('Not Found'), { status: 404, body: { detail: 'Not Found' } });

/** /api/fs/preview answers per file name; photo endpoints are missing. */
function serve(/** @type {Record<string, any>} */ byName) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/fs/preview')) {
      const name = String(decodeURIComponent(url).split('/').pop());
      const answer = byName[name];
      if (answer instanceof Error) throw answer;
      return { status: 'ok', size: 2048, ...answer };
    }
    if (url.startsWith('/api/fs/labels')) return { names: {}, items: {} };
    throw notFound();
  });
}

beforeEach(() => {
  resetPhotoApi();
  document.body.innerHTML = '';
  vi.mocked(toast.showToast).mockClear();
  Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  });
});
afterEach(() => {
  closeFilePreviewModal();
  vi.restoreAllMocks();
  // @ts-ignore
  delete navigator.clipboard;
  // @ts-ignore
  delete window.isSecureContext;
});

describe('read-only Trash preview', () => {
  it('shows only the stored file without editing, deleting, browsing siblings or recording a recent file', async () => {
    const { openTrashPreview } = await import('../file-preview-loader.js');
    const { buildQuickActions } = await import('../components/file-preview-modal.js');
    const get = serve({
      'copy.jpg': { type: 'image' },
      'copy.txt': { type: 'text', content: 'sample' },
      'copy.mp4': { type: 'media', ext: '.mp4' },
    });
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const del = vi.spyOn(api, 'delete').mockResolvedValue({});
    await openTrashPreview('/Trash/copy.jpg', 'photo.jpg', 'bin-first');
    expect(q('#quicklook-body img').getAttribute('src')).toContain('no_wake=1&v=bin-first');
    expect(q('#quicklook-body img').getAttribute('src')).toContain('copy.jpg');
    expect(q('#quicklook-image-tools')).toBeNull();
    key('Delete');
    key('k', { ctrlKey: true });
    expect(buildQuickActions()).toEqual([]);
    expect(q('#ql-cmd-backdrop')).toBeNull();
    expect(q('#ql-actions-btn, #quicklook-copy-btn')).toBeNull();
    await triggerCopy();
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
    await openTrashPreview('/Trash/copy.txt', 'notes.txt');
    expect(q('.quicklook-code').textContent).toBe('sample');
    expect(q('#ql-edit-btn, #ql-app-action-btn')).toBeNull();
    await openTrashPreview('/Trash/copy.mp4', 'clip.mp4');
    expect(q('#quicklook-body video').getAttribute('src')).toContain('copy.mp4');
    const video = q('#quicklook-body video');
    video.tabIndex = 0;
    video.focus();
    expect(key(' ', { code: 'Space' })).toBe(true);
    expect(q('#quicklook-body video')).toBe(video);
    expect(get).toHaveBeenCalledTimes(3);
    expect(post).not.toHaveBeenCalled();
    expect(del).not.toHaveBeenCalled();
  });
});

describe('documents in the window', () => {
  const DOCS = [file('notes.txt'), file('readme.md'), file('data.zip'), file('blob.bin'), file('report.pdf')];
  const ANSWERS = {
    'notes.txt': { type: 'text', content: 'hello <world>', lines_count: 2, truncated: true },
    'readme.md': { type: 'text', content: '# Title' },
    'data.zip': { type: 'hex', hex_dump: ['00 01'] },
    'blob.bin': { type: 'hex', hex_dump: ['de ad be ef'] },
    'report.pdf': { type: 'pdf' },
  };

  it('text, Markdown, an archive, a hex dump and a PDF each show their own way', async () => {
    serve(ANSWERS);
    const open = (/** @type {number} */ i) => openFilePreviewModal(DOCS[i].path, DOCS[i].name, null, [DOCS[i]]);
    await open(0);
    expect(q('.quicklook-code').textContent).toBe('hello <world>');
    expect(q('#quicklook-meta').textContent).toContain(t('ql.first_64kb'));
    expect(q('#quicklook-copy-btn').dataset.copyKind).toBe('text');
    expect(q('#quicklook-image-tools').style.display).toBe('none');
    await triggerCopy();
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('hello <world>');
    expect(toast.showToast).toHaveBeenLastCalledWith(t('ql.copied_text'), 'success');
    vi.mocked(navigator.clipboard.writeText).mockRejectedValueOnce(new Error('denied'));
    await triggerCopy();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('toast.failed_to_copy_text'), 'error');
    key('f');
    expect(q('#quicklook-modal-dialog').classList.contains('maximized')).toBe(true);
    key('M');
    expect(q('#quicklook-modal-dialog').classList.contains('maximized')).toBe(false);
    await open(1);
    expect(q('.quicklook-markdown').textContent).toContain('Title');
    expect(q('.quicklook-markdown').textContent).not.toContain('#');
    await open(2);
    expect(q('#quicklook-meta').textContent).toContain(t('ql.archive_kind'));
    expect(q('#quicklook-copy-btn').dataset.copyKind).toBe('path');
    await triggerCopy();
    expect(navigator.clipboard.writeText).toHaveBeenLastCalledWith(DOCS[2].path);
    await open(3);
    expect(q('.quicklook-hex').textContent).toBe('de ad be ef');
    await open(4);
    expect(q('iframe').getAttribute('src')).toBe('/api/fs/download?path=%2Fmnt%2Fuser%2FDocs%2Freport.pdf');
    key(' ', { code: 'Space' });
    expect(q('#quicklook-modal-overlay')).toBeNull();
  });

  it('a file without a preview says so; a failed preview says why', async () => {
    serve({
      'a.xyz': { type: 'other' },
      'b.xyz': Object.assign(new Error('Permission denied'), { status: 403 }),
    });
    const list = [file('a.xyz'), file('b.xyz')];
    await openFilePreviewModal(list[0].path, list[0].name, null, list);
    expect(q('#quicklook-body').textContent).toContain(t('ql.none'));
    expect(q('#quicklook-meta').textContent).toContain(t('ql.binary'));
    expect(q('.quicklook-next-btn')).toBeNull(); // .xyz is no media: a list of one
    await openFilePreviewModal(list[1].path, list[1].name, null, list);
    expect(q('#quicklook-meta').textContent).toBe(t('ui.preview_error'));
    expect(q('#quicklook-body').textContent).toContain('Permission denied');
  });

  it('a file the server reads as a picture is handed to the picture viewer', async () => {
    serve({ 'scan.dat': { type: 'image', dimensions: '10 × 10', ext: '.dat' } });
    await openFilePreviewModal('/mnt/user/Docs/scan.dat', 'scan.dat', null, null);
    expect(q('#quicklook-img')).not.toBeNull();
    expect(q('#quicklook-copy-btn').dataset.copyKind).toBe('image');
    expect(q('#quicklook-meta').textContent).toContain('10 × 10');
  });
});

describe('the window itself', () => {
  const PHOTOS = ['a.jpg', 'b.jpg'].map((n) => ({ ...file(n), path: `/mnt/user/Photos/${n}` }));

  it('keys typed in a field stay there, Escape still closes', async () => {
    serve({});
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    const input = document.createElement('input');
    q('#quicklook-modal-dialog').append(input);
    input.focus();
    key('ArrowRight');
    await tick();
    expect(q('#quicklook-title-text').textContent).toBe('a.jpg');
    key('Escape');
    expect(q('#quicklook-modal-overlay')).toBeNull();
  });

  it('a dialog opened over the viewer keeps the keys', async () => {
    serve({});
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    const dlg = document.createElement('div');
    dlg.setAttribute('role', 'dialog');
    const ok = document.createElement('button');
    dlg.append(ok);
    document.body.append(dlg);
    ok.focus();
    key('Escape');
    expect(q('#quicklook-modal-overlay')).not.toBeNull();
  });

  it('the header buttons: details, strip, full screen (the real one where allowed), download, close', async () => {
    serve({ 'a.jpg': { type: 'image', ext: '.jpg' } });
    const fs = vi.fn().mockResolvedValue(undefined);
    document.documentElement.requestFullscreen = fs;
    const clicks = /** @type {string[]} */ ([]);
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      clicks.push(String(/** @type {any} */ (this).getAttribute('href')));
    });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-info-toggle').click();
    expect(q('#quicklook-inspector').classList.contains('open')).toBe(true);
    q('#ql-inspector-close').click();
    expect(q('#quicklook-inspector').classList.contains('open')).toBe(false);
    q('#ql-filmstrip-toggle').click();
    expect(q('#quicklook-filmstrip').classList.contains('collapsed')).toBe(true);
    expect(q('#ql-filmstrip-toggle').getAttribute('aria-pressed')).toBe('false');
    q('#ql-maximize-btn').click();
    expect(fs).toHaveBeenCalled();
    expect(q('#ql-maximize-btn').title).toBe(t('preview.restore'));
    q('#ql-download-btn').click();
    expect(clicks).toEqual(['/api/fs/download?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg']);
    q('#quicklook-copy-btn').click(); // no picture clipboard here: the path
    await tick();
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(PHOTOS[0].path);
    q('#quicklook-close-btn').click();
    expect(q('#quicklook-modal-overlay')).toBeNull();
    // @ts-ignore
    delete document.documentElement.requestFullscreen;
  });

  it('a click on the dark area around the window closes it', async () => {
    serve({});
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#quicklook-modal-overlay').click();
    expect(q('#quicklook-modal-overlay')).toBeNull();
  });

  it('knows what Copy does and which names are archives', () => {
    expect(copyKind({ type: 'text' }, 'a.txt')).toBe('text');
    expect(copyKind(null, 'a.heic')).toBe('image');
    expect(copyKind({ type: 'media' }, 'a.mp4')).toBe('path');
    expect(isArchiveName('x.tar.zst')).toBe(true);
    expect(isArchiveName('x.txt')).toBe(false);
  });
});
