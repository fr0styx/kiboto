// Kiboto picks (mkt-p): the switch beside the community one, the "Kiboto picks" filter and the card's mark.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { renderPicksSwitch, renderCommunitySwitch, PICKS_ID } from '../components/catalog-community.js';
import {
  setStoreData,
  renderCategories,
  renderResults,
  chooseCategory,
  _resetStoreForTesting,
} from '../components/apps-store.js';
import { appPageHtml } from '../components/apps-page.js';
import { PICKS, categoryLabel, filterCatalog, isChecked, isPick, notCheckedHtml } from '../components/catalog-view.js';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn() }));

const page = () =>
  (document.body.innerHTML = '<section id="aps-settings"><div id="aps-community-mount"></div></section>');
const PICK = {
  id: 'pick-jackett',
  name: 'Jackett',
  category: 'downloads',
  source_id: 'picks',
  trust: { source: 'picks' },
};
const OWN = { id: 'sonarr', name: 'Sonarr', category: 'downloads', source_id: 'builtin', trust: { source: 'curated' } };
const OTHER = {
  id: 'c_x',
  name: 'X',
  category: 'other',
  source_id: 'community_portainer',
  trust: { source: 'community' },
};

describe('Kiboto picks', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(showToast).mockClear();
    document.body.innerHTML = '';
  });

  it('the filter shows only the picks, under its own name', () => {
    expect(filterCatalog([PICK, OWN, OTHER], PICKS, '').map((a) => a.id)).toEqual(['pick-jackett']);
    expect(filterCatalog([PICK, OWN], PICKS, 'sonarr')).toEqual([]);
    expect(filterCatalog([PICK, OWN], 'downloads', '').length).toBe(2);
    expect(categoryLabel(PICKS)).toBe('Kiboto picks');
  });

  it('a pick is marked as a pick, never as "Not checked"', () => {
    expect(isPick(PICK) && isPick({ trust: { source: 'picks' } })).toBe(true);
    expect(isPick(OWN) || isPick(null)).toBe(false);
    expect(isChecked(PICK)).toBe(null);
    expect(isChecked(OTHER)).toBe(false);
    expect(String(notCheckedHtml(PICK))).toContain('Kiboto pick');
    expect(String(notCheckedHtml(PICK))).not.toContain('Not checked');
    expect(String(notCheckedHtml(OTHER))).toContain('Not checked');
    expect(String(notCheckedHtml(OWN))).toBe('');
  });

  it('its switch sits under the community one, off, and turning it on fetches nothing', async () => {
    page();
    const src = { id: PICKS_ID, enabled: false, status: 'ok', item_count: 10 };
    vi.spyOn(api, 'get').mockResolvedValue([{ id: 'community_portainer', enabled: false }, src]);
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    const reload = vi.fn();
    await Promise.all([renderCommunitySwitch(reload), renderPicksSwitch(reload)]);
    const rows = [...document.querySelectorAll('#aps-community-mount > div')].map((r) => r.id);
    expect(rows).toEqual(['cw-community-switch', 'cw-picks-switch']);
    const input = /** @type {HTMLInputElement} */ (document.querySelector('#cw-picks-switch input'));
    expect(input.checked).toBe(false);
    expect(document.getElementById('cw-picks-switch')?.textContent).toContain('reviewed by hand');
    input.checked = true;
    input.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(post.mock.calls).toEqual([[`/api/docker/catalog/sources/${PICKS_ID}/toggle`, { enabled: true }]]);
    expect(vi.mocked(showToast).mock.calls.at(-1)).toEqual(['Kiboto picks are in the catalog now.', 'success']);
  });

  it('an older server without the source: no switch', async () => {
    page();
    vi.spyOn(api, 'get').mockResolvedValue([{ id: 'builtin', enabled: true }]);
    expect(await renderPicksSwitch()).toBe(false);
    expect(document.getElementById('cw-picks-switch')?.hidden).toBe(true);
  });

  it('App Center shows the filter only with picks, lists them under it and says they were reviewed', () => {
    _resetStoreForTesting();
    document.body.innerHTML =
      '<div id="aps-win"><nav id="aps-cats"></nav><div id="aps-chips"></div><input id="aps-search" /><p id="aps-checked"></p><div id="aps-body"><div id="aps-results"></div></div></div>';
    const win = /** @type {HTMLElement} */ (document.getElementById('aps-win'));
    setStoreData({ apps: [OWN] });
    renderCategories(win);
    renderResults(win);
    expect(win.querySelector('[data-cat="picks"]')).toBeNull();
    expect(win.querySelector('#aps-checked')?.textContent).toBe('Every app here is checked by Kiboto');
    setStoreData({ apps: [OWN, PICK] });
    renderCategories(win);
    expect(win.querySelector('#aps-cats [data-cat="picks"]')?.textContent).toContain('Kiboto picks');
    expect(win.querySelector('#aps-chips [data-cat="picks"]')).not.toBeNull();
    chooseCategory(win, PICKS);
    expect(win.querySelector('#aps-checked')?.textContent).toContain('reviewed each Kiboto pick by hand');
    const cards = [...win.querySelectorAll('#aps-results .aps-card')];
    expect(cards.map((c) => c.getAttribute('data-app-id'))).toEqual(['pick-jackett']);
    expect(win.querySelector('.aps-results-title')?.textContent).toContain('Kiboto picks');
    expect(cards[0].querySelector('.aps-mark')?.textContent).toBe('Kiboto pick');
    _resetStoreForTesting();
  });

  it("a pick's page says it is a Kiboto pick, not that it went unchecked", () => {
    const text = String(appPageHtml(PICK, { action: 'install', canManage: true }));
    expect(text).toContain('Kiboto pick: reviewed by Kiboto, made by other people');
    expect(text).not.toContain('Not checked');
  });
});
