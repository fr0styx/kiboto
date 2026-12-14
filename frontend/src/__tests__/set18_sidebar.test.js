/** SET-18 (X1, X2): the sidebar as approved (regrouped by setui-a, no Advanced group), and the links to its names. */
import { describe, it, expect, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ROUTES, routeFromHash } from '../router.js';
import { canOpen } from '../route-access.js';

const html = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const nav = () => html.slice(html.indexOf('<nav class="mgmt-sidebar-nav"'), html.indexOf('</nav>'));

describe('the sidebar (SET-18; regrouped by setui-a)', () => {
  it('has Overview and the twelve groups in order, in four clusters (setcv-a: Notifications is back, opening its app’s settings)', () => {
    const keys = [...nav().matchAll(/class="mgmt-sidebar-text" data-i18n="([a-z_.]+)"/g)].map((m) => m[1]);
    // the first row is the search field (SET-20), not an entry
    expect(nav().indexOf('id="mgmt-search-input"')).toBeLessThan(nav().indexOf('mgmt-sidebar-item'));
    const groups = [...nav().matchAll(/data-settings-group="([a-z]+)"/g)].map((m) => m[1]);
    expect(groups).toEqual([
      'you',
      'people',
      'storage',
      'folders',
      'backup',
      'apps',
      'network',
      'away',
      'security',
      'notifications',
      'hardware',
      'system',
    ]);
    expect(keys[0]).toBe('mgmt.sidebar_overview');
    expect(keys).toContain('setb.page_power'); // UPS and power use, a page of Hardware & power (polish-b)
    expect((nav().match(/mgmt-sidebar-cluster/g) || []).length).toBe(3); // lines between the four clusters
    expect(nav()).not.toContain('mgmt.cat_'); // no headings and no Advanced group any more
    expect(nav()).not.toContain('data-group="advanced"');
  });
  it('links to the new names open their places; the old ones still do', () => {
    const open = vi.fn();
    window.openManagementSection = open;
    for (const [route, target] of [
      ['people', 'mgmt-pane-users'],
      ['folders', 'mgmt-pane-storage-shares'],
      ['kib', 'mgmt-sec-ai'],
      ['away', 'mgmt-pane-network-wireguard'],
      ['notifications', 'mgmt-pane-notifications'],
      ['security', 'mgmt-pane-security'],
      ['general', 'mgmt-pane-about'],
      ['connections', 'mgmt-pane-connections'],
    ]) {
      expect(routeFromHash(`#/${route}`)).toBe(route);
      ROUTES[route]();
      expect(open).toHaveBeenLastCalledWith(target);
    }
    for (const old of ['users', 'shares', 'ai', 'network', 'backup']) expect(routeFromHash(`#/${old}`)).toBe(old);
  });

  it('a family member sees no household set-up entries; kids and guests not even About', () => {
    const family = { scopes: ['storage:read', 'shares:read'] };
    for (const r of ['away', 'notifications', 'security', 'connections', 'people', 'kib'])
      expect(canOpen(r, family)).toBe(false);
    for (const r of ['appearance', 'general', 'calendar']) expect(canOpen(r, family)).toBe(true);
    for (const role_id of ['kid', 'guest'])
      expect(canOpen('general', { role_id, scopes: ['shares:read'] })).toBe(false);
  });
});

describe('Search settings', () => {
  it('Spotlight registers itself, so the sidebar and the desktop menu can open it without loading it', async () => {
    const { initSpotlight, openSpotlight } = await import('../components/spotlight.js');
    delete window.openSpotlight;
    initSpotlight();
    expect(window.openSpotlight).toBe(openSpotlight);
  });
});
