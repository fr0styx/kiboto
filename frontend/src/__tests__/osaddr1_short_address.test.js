/** Kiboto OS: "Open it without a number", the row under this Kiboto's name in Home network. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { renderShortAddress, shortAddressTrouble } = await import('../components/management/short-address.js');
const { loadNasNameCard } = await import('../components/management/nas-name.js');

const ON = { on: true, works: true, used_by: [], port: 8082, address: 'kiboto.local', scheme: 'https' };
const OFF = { ...ON, on: false, works: false };
const APP = {
  ...ON,
  works: false,
  used_by: [
    { port: 80, name: 'My website' },
    { port: 443, name: 'My website' },
  ],
};
const q = (s) => document.querySelector(s);
const words = (s) => q(s).textContent.replace(/\s+/g, ' ').trim();

describe('the address without a number (osaddr-1)', () => {
  beforeEach(() => {
    document.body.innerHTML = `<div id="nas-name-card">
      <div id="nas-name-status"></div><input type="checkbox" role="switch" id="nas-name-toggle" />
      <input id="nas-name-input" /><button id="nas-name-save"></button>
      <a id="nas-name-link" hidden></a><div id="nas-name-old" hidden></div>
      <div class="sadr" id="short-address-mount" hidden></div></div>`;
  });
  afterEach(() => vi.restoreAllMocks());

  it('says what opens Kiboto and what the address bar shows then', () => {
    renderShortAddress(ON);
    expect(q('#short-address-mount').hidden).toBe(false);
    expect(q('#sadr-toggle').checked).toBe(true);
    expect(words('#sadr-status')).toBe('On: kiboto.local opens this Kiboto');
    expect(q('#sadr-status a').getAttribute('href')).toBe('https://kiboto.local');
    expect(words('#sadr-help')).toBe('The address bar then shows kiboto.local:8082. That address always works.');
    renderShortAddress(OFF);
    expect(q('#sadr-toggle').checked).toBe(false);
    expect(words('#sadr-status')).toBe('Off: this Kiboto opens at kiboto.local:8082');
    expect(words('#sadr-help')).toContain('Turn it on to type only kiboto.local.');
  });

  it('names the app that uses it, and gives the address that works', () => {
    renderShortAddress(APP);
    expect(q('#sadr-toggle').checked).toBe(true);
    expect(words('#sadr-status')).toBe('For now this Kiboto opens at kiboto.local:8082');
    expect(words('[role="note"]')).toContain(
      'The app “My website” uses the short address, so kiboto.local opens that app.'
    );
    expect(words('#sadr-help')).toBe('The address with :8082 always works.');
  });

  it('knows an app with https only, a program without a name, and a rule that is missing', () => {
    expect(shortAddressTrouble({ ...APP, used_by: [{ port: 443, name: 'Proxy' }] })).toContain('may open that app');
    expect(shortAddressTrouble({ ...APP, used_by: [{ port: 80, name: '' }] })).toContain('Another app or program');
    expect(shortAddressTrouble({ ...APP, used_by: [] })).toContain('did not start');
    expect(shortAddressTrouble(OFF)).toBe('');
  });

  it('an app cannot write into the page with its name', () => {
    renderShortAddress({ ...APP, used_by: [{ port: 80, name: '<img id="bad">' }] });
    expect(q('#bad')).toBe(null);
  });

  it('switches it, and puts the switch back when that fails', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({ short: ON });
    renderShortAddress(OFF);
    q('#sadr-toggle').click();
    await vi.waitFor(() => expect(words('#sadr-status')).toContain('On:'));
    expect(put).toHaveBeenCalledWith('/api/network/short-address', { on: true });
    put.mockRejectedValue(new Error('no'));
    q('#sadr-toggle').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(q('#sadr-toggle').checked).toBe(true);
    expect(document.activeElement).toBe(q('#sadr-toggle'));
  });

  it('comes with the name card, and is not there on Kiboto Companion', async () => {
    const st = {
      enabled: true,
      running: true,
      name: 'kiboto',
      address: 'kiboto.local',
      url: 'https://kiboto.local:8082',
    };
    const get = vi.spyOn(api, 'get').mockResolvedValue({ ...st, short: ON });
    await loadNasNameCard();
    expect(q('#short-address-mount').hidden).toBe(false);
    expect(q('#nas-name-link').hidden).toBe(true); // the row has the address
    get.mockResolvedValue({ ...st, short: null });
    await loadNasNameCard();
    expect(q('#short-address-mount').hidden).toBe(true);
    expect(q('#nas-name-link').hidden).toBe(false);
  });
});
