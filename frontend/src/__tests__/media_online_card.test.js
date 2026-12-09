// Video settings → your own TMDb and OpenSubtitles accounts (My account until setui-b): TMDb and OpenSubtitles each off until the person turns
// them on with their own key; a key is sent once and never shown again.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const { api } = await import('../api.js');
const { installMediaOnline, mediaOnlineHtml } = await import('../components/management/media-online.js');

const OFF = {
  tmdb: { enabled: false, key_set: false },
  opensubtitles: { enabled: false, key_set: false, username: '', password_set: false },
  allowed: true,
};

const flush = () => new Promise((r) => setTimeout(r, 0));

describe('Films and subtitles online card', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div data-vset-own-online></div>'; // in Video settings since setui-b
  });
  afterEach(() => vi.restoreAllMocks());

  it('starts off, with no key shown, and saves only what was typed', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(OFF);
    const put = vi.spyOn(api, 'put').mockResolvedValue({
      ...OFF,
      tmdb: { enabled: true, key_set: true },
    });
    await installMediaOnline();
    const tmdb = document.querySelector('[data-service="tmdb"]');
    const checkbox = /** @type {HTMLInputElement} */ (tmdb.querySelector('[data-mo="enabled"]'));
    expect(checkbox.checked).toBe(false);
    expect(document.querySelector('[data-service="opensubtitles"] [data-mo="enabled"]').checked).toBe(false);
    checkbox.checked = true;
    /** @type {HTMLInputElement} */ (tmdb.querySelector('[data-mo="key"]')).value = ' Dummy-Other-77 ';
    tmdb.querySelector('[data-mo="save"]').click();
    await flush();
    expect(put).toHaveBeenCalledWith('/api/media/online', { tmdb: { enabled: true, key: 'Dummy-Other-77' } });
    const again = document.querySelector('[data-service="tmdb"]');
    const key = /** @type {HTMLInputElement} */ (again.querySelector('[data-mo="key"]'));
    expect(key.value).toBe(''); // never shown back
    expect(key.placeholder).toBe('Key set. Type a new one to replace it.');
    expect(again.querySelector('[data-mo="said"]').textContent).toBe('Saved.');
    expect(again.querySelector('[data-mo="remove"]')).toBeTruthy();
  });

  it('removes a key, and says why it failed when the NAS refuses', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...OFF, opensubtitles: { ...OFF.opensubtitles, key_set: true } });
    const put = vi
      .spyOn(api, 'put')
      .mockRejectedValueOnce(new Error('Enter your API key before turning this on.'))
      .mockResolvedValueOnce(OFF);
    await installMediaOnline();
    const box = document.querySelector('[data-service="opensubtitles"]');
    box.querySelector('[data-mo="save"]').click();
    await flush();
    expect(box.querySelector('[data-mo="said"]').textContent).toContain('Enter your API key');
    box.querySelector('[data-mo="remove"]').click();
    await flush();
    expect(put).toHaveBeenLastCalledWith('/api/media/online', {
      opensubtitles: { enabled: false, key: '', password: '' },
    });
  });

  it('kids and guests see that outside services are not for them', () => {
    const box = document.createElement('div');
    box.innerHTML = String(mediaOnlineHtml({ ...OFF, allowed: false }));
    expect(box.textContent).toContain('Outside services are not available for this account.');
    expect(box.querySelector('input')).toBeNull();
  });
});
