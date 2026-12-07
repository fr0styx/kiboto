/** The default-password warning (VM trial 18): it came in English under a German heading, during the
 *  first-run setup that replaces that password, and stayed after it. Now: once, after the rest of the
 *  language is in, only when setup was put off, only while the server still says so, gone once the
 *  password is replaced. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const texts = vi.hoisted(() => ({ done: () => {}, ready: Promise.resolve() }));
vi.mock('../i18n.js', async (importOriginal) => ({
  .../** @type {any} */ (await importOriginal()),
  textsComplete: () => texts.ready,
}));
vi.mock('../toast.js', async (importOriginal) => ({
  .../** @type {any} */ (await importOriginal()),
  showToast: vi.fn(),
}));

const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { warnDefaultPassword, clearDefaultPwdWarning } = await import('../components/dashboard.js');

const LONG = 60_000; // the language always comes first in these tests
const putOff = () => {
  const store = new Map([['kiboto_wizard_dismissed', '1']]);
  return /** @type {Storage} */ (/** @type {unknown} */ ({ getItem: (k) => store.get(k) ?? null }));
};

describe('the default-password warning', () => {
  beforeEach(() => {
    clearDefaultPwdWarning();
    vi.clearAllMocks();
    texts.ready = Promise.resolve();
    document.body.innerHTML = '';
  });

  it('does not show while the setup wizard is due: it replaces that password itself', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ is_default_password: true });
    const none = /** @type {Storage} */ (/** @type {unknown} */ ({ getItem: () => null }));
    expect(await warnDefaultPassword(none, LONG)).toBe(false);
    expect(get).not.toHaveBeenCalled();
    expect(showToast).not.toHaveBeenCalled();
  });

  it('once setup was put off: waits for the language, asks the server again, shows once', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ is_default_password: true });
    texts.ready = new Promise((r) => (texts.done = r));
    const first = warnDefaultPassword(putOff(), LONG);
    const second = warnDefaultPassword(putOff(), LONG); // a second figure while the first waits
    expect(showToast).not.toHaveBeenCalled();
    texts.done();
    expect([await first, await second]).toEqual([true, false]);
    expect(get).toHaveBeenCalledWith('/api/security', { dedupe: false });
    expect(showToast).toHaveBeenCalledTimes(1);
    expect(showToast.mock.calls[0][1]).toBe('error');
    expect(await warnDefaultPassword(putOff(), LONG)).toBe(false);
    expect(showToast).toHaveBeenCalledTimes(1);
  });

  it('says nothing when the server no longer has the default password, or cannot be asked', async () => {
    vi.spyOn(api, 'get').mockResolvedValueOnce({ is_default_password: false });
    expect(await warnDefaultPassword(putOff(), LONG)).toBe(false);
    vi.spyOn(api, 'get').mockRejectedValueOnce(new Error('403'));
    expect(await warnDefaultPassword(putOff(), LONG)).toBe(false);
    expect(showToast).not.toHaveBeenCalled();
  });

  it('goes away once the password is replaced', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ is_default_password: true });
    await warnDefaultPassword(putOff(), LONG);
    const text = showToast.mock.calls[0][0];
    document.body.innerHTML = `<div id="top-toast-container">
      <div class="top-toast-item" id="other"><div class="tst-msg">Something else</div><button class="top-toast-close"></button></div>
      <div class="top-toast-item" id="pwd"><div class="tst-msg"></div><button class="top-toast-close"></button></div></div>`;
    document.querySelector('#pwd .tst-msg').textContent = text;
    const closed = [];
    for (const id of ['other', 'pwd'])
      document.querySelector(`#${id} .top-toast-close`).addEventListener('click', () => closed.push(id));
    clearDefaultPwdWarning();
    expect(closed).toEqual(['pwd']);
    clearDefaultPwdWarning(); // nothing shown any more: nothing to close
    expect(closed).toEqual(['pwd']);
  });
  it('goes away too when the page drew its emoji as an icon (German, French, Spanish, Chinese)', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ is_default_password: true });
    showToast.mockClear();
    await warnDefaultPassword(putOff(), LONG);
    const text = showToast.mock.calls[0][0];
    document.body.innerHTML = `<div id="top-toast-container">
      <div class="top-toast-item" id="pwd"><div class="tst-msg"><svg class="kb-icon"></svg> </div><button class="top-toast-close"></button></div></div>`;
    // as icons.js leaves it: the emoji gone, an icon in its place, the words after it
    document
      .querySelector('#pwd .tst-msg')
      .append(`\u26A0\uFE0F ${text}`.replace(/\p{Extended_Pictographic}|\uFE0F/gu, ''));
    const closed = [];
    document.querySelector('#pwd .top-toast-close').addEventListener('click', () => closed.push('pwd'));
    clearDefaultPwdWarning();
    expect(closed).toEqual(['pwd']);
  });
});
