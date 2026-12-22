// Network → "TVs and consoles at home (DLNA)": off by default, the no-sign-in warning always shown,
// the folders offered from the picked ones and the suggestions, a tick or untick sending the new
// list, and how the server stands in words.
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { loadDlnaCard, dlnaStatus, dlnaDetails, folderChoices } = await import('../components/management/dlna-card.js');

const OFF = {
  enabled: false,
  folders: [],
  name: 'Kiboto (ark)',
  running: false,
  how: '',
  addresses: [],
  port: 8202,
  devices_recent: 0,
  error: '',
  suggested: [
    { path: '/mnt/user/Films', name: 'Films', videos: 12 },
    { path: '/mnt/user/Home & <Videos>', name: 'Home & <Videos>', videos: 1 },
  ],
};
const ON = { ...OFF, enabled: true, running: true, how: 'self', addresses: ['192.168.1.10'], devices_recent: 2 };

function mount() {
  document.body.innerHTML = '<div id="dlna-card" hidden></div>';
  return /** @type {HTMLElement} */ (document.getElementById('dlna-card'));
}

describe('the DLNA card', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('says it is off and warns about no sign-in, with no folder list while off (lookfix-4)', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(OFF);
    const card = mount();
    await loadDlnaCard();
    expect(card.hidden).toBe(false);
    const sw = /** @type {HTMLInputElement} */ (card.querySelector('#dlna-toggle'));
    expect(sw.getAttribute('role')).toBe('switch');
    expect(sw.checked).toBe(false);
    expect(card.querySelector('#dlna-status')?.textContent).toContain('Off');
    expect(card.querySelector('[role="note"]')?.textContent).toContain('no sign-in');
    expect(card.querySelector('#dlna-folders')).toBeNull();
    expect(card.querySelector('#dlna-details')).toBeNull();
    expect(card.textContent).not.toContain('Films play as they are');
  });

  it('offers the suggested folders unticked once on', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...ON, suggested: OFF.suggested });
    const card = mount();
    await loadDlnaCard();
    const boxes = /** @type {HTMLInputElement[]} */ ([...card.querySelectorAll('input[data-dlna-folder]')]);
    expect(boxes.map((b) => b.dataset.dlnaFolder)).toEqual(['/mnt/user/Films', '/mnt/user/Home & <Videos>']);
    expect(boxes.every((b) => !b.checked)).toBe(true);
    expect(card.innerHTML).toContain('Home &amp; &lt;Videos&gt;'); // names are escaped
    expect(card.textContent).toContain('12 videos');
    expect(card.textContent).toContain('1 video');
  });

  it('turns on with the switch and redraws what the server says', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(OFF);
    const put = vi.spyOn(api, 'put').mockResolvedValue({ ...ON });
    const card = mount();
    await loadDlnaCard();
    /** @type {HTMLInputElement} */ (card.querySelector('#dlna-toggle')).click();
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ (card.querySelector('#dlna-toggle')).checked).toBe(true)
    );
    expect(put).toHaveBeenCalledWith('/api/dlna', { enabled: true });
    expect(card.querySelector('#dlna-details')?.textContent).toContain('192.168.1.10');
    expect(card.querySelectorAll('input[data-dlna-folder]').length).toBe(2); // the suggestions stay
  });

  it('sends the new list when a folder is ticked or unticked', async () => {
    const picked = { ...ON, folders: [{ path: '/mnt/user/Films', name: 'Films' }] };
    vi.spyOn(api, 'get').mockResolvedValue({ ...ON });
    const put = vi.spyOn(api, 'put').mockResolvedValue(picked);
    const card = mount();
    await loadDlnaCard();
    const box = /** @type {HTMLInputElement} */ (card.querySelector('input[data-dlna-folder="/mnt/user/Films"]'));
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/dlna', { folders: ['/mnt/user/Films'] }));
    await vi.waitFor(() =>
      expect(
        /** @type {HTMLInputElement} */ (card.querySelector('input[data-dlna-folder="/mnt/user/Films"]')).checked
      ).toBe(true)
    );
    put.mockResolvedValue({ ...ON, folders: [] });
    const again = /** @type {HTMLInputElement} */ (card.querySelector('input[data-dlna-folder="/mnt/user/Films"]'));
    again.checked = false;
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(put).toHaveBeenLastCalledWith('/api/dlna', { folders: [] }));
  });

  it('puts the boxes back when the person cancels the confirmation, and says other failures', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...ON });
    const put = vi.spyOn(api, 'put').mockRejectedValue(Object.assign(new Error('Cancelled'), { error: 'cancelled' }));
    const card = mount();
    await loadDlnaCard();
    const box = /** @type {HTMLInputElement} */ (card.querySelector('input[data-dlna-folder]'));
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(put).toHaveBeenCalled());
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ (card.querySelector('input[data-dlna-folder]')).checked).toBe(false)
    );
    expect(showToast).not.toHaveBeenCalled();
    put.mockRejectedValue(new Error('That folder can’t be shared.'));
    /** @type {HTMLInputElement} */ (card.querySelector('#dlna-toggle')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('That folder can’t be shared.', 'error'));
  });

  it('says calmly that someone may not see it, instead of hiding (setui-c)', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('no'), { status: 403 }));
    const card = mount();
    await loadDlnaCard();
    expect(card.hidden).toBe(false);
    expect(card.textContent).toContain('Only an administrator can see and change this.');
    document.body.innerHTML = '';
    await loadDlnaCard(); // no mount: nothing happens
  });

  it('says how it stands in words', () => {
    expect(dlnaStatus(null)).toContain('Off');
    expect(dlnaStatus({ ...ON, error: 'Port 8202 on 192.168.1.10 is taken by another program.' })).toContain('8202');
    expect(dlnaStatus(ON)).toContain('empty list');
    expect(dlnaStatus({ ...ON, folders: [{ path: '/a', name: 'a' }] })).toContain('Kiboto (ark)');
    expect(dlnaDetails(OFF)).toBe('');
    expect(dlnaDetails(ON)).toContain('port 8202');
    expect(dlnaDetails({ ...ON, how: 'helper', addresses: [] })).toContain('helper');
    expect(dlnaDetails({ ...ON, addresses: [] })).toContain('—');
  });

  it('lists the picked folders first, with their counts from the suggestions', () => {
    const rows = folderChoices({
      folders: [{ path: '/b', name: 'b' }],
      suggested: [
        { path: '/a', name: 'a', videos: 3 },
        { path: '/b', name: 'b', videos: 5 },
      ],
    });
    expect(rows).toEqual([
      { path: '/b', name: 'b', videos: 5, picked: true },
      { path: '/a', name: 'a', videos: 3, picked: false },
    ]);
    expect(folderChoices({})).toEqual([]);
  });

  it('says when no folder with videos is known yet', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...ON, suggested: [] });
    const card = mount();
    await loadDlnaCard();
    expect(card.textContent).toContain('No folders with videos found yet');
  });
});
