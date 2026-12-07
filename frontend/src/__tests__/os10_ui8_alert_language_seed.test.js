// OS10-UI-8 (a): at setup the household's alerts take the administrator's language, unless a language
// other than English was chosen already; the rest of the saved settings go back unchanged.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { seedAlertLanguage } from '../components/setup-wizard.js';

describe('the alert language at setup (OS10-UI-8)', () => {
  afterEach(() => vi.restoreAllMocks());

  it("sets the household's language from a German administrator, keeping the rest", async () => {
    const saved = { enabled: true, apprise_urls: ['ntfy://x'], language: 'en', smtp_pass: '********' };
    vi.spyOn(api, 'get').mockResolvedValue(saved);
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    expect(await seedAlertLanguage('de')).toBe(true);
    expect(post).toHaveBeenCalledWith('/api/notifications/config', { ...saved, language: 'de' });
  });

  it('leaves a language someone chose, and English needs nothing', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ language: 'fr' });
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    expect(await seedAlertLanguage('de')).toBe(false);
    expect(await seedAlertLanguage('en')).toBe(false);
    expect(get).toHaveBeenCalledTimes(1);
    expect(post).not.toHaveBeenCalled();
  });

  it('a refused save is no failure of the setup', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({});
    vi.spyOn(api, 'post').mockRejectedValue(new Error('403'));
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(await seedAlertLanguage('zh')).toBe(false);
  });
});
