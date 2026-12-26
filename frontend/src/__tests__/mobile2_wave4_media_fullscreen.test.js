import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = (name) => readFileSync(resolve(process.cwd(), 'frontend/src/styles', name), 'utf8');

const { sheetCalls, mockApi } = vi.hoisted(() => ({
  sheetCalls: [],
  mockApi: {
    get: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  },
}));

vi.mock('../api.js', () => ({
  api: mockApi,
  signedUrl: (u) => u,
  SHORT_URL_SECS: 120,
}));

vi.mock('../mobile-sheet.js', async () => {
  const actual = await vi.importActual('../mobile-sheet.js');
  return {
    ...actual,
    openMobileSheet: vi.fn((opts) => {
      sheetCalls.push(opts);
      return actual.openMobileSheet(opts);
    }),
  };
});

describe('Mobile 2.0 Wave 4 — Fullscreen Media & Viewing Suite', () => {
  /** @type {Array<{fn: string, args: any[]}>} */
  let headerCalls;

  beforeEach(() => {
    sheetCalls.length = 0;
    headerCalls = [];
    mockApi.get.mockReset().mockResolvedValue({});
    mockApi.post.mockReset().mockResolvedValue({});
    mockApi.put.mockReset().mockResolvedValue({});
    mockApi.delete.mockReset().mockResolvedValue({});
    document.body.innerHTML = '';
    document.body.className = 'phone-shell';
    globalThis.kibotoPhoneShell = {
      setHeader: vi.fn((opts) => headerCalls.push({ fn: 'setHeader', args: [opts] })),
      clearHeader: vi.fn((id) => headerCalls.push({ fn: 'clearHeader', args: [id] })),
    };
    if (!globalThis.ResizeObserver) {
      globalThis.ResizeObserver = class {
        observe() {}
        disconnect() {}
      };
    }
  });

  afterEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    delete globalThis.kibotoPhoneShell;
  });

  describe('0. Shared Fullscreen Infrastructure & enablePhoneShell(false)', () => {
    it('clears kb-phone-fs-open and strips .kb-phone-fullscreen on enablePhoneShell(false)', async () => {
      const { enablePhoneShell } = await import('../components/phone-shell.js');
      const el = document.createElement('div');
      el.className = 'kb-phone-fullscreen';
      document.body.appendChild(el);
      document.body.classList.add('phone-shell', 'kb-phone-fs-open');

      enablePhoneShell(false);

      expect(document.body.classList.contains('phone-shell')).toBe(false);
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);
      expect(el.classList.contains('kb-phone-fullscreen')).toBe(false);
    });

    it('gives .kb-phone-fullscreen higher specificity for quicklook and os-window in 61-touch.css', () => {
      const touch = css('61-touch.css');
      expect(touch).toContain(':root body.phone-shell .quicklook-modal-overlay.kb-phone-fullscreen');
      expect(touch).toContain(':root body.phone-shell .os-window.kb-phone-fullscreen');
      expect(touch).toContain('body.phone-shell.kb-phone-fs-open .suite-navbar');
    });
  });

  describe('A. Photos — Fullscreen Viewer, pageBack chain, setHeader, Select Sheet & OLED', () => {
    it('opens photo viewer in .kb-phone-fullscreen + body.kb-phone-fs-open and cleans up on close', async () => {
      const { openViewer, viewerOpen } = await import('../components/photos-app/viewer.js');
      const host = document.createElement('div');
      host.id = 'photos-window';
      document.body.appendChild(host);

      const v = openViewer(
        [{ path: '/photos/a.jpg', name: 'a.jpg', width: 1200, height: 800, taken: 1700000000 }],
        0,
        host
      );
      expect(viewerOpen()).toBe(true);
      expect(v?.root.classList.contains('kb-phone-fullscreen')).toBe(true);
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(true);

      v?.close(false);
      expect(viewerOpen()).toBe(false);
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);
    });

    it('walks win.pageBack in strict order: RAW Adjust -> Info -> Viewer -> Settings -> Detail -> root', async () => {
      const { openPhotos, showList } = await import('../components/photos-app/photos-app.js');
      const { openViewer } = await import('../components/photos-app/viewer.js');

      mockApi.get.mockImplementation(async (url) => {
        if (url.includes('/overview')) return { photos: 2, can_album: true, can_link: true, reading: null };
        if (url.includes('/months')) return { months: [{ ym: '2026-10', count: 2 }] };
        return {
          days: [{ day: '2026-10-08', items: [{ path: '/p/1.jpg', name: '1.jpg', width: 800, height: 600 }] }],
          total: 1,
          next_offset: null,
        };
      });

      const win = await openPhotos();
      // Sync header pushed on open
      expect(headerCalls.some((c) => c.fn === 'setHeader' && c.args[0].pageId === 'photos-window')).toBe(true);

      // 1. Open collection/album detail via showList
      await showList(
        'Porto',
        async () => ({
          days: [{ day: '2026-10-08', items: [{ path: '/p/1.jpg', name: '1.jpg', width: 800, height: 600 }] }],
          total: 1,
          next_offset: null,
        }),
        { back: 'collections' }
      );
      const lastHdr = [...headerCalls].reverse().find((c) => c.fn === 'setHeader');
      expect(lastHdr?.args[0].title).toBe('Porto');
      expect(lastHdr?.args[0].primaryAction?.label).toBeTruthy();

      // 2. Mount simulated Photo Settings overlay
      const settingsEl = document.createElement('section');
      settingsEl.setAttribute('data-pa-settings', '');
      const setCloseBtn = document.createElement('button');
      setCloseBtn.setAttribute('data-set-close', '');
      setCloseBtn.addEventListener('click', () => settingsEl.remove());
      settingsEl.appendChild(setCloseBtn);
      win.appendChild(settingsEl);

      // 3. Open Photo Viewer + Info drawer + simulated RAW Adjust
      const v = openViewer([{ path: '/p/1.jpg', name: '1.jpg', width: 800, height: 600 }], 0, win);
      v?.toggleInfo(true);
      const raBack = document.createElement('div');
      raBack.className = 'pa-ra-back';
      const raCancel = document.createElement('button');
      raCancel.setAttribute('data-ra-act', 'cancel');
      raCancel.addEventListener('click', () => raBack.remove());
      raBack.appendChild(raCancel);
      v?.root.querySelector('.pa-vw-main')?.appendChild(raBack);

      // Step 1: RAW Adjust closes first
      expect(win.pageBack()).toBe(true);
      expect(win.querySelector('.pa-ra-back')).toBeNull();
      expect(win.querySelector('.pa-vw')).not.toBeNull();

      // Step 2: Info drawer closes second
      expect(win.pageBack()).toBe(true);
      expect(win.querySelector('[data-vw-info]')?.hidden).toBe(true);
      expect(win.querySelector('.pa-vw')).not.toBeNull();

      // Step 3: Photo Viewer closes third (and clears kb-phone-fs-open)
      expect(win.pageBack()).toBe(true);
      expect(win.querySelector('.pa-vw')).toBeNull();
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);

      // Step 4: Settings closes fourth
      expect(win.pageBack()).toBe(true);
      expect(win.querySelector('[data-pa-settings]')).toBeNull();

      // Step 5: Collection detail back button closes fifth
      expect(win.pageBack()).toBe(true);
      expect(win.querySelector('[data-pa-back]')).toBeNull();

      // Step 6: At root -> returns false so #phone-back can exit Photos
      expect(win.pageBack()).toBe(false);

      // Closing window clears header & fullscreen cleanly
      win.querySelector('[data-paw="close"]')?.click();
      expect(headerCalls.some((c) => c.fn === 'clearHeader' && c.args[0] === 'photos-window')).toBe(true);
    });

    it('routes Select bulk actions via openMobileSheet with #zi-* SVG icons and destructive Move to Trash', async () => {
      const { useHooks, startSelect, chooseClick, drawBar, stopSelect } =
        await import('../components/photos-app/select.js');
      useHooks({
        overview: () => ({ can_album: true, can_link: true, cast: true }),
        changed: () => {},
        refresh: () => {},
        openShared: () => {},
      });
      const bar = document.createElement('div');
      document.body.appendChild(bar);
      startSelect();
      chooseClick([{ path: '/p/a.jpg', name: 'a.jpg' }], 0, {}, true);
      drawBar(bar);

      const actionsBtn = bar.querySelector('[data-sel-sheet]');
      expect(actionsBtn).not.toBeNull();
      actionsBtn?.click();
      await vi.waitFor(() => expect(sheetCalls.length).toBeGreaterThan(0));

      const opts = sheetCalls[sheetCalls.length - 1];
      const ids = opts.items.map((i) => i.id);
      expect(ids).toEqual(expect.arrayContaining(['album', 'fav', 'link', 'download', 'bin']));
      for (const item of opts.items) {
        expect(item.iconHref).toMatch(/^\/zi-sprite\.svg#zi-/);
      }
      const binItem = opts.items.find((i) => i.id === 'bin');
      expect(binItem?.destructive).toBe(true);
      stopSelect();
    });

    it('hides duplicate .pa-tools-title on phone-shell and defines OLED tokens in photos-app-lazy.css', () => {
      const pcss = css('photos-app-lazy.css');
      expect(pcss).toContain('body.phone-shell .pa-is-tabs .pa-tools-title');
      expect(pcss).toContain('body.phone-shell .pa-vw.kb-phone-fullscreen');
      expect(pcss).toContain('body.theme-oled:not(.theme-light) #photos-window');
    });
  });

  describe('B. Cinema / Videos — Fullscreen Player, Compact Portrait HUD & Single Header', () => {
    it('opens video player in .kb-phone-fullscreen + body.kb-phone-fs-open and cleans up on close', async () => {
      const { openVideo, closeAllVideos } = await import('../components/videos/videos-app.js');
      mockApi.get.mockResolvedValue({ type: 'video', url: '/api/fs/raw' });

      const win = openVideo('/videos/harbour.mp4', 'The Long Harbour');
      expect(win.classList.contains('videos-player-window')).toBe(true);
      expect(win.classList.contains('kb-phone-fullscreen')).toBe(true);
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(true);
      expect(win.querySelector('[data-vapp-fs-close]')).not.toBeNull();

      // pageBack closes the fullscreen player and clears kb-phone-fs-open
      expect(win.pageBack()).toBe(true);
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);
      expect(document.querySelector('.videos-player-window')).toBeNull();
      closeAllVideos();
    });

    it('syncs Show detail & Settings single header via kibotoPhoneShell.setHeader and clears on root', async () => {
      const { createHome } = await import('../components/videos/videos-home.js');
      const root = document.createElement('div');
      root.id = 'videos-window';
      root.className = 'os-window videos-window open';
      root.innerHTML = `<button data-vapp-back hidden>Back</button><h2 class="vapp-heading">Cinema</h2><input class="vapp-search" /><div data-vapp-body></div>`;
      document.body.appendChild(root);

      const get = vi.fn(async (url) => {
        if (url.includes('/show')) return { name: 'The Long Harbour', seasons: [] };
        return { counts: {}, continue: [], recent: [], lists: [] };
      });

      const home = createHome(
        {
          root,
          body: root.querySelector('[data-vapp-body]'),
          heading: root.querySelector('.vapp-heading'),
          back: root.querySelector('[data-vapp-back]'),
          search: root.querySelector('.vapp-search'),
          open: () => {},
          files: () => {},
        },
        get
      );

      await home.home();
      expect(headerCalls.some((c) => c.fn === 'clearHeader' && c.args[0] === 'videos-window')).toBe(true);

      await home.show('harbour');
      const showHdr = [...headerCalls].reverse().find((c) => c.fn === 'setHeader');
      expect(showHdr?.args[0].pageId).toBe('videos-window');
      expect(showHdr?.args[0].title).toBe('The Long Harbour');
      expect(typeof showHdr?.args[0].onBack).toBe('function');

      // Calling onBack returns to root and clears header
      showHdr?.args[0].onBack();
      await vi.waitFor(() => {
        const last = headerCalls[headerCalls.length - 1];
        expect(last?.fn).toBe('clearHeader');
        expect(last?.args[0]).toBe('videos-window');
      });
      home.destroy();
    });

    it('compacts portrait HUD <=120px in 76-player.css and hides duplicate Cinema headers in videos-lazy.css', () => {
      const pcss = css('76-player.css');
      expect(pcss).toContain('--kbp-hud-h: 112px');
      expect(pcss).toContain('max-height: calc(120px + var(--sab, 0px))');
      expect(pcss).toContain('backdrop-filter: none');

      const vcss = css('videos-lazy.css');
      expect(vcss).toContain('body.phone-shell .vapp-back');
      expect(vcss).toContain('body.phone-shell .vapp-heading');
      expect(vcss).toContain('body.phone-shell .vset-back');
      expect(vcss).toContain('body.theme-oled:not(.theme-light) #videos-window');
    });
  });

  describe('C. Cameras — Snap-Scroll Chips, True Fullscreen Live Feed & Light/OLED Parity', () => {
    it('expands camera feed in .kb-phone-fullscreen + body.kb-phone-fs-open and exits via pageBack/Escape/close', async () => {
      const { openCamerasApp } = await import('../components/cameras-app.js');
      mockApi.get.mockImplementation(async (url) => {
        if (url === '/api/cameras') return { installed: true, running: true, admin: true, cameras: ['front_door'] };
        if (url.startsWith('/api/cameras/events')) return { events: [] };
        return {};
      });

      const win = await openCamerasApp();
      const bigBtn = win.querySelector('[data-cams-big]');
      expect(bigBtn).not.toBeNull();

      bigBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      const tile = win.querySelector('.cams-tile');
      expect(tile?.classList.contains('is-big')).toBe(true);
      expect(tile?.classList.contains('kb-phone-fullscreen')).toBe(true);
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(true);

      // pageBack exits fullscreen first
      expect(win.pageBack()).toBe(true);
      expect(tile?.classList.contains('kb-phone-fullscreen')).toBe(false);
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);
      expect(win.pageBack()).toBe(false);

      // Re-open and close via Escape
      bigBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(true);
      win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);

      // Switch to Events tab and verify snap-scroll filter chip bar is wired
      win.querySelector('[data-cams-tab="events"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() => expect(win.querySelector('.cams-chips')).not.toBeNull());
      expect(win.querySelector('.cams-chips')?.classList.contains('mobile-filter-chip-bar')).toBe(true);

      // Hide cleans up
      win.querySelector('[data-camsw="close"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });

    it('adds tokenized Light Mode 2.0 and OLED parity rules in cameras-lazy.css', () => {
      const ccss = css('cameras-lazy.css');
      expect(ccss).toContain('body.theme-light #cameras-window');
      expect(ccss).toContain('--role-n0');
      expect(ccss).toContain('--role-n1');
      expect(ccss).toContain('--kb-stroke-1');
      expect(ccss).toContain('body.theme-oled:not(.theme-light) #cameras-window');
      expect(ccss).toContain('var(--c-bg)');
      expect(ccss).toContain('var(--card)');
    });
  });

  describe('D. Music — Zero-Blur Opaque Mobile Subpage, Mobile-First Copy URL & Light/OLED Parity', () => {
    it('surfaces 1-tap Copy server URL above collapsible QR on body.phone-shell and keeps desktop unchanged', async () => {
      const { connectHtml } = await import('../components/music-settings.js');
      const { helpHtml } = await import('../components/music-phone.js');

      const phoneHtml = String(
        connectHtml({ on: true, may_use: true, user: 'alex' }, { protocol: 'https:', host: 'kiboto.local' })
      );
      const phoneBox = document.createElement('div');
      phoneBox.innerHTML = phoneHtml;
      expect(phoneBox.querySelector('[data-mus-copy="https://kiboto.local"]')).not.toBeNull();
      expect(phoneBox.querySelector('details.mus-qr-details [data-mus-qr="https://kiboto.local"]')).not.toBeNull();

      // Desktop layout remains unchanged (no collapsible details wrapper)
      document.body.classList.remove('phone-shell');
      const deskHtml = String(
        connectHtml({ on: true, may_use: true, user: 'alex' }, { protocol: 'https:', host: 'kiboto.local' })
      );
      const deskBox = document.createElement('div');
      deskBox.innerHTML = deskHtml;
      expect(deskBox.querySelector('details.mus-qr-details')).toBeNull();
      expect(deskBox.querySelector('.mus-qrbox [data-mus-qr="https://kiboto.local"]')).not.toBeNull();

      // music-phone helpHtml includes 1-tap Copy server URL
      const helpBox = document.createElement('div');
      helpBox.innerHTML = String(helpHtml('https://kiboto.local:4533'));
      expect(helpBox.querySelector('[data-mph-copy="https://kiboto.local:4533"]')).not.toBeNull();
    });

    it('strips backdrop-filter on phone-shell and adds Light 2.0 + OLED parity in music-settings-lazy.css', () => {
      const mcss = css('music-settings-lazy.css');
      expect(mcss).toContain('body.phone-shell dialog.drive-guide.mus-dialog');
      expect(mcss).toContain('backdrop-filter: none');
      expect(mcss).toContain('var(--kb-vvh, 100dvh)');
      expect(mcss).toContain('body.phone-shell .mus-foot');
      expect(mcss).toContain('body.theme-light dialog.drive-guide.mus-dialog');
      expect(mcss).toContain('--role-n0');
      expect(mcss).toContain('body.theme-oled:not(.theme-light) dialog.drive-guide.mus-dialog');
    });
  });

  describe('E. Quick Look — Fullscreen, 44px Controls, Overflow Bottom Sheet & Token Parity', () => {
    it('opens Quick Look in .kb-phone-fullscreen + body.kb-phone-fs-open, opens overflow sheet, and clears on close', async () => {
      const { openInViewer, closeFilePreviewModal } = await import('../components/file-preview-modal.js');
      mockApi.get.mockResolvedValue({ type: 'text', content: 'Hello world', size: 11 });

      await openInViewer('/docs/readme.txt', 'readme.txt', null, [{ path: '/docs/readme.txt', name: 'readme.txt' }]);
      const overlay = document.getElementById('quicklook-modal-overlay');
      expect(overlay?.classList.contains('kb-phone-fullscreen')).toBe(true);
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(true);

      const moreBtn = overlay?.querySelector('#quicklook-phone-more');
      expect(moreBtn).not.toBeNull();
      moreBtn?.click();
      await vi.waitFor(() => expect(sheetCalls.length).toBeGreaterThan(0));

      const opts = sheetCalls[sheetCalls.length - 1];
      expect(opts.items.length).toBeGreaterThan(0);
      for (const item of opts.items) {
        expect(item.iconHref).toMatch(/^\/zi-sprite\.svg#zi-/);
      }
      expect(opts.items.some((i) => i.id === 'download')).toBe(true);

      closeFilePreviewModal({ immediate: true });
      expect(document.getElementById('quicklook-modal-overlay')).toBeNull();
      expect(document.body.classList.contains('kb-phone-fs-open')).toBe(false);
    });

    it('replaces hardcoded dark colors in 48-viewer.css, enforces 44px phone controls, and strips blur in 90-image-viewer.css', () => {
      const v48 = css('48-viewer.css');
      expect(v48).not.toContain('#e2e8f0');
      expect(v48).not.toContain('#94a3b8');
      expect(v48).not.toContain('rgba(255, 255, 255, 0.08)');
      expect(v48).not.toContain('rgba(255,255,255,0.08)');
      expect(v48).toContain('min-width: 44px; min-height: 44px');
      expect(v48).toContain('body.theme-light .quicklook-modal-overlay');
      expect(v48).toContain('body.theme-oled:not(.theme-light) .quicklook-modal-overlay');

      const v90 = css('90-image-viewer.css');
      expect(v90).toContain('body.phone-shell :is(.iv-badge, .iv-hint, .iv-menu, .iv-show-bar)');
      expect(v90).toContain('backdrop-filter: none');
      expect(v90).toContain('body.theme-light .iv-menu');
      expect(v90).toContain('body.theme-oled:not(.theme-light) .iv-panel');
    });
  });
});
