// Window title bars with a long title (a film's file name, a VM's name, a folder path): the window's
// buttons keep their place, the title ends in "…", a meta part ("Video • 853 MB • 1920×1080") gives
// way first, and the whole text is there on hover and for screen readers.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));

const { api } = await import('../api.js');
const { tipLongTitle, installWindowFocus } = await import('../window-focus.js');
const videos = await import('../components/videos/videos-app.js');
const { openInViewer, closeFilePreviewModal } = await import('../components/file-preview-modal.js');

const STYLES = path.resolve(__dirname, '..', 'styles');
const css = (name) => fs.readFileSync(path.join(STYLES, name), 'utf8');
const rule = (src, selector) => {
  const at = src.indexOf(`\n${selector} {`);
  expect(at, `no rule for ${selector}`).toBeGreaterThanOrEqual(0);
  return src.slice(at, src.indexOf('}', at));
};

// a made-up name, long enough for any title bar
const LONG =
  'A Walk Along The Old Canal Path (2022) - Part 07 - Lanterns Over The Water [WEB-1080p][AAC 2.0][x264]-NOBODY.mkv';
const SONG = 'The Imaginary Choir - A Song With A Title Much Longer Than Any Title Bar Could Ever Show (Live).flac';

function mockApi() {
  vi.spyOn(api, 'put').mockResolvedValue({});
  vi.spyOn(api, 'post').mockResolvedValue({});
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/fs/preview?'))
      return { status: 'ok', type: 'media', ext: url.split('.').pop(), size: 894456789 };
    if (url.startsWith('/api/fs/media/info'))
      return url.includes('.flac')
        ? { duration: 240, audio: { codec: 'flac', channels: 2 } }
        : { duration: 1500, video: { codec: 'h264', width: 1920, height: 1080 }, audio: { codec: 'aac', channels: 2 } };
    if (url.startsWith('/api/media/progress')) return {};
    if (url.startsWith('/api/media/next')) return { path: null };
    if (url.startsWith('/api/fs/labels')) return { names: {}, items: {} };
    throw Object.assign(new Error('not here'), { status: 404 });
  });
}

describe('the shared title bar rules', () => {
  const src = css('25-mobile-ergonomics.css');

  it('keeps the default bar as it was: 40 px high, same padding and font', () => {
    const head = rule(src, '.os-window-header');
    expect(head).toMatch(/height: 40px;/);
    expect(head).toMatch(/padding: 0 16px;/);
    const title = rule(src, '.os-window-title');
    expect(title).toMatch(/font-weight: 600;/);
    expect(title).toMatch(/font-size: 0\.9rem;/);
  });

  it('lets the title shrink and cut off, never the buttons', () => {
    expect(src).toContain(':is(.os-window-header, .smart-modal-header) { gap: 12px; }');
    expect(rule(src, ':is(.os-window-title, .smart-modal-title)')).toMatch(
      /min-width: 0; flex: 0 1 auto; overflow-x: clip;/
    );
    expect(rule(src, ':is(.os-window-title, .smart-modal-title) > span')).toMatch(
      /min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;/
    );
    expect(rule(src, ':is(.os-window-title, .smart-modal-title) > :is(svg, .ic, .console-status-pill)')).toMatch(
      /flex: none;/
    );
    expect(rule(src, ':is(.os-window-header, .smart-modal-header) .os-window-controls')).toMatch(/flex: none;/);
  });

  it('gives way with the meta part first, and takes it out of the row (not out of reach) when the title is short of room', () => {
    expect(rule(src, '.os-window-title:has(> .os-window-title-meta)')).toMatch(/container: kb-title \/ inline-size;/);
    expect(rule(src, '.os-window-title > .os-window-title-meta')).toMatch(/flex: 0 1000 auto; min-width: 4\.5rem;/);
    const narrow = src.slice(src.indexOf('@container kb-title (max-width: 18rem)'));
    const hidden = rule(narrow, '  .os-window-title > .os-window-title-meta');
    expect(hidden).toMatch(/position: absolute; width: 1px; height: 1px;/);
    expect(hidden).toMatch(/clip-path: inset\(50%\);/);
    expect(hidden).not.toMatch(/display: none/); // screen readers still read it
  });

  it("Quick Look on a phone: the name fills the top row, and a song's empty tool row is not drawn", () => {
    const fe = css('49-file-explorer-layout.css');
    expect(fe).toContain('.quicklook-title { order: 1; flex: 1 1 calc(100% - 60px); min-width: 0; }');
    expect(fe).toContain(
      '.quicklook-toolbar:has(> #quicklook-image-tools[style*="none"]):not(:has(#ql-info-toggle:not([style*="none"]))) { display: none; }'
    );
  });
});

describe('the whole title on hover', () => {
  const overflow = (el, scroll, client) => {
    Object.defineProperty(el, 'scrollWidth', { configurable: true, value: scroll });
    Object.defineProperty(el, 'clientWidth', { configurable: true, value: client });
  };
  beforeEach(() => {
    document.body.innerHTML = `<div class="os-window"><div class="os-window-header"><div class="os-window-title">
      <span id="t1">VM Console:   ${LONG}</span><span id="t2" title="Set by the window">x</span></div></div></div>`;
  });

  it('a title cut short gets its whole text as a tooltip; one that fits again loses it', () => {
    const span = /** @type {HTMLElement} */ (document.getElementById('t1'));
    overflow(span, 900, 300);
    tipLongTitle({ target: span });
    expect(span.title).toBe(`VM Console: ${LONG}`);
    expect(span.hasAttribute('data-auto-tip')).toBe(true);
    overflow(span, 300, 300);
    tipLongTitle({ target: span });
    expect(span.hasAttribute('title')).toBe(false);
    expect(span.hasAttribute('data-auto-tip')).toBe(false);
  });

  it("a title that fits gets no tooltip, and one the window set stays the window's", () => {
    const span = /** @type {HTMLElement} */ (document.getElementById('t1'));
    overflow(span, 200, 300);
    tipLongTitle({ target: span });
    expect(span.hasAttribute('title')).toBe(false);
    const own = /** @type {HTMLElement} */ (document.getElementById('t2'));
    overflow(own, 900, 10);
    tipLongTitle({ target: own });
    expect(own.title).toBe('Set by the window');
    tipLongTitle({ target: null });
    tipLongTitle({ target: document.body });
  });

  it('works for the pointer anywhere on the page once window focus is installed', () => {
    const dock = { windows: {}, restore() {}, register() {}, minimize() {}, unregister() {} };
    installWindowFocus(dock);
    const span = /** @type {HTMLElement} */ (document.getElementById('t1'));
    overflow(span, 900, 300);
    span.dispatchEvent(new MouseEvent('pointerover', { bubbles: true }));
    expect(span.title).toContain('Lanterns Over The Water');
  });
});

describe('a film window with a long name', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
    /** @type {any} */ (window).DockManager = {
      windows: {},
      register: vi.fn(),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn(),
    };
    mockApi();
  });
  afterEach(() => {
    videos.closeAllVideos();
    closeFilePreviewModal();
    delete (/** @type {any} */ (window).DockManager);
    vi.restoreAllMocks();
  });

  it('marks the name and the meta for the shared rules and puts both in full on hover', async () => {
    const win = videos.openVideo(`/mnt/user/Media/${LONG}`, LONG);
    const title = /** @type {HTMLElement} */ (win.querySelector('.vapp-film-title'));
    const meta = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-meta]'));
    expect(title.classList.contains('os-window-title-text')).toBe(true);
    expect(meta.classList.contains('os-window-title-meta')).toBe(true);
    expect(title.parentElement?.classList.contains('os-window-title')).toBe(true);
    expect(title.title).toBe(LONG);
    // the buttons stay in the bar, after the title
    const head = win.querySelector('.os-window-header');
    expect(head?.lastElementChild?.classList.contains('os-window-controls')).toBe(true);
    await vi.waitFor(() => expect(meta.textContent).toContain('1920×1080'));
    expect(meta.textContent).toBe('Video • 853.02 MB • 1920×1080 • H.264 • 25:00');
    expect(meta.title).toBe(meta.textContent);
    // the window is named by the whole film name
    expect(win.getAttribute('aria-labelledby')).toBe(title.id);
  });

  it('a song in Quick Look: its name and meta line in full on hover too', async () => {
    await openInViewer(`/mnt/user/Music/${SONG}`, SONG, null, [{ path: `/mnt/user/Music/${SONG}`, name: SONG }]);
    const title = /** @type {HTMLElement} */ (document.querySelector('#quicklook-title-text'));
    const meta = /** @type {HTMLElement} */ (document.querySelector('#quicklook-meta'));
    expect(title.title).toBe(SONG);
    await vi.waitFor(() => expect(meta.textContent).toContain('FLAC'));
    expect(meta.title).toBe(meta.textContent);
  });
});
