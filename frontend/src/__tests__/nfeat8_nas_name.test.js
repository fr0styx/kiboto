/** NFEAT-8: the "Find this Kiboto by name" card. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { loadNasNameCard, nasNameStatus } = await import('../components/management/nas-name.js');

const ON = {
  enabled: true,
  running: true,
  name: 'kiboto',
  address: 'kiboto.local',
  url: 'http://kiboto.local:8082',
  also_answers: [],
  error: '',
};
const q = (s) => document.querySelector(s);

describe('find this Kiboto by name (NFEAT-8)', () => {
  beforeEach(() => {
    document.body.innerHTML = `<div id="nas-name-card">
      <div id="nas-name-status"></div><input type="checkbox" role="switch" id="nas-name-toggle" />
      <input id="nas-name-input" /><button id="nas-name-save"></button>
      <a id="nas-name-link" hidden></a><div id="nas-name-old" hidden></div></div>`;
  });
  afterEach(() => vi.restoreAllMocks());

  it('says how it stands', () => {
    expect(nasNameStatus(ON)).toBe('On: kiboto.local on this network.');
    expect(nasNameStatus({ ...ON, enabled: false })).toBe('Off: computers find this Kiboto only by its address.');
    expect(nasNameStatus({ ...ON, running: false })).toBe('Starting…');
    expect(nasNameStatus({ ...ON, error: 'Docker is not reachable' })).toBe('Docker is not reachable');
  });

  it('shows the name and link, renames and turns it off', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(ON);
    const put = vi.spyOn(api, 'put').mockResolvedValue({
      ...ON,
      name: 'smith-nas',
      address: 'smith-nas.local',
      url: 'http://smith-nas.local:8082',
      also_answers: ['kiboto'],
    });
    await loadNasNameCard();
    expect(q('#nas-name-toggle').checked).toBe(true);
    expect(q('#nas-name-input').value).toBe('kiboto');
    expect(q('#nas-name-link').hidden).toBe(false);
    expect(q('#nas-name-link').getAttribute('href')).toBe('http://kiboto.local:8082');
    q('#nas-name-input').value = ' smith-nas ';
    q('#nas-name-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await vi.waitFor(() => expect(q('#nas-name-old').hidden).toBe(false));
    expect(put).toHaveBeenCalledWith('/api/network/nas-name', { name: 'smith-nas' });
    expect(q('#nas-name-old').textContent).toBe('Also still answers to kiboto.local, so older bookmarks keep working.');
    put.mockResolvedValue({ ...ON, enabled: false, running: false });
    q('#nas-name-toggle').click();
    await vi.waitFor(() => expect(q('#nas-name-toggle').checked).toBe(false));
    expect(put).toHaveBeenLastCalledWith('/api/network/nas-name', { enabled: false });
    expect(q('#nas-name-link').hidden).toBe(true);
  });

  it('promises only names it really answers to', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ ...ON, name: 'attic', checked: true, taken: ['kiboto'] });
    await loadNasNameCard();
    expect(q('#nas-name-old').textContent).toBe('Another device on this network has kiboto.local.');
    get.mockResolvedValue({ ...ON, name: 'attic', checked: false, also_answers: ['kiboto'], taken: [] });
    await loadNasNameCard();
    expect(q('#nas-name-old').hidden).toBe(true); // still asking the network
  });

  it('says why a change failed, and a failed load', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(ON);
    vi.spyOn(api, 'put').mockRejectedValue(new Error('Use letters, digits and dashes'));
    await loadNasNameCard();
    q('#nas-name-save').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Use letters, digits and dashes', 'error'));
    q('#nas-name-toggle').click(); // refused: the switch goes back to on
    expect(q('#nas-name-toggle').checked).toBe(false);
    await vi.waitFor(() => expect(q('#nas-name-toggle').checked).toBe(true));
    vi.spyOn(api, 'get').mockRejectedValue(new Error('Forbidden'));
    await loadNasNameCard();
    expect(q('#nas-name-status').textContent).toBe('Forbidden');
    document.body.innerHTML = '';
    await loadNasNameCard(); // no card on the page: nothing happens
  });
  it('says when Windows PCs list this Kiboto, and when the name is held back for a second NAS', () => {
    const on = { enabled: true, running: true, address: 'familynas.local' };
    expect(nasNameStatus(on)).toBe('On: familynas.local on this network.');
    expect(nasNameStatus({ ...on, windows: true })).toBe(
      'On: familynas.local on this network. Windows PCs list it under Network.'
    );
    expect(nasNameStatus({ ...on, running: false, held: true })).toMatch(/^Held back: the second NAS took over/);
    expect(nasNameStatus({ ...on, enabled: false, held: true })).toMatch(/^Off:/); // off is off
  });
});
