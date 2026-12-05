// The one search matcher (search-match.js), shared by Start's search and Spotlight: folding (accents,
// width, case, ß, Turkish ı, German ae/oe/ue), fixed tiers, search words and the line under an entry,
// one typo from 4 letters, Han characters, and a search box that waits for a composed word.
import { describe, it, expect, vi } from 'vitest';
import { fold, imeSafe, oneEditApart, search, tier, words } from '../components/search-match.js';

const item = (name, keys = [], sub = '') => ({ name, keys, sub });
const names = (q, items, locale = 'en') => search(q, items, locale).map((i) => i.name);

describe('folding', () => {
  it('folds German: ß is ss, umlauts lose their dots, and ae/oe/ue find them too', () => {
    expect(fold('Straße')).toBe('strasse');
    expect(fold('Größe')).toBe('grosse');
    expect(fold('Lüfter')).toBe('lufter');
    const items = [item('Müll'), item('Lüfter'), item('Öffnen'), item('Straße')];
    expect(names('mull', items)).toEqual(['Müll']);
    expect(names('muell', items)).toEqual(['Müll']); // as typed without umlauts
    expect(names('luef', items)).toEqual(['Lüfter']);
    expect(names('oeff', items)).toEqual(['Öffnen']);
    expect(names('strasse', items)).toEqual(['Straße']);
    expect(names('STRASSE', items)).toEqual(['Straße']);
  });

  it('folds Turkish dotless and dotted i, and the letters with no decomposition', () => {
    expect(fold('ılık')).toBe('ilik');
    expect(fold('İzmir')).toBe('izmir');
    expect(names('izmir', [item('İzmir'), item('Paris')])).toEqual(['İzmir']);
    expect(names('disk', [item('Dışkı yedek')])).toEqual(['Dışkı yedek']); // ı is i, ş is s
    expect(names('dişk', [item('Disk usage')])).toEqual(['Disk usage']); // on both sides
    expect(fold('Øre Łódź Æsir Œuvre Đuro Þing')).toBe('ore lodz aesir oeuvre duro thing');
  });

  it('folds full-width letters and digits', () => {
    expect(fold('Ｄｏｃｋｅｒ １２')).toBe('docker 12');
    expect(names('docker', [item('Ｄｏｃｋｅｒ')])).toEqual(['Ｄｏｃｋｅｒ']);
    expect(names('ｐｈｏ', [item('Photos')])).toEqual(['Photos']);
  });

  it('words split on spaces, punctuation, camelCase and Han runs', () => {
    expect(words('Drive-Health monitor')).toEqual(['drive', 'health', 'monitor']);
    expect(words('myApps')).toEqual(['my', 'apps']);
    expect(words('Kiboto文件')).toEqual(['kiboto', '文件']);
    expect(words(undefined)).toEqual([]);
  });
});

describe('tiers', () => {
  it('ranks the name first, then search words, then a part of a word anywhere, then a typo', () => {
    expect(tier('photos', item('Photos'))).toBe(1);
    expect(tier('pho', item('Photos'))).toBe(2);
    expect(tier('expl', item('File Explorer'))).toBe(3);
    expect(tier('fe', item('File Explorer'))).toBe(4);
    expect(tier('album', item('Photos', ['albums']))).toBe(5);
    expect(tier('noise', item('Make the fans quieter', ['fan noise']))).toBe(5); // a word inside a search phrase
    expect(tier('rer', item('File Explorer'))).toBe(6);
    expect(tier('ature', item('Refresh', [], 'Read temperatures now'))).toBe(6); // the line under it
    expect(tier('exlporer', item('File Explorer'))).toBe(7);
    expect(tier('albmus', item('Photos', ['albums']))).toBe(7); // a typo in a search word
    expect(tier('r', item('File Explorer'))).toBe(0); // one Latin letter only at the start of a word
    expect(tier('exl', item('File Explorer'))).toBe(0); // no typos under 4 letters
    expect(tier('', item('Photos'))).toBe(0);
    expect(tier('x', item('Photos', [null, 3]))).toBe(0); // odd search words are ignored
  });

  it('one edit apart: changed, added, dropped or swapped letters', () => {
    expect(oneEditApart('fiels', 'files')).toBe(true);
    expect(oneEditApart('filss', 'files')).toBe(true);
    expect(oneEditApart('file', 'files')).toBe(true);
    expect(oneEditApart('filees', 'files')).toBe(true);
    expect(oneEditApart('flies', 'filex')).toBe(false);
    expect(oneEditApart('fi', 'files')).toBe(false);
  });

  it('one Han character is enough, and Han names match inside', () => {
    const items = [item('文件管理'), item('照片'), item('设置', ['shezhi'])];
    expect(names('件', items, 'zh')).toEqual(['文件管理']);
    expect(names('照', items, 'zh')).toEqual(['照片']);
    expect(names('shez', items, 'zh')).toEqual(['设置']);
  });

  it('sorts by tier, then by name in the reader’s language, the same while a word grows', () => {
    const items = [item('Files'), item('File Explorer'), item('Profiles'), item('Ärger', ['file'])];
    expect(names('fil', items)).toEqual(['File Explorer', 'Files', 'Ärger', 'Profiles']);
    expect(names('file', items)).toEqual(['File Explorer', 'Files', 'Ärger', 'Profiles']);
    expect(names('  ', items)).toEqual([]);
  });

  it('reads entries of another shape through a view', () => {
    const spot = [{ title: 'Snapshot a pool', keywords: ['zfs'], subtitle: 'Take a snapshot now' }];
    const view = (i) => ({ name: i.title, keys: i.keywords, sub: i.subtitle });
    expect(search('zfs', spot, 'en', view)).toEqual(spot);
    expect(search('now', spot, 'en', view)).toEqual(spot);
  });
});

describe('a search box that waits for a composed word', () => {
  it('searches on each change, not while composing, and once the word is done', () => {
    const input = document.createElement('input');
    const seen = vi.fn();
    const ime = imeSafe(input, seen);
    input.value = 'p';
    input.dispatchEvent(new InputEvent('input'));
    expect(seen).toHaveBeenLastCalledWith('p');
    input.dispatchEvent(new CompositionEvent('compositionstart'));
    input.value = 'zhao';
    input.dispatchEvent(new InputEvent('input', { isComposing: true }));
    input.dispatchEvent(new InputEvent('input')); // a browser that sends the flag late
    expect(seen).toHaveBeenCalledTimes(1);
    expect(ime.busy(new KeyboardEvent('keydown', { key: 'Enter' }))).toBe(true); // still composing
    input.value = '照片';
    input.dispatchEvent(new CompositionEvent('compositionend'));
    expect(seen).toHaveBeenLastCalledWith('照片');
    expect(ime.busy(new KeyboardEvent('keydown', { key: 'Enter' }))).toBe(false);
    expect(ime.busy(new KeyboardEvent('keydown', { key: 'Enter', keyCode: 229 }))).toBe(true); // Safari's late Enter
    expect(ime.busy(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true }))).toBe(true);
    expect(ime.busy(undefined)).toBe(false);
  });
});
