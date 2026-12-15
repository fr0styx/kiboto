import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { describe, it, expect, vi, afterEach } from 'vitest';
import enLate from '../locales/en-late.js';
import { collectEnLate } from '../../scripts/build-en-boot.mjs';

// Keys built at run time (alerts, job titles, drive findings) read in Kiboto's English, not the
// server's: they load right after the page opens, never with the first paint.
describe('English keys built at run time (en-late)', () => {
  afterEach(() => {
    localStorage.removeItem('kiboto_language');
    vi.resetModules();
  });

  // the boot file is checked against the builder in i18n_en_boot_sync; one scan here is enough
  it('matches what the builder computes and stays small', { timeout: 30_000 }, async () => {
    expect(enLate).toEqual(await collectEnLate(process.cwd()));
    expect(enLate['alert.app_ask.title']).toBe('{who} asks for {app}');
    expect(enLate['dh.f.attribute_failing.title']).toBeUndefined(); // Drive Health's own: in its window's part
    expect(Object.keys(enLate).some((k) => k.startsWith('jobs.t.'))).toBe(true);
    const raw = fs.readFileSync(path.join(process.cwd(), 'frontend/src/locales/en-late.js'));
    expect(zlib.brotliCompressSync(raw).length).toBeLessThan(30_000);
  });

  it('an English user gets them after the page opens, and the labels are filled in again', async () => {
    vi.resetModules();
    localStorage.setItem('kiboto_language', 'en');
    const m = await import('../i18n.js');
    await m.setLanguage('en');
    const key = 'alert.app_ask.title';
    expect(m.t(key, 'the server says this')).toBe('the server says this');
    document.body.innerHTML = `<span data-i18n="${key}">the server says this</span>`;
    const changed = vi.fn();
    window.addEventListener('kiboto:lang-changed', changed);
    expect(await m.loadEnglishLate()).toBe(true);
    expect(m.t(key, 'the server says this')).toBe('{who} asks for {app}');
    expect(document.querySelector('span')?.textContent).toBe('{who} asks for {app}');
    expect(changed).toHaveBeenCalledTimes(1);
    expect(m.TRANSLATIONS.en).toBeUndefined(); // still not the whole dictionary
    expect(await m.loadEnglishLate()).toBe(true); // once
    expect(changed).toHaveBeenCalledTimes(1);
    window.removeEventListener('kiboto:lang-changed', changed);
  });

  it('a failed load can be tried again and changes nothing', async () => {
    vi.resetModules();
    const m = await import('../i18n.js');
    await m.setLanguage('en');
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(await m.loadEnglishLate(() => Promise.reject(new Error('offline')))).toBe(false);
    expect(m.t('alert.app_ask.title', 'server words')).toBe('server words');
    expect(await m.loadEnglishLate(() => Promise.resolve({ default: { 'x.late': 'Late' } }))).toBe(true);
    expect(m.t('x.late', 'x')).toBe('Late');
    warn.mockRestore();
  });

  it('a German user never loads it: German has every key already', async () => {
    vi.resetModules();
    const m = await import('../i18n.js');
    await m.loadRestOfLanguage(); // signed in: the whole language (UI-19)
    await m.setLanguage('de');
    expect(m.t('alert.app_ask.title', 'x')).not.toBe('x');
    await m.loadTexts('drives'); // a window's own keys come with the window (langsplit-a)
    expect(m.t('dh.f.attribute_failing.title', 'x')).not.toBe('x');
  });
});
