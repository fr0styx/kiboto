/**
 * Files redesign: the app is called "Files" wherever it is shown (window, Start, dock, desktop icon,
 * every other app's "Open in Files" line), in all five languages. "File Explorer" still finds it in
 * search. Windows' own File Explorer (the SMB hints) keeps its name: it is another program.
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, afterEach } from 'vitest';

const { appById, APPS } = await import('../app-registry.js');
const { search } = await import('../components/search-match.js');
const { fmWindowHtml } = await import('../components/fm-window-template.js');
const { t, setLanguage } = await import('../i18n.js');

const SRC = path.resolve(__dirname, '..');
const locale = (lang) => fs.readFileSync(path.join(SRC, 'locales', `${lang}.js`), 'utf8');
const view = (/** @type {any} */ e) => ({ name: e.title(), keys: e.keywords, sub: e.subtitle?.() || '' });

afterEach(async () => {
  await setLanguage('en');
});

describe('the name', () => {
  it.each([
    ['en', 'Files'],
    ['de', 'Dateien'],
    ['es', 'Archivos'],
    ['fr', 'Fichiers'],
    ['zh', '文件'],
  ])('is %s "%s" in Start, the dock and the window', async (lang, name) => {
    await setLanguage(lang);
    expect(appById('fm')?.title()).toBe(name);
    expect(t('fm.title', 'Files')).toBe(name);
    const doc = new DOMParser().parseFromString(String(fmWindowHtml({ id: 'w', prefix: 'w-' })), 'text/html');
    expect(doc.querySelector('.fm-title-main')?.textContent).toBe(name);
  });

  it('no locale names Kiboto’s own app File Explorer any more; Windows’ File Explorer keeps its name', () => {
    const old = {
      en: /File Explorer/,
      de: /Datei-Explorer/,
      es: /xplorador de archivos/,
      fr: /xplorateur de fichiers/,
    };
    for (const [lang, re] of Object.entries(old)) {
      const lines = locale(lang)
        .split('\n')
        .filter((l) => re.test(l) && !/"(?:sc\.windows|vmx\.share_win)"/.test(l));
      expect(lines, lang).toEqual([]);
    }
    expect(locale('en')).toMatch(/"vmx\.share_win": "Windows reaches NAS folders over the network: in File Explorer/);
  });

  it('the desktop icon says Files before any translation loads', () => {
    const page = fs.readFileSync(path.join(SRC, '..', 'index.html'), 'utf8');
    expect(page).toMatch(/<span class="icon-text" data-i18n="dock\.file_manager">Files<\/span>/);
  });
});

describe('search', () => {
  it.each(['file explorer', 'explorer', 'files', 'file manager'])('"%s" finds Files', (q) => {
    const found = search(q, APPS, 'en', view);
    expect(found[0]?.id, q).toBe('fm');
  });
});
