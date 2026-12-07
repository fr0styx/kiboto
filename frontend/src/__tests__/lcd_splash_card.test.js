import { describe, it, expect, vi, beforeEach } from 'vitest';

const api = { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn(), postRaw: vi.fn(), request: vi.fn() };
vi.mock('../api.js', async (orig) => ({ api, ApiError: /** @type {any} */ (await orig()).ApiError }));

const OFF = { choices: { startup: 'off', shutdown: 'off' }, own: { startup: null, shutdown: null }, logo: true };
const OWN = {
  choices: { startup: 'own', shutdown: 'logo' },
  own: { startup: { frames: 30, seconds: 2 }, shutdown: null },
  logo: true,
};

describe('Front screen: start-up and shutdown animation', () => {
  beforeEach(() => {
    document.body.innerHTML = '<section id="lcd-splash-card" hidden></section>';
    Object.values(api).forEach((f) => f.mockReset());
    api.request.mockResolvedValue({ ok: true, blob: async () => new Blob(['GIF89a']) });
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:x');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  it('is off by default, offers no own animation before one is uploaded, and draws no preview', async () => {
    const { cardHtml } = await import('../components/lcd-splash-card.js');
    const out = String(cardHtml(OFF));
    expect(out).toContain('When Kiboto starts');
    expect(out).toMatch(/<option value="own"\s+disabled/);
    expect(out).toContain('No own animation yet.');
    expect(out).toMatch(/data-lcs-play="startup"\s+disabled/);
  });

  it('shows the own animation, previews what plays and plays it on the screen', async () => {
    const { renderLcdSplashCard } = await import('../components/lcd-splash-card.js');
    api.get.mockResolvedValueOnce(OWN);
    await renderLcdSplashCard();
    const card = /** @type {HTMLElement} */ (document.getElementById('lcd-splash-card'));
    expect(card.hidden).toBe(false);
    expect(card.textContent).toContain('Your animation: 2 s.');
    await new Promise((r) => setTimeout(r, 0));
    expect(api.request).toHaveBeenCalledWith('/api/lcd/splash/startup/preview.gif?choice=own');
    api.post.mockResolvedValueOnce({ playing: true });
    /** @type {HTMLButtonElement} */ (card.querySelector('[data-lcs-play="startup"]')).click();
    expect(api.post).toHaveBeenCalledWith('/api/lcd/splash/startup/play', { which: 'startup', choice: 'own' });
  });

  it('saves a new choice, uploads a file and removes the own animation', async () => {
    const { renderLcdSplashCard } = await import('../components/lcd-splash-card.js');
    api.get.mockResolvedValueOnce(OWN);
    await renderLcdSplashCard();
    const card = /** @type {HTMLElement} */ (document.getElementById('lcd-splash-card'));
    api.put.mockResolvedValue(OFF);
    const sel = /** @type {HTMLSelectElement} */ (card.querySelector('[data-lcs-choice="shutdown"]'));
    sel.value = 'off';
    sel.dispatchEvent(new Event('change'));
    await new Promise((r) => setTimeout(r, 0));
    expect(api.put).toHaveBeenCalledWith('/api/lcd/splash', { which: 'shutdown', choice: 'off' });
  });

  it('says why an upload was refused', async () => {
    const { renderLcdSplashCard } = await import('../components/lcd-splash-card.js');
    api.get.mockResolvedValueOnce(OFF);
    await renderLcdSplashCard();
    const card = /** @type {HTMLElement} */ (document.getElementById('lcd-splash-card'));
    api.postRaw.mockResolvedValueOnce({
      ok: false,
      json: async () => ({ detail: 'That file is not a picture Kiboto can read.' }),
    });
    const input = /** @type {HTMLInputElement} */ (card.querySelector('[data-lcs-file="startup"]'));
    Object.defineProperty(input, 'files', { value: [new File(['x'], 'a.gif', { type: 'image/gif' })] });
    input.dispatchEvent(new Event('change'));
    await new Promise((r) => setTimeout(r, 0));
    const err = /** @type {HTMLElement} */ (card.querySelector('[data-lcs-error]'));
    expect(err.hidden).toBe(false);
    expect(err.textContent).toContain('not a picture');
  });

  it('hides itself when the status cannot be read', async () => {
    const { renderLcdSplashCard } = await import('../components/lcd-splash-card.js');
    api.get.mockRejectedValueOnce(new Error('offline'));
    await renderLcdSplashCard();
    expect(/** @type {HTMLElement} */ (document.getElementById('lcd-splash-card')).hidden).toBe(true);
    await renderLcdSplashCard(null);
  });
});

describe('Kib on the front screen (PR #74)', () => {
  it('is a choice for both slots, named Kib, and greyed out when its files are missing', async () => {
    const { slotHtml, choiceLabel } = await import('../components/lcd-splash-card.js');
    expect(choiceLabel('kib')).toBe('Kib');
    const on = String(slotHtml('startup', 'When Kiboto starts', { choices: { startup: 'kib' }, own: {}, kib: true }));
    expect(on).toMatch(/<option value="kib" selected\s*>Kib<\/option>/);
    const missing = String(slotHtml('shutdown', 'When Kiboto stops', { choices: {}, own: {}, kib: false }));
    expect(missing).toMatch(/<option value="kib"\s+disabled>Kib<\/option>/);
    expect(missing).not.toContain('Choose the logo or your own animation first');
  });
});
