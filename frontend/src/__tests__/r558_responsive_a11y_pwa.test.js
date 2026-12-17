import fs from 'node:fs';
import { describe, it, expect, vi } from 'vitest';
import { installDialogFocusRestore } from '../a11y-dialogs.js';
import { RESPONSIVE_QUERY, ensureResponsiveStyles, initResponsiveStyles } from '../device.js';

describe('Batch 2.3a (r558): media-gated mobile CSS, dialog focus restore, skip-link & SW cache', () => {
  it('excludes mobile/tablet stylesheets from global style.css and groups them in responsive-lazy.css', () => {
    const globalCss = fs.readFileSync('frontend/src/style.css', 'utf8');
    const lazyCss = fs.readFileSync('frontend/src/styles/responsive-lazy.css', 'utf8');
    const tabletCss = fs.readFileSync('frontend/src/styles/tablet-lazy.css', 'utf8');
    const stackedCss = fs.readFileSync('frontend/src/styles/stacked-mode-lazy.css', 'utf8');
    for (const sheet of ['23-mobile-stacked.css', 'mobile-bottom-sheet.css', '61-touch.css']) {
      expect(globalCss).not.toContain(sheet);
      expect(lazyCss).toContain(sheet);
    }
    expect(globalCss).not.toContain('24-tablet-bottom-sheet.css');
    expect(lazyCss).not.toContain('24-tablet-bottom-sheet.css');
    expect(stackedCss).toContain('24-tablet-bottom-sheet.css');
    expect(tabletCss).toContain('@media (min-width: 769px) and (max-width: 1024px)');
    expect(RESPONSIVE_QUERY).toContain('1024px');

    let changeCb = null;
    const origMM = window.matchMedia;
    window.matchMedia = vi.fn(() => ({
      matches: false,
      addEventListener: (_ev, cb) => {
        changeCb = cb;
      },
    }));
    try {
      initResponsiveStyles();
      if (changeCb) changeCb({ matches: true });
      expect(typeof ensureResponsiveStyles().then).toBe('function');
    } finally {
      window.matchMedia = origMM;
    }
  });

  it('restores focus to the opener button when a <dialog> closes and handles fallback/non-dialog', async () => {
    if (typeof HTMLDialogElement !== 'undefined' && !HTMLDialogElement.prototype.showModal) {
      HTMLDialogElement.prototype.showModal = function () {
        this.setAttribute('open', '');
      };
    }
    installDialogFocusRestore();
    installDialogFocusRestore(); // idempotent second call

    const btn = document.createElement('button');
    btn.textContent = 'Open';
    document.body.appendChild(btn);
    const dlg = document.createElement('dialog');
    document.body.appendChild(dlg);

    // 1. Normal focus restore
    btn.focus();
    let calls = 0;
    btn.focus = (opts) => {
      calls++;
      if (opts && opts.preventScroll) throw new Error('unsupported option');
    };
    dlg.showModal();
    btn.blur();
    dlg.dispatchEvent(new Event('close'));
    await Promise.resolve();
    expect(calls).toBeGreaterThanOrEqual(2);

    // 2. Non-dialog close event is ignored cleanly
    const div = document.createElement('div');
    document.body.appendChild(div);
    div.dispatchEvent(new Event('close'));

    // 3. Disconnected opener does not throw
    btn.remove();
    dlg.showModal();
    dlg.dispatchEvent(new Event('close'));
    await Promise.resolve();

    div.remove();
    dlg.remove();
  });

  it('includes a top-level skip-link, .kb-skeleton primitive, and SW immutable asset cache without caching /api', () => {
    const html = fs.readFileSync('frontend/index.html', 'utf8');
    expect(html).toContain('class="kb-skip-link"');
    const a11yCss = fs.readFileSync('frontend/src/styles/03-performance-a11y.css', 'utf8');
    expect(a11yCss).toContain('.kb-skeleton');
    const sw = fs.readFileSync('frontend/public/sw.js', 'utf8');
    const { isImmutableStaticAsset } = new Function('self', `${sw}; return { isImmutableStaticAsset };`)({
      addEventListener() {},
      skipWaiting() {},
      clients: { claim() {} },
    });
    expect(isImmutableStaticAsset('/assets/index-abc.js')).toBe(true);
    expect(isImmutableStaticAsset('/img/icon-192.png')).toBe(true);
    expect(isImmutableStaticAsset('/api/stats')).toBe(false);
    expect(isImmutableStaticAsset('/api/fs/download')).toBe(false);
  });
});
