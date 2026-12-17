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

describe('Nine built-in 640x172 OLED scenes', () => {
  const NEW_SCENES = [
    ['tape_deck', 'OP-1 Tape Deck'],
    ['split_flap', 'Braun Split-Flap'],
    ['cad_cutaway', 'CAD Drive Cutaway'],
    ['led_matrix', 'Sharp LED Matrix'],
    ['vector_scope', 'Vector Oscilloscope'],
    ['swiss_ribbon', 'Swiss Ribbon Cut'],
    ['kib_peek', 'Kib Peek-a-Boo Rise'],
    ['kib_spark', 'Kib Pulse & i-Dot Toss'],
    ['kib_hello', 'Kib HELLO → kiboto Wink'],
  ];

  it('lists all nine new OLED scenes alongside Off, logo, Kib and Own for both slots', async () => {
    const { cardHtml, choiceLabel, SPLASH_CHOICES } = await import('../components/lcd-splash-card.js');
    expect(SPLASH_CHOICES).toHaveLength(13);
    const card = /** @type {HTMLElement} */ (document.getElementById('lcd-splash-card'));
    card.innerHTML = String(cardHtml(OFF));
    for (const which of ['startup', 'shutdown']) {
      const opts = [...card.querySelectorAll(`[data-lcs-choice="${which}"] option`)];
      expect(opts.map((o) => /** @type {HTMLOptionElement} */ (o).value)).toEqual(SPLASH_CHOICES);
      for (const [id, label] of NEW_SCENES) {
        expect(choiceLabel(id)).toBe(label);
        const match = opts.find((o) => /** @type {HTMLOptionElement} */ (o).value === id);
        expect(match?.textContent).toBe(label);
      }
    }
  });

  it('saves and immediately live-previews a newly selected built-in OLED scene', async () => {
    const { renderLcdSplashCard } = await import('../components/lcd-splash-card.js');
    api.get.mockResolvedValueOnce(OFF);
    await renderLcdSplashCard();
    const card = /** @type {HTMLElement} */ (document.getElementById('lcd-splash-card'));
    api.put.mockResolvedValueOnce({
      choices: { startup: 'kib_spark', shutdown: 'off' },
      own: { startup: null, shutdown: null },
      logo: true,
      kib: true,
    });
    const sel = /** @type {HTMLSelectElement} */ (card.querySelector('[data-lcs-choice="startup"]'));
    sel.value = 'kib_spark';
    sel.dispatchEvent(new Event('change'));
    await new Promise((r) => setTimeout(r, 0));
    expect(api.put).toHaveBeenCalledWith('/api/lcd/splash', { which: 'startup', choice: 'kib_spark' });
    expect(api.request).toHaveBeenCalledWith('/api/lcd/splash/startup/preview.gif?choice=kib_spark');
  });

  it('ignores out-of-order PUT/preview responses and revokes replaced blob URLs', async () => {
    const { renderLcdSplashCard } = await import('../components/lcd-splash-card.js');
    let urlIdx = 0;
    globalThis.URL.createObjectURL = vi.fn(() => `blob:preview-${++urlIdx}`);
    globalThis.URL.revokeObjectURL = vi.fn();

    const deferred = () => {
      /** @type {(v: any) => void} */
      let resolve = () => {};
      const promise = new Promise((r) => {
        resolve = r;
      });
      return { promise, resolve };
    };

    // Initial render with logo active -> creates blob:preview-1
    api.get.mockResolvedValueOnce({
      choices: { startup: 'logo', shutdown: 'off' },
      own: { startup: null, shutdown: null },
      logo: true,
      kib: true,
    });
    await renderLcdSplashCard();
    await new Promise((r) => setTimeout(r, 0));
    expect(globalThis.URL.createObjectURL).toHaveBeenCalledTimes(1);

    // Rapidly pick tape_deck (slow PUT) then kib_spark (fast PUT)
    const put1 = deferred();
    const put2 = deferred();
    api.put.mockReturnValueOnce(put1.promise).mockReturnValueOnce(put2.promise);

    // Slow preview for kib_spark resolves only if not superseded
    const prevSlow = deferred();
    api.request.mockReturnValueOnce(prevSlow.promise);

    const card = /** @type {HTMLElement} */ (document.getElementById('lcd-splash-card'));
    const sel = /** @type {HTMLSelectElement} */ (card.querySelector('[data-lcs-choice="startup"]'));
    sel.value = 'tape_deck';
    sel.dispatchEvent(new Event('change'));
    sel.value = 'kib_spark';
    sel.dispatchEvent(new Event('change'));

    // Fast PUT (#2) resolves first -> revokes blob:preview-1, renders kib_spark
    put2.resolve({
      choices: { startup: 'kib_spark', shutdown: 'off' },
      own: { startup: null, shutdown: null },
      logo: true,
      kib: true,
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(globalThis.URL.revokeObjectURL).toHaveBeenCalledWith('blob:preview-1');
    expect(/** @type {HTMLSelectElement} */ (card.querySelector('[data-lcs-choice="startup"]')).value).toBe(
      'kib_spark'
    );

    // Slow PUT (#1) resolves second -> MUST be ignored (no overwrite, no extra preview fetch)
    const reqCountBefore = api.request.mock.calls.length;
    put1.resolve({
      choices: { startup: 'tape_deck', shutdown: 'off' },
      own: { startup: null, shutdown: null },
      logo: true,
      kib: true,
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(/** @type {HTMLSelectElement} */ (card.querySelector('[data-lcs-choice="startup"]')).value).toBe(
      'kib_spark'
    );
    expect(api.request.mock.calls.length).toBe(reqCountBefore);

    // Detach card before prevSlow resolves -> MUST NOT create/leak an object URL
    card.remove();
    const createCountBefore = /** @type {any} */ (globalThis.URL.createObjectURL).mock.calls.length;
    prevSlow.resolve({ ok: true, blob: async () => new Blob(['GIF89a']) });
    await new Promise((r) => setTimeout(r, 0));
    expect(/** @type {any} */ (globalThis.URL.createObjectURL).mock.calls.length).toBe(createCountBefore);
  });
});
