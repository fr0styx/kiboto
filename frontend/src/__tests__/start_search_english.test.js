// An app's English name is matched like its name in every language: the keywords are English, so in German
// "photo" missed Fotos and a one-typo match brought up Ereignisprotokoll instead (trial, 4 Dec).
import { afterEach, describe, expect, it } from 'vitest';
import { appById, APPS } from '../app-registry.js';
import { english, setLanguage, t } from '../i18n.js';
import { englishName, search } from '../components/start/start-model.js';

const entries = () =>
  APPS.filter((e) => e.listed !== false).map((e) => ({
    key: e.id,
    name: e.title(),
    keys: e.keywords || [],
    alt: englishName(e),
  }));

afterEach(() => setLanguage('en', { remember: false }));

describe('English names in other languages', () => {
  it('english() reads the English text whatever the language, and leaves t() as it was', async () => {
    await setLanguage('de', { remember: false });
    const photos = /** @type {any} */ (appById('photos'));
    expect(photos.title()).toBe('Fotos');
    expect(english(photos.title)).toBe('Photos');
    expect(t('photos.title', 'Photos')).toBe('Fotos');
  });

  it('in German, "photo" finds Photos first and "explorer" finds File Explorer', async () => {
    await setLanguage('de', { remember: false });
    expect(search('photo', entries(), 'de')[0].key).toBe('photos');
    expect(search('explorer', entries(), 'de')[0].key).toBe('fm');
  });

  it('in English there is no second name', () => {
    expect(englishName(/** @type {any} */ (appById('photos')))).toBe('');
  });
});
