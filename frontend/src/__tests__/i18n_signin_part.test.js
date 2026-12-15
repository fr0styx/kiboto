// UI-19: before anyone is signed in, a German, Chinese, French or Spanish browser loads only the sign-in
// screen's words of its language; the rest follows once someone is signed in.
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { SIGNIN_LANGS, collectSignIn, collectSignInKeys, signinMarkup } from '../../scripts/build-en-boot.mjs';
import de from '../locales/de.js';

afterEach(() => {
  localStorage.removeItem('kiboto_language');
  vi.resetModules();
});

describe("each language's sign-in words (signin-<lang>.js)", () => {
  it('match what the generator makes, and stay small', async () => {
    const want = await collectSignIn(process.cwd());
    for (const lang of SIGNIN_LANGS) {
      const file = path.join(process.cwd(), `frontend/src/locales/signin-${lang}.js`);
      const { default: part } = await import(`../locales/signin-${lang}.js`);
      expect(part).toEqual(want[lang]);
      expect(zlib.brotliCompressSync(fs.readFileSync(file)).length).toBeLessThan(10_000);
    }
  });

  it("hold the sign-in and lock screens' words and the sign-in script's", () => {
    const keys = collectSignInKeys(process.cwd());
    for (const k of ['login.btn', 'login.placeholder', 'lock.unlock', 'signin.passkey']) expect(keys).toContain(k);
    const page = fs.readFileSync(path.join(process.cwd(), 'frontend/index.html'), 'utf8');
    const part = signinMarkup(page);
    expect(part.startsWith('<div id="login-overlay"')).toBe(true);
    expect(part).toContain('id="lock-unlock-btn"');
    expect(part).not.toContain('id="suite-lang-select"'); // the desktop's top bar is not part of it
    expect(() => signinMarkup('<p>nothing</p>')).toThrow();
    expect(() => signinMarkup('<div id="login-overlay"></div><div id="lock-overlay"><div>')).toThrow();
  });
});

describe('the rest of the language after sign-in (i18n.js)', () => {
  it('signed out: only the sign-in words, no English fetched for the rest', async () => {
    localStorage.setItem('kiboto_language', 'de');
    const m = await import('../i18n.js');
    await m.setLanguage('de', { remember: false });
    expect(m.languagePartial('de')).toBe(true);
    expect(m.t('login.btn', 'Sign in')).toBe(de['login.btn']);
    expect(m.t('fm.search_results', 'Found {count} item(s)', { count: 2 })).toBe('Found 2 item(s)');
    await new Promise((r) => setTimeout(r, 0));
    expect(m.TRANSLATIONS.en).toBeUndefined(); // a key of the rest: its English beside it, not en.js
    let complete = false;
    m.textsComplete().then(() => (complete = true));
    await new Promise((r) => setTimeout(r, 0));
    expect(complete).toBe(false); // windows wait for the whole language

    const told = vi.fn();
    window.addEventListener('kiboto:lang-changed', told);
    document.body.innerHTML = `<span data-i18n="fm.search_title">Search</span>`;
    await m.loadRestOfLanguage();
    window.removeEventListener('kiboto:lang-changed', told);
    expect(m.languagePartial('de')).toBe(false);
    // the shell's words with the sign-in words; each window brings its own (langsplit-a)
    const { default: shared } = await import('virtual:locale-part/de-shared');
    const { default: signin } = await import('../locales/signin-de.js');
    expect(Object.keys(m.TRANSLATIONS.de).length).toBe(Object.keys({ ...shared, ...signin }).length);
    expect(m.t('fm.search_results', 'x', { count: 2 })).toBe('2 Elemente gefunden');
    expect(told).toHaveBeenCalled(); // parts drawn in code draw themselves again
    await m.textsComplete();
    expect(complete).toBe(true);
    if (de['fm.search_title']) expect(document.body.textContent).toBe(de['fm.search_title']);
  });

  it('signed in before the language is chosen: the whole language at once', async () => {
    const m = await import('../i18n.js');
    await m.loadRestOfLanguage(); // English in use: nothing to fill
    await m.setLanguage('fr', { remember: false });
    expect(m.languagePartial('fr')).toBe(false);
    await m.textsComplete();
  });

  it('signed in while the sign-in words were loading: the rest follows by itself', async () => {
    const m = await import('../i18n.js');
    const choosing = m.setLanguage('es', { remember: false });
    m.loadRestOfLanguage(); // English still in use at this moment
    await choosing;
    await vi.waitFor(() => expect(m.languagePartial('es')).toBe(false));
    await m.textsComplete();
  });

  it('English has no sign-in part and is never partial', async () => {
    const m = await import('../i18n.js');
    await m.setLanguage('en', { remember: false });
    expect(m.languagePartial()).toBe(false);
    await m.textsComplete();
  });
});
