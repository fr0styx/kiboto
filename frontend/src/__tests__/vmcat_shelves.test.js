/** The download catalog's shelves and search (catalog-shelves.js), shared by Disc images and the
 *  new machine's picker: an entry's shelf, also for an entry from an older Kiboto without one, a
 *  search by other names that ignores case, punctuation and spaces, and the chips. */
import { describe, it, expect } from 'vitest';
import { catalogMatch, onShelf, shelfChipsHtml, shelfOf, shelfWords } from '../components/vm/catalog-shelves.js';

const POP = {
  id: 'popos-2404',
  name: 'Pop!_OS 24.04 LTS',
  distribution: 'Pop!_OS',
  section: 'desktop',
  aliases: ['pop', 'cosmic'],
};
const MINT = {
  id: 'mint',
  name: 'Linux Mint 27 Cinnamon',
  section: 'desktop',
  aliases: ['mint'],
  description: 'Familiar.',
};
const OPN = { id: 'opnsense', name: 'OPNsense 26.7', section: 'network', aliases: ['opnsense', 'pfsense'] };
const ARCH = { id: 'arch', name: 'Arch Linux', section: 'server', version: '2026.12.01', aliases: ['archlinux'] };

describe('the shelves', () => {
  it('puts an entry on its section, and an older entry by its category', () => {
    expect(shelfOf(POP)).toBe('desktop');
    expect(shelfOf({ category: 'windows' })).toBe('desktop');
    expect(shelfOf({ guided_url: 'https://www.microsoft.com/x' })).toBe('desktop');
    expect(shelfOf({ id: 'haos', distribution: 'Home Assistant' })).toBe('home');
    expect(shelfOf({ network: 'home' })).toBe('home');
    expect(shelfOf({ category: 'appliance' })).toBe('network');
    expect(shelfOf({ category: 'drivers' })).toBe('other');
    expect(shelfOf({ category: 'linux', section: 'nonsense' })).toBe('server');
    expect(shelfOf(null)).toBe('server');
    expect(shelfWords('home')).toBe('Home automation');
    expect(shelfWords('odd')).toBe('odd');
  });

  it('draws All and only the shelves something stands on, the chosen one pressed', () => {
    const div = document.createElement('div');
    div.innerHTML = String(shelfChipsHtml(['network', 'desktop'], 'network', 'data-x'));
    const chips = [...div.querySelectorAll('button')];
    expect(chips.map((b) => b.textContent)).toEqual(['All', 'Desktop', 'Network and firewall']);
    expect(chips.map((b) => b.getAttribute('data-x'))).toEqual(['all', 'desktop', 'network']);
    expect(chips.map((b) => b.getAttribute('aria-pressed'))).toEqual(['false', 'false', 'true']);
    expect(div.firstElementChild?.getAttribute('role')).toBe('group');
  });
});

describe('the search', () => {
  it('finds an entry by its other names, whatever the case, punctuation or spaces', () => {
    for (const q of ['popos', 'Pop!_OS', 'pop os', 'POP-OS', 'cosmic', '24.04', 'desktop'])
      expect(catalogMatch(POP, q)).toBe(true);
    expect(catalogMatch(OPN, 'pfSense')).toBe(true);
    expect(catalogMatch(MINT, 'linux mint')).toBe(true);
    expect(catalogMatch(MINT, 'familiar')).toBe(true); // the description too
    expect(catalogMatch(MINT, 'mint xfce')).toBe(false); // every word must be found
    expect(catalogMatch(ARCH, '  ')).toBe(true);
    expect(catalogMatch({ name: 'Réseau privé' }, 'reseau')).toBe(true); // accents ignored
    expect(catalogMatch({ name: 'Debian', aliases: ['服务器'] }, '服务器')).toBe(true); // every script stays
  });

  it('forgives a small typing slip in a longer word, never in a short one or a number', () => {
    const OMARCHY = { id: 'omarchy', name: 'Omarchy 4.6.1', distribution: 'Omarchy', aliases: ['omakub', 'hyprland'] };
    for (const q of ['omachy', 'omarhcy', 'omarchyy', 'omrachy', 'omarc', 'hyprlnad'])
      expect(catalogMatch(OMARCHY, q)).toBe(true);
    expect(catalogMatch({ name: 'Ubuntu Server 24.04' }, 'ubunut')).toBe(true);
    expect(catalogMatch({ name: 'Ubuntu Server 24.04' }, 'ubuntu 22.04')).toBe(false); // numbers exact
    expect(catalogMatch(OMARCHY, 'omx')).toBe(false); // too short to guess
    expect(catalogMatch(OMARCHY, 'windows')).toBe(false);
    expect(catalogMatch(MINT, 'mint xfce')).toBe(false);
  });

  it('leaves the entries of a shelf that match, in their order', () => {
    const all = [POP, MINT, OPN, ARCH, null];
    expect(onShelf(all).map((e) => e.id)).toEqual(['popos-2404', 'mint', 'opnsense', 'arch']);
    expect(onShelf(all, 'desktop').map((e) => e.id)).toEqual(['popos-2404', 'mint']);
    expect(onShelf(all, 'desktop', 'pfsense')).toEqual([]);
    expect(onShelf(all, 'all', 'arch').map((e) => e.id)).toEqual(['arch']);
    expect(onShelf(undefined, 'all', 'x')).toEqual([]);
  });
});
