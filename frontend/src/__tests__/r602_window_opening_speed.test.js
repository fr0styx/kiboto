import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { lazyWindow, prefetchWindow, registerPrefetch } from '../lazy-windows.js';
import { applyTranslations } from '../i18n.js';
import { iconizeTree } from '../icons.js';
import { api } from '../api.js';

describe('Batch 3A+3B (r602): instant desktop window opening & zero-waterfall loading', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    api.invalidateCache();
    document.body.innerHTML = '';
  });

  it('pointerenter prefetches chunks without running init until click, and prefetchWindow resolves aliases', async () => {
    document.body.innerHTML = '<div id="p-icon"></div>';
    const real = vi.fn();
    const init = vi.fn(() => {
      window.openPrefetchDemo = real;
    });
    const load = vi.fn(() => Promise.resolve({ initPrefetchDemo: init }));

    lazyWindow({
      id: 'file-manager-window',
      iconId: 'p-icon',
      load,
      init: 'initPrefetchDemo',
      globals: ['openPrefetchDemo'],
      openGlobal: 'openPrefetchDemo',
    });

    document.getElementById('p-icon').dispatchEvent(new Event('pointerenter'));
    await Promise.resolve();
    expect(load).toHaveBeenCalledTimes(1);
    expect(init).not.toHaveBeenCalled();

    await prefetchWindow('fm');
    expect(load).toHaveBeenCalledTimes(1);
    expect(init).not.toHaveBeenCalled();

    document.getElementById('p-icon').click();
    await vi.waitFor(() => expect(real).toHaveBeenCalledTimes(1));
    expect(init).toHaveBeenCalledTimes(1);
    expect(load).toHaveBeenCalledTimes(1);

    const extraLoader = vi.fn(() => Promise.resolve({ ok: true }));
    registerPrefetch('smart', extraLoader);
    await prefetchWindow('smart');
    await prefetchWindow('smart');
    expect(extraLoader).toHaveBeenCalledTimes(1);
  });

  it('applyTranslations(root) scopes translation to the inserted subtree only', () => {
    document.body.innerHTML = `
      <div id="outside"><span data-i18n="common.cancel">KEEP_OUTSIDE</span></div>
      <div id="inside"><span data-i18n="common.cancel">OLD_INSIDE</span></div>
    `;
    applyTranslations(document.getElementById('inside'));
    expect(document.querySelector('#outside span').textContent).toBe('KEEP_OUTSIDE');
    expect(document.querySelector('#inside span').textContent).toBe('Cancel');
  });

  it('iconizeTree batches getComputedStyle once per parent across multiple emoji text nodes', () => {
    document.body.innerHTML = '<div id="row"></div>';
    const row = document.getElementById('row');
    const multi = document.createElement('div');
    multi.appendChild(document.createTextNode('⚠️ One'));
    multi.appendChild(document.createElement('b'));
    multi.appendChild(document.createTextNode('⚠️ Two'));
    row.appendChild(multi);

    const spy = vi.spyOn(window, 'getComputedStyle').mockReturnValue(/** @type {any} */ ({ display: 'flex' }));
    iconizeTree(multi);
    expect(spy).toHaveBeenCalledTimes(1);
    expect(multi.querySelectorAll('span.zi-run').length).toBe(2);
  });

  it('api.get deduplicates concurrent in-flight requests and caches with ttlMs until invalidated', async () => {
    let resolveFetch;
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation(
      () =>
        new Promise((res) => {
          resolveFetch = () =>
            res(
              /** @type {any} */ ({
                ok: true,
                status: 200,
                json: async () => ({ ok: true, n: 1 }),
              })
            );
        })
    );

    const p1 = api.get('/api/test-dedupe', { ttlMs: 5000 });
    const p2 = api.get('/api/test-dedupe', { ttlMs: 5000 });
    resolveFetch();
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1).toEqual({ ok: true, n: 1 });
    expect(r2).toEqual({ ok: true, n: 1 });
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // Subsequent call within ttlMs hits cache
    const r3 = await api.get('/api/test-dedupe', { ttlMs: 5000 });
    expect(r3).toEqual({ ok: true, n: 1 });
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // Invalidating clears cache
    api.invalidateCache('/api/test');
    const p4 = api.get('/api/test-dedupe', { ttlMs: 5000 });
    resolveFetch();
    await p4;
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it('uses compositor-only windowFocusPulse, CSS containment, lazy container modals, and paginated browse', () => {
    const stageCss = readFileSync(resolve(__dirname, '../styles/05-studio-stage.css'), 'utf8');
    const a11yCss = readFileSync(resolve(__dirname, '../styles/03-performance-a11y.css'), 'utf8');
    const cwJs = readFileSync(resolve(__dirname, '../components/containers-manager.js'), 'utf8');
    const fmJs = readFileSync(resolve(__dirname, '../components/file-manager.js'), 'utf8');
    // the pulse scales with the `scale` property: `transform` would undo a centring translate
    expect(stageCss).toMatch(/@keyframes windowFocusPulse \{[^}]*scale: 0\.992/);
    expect(stageCss).not.toMatch(/@keyframes windowFocusPulse \{[^}]*transform:/);
    expect(stageCss).not.toContain('animation: windowFocusPulse 0.8s');
    expect(a11yCss).toContain('contain: layout style paint');
    // a window behind another keeps Appearance's glass
    expect(a11yCss).not.toContain(':not(.active-window)');
    expect(cwJs).not.toContain("from './container-modal.js'");
    expect(cwJs).toContain("import('./container-modal.js')");
    expect(fmJs).toContain('limit=200&offset=0');
  });
});
