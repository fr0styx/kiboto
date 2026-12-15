import { describe, it, expect } from 'vitest';
import { TRANSLATIONS, getLanguage, loadLanguage, setLanguage, t } from '../i18n.js';
import de from '../locales/de.js';

describe('per-language files (FE-03)', () => {
  it('loads languages on demand and restores English when switching back', async () => {
    expect(await loadLanguage('xx')).toBe(false);
    await setLanguage('de');
    expect(getLanguage()).toBe('de');
    // the shell's German words, as de.js has them; each window brings its own (langsplit-a)
    expect(Object.entries(TRANSLATIONS.de).filter(([k, v]) => de[k] !== v)).toEqual([]);
    expect(TRANSLATIONS.de['a11y.status_ok']).toBe('Alles in Ordnung.');
    await setLanguage('en');
    expect(getLanguage()).toBe('en');
    expect(TRANSLATIONS.en).toBeDefined();
    await setLanguage('de');
    const key = Object.keys(TRANSLATIONS.de).find((k) => de[k] !== TRANSLATIONS.en[k]);
    expect(t(key)).toBe(de[key]);
    await setLanguage('en');
  });

  it('falls back to English for unknown languages', async () => {
    await setLanguage('klingon');
    expect(getLanguage()).toBe('en');
  });
});

describe('toasts are translated (FE-13)', () => {
  it('shows a converted toast in German with its value filled in', async () => {
    await setLanguage('de');
    expect(t('toast.trash_emptied_storage_reclaimed', 'Trash emptied. Storage reclaimed.')).toBe(
      'Papierkorb geleert, Speicher freigegeben.'
    );
    expect(
      t('toast.failed_to_empty_trash', 'Failed to empty trash: {message}', { message: 'Zugriff verweigert' })
    ).toBe('Papierkorb konnte nicht geleert werden: Zugriff verweigert');
    await setLanguage('en');
  });
});
