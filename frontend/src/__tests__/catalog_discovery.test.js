import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { loadRestOfLanguage, loadTexts, setLanguage } from '../i18n.js';
import { filterCatalog } from '../components/catalog-view.js';
import * as store from '../components/apps-store.js';

const catalog = [
  { id: 'mealie', name: 'Mealie', category: 'productivity', description: 'Recipe manager and meal planner' },
  { id: 'tandoor', name: 'Tandoor Recipes', category: 'productivity', tags: ['recipes'] },
  { id: 'money', name: 'Budget', category: 'productivity', description: 'Plan a budget' },
  { id: 'immich', name: 'Immich', category: 'photos' },
  { id: 'jellyfin', name: 'Jellyfin', category: 'media', description: 'Stream music at home' },
];

beforeAll(async () => {
  await loadRestOfLanguage();
  await loadTexts('apps');
});

afterEach(async () => {
  store._resetStoreForTesting();
  document.body.classList.remove('phone-shell');
  document.body.replaceChildren();
  await setLanguage('en', { remember: false });
});

function discover(apps = catalog) {
  document.body.innerHTML = '<nav id="aps-cats"></nav><section id="aps-discover"></section>';
  document.querySelector('#aps-discover').innerHTML = String(store.discoverHtml());
  store.setStoreData({ apps });
  store.renderCategories(document.body);
  store.renderResults(document.body);
  store.bindDiscover(document.body);
}

describe('App Center discovery', () => {
  it.each([
    ['en', 'recipes', 'photos', 'music'],
    ['de', 'Rezepte', 'Fotos', 'Musik'],
    ['es', 'recetas', 'fotos', 'música'],
    ['fr', 'recettes', 'photos', 'musique'],
    ['zh', '菜谱', '照片', '音乐'],
  ])('finds both examples in the %s search prompt', async (lang, recipes, photos, music) => {
    await setLanguage(lang, { remember: false });
    const prompt = store.searchWords(catalog.length, false).toLowerCase();
    expect(prompt).toContain(recipes.toLowerCase());
    expect(prompt).toContain(photos.toLowerCase());
    const ids = (query, category = 'all') => filterCatalog(catalog, category, query).map((a) => a.id);
    expect(ids(recipes)).toEqual(['mealie', 'tandoor']);
    expect(ids(photos)).toEqual(['immich']);
    expect(ids(music)).toEqual(['jellyfin']);
    expect(ids(`  ${recipes}  MEALIE  `, 'productivity')).toEqual(['mealie']);
    expect(ids(recipes, 'media')).toEqual([]);
    expect(ids(recipes, 'picks')).toEqual([]);
  });

  it('finds an app by the translated description shown on its card', async () => {
    await setLanguage('de', { remember: false });
    discover();
    store.setSearch(document.body, 'Alben');
    expect(document.querySelector('.aps-card-link')?.textContent).toBe('Immich');
  });

  it('searches both Featured and Start here descriptions when the same app appears twice', async () => {
    await setLanguage('de', { remember: false });
    discover();
    for (const word of ['Gerät', 'ansehen']) {
      store.setSearch(document.body, word);
      expect([...document.querySelectorAll('.aps-card-link')].map((a) => a.textContent)).toEqual(['Jellyfin']);
    }
  });

  it('puts focus on the result heading and count after Start here disappears', () => {
    discover();
    document.querySelector('.aps-start .aps-see-all').click();
    expect(document.activeElement).toBe(document.querySelector('.aps-results-title'));
    expect(document.activeElement.textContent).toContain('All apps 5');
  });

  it('keeps focus in the results on a phone with no sidebar', () => {
    document.body.classList.add('phone-shell');
    discover(Array.from({ length: 9 }, (_, i) => ({ id: String(i), name: 'Book ' + i, category: 'media' })));
    document.querySelector('#aps-cats').hidden = true;
    document.querySelector('.aps-see-all').click();
    expect(document.activeElement).toBe(document.querySelector('.aps-results-title'));
    expect(document.activeElement.querySelector('.aps-results-count')?.textContent).toBe('9');
    expect(document.querySelector('#aps-chips [data-cat="media"]').getAttribute('aria-pressed')).toBe('true');
  });
});
