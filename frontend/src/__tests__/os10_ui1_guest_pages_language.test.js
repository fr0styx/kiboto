// OS10-UI-1: pages opened without signing in (a Watch-together invite, a console share link) show their words in
// the browser's language. Before, only the sign-in screen's part of the language loaded there, which holds none of
// these pages' words, so a German guest read English.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import de from '../locales/de.js';

afterEach(() => {
  localStorage.removeItem('kiboto_language');
  vi.resetModules();
  document.body.innerHTML = '';
});

describe('guest pages load the whole language', () => {
  it('initI18n({ full: true }) loads the whole language, not the sign-in part', async () => {
    localStorage.setItem('kiboto_language', 'de');
    const m = await import('../i18n.js');
    await m.initI18n({ full: true });
    expect(m.languagePartial('de')).toBe(false);
    expect(m.t('wtg.g_welcome', 'You are invited to watch a film together.')).toBe(de['wtg.g_welcome']);
    expect(m.t('cshare.opening', 'Opening the screen…')).toBe(de['cshare.opening']);
  });

  it('the Watch-together page greets a German guest in German', async () => {
    localStorage.setItem('kiboto_language', 'de');
    const page = readFileSync('frontend/watch/index.html', 'utf8');
    document.body.innerHTML = page.slice(page.indexOf('<body>') + 6, page.indexOf('</body>'));
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: false, status: 401, json: async () => ({ why: 'no_cookie' }) }))
    );
    window.history.replaceState(null, '', '/watch/');
    const { boot } = await import('../watch-page.js'); // the page starts itself on import: no link yet
    await vi.waitFor(() => expect(document.getElementById('wt-note').textContent).toContain(de['wtg.g_no_cookie']));
    window.history.replaceState(null, '', `/watch/#zwt_${'c'.repeat(43)}`);
    await boot();
    vi.unstubAllGlobals();
    expect(document.getElementById('wt-note').textContent).toContain(de['wtg.g_welcome']);
  });

  it('the console share page speaks German before the screen opens', async () => {
    localStorage.setItem('kiboto_language', 'de');
    const page = readFileSync('frontend/console-share/index.html', 'utf8');
    document.body.innerHTML = page.slice(page.indexOf('<body>') + 6, page.indexOf('</body>'));
    window.history.replaceState(null, '', '/console-share/');
    const fetchMock = vi.fn(() => new Promise(() => {})); // the screen never answers: the page stays at "Opening"
    vi.stubGlobal('fetch', fetchMock);
    const { start } = await import('../console-share-page.js');
    start();
    await vi.waitFor(() => expect(document.getElementById('cs-note').textContent).toContain(de['cshare.opening']));
    vi.unstubAllGlobals();
  });
});
