import { describe, it, expect, vi, afterEach } from 'vitest';

// PERF-9: a German user doesn't download the English strings unless one is missing
describe('English only for missing keys (PERF-9)', () => {
  afterEach(() => {
    localStorage.removeItem('kiboto_language');
    vi.resetModules();
  });

  it('loads only the saved language at start, and English on the first missing key', async () => {
    vi.resetModules();
    localStorage.setItem('kiboto_language', 'de');
    const m = await import('../i18n.js');
    await m.loadRestOfLanguage(); // signed in: the whole language (UI-19)
    await m.setLanguage('de');
    expect(m.TRANSLATIONS.de).toBeDefined();
    expect(m.TRANSLATIONS.en).toBeUndefined();
    expect(m.t('fm.search_results', 'Found {count} item(s)', { count: 2 })).toBe('2 Elemente gefunden');
    expect(m.TRANSLATIONS.en).toBeUndefined(); // a key German has: still no English
    // a key with its English beside it (a window's, before the window opened): that English, nothing fetched
    expect(m.t('no.such.key', 'Fallback text')).toBe('Fallback text');
    expect(m.TRANSLATIONS.en).toBeUndefined();
    expect(m.t('no.such.key')).toBe('no.such.key'); // nothing to show but the key: then English
    await vi.waitFor(() => expect(m.TRANSLATIONS.en).toBeDefined());
  });

  it('an English user boots without fetching the full en.js dictionary', async () => {
    vi.resetModules();
    localStorage.setItem('kiboto_language', 'en');
    const m = await import('../i18n.js');
    await m.setLanguage('en');
    expect(m.TRANSLATIONS.en).toBeUndefined();
    expect(m.t('dsc.ups', 'UPS & Power Integrity')).toBe('Power'); // a fallback older than its en.js text
    expect(m.t('fm.search_results', 'Found {count} item(s)', { count: 2 })).toBe('Found 2 items');
    // A fallback-less unknown key triggers full en.js on demand
    expect(m.t('no.such.key')).toBe('no.such.key');
    await vi.waitFor(() => expect(m.TRANSLATIONS.en).toBeDefined());
  });

  it('switching from a non-English language back to English loads full en.js to restore DOM text', async () => {
    vi.resetModules();
    localStorage.setItem('kiboto_language', 'de');
    const m = await import('../i18n.js');
    await m.setLanguage('de');
    expect(m.TRANSLATIONS.en).toBeUndefined();
    await m.setLanguage('en');
    expect(m.TRANSLATIONS.en).toBeDefined();
  });
});
