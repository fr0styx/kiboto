/** SET-20: "Search settings" finds the Settings pages by name and by everyday words. */
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { setLanguage } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { initSpotlight, spotlightMatches, loadSpotlightPages, relabelSpotlight } from '../components/spotlight.js';
import { PAGES, TABS, TASKS, pageItems, tabItems, taskItems, words } from '../components/spotlight-pages.js';

/** What a search finds, each as its name and the line under it (as Start's search shows them). */
const titles = (q) => spotlightMatches(q).map((i) => `${i.title} ${i.subtitle || ''}`);

// household words and the page each should find
const ASKED = [
  ['tailscale', 'Away from home'],
  ['password', 'Security'],
  ['wallpaper', 'Appearance'],
  ['battery', 'Power'],
  ['kids', 'People'],
  ['restore', 'Backup'],
  ['fans', 'Hardware'],
  ['update', 'General'],
  ['samba', 'Shared folders'],
  ['what happened', 'Performance'],
  ['activity', 'Performance'], // the page's old name still finds it (Activity is the app now)
  ['slow', 'Performance'],
  ['sign out', 'My account'],
  ['time zone', 'Time, language and region'],
  ['fan curve', 'Fans'],
  ['dropbox', 'Cloud drives'],
  ['dark mode', 'Switch between dark and light'],
  ['fan noise', 'Make the fans quieter'],
  ['add a person', 'Add a person'],
  ['deleted', 'Get a file back'],
];

describe('Spotlight finds Settings pages (SET-20)', () => {
  beforeAll(async () => {
    document.body.innerHTML = '';
    initSpotlight();
    await loadSpotlightPages();
  });

  it.each(ASKED)('"%s" finds %s', (word, page) => {
    expect(titles(word).some((x) => x.includes(page))).toBe(true);
  });

  it('every page has a route and words, and opens its route', () => {
    for (const [route] of PAGES)
      expect(pageItems().find((i) => i.id === `page-${route}`).keywords.length).toBeGreaterThan(2);
    window.openManagementSection = vi.fn();
    pageItems()
      .find((i) => i.route === 'away')
      .run();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-network-wireguard');
    delete window.openManagementSection;
    expect(words(' A, b ,, ')).toEqual(['a', 'b']);
    expect(words(undefined)).toEqual([]);
    expect(tabItems()).toHaveLength(TABS.length);
    window.openManagementSection = vi.fn();
    const history = tabItems().find((i) => i.id === 'tab-mgmt-pane-events');
    expect(history.title).toBe('History'); // the tab's own name on Performance, not "Event Log"
    history.run();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-events');
    delete window.openManagementSection;
    expect(() => tabItems()[0].run()).not.toThrow();
    expect(taskItems()).toHaveLength(TASKS.length);
    const fans = taskItems().find((i) => i.id === 'task-fans');
    expect(fans.subtitle).toBe('Hardware · Settings');
    window.openManagementSection = vi.fn();
    fans.run();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-hardware-fans');
    taskItems()
      .find((i) => i.id === 'task-share')
      .run();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-storage-shares');
    delete window.openManagementSection;
  });

  it('hides a page this account cannot open', () => {
    KibotoEventBus.emit('session:user', { username: 'kid', scopes: ['shares:read'] });
    expect(titles('tailscale').some((x) => x.includes('Away from home'))).toBe(false);
    KibotoEventBus.emit('session:user', null);
  });

  it('finds German words, and English ones still, after a change of language', async () => {
    await setLanguage('de');
    relabelSpotlight();
    expect(titles('passwort ändern').some((x) => x.includes('Mein Passwort ändern'))).toBe(true);
    expect(titles('lüfter').some((x) => x.includes('Hardware'))).toBe(true);
    expect(titles('battery').some((x) => x.includes('Strom') || x.includes('Power') || x.includes('USV'))).toBe(true);
    await setLanguage('en');
    relabelSpotlight();
  });
});
