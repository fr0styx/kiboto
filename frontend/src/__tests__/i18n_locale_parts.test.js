// langsplit-a (owner 15 Dec 2026: "Split per window"): each app window loads its own words when it opens;
// the shell's words load after sign-in (the other languages) or with the page (English).
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { PARTS, TOPICS, assignKeys, moduleOwners } from '../../scripts/locale-parts.mjs';
import { LANGS, collectLocaleParts, partSource } from '../../scripts/build-en-boot.mjs';
import enBoot from '../locales/en-boot.js';
import enLate from '../locales/en-late.js';

const ROOT = process.cwd();
const BUDGETS = JSON.parse(fs.readFileSync(path.join(ROOT, 'frontend/scripts/locale-parts-budget.json'), 'utf8'));
const brotli = (words) => zlib.brotliCompressSync(Buffer.from(partSource(words))).length;

afterEach(() => {
  localStorage.removeItem('kiboto_language');
  vi.restoreAllMocks();
  vi.resetModules();
});

describe('which window each key belongs to (locale-parts.mjs)', () => {
  it('finds every window, each waiting for its words at its top, and no shell module importing one', async () => {
    const { problems } = await assignKeys(ROOT);
    expect(problems).toEqual([]);
    for (const roots of Object.values(PARTS))
      for (const r of roots) expect(fs.existsSync(path.join(ROOT, 'frontend', r))).toBe(true);
  });

  it('names a missing wait, a shell module importing a window and a t() before any words', () => {
    const { text } = moduleOwners(ROOT);
    const files = { ...text };
    files['src/components/jobs-app.js'] = "import { t } from '../i18n.js';\nexport const x = 1;\n";
    files['src/main.js'] += "\nimport './components/jobs-app.js';\nconst early = t('a.b');\n";
    const { problems } = moduleOwners(ROOT, files);
    expect(problems).toContain(
      "src/components/jobs-app.js: does not wait for its words at its top (await loadTexts('jobs'))"
    );
    expect(problems).toContain('src/main.js: imports src/components/jobs-app.js without import()');
    expect(problems.some((p) => p.endsWith('t() runs before any words are in'))).toBe(true);
  });

  it('keeps what it read of each module for the next run, and reads again what other readers kept', async () => {
    // a whole-tree parse takes seconds on a busy machine: an unchanged module is read once
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-locale-parts-'));
    const kept = path.join(tmp, 'node_modules/.cache/kiboto-locale-parts.json');
    /** @type {Record<string, string>} */
    const tree = { 'index.html': '<script type="module" src="/src/a.js"></script>', 'console-share/index.html': '' };
    Object.assign(tree, {
      'watch/index.html': '',
      'port-test/index.html': '',
      'src/windows/management-window.html': '',
    });
    Object.assign(tree, { 'src/a.js': "import './b.js';\n", 'src/b.js': 'export const b = 1;\n' });
    for (const [part, roots] of Object.entries(PARTS))
      for (const r of roots) tree[r] = r.endsWith('.js') ? `await loadTexts('${part}');\n` : '';
    const fresh = async () => {
      vi.resetModules();
      return import('../../scripts/locale-parts.mjs');
    };
    try {
      expect((await fresh()).moduleOwners(tmp, { ...tree }).mods['src/a.js'].stat).toEqual(['src/b.js']);
      const saved = JSON.parse(fs.readFileSync(kept, 'utf8'));
      expect(Object.keys(saved.readings)).toHaveLength(Object.keys(tree).filter((f) => f.endsWith('.js')).length);
      // the next run takes a module's reading from the file: a planted one shows it was used
      for (const r of Object.values(saved.readings)) r.stat = r.stat.map(() => './planted.js');
      fs.writeFileSync(kept, JSON.stringify(saved));
      const next = await fresh();
      expect(() => next.moduleOwners(tmp, { ...tree })).toThrow('src/a.js: cannot find ./planted.js');
      // kept by other readers (or unreadable): every module is read again
      fs.writeFileSync(kept, JSON.stringify({ ...saved, reader: 'older' }));
      expect((await fresh()).moduleOwners(tmp, { ...tree }).mods['src/a.js'].stat).toEqual(['src/b.js']);
      fs.writeFileSync(kept, '{');
      expect((await fresh()).moduleOwners(tmp, { ...tree }).problems).toEqual([]);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it(
    "puts each key a window's modules write out in that window's part or the shell's, in every language",
    { timeout: 60_000 },
    async () => {
      const { text, ownerOf } = moduleOwners(ROOT);
      const parts = await collectLocaleParts(ROOT);
      const signin = {};
      for (const lang of LANGS.filter((l) => l !== 'en'))
        signin[lang] = (await import(`../locales/signin-${lang}.js`)).default;
      const english = new Set([...Object.keys(enBoot), ...Object.keys(enLate)]);
      for (const name of Object.keys(parts))
        if (name.startsWith('en-') && name !== 'en-shared' && !name.startsWith('en-full-'))
          for (const k of Object.keys(parts[name])) english.add(k);
      const wrong = [];
      for (const [rel, src] of Object.entries(text)) {
        const part = ownerOf(rel);
        const used = [
          ...src.matchAll(/\bt\(\s*(['"])([\w.-]+)\1/g),
          ...src.matchAll(/\bdata-i18n(?:-[\w-]+)?="([\w.-]+)"/g),
        ].map((m) => m[2] || m[1]);
        for (const k of used)
          for (const lang of LANGS) {
            // a topic's file (the server's confirmations) waits for the topic's words before it asks
            const topic = Object.keys(TOPICS).find(
              (n) => k.startsWith(TOPICS[n].prefix) && TOPICS[n].files.includes(rel)
            );
            const own = parts[`${lang}-${topic || part}`] || {};
            if (lang === 'en') {
              // English shows the text beside each t() call: only a key with words of its own needs them here
              if (english.has(k) && !(k in own) && !(k in enBoot) && !(k in enLate)) wrong.push(`${rel}: ${k} (en)`);
              const ownFull = parts[`en-full-${topic || part}`] || {};
              if (!(k in ownFull) && !(k in parts['en-shared'])) {
                const anyFull = Object.entries(parts).some(
                  ([n, words]) => (n === 'en-shared' || n.startsWith('en-full-')) && k in words
                );
                if (anyFull) wrong.push(`${rel}: ${k} (en-full, ${part})`);
              }
            } else if (!(k in own) && !(k in parts[`${lang}-shared`]) && !(k in signin[lang])) {
              const all = Object.values(parts).some((words) => k in words);
              if (all) wrong.push(`${rel}: ${k} (${lang}, ${part})`);
            }
          }
      }
      expect(wrong).toEqual([]);
    }
  );

  it('keeps each part and the shell within its budget, and gives every part one', { timeout: 60_000 }, async () => {
    const parts = await collectLocaleParts(ROOT);
    const over = [];
    for (const [name, words] of Object.entries(parts)) {
      if (name.endsWith('-shared')) continue; // i18n_language_budget.test.js; English: en-boot, en-late
      if (name.startsWith('en-full-')) {
        const deBudget = BUDGETS[`de-${name.slice('en-full-'.length)}`];
        if (!deBudget) over.push(`${name}: no budget`);
        else if (brotli(words) >= deBudget) over.push(`${name}: ${brotli(words)} >= ${deBudget}`);
        continue;
      }
      if (!BUDGETS[name]) over.push(`${name}: no budget`);
      else if (brotli(words) >= BUDGETS[name]) over.push(`${name}: ${brotli(words)} >= ${BUDGETS[name]}`);
    }
    expect(over).toEqual([]);
    for (const name of Object.keys(BUDGETS)) expect(parts[name], name).toBeDefined();
  });
});

describe('a window waits for its words (i18n.js loadTexts)', () => {
  it('loads them in the language in use, once, and fills in the page', async () => {
    const m = await import('../i18n.js');
    await m.loadRestOfLanguage();
    await m.setLanguage('de', { remember: false });
    const { default: files } = await import('virtual:locale-part/de-files');
    const key = Object.keys(files)[0];
    expect(m.t(key, 'English')).toBe('English'); // not yet: the window has not opened
    document.body.innerHTML = `<span data-i18n="${key}">English</span>`;
    expect(await m.loadTexts('files')).toBe(true);
    expect(m.t(key, 'English')).toBe(files[key]);
    expect(document.querySelector('span')?.textContent).toBe(files[key]);
    expect(m.loadTexts('files')).toBe(m.loadTexts('files'));
  });

  it("switching language brings the open windows' words in the new language before the page redraws", async () => {
    const m = await import('../i18n.js');
    await m.loadRestOfLanguage();
    await m.setLanguage('de', { remember: false });
    await m.loadTexts('vms');
    const { default: fr } = await import('virtual:locale-part/fr-vms');
    const key = Object.keys(fr)[0];
    let seen = '';
    window.addEventListener('kiboto:lang-changed', () => (seen = m.t(key, 'English')), { once: true });
    await m.setLanguage('fr', { remember: false });
    expect(seen).toBe(fr[key]);
  });

  it('English: a window brings the words its keys have in en.js', async () => {
    localStorage.setItem('kiboto_language', 'en');
    const m = await import('../i18n.js');
    await m.setLanguage('en');
    const { default: drives } = await import('virtual:locale-part/en-drives');
    const [key, words] = Object.entries(drives)[0];
    expect(m.t(key, 'the server says this')).toBe('the server says this');
    await m.loadTexts('drives');
    expect(m.t(key, 'the server says this')).toBe(words);
    expect(m.TRANSLATIONS.en).toBeUndefined(); // still not the whole dictionary
    expect(await m.loadTexts('no-such-window')).toBe(true); // a window with no words of its own
  });

  it("a part that can't be loaded leaves each key its English, and is tried again next time", async () => {
    const m = await import('../i18n.js');
    await m.loadRestOfLanguage();
    await m.setLanguage('de', { remember: false });
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(await m.loadTexts('kib', () => Promise.reject(new Error('offline')))).toBe(false);
    expect(warn).toHaveBeenCalled();
    expect(m.t('kib.only.key', 'English words')).toBe('English words');
    const list = () =>
      Promise.resolve({ PARTS: { 'de-kib': () => Promise.resolve({ default: { 'kib.only.key': 'Deutsch' } }) } });
    expect(await m.loadTexts('kib', list)).toBe(true);
    expect(m.t('kib.only.key', 'English words')).toBe('Deutsch');
  });

  it('partitions every string in en.js across en-shared and en-full-<part>', async () => {
    const { default: en } = await import('../locales/en.js');
    const parts = await collectLocaleParts(ROOT);
    const seen = new Set();
    for (const [name, words] of Object.entries(parts)) {
      if (name !== 'en-shared' && !name.startsWith('en-full-')) continue;
      for (const [k, v] of Object.entries(words)) {
        expect(seen.has(k), `duplicate English key ${k} in ${name}`).toBe(false);
        expect(v).toBe(en[k]);
        seen.add(k);
      }
    }
    const allStringKeys = Object.keys(en).filter((k) => typeof en[k] === 'string');
    expect(seen.size).toBe(allStringKeys.length);
  });

  it('switching de -> en restores both shell and open-window strings via en-shared and en-full-<part>', async () => {
    const m = await import('../i18n.js');
    await m.loadRestOfLanguage();
    await m.setLanguage('de', { remember: false });
    await m.loadTexts('files');
    const { default: deFiles } = await import('virtual:locale-part/de-files');
    const { default: enFiles } = await import('virtual:locale-part/en-files');
    const { default: enFullFiles } = await import('virtual:locale-part/en-full-files');
    // Pick a Files key NOT in en-files overrides so restoring it proves en-full-files loaded
    const key = Object.keys(enFullFiles).find((k) => !(k in enFiles) && deFiles[k] && deFiles[k] !== enFullFiles[k]);
    expect(key).toBeDefined();
    document.body.innerHTML = `<span data-i18n="${key}">${deFiles[key]}</span>`;
    expect(m.t(key, 'fallback')).toBe(deFiles[key]);
    await m.setLanguage('en', { remember: false });
    expect(m.t(key)).toBe(enFullFiles[key]);
    expect(document.querySelector('span')?.textContent).toBe(enFullFiles[key]);
  });

  it('switching en -> de -> en upgrades an already-opened en-<part> to en-full-<part>', async () => {
    localStorage.setItem('kiboto_language', 'en');
    const m = await import('../i18n.js');
    await m.setLanguage('en', { remember: false });
    await m.loadTexts('files');
    expect(m.TRANSLATIONS.en).toBeUndefined(); // pure English boot: only en-files overrides loaded
    await m.loadRestOfLanguage();
    await m.setLanguage('de', { remember: false });
    const { default: deFiles } = await import('virtual:locale-part/de-files');
    const { default: enFiles } = await import('virtual:locale-part/en-files');
    const { default: enFullFiles } = await import('virtual:locale-part/en-full-files');
    const key = Object.keys(enFullFiles).find((k) => !(k in enFiles) && deFiles[k] && deFiles[k] !== enFullFiles[k]);
    expect(key).toBeDefined();
    document.body.innerHTML = `<span data-i18n="${key}">${deFiles[key]}</span>`;
    await m.setLanguage('en', { remember: false });
    expect(m.TRANSLATIONS.en?.[key]).toBe(enFullFiles[key]);
    expect(document.querySelector('span')?.textContent).toBe(enFullFiles[key]);
  });

  it('fallback-less miss in another language loads en-shared and open en-full-<part>', async () => {
    const m = await import('../i18n.js');
    await m.loadRestOfLanguage();
    await m.setLanguage('de', { remember: false });
    await m.loadTexts('files');
    const { default: enFullFiles } = await import('virtual:locale-part/en-full-files');
    const key = Object.keys(enFullFiles)[0];
    // Simulate a missing key in German so t() triggers _fetchEnglishForMisses()
    delete m.TRANSLATIONS.de[key];
    expect(m.TRANSLATIONS.en).toBeUndefined();
    expect(m.t(key)).toBe(key);
    await vi.waitFor(() => expect(m.TRANSLATIONS.en?.[key]).toBe(enFullFiles[key]));
    expect(m.t(key)).toBe(enFullFiles[key]);
  });

  it("a language whose sign-in words can't be loaded is not called loaded", async () => {
    vi.doMock('../locales/signin-es.js', () => {
      throw new Error('offline');
    });
    const m = await import('../i18n.js');
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(await m.loadLanguage('es')).toBe(false);
    expect(warn).toHaveBeenCalled();
    vi.doUnmock('../locales/signin-es.js');
  });
});
