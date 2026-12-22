// mkt-b: the files a pool error damaged, each with "Put back an earlier version" (damaged-files.js),
// the line in Drive Health's checks card that leads there, and the alert's link (#/drives/damaged).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

const { api } = await import('../api.js');
const { showConfirmToast } = await import('../toast.js');
const { KibotoEventBus } = await import('../event-bus.js');
const D = await import('../components/damaged-files.js');
const home = await import('../components/drive-health-home.js');

const FOUND = 1797040800; // 12 Dec 2026
const flush = async (n = 6) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};

const FILE = {
  id: 'a1',
  pool: 'tank',
  kind: 'file',
  name: 'Café day.jpg',
  path: '/mnt/tank/Photos/2024/Café day.jpg',
  where: { kind: 'share', name: 'Photos', folders: ['2024'] },
  size: 4200000,
  gone: false,
  found_at: FOUND,
  handled: false,
  can_copy: true,
  can_replace: true,
  raw: '/mnt/tank/Photos/2024/Café day.jpg',
  snapshot: '',
  put_back: null,
};
const HOME = {
  ...FILE,
  id: 'a2',
  name: 'tax.pdf',
  path: '/mnt/tank/homes/sam/Tax/tax.pdf',
  where: { kind: 'home', name: 'sam', folders: ['Tax'] },
  can_replace: false,
};
const META = {
  ...FILE,
  id: 'm1',
  kind: 'metadata',
  name: '',
  path: '',
  where: { kind: 'other', name: '', folders: [] },
  size: null,
  can_copy: false,
  can_replace: false,
  raw: '<metadata>:<0x1a>',
};
const CHECKS = [{ pool: 'tank', state: 'finished', finished_at: FOUND }];
const DATA = {
  checks: CHECKS,
  checked_at: FOUND,
  items: [FILE, HOME, META],
  handled: 1,
  more: 0,
  asleep: false,
  can_mark: true,
};

afterEach(() => {
  document.querySelector('#damaged-files-dialog .btn-pill-toggle[data-dmf-close]')?.click();
  vi.clearAllMocks();
});

describe('the words of the list', () => {
  it('says what the last check found, or that it found nothing', () => {
    expect(D.summaryText(DATA)).toMatch(/^Damaged files found in the last check, (12 Dec|Dec 12): 3$/);
    expect(D.summaryText({ checks: CHECKS, checked_at: FOUND, items: [] })).toMatch(
      /^No damaged files found in the last check, (12 Dec|Dec 12)\.$/
    );
    expect(D.summaryText({ checks: [{ pool: 'tank', state: 'never' }], items: [] })).toBe(
      'No check of the pools has run yet.'
    );
    expect(D.summaryText({ checks: [{ pool: 'md0', state: '' }], items: [] })).toBe(''); // no pool keeps checks
    expect(D.summaryText({ checks: CHECKS, items: [FILE] })).toBe('Damaged files found: 1');
  });

  it('names where a file is in the household’s words, and what has no file', () => {
    expect(D.whereText(FILE)).toBe('Photos › 2024');
    expect(D.whereText(HOME)).toBe('Private folder of sam › Tax');
    expect(D.whereText(META)).toBe('');
    expect(D.nameText(META)).toBe('Pool metadata');
    expect(D.nameText({ kind: 'object' })).toBe('A file without a name');
    expect(D.nameText({ kind: 'unreachable', raw: 'tank/vm:/disk.img' })).toBe('tank/vm:/disk.img');
    expect(D.nameText({ kind: 'file' })).toBe('A damaged file');
    expect(D.noteText(META)).toContain('no file to put back');
    expect(D.noteText({ kind: 'object' })).toContain('no file to put back');
    expect(D.noteText({ kind: 'snapshot_copy', snapshot: 'auto-20261212' })).toContain('snapshot auto-20261212');
    expect(D.noteText({ kind: 'unreachable' })).toContain('can’t be put back');
    expect(D.noteText({ kind: 'file', where: { kind: 'other' } })).toContain('Outside the shared folders');
    expect(D.noteText({ ...FILE, gone: true })).toContain('Not there any more');
    expect(D.noteText(FILE)).toBe('');
    expect(D.metaText(FILE)).toMatch(/^4(\.\d)? MB · found (12 Dec|Dec 12) · pool tank$/);
    expect(D.besideName(FILE)).toBe('Café day (restored).jpg');
    expect(D.besideName({ name: 'README' })).toBe('README (restored)');
  });

  it('says how a put back went', () => {
    expect(D.putBackText(null)).toBe('');
    expect(D.putBackText({ state: 'running' })).toBe('Looking for a good copy…');
    for (const [error, words] of [
      ['no_copy', 'no snapshot or backup keeps a copy'],
      ['no_good_copy', 'damaged too'],
      ['no_room', 'free space'],
      ['no_bin', 'no Trash'],
      ['too_many', 'too many'],
      ['what', 'went wrong'],
    ])
      expect(D.putBackText({ state: 'failed', error })).toContain(words);
    const beside = { state: 'done', to: '/x/Café day (restored).jpg', source: { kind: 'snapshot', when: FOUND } };
    expect(D.putBackText(beside)).toMatch(
      /^Put back from the snapshot of (12 Dec|Dec 12) as “Café day \(restored\)\.jpg”\.$/
    );
    const backup = { ...beside, source: { kind: 'backup', when: FOUND, name: 'Weekly to USB' }, replaced: true };
    expect(D.putBackText(backup)).toMatch(/^Put back in its place from the backup “Weekly to USB” of .*Trash\.$/);
  });
});

describe('the rows', () => {
  it('draws only the actions the server allows', () => {
    const box = document.createElement('ul');
    box.innerHTML = String(D.itemHtml(FILE));
    expect(box.querySelector('[data-dmf-put]')).not.toBeNull();
    expect(box.querySelector('[data-dmf-open]').dataset.dmfOpen).toBe('/mnt/tank/Photos/2024');
    expect(box.querySelector('[data-dmf-handled]').textContent.trim()).toBe('Mark as handled');
    box.innerHTML = String(D.itemHtml(META));
    expect(box.querySelector('[data-dmf-put]')).toBeNull();
    expect(box.querySelector('[data-dmf-open]')).toBeNull();
    expect(box.querySelector('.dmf-note').textContent).toContain('no file to put back');
    box.innerHTML = String(D.itemHtml({ ...FILE, handled: true }));
    expect(box.querySelector('[data-dmf-handled]').dataset.dmfOn).toBe('0');
    box.innerHTML = String(D.itemHtml(FILE, '', false)); // a read-only account reads the list only
    expect(box.querySelector('[data-dmf-handled]')).toBeNull();
    box.innerHTML = String(D.itemHtml({ ...FILE, put_back: { state: 'running' } }, 'a1'));
    const put = box.querySelector('[data-dmf-put]');
    expect(put.disabled).toBe(true);
    expect(put.title).toBe('Looking for a good copy…'); // a disabled button says why
    expect(box.querySelector('.dmf-choice')).toBeNull();
  });

  it('a file already put back offers no second Put back, and says where it went with a tick', () => {
    const box = document.createElement('ul');
    const done = {
      state: 'done',
      to: '/mnt/tank/Photos/2024/Café day (restored).jpg',
      source: { kind: 'snapshot', when: FOUND },
    };
    box.innerHTML = String(D.itemHtml({ ...FILE, put_back: done }, 'a1'));
    expect(box.querySelector('[data-dmf-put]')).toBeNull();
    expect(box.querySelector('.dmf-choice')).toBeNull(); // not even when it was open
    expect(box.querySelector('[data-dmf-open]')).not.toBeNull();
    expect(box.querySelector('[data-dmf-handled]')).not.toBeNull();
    const said = box.querySelector('.dmf-said.is-done');
    expect(said.querySelector('.dmf-tick')).not.toBeNull();
    expect(said.textContent).toContain('Café day (restored).jpg');
    // the line sits between the file's details and its buttons, as the board draws it
    expect(said.previousElementSibling.className).toBe('dmf-what');
    expect(said.nextElementSibling.className).toBe('dmf-acts');
    box.innerHTML = String(D.itemHtml({ ...FILE, put_back: { state: 'failed', error: 'no_copy' } }));
    expect(box.querySelector('[data-dmf-put]')).not.toBeNull(); // a failed one may be tried again
    expect(box.querySelector('.dmf-said.is-bad .dmf-tick')).toBeNull();
  });

  it('opens the two ways: beside by default, replace only where allowed; a gone file back in its place', () => {
    const box = document.createElement('ul');
    box.innerHTML = String(D.itemHtml(FILE, 'a1'));
    const ways = [...box.querySelectorAll('[data-dmf-go]')].map((b) => [b.dataset.dmfGo, b.textContent.trim()]);
    expect(ways).toEqual([
      ['beside', 'Put it beside, as “Café day (restored).jpg”'],
      ['replace', 'Replace the damaged file'],
    ]);
    expect(box.querySelector('[data-dmf-go="beside"]').className).toContain('is-primary');
    box.innerHTML = String(D.itemHtml(HOME, 'a2'));
    expect([...box.querySelectorAll('[data-dmf-go]')].map((b) => b.dataset.dmfGo)).toEqual(['beside']);
    box.innerHTML = String(D.itemHtml({ ...FILE, gone: true }, 'a1'));
    expect([...box.querySelectorAll('[data-dmf-go]')].map((b) => b.textContent.trim())).toEqual([
      'Put it back in its place',
    ]);
    expect(box.querySelector('[data-dmf-open]')).toBeNull();
  });

  it('the whole list: the empty state, the handled ones, what ZFS did not list, sleeping drives', () => {
    const box = document.createElement('div');
    box.innerHTML = String(D.listHtml({ checks: CHECKS, checked_at: FOUND, items: [], handled: 0 }));
    expect(box.querySelector('.dmf-empty').textContent).toMatch(/No damaged files found in the last check/);
    expect(box.querySelector('.dmf-list')).toBeNull();
    box.innerHTML = String(D.listHtml({ ...DATA, items: [FILE, { ...HOME, handled: true }], more: 48, asleep: true }));
    expect(box.querySelectorAll('.dmf-item')).toHaveLength(1);
    expect(box.textContent).toContain('Show the ones marked as handled: 1');
    expect(box.textContent).toContain('More damaged files that ZFS does not list here: 48');
    expect(box.textContent).toContain('Some drives are asleep');
    box.innerHTML = String(
      D.listHtml({ ...DATA, items: [FILE, { ...HOME, handled: true }] }, { showHandled: true, error: 'No.' })
    );
    expect(box.querySelectorAll('.dmf-item')).toHaveLength(2);
    expect(box.textContent).toContain('Hide the ones marked as handled');
    expect(box.querySelector('.dmf-error').hidden).toBe(false);
  });
});

describe('the dialog', () => {
  beforeEach(() => {
    api.get.mockResolvedValue(DATA);
    api.post.mockResolvedValue({ job: 'job:1' });
  });

  it('opens with the list, puts a file back beside it, and asks once before replacing', async () => {
    const dlg = await D.openDamagedFiles();
    expect(api.get).toHaveBeenCalledWith('/api/storage/damaged-files/list');
    expect(dlg.querySelectorAll('.dmf-item')).toHaveLength(3);
    dlg.querySelector('[data-dmf-put="a1"]').click();
    expect(dlg.querySelector('[data-dmf-put="a1"]').getAttribute('aria-expanded')).toBe('true');
    dlg.querySelector('[data-dmf-go="beside"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/storage/damaged-files/put-back', { id: 'a1', how: 'beside' });
    expect(dlg.querySelector('.dmf-choice')).toBeNull();
    dlg.querySelector('[data-dmf-put="a1"]').click();
    dlg.querySelector('[data-dmf-go="replace"]').click();
    expect(showConfirmToast).toHaveBeenCalledTimes(1);
    expect(showConfirmToast.mock.calls[0][1]).toContain('Café day.jpg');
    expect(api.post).toHaveBeenCalledTimes(1); // nothing until it is confirmed
    showConfirmToast.mock.calls[0][2]();
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/storage/damaged-files/put-back', { id: 'a1', how: 'replace' });
  });

  it('marks as handled, shows the handled ones, opens the folder and closes', async () => {
    const opened = vi.fn();
    KibotoEventBus.on('window:open', opened);
    const dlg = await D.openDamagedFiles();
    dlg.querySelector('[data-dmf-handled="a2"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/storage/damaged-files/handled', { id: 'a2', handled: true });
    dlg.querySelector('[data-dmf-show-handled]').click();
    await flush();
    expect(api.get).toHaveBeenLastCalledWith('/api/storage/damaged-files/list?handled=1');
    document.querySelector('#damaged-files-dialog [data-dmf-open]').click();
    expect(opened.mock.calls[0][0]).toEqual({ id: 'file-manager-window', path: '/mnt/tank/Photos/2024' });
    expect(document.getElementById('damaged-files-dialog')).toBeNull(); // the folder opens in its place
    KibotoEventBus.off?.('window:open', opened);
  });

  it('says a refusal, follows a running put back until it ends, and closes with Escape', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      api.get.mockResolvedValueOnce({ ...DATA, items: [{ ...FILE, put_back: { state: 'running' } }] });
      api.get.mockResolvedValueOnce({ ...DATA, items: [{ ...FILE, put_back: { state: 'failed', error: 'no_copy' } }] });
      const dlg = await D.openDamagedFiles();
      expect(dlg.querySelector('.dmf-said').textContent).toBe('Looking for a good copy…');
      await vi.advanceTimersByTimeAsync(2100);
      expect(api.get).toHaveBeenCalledTimes(2);
      expect(dlg.querySelector('.dmf-said.is-bad').textContent).toContain('no snapshot or backup keeps a copy');
      api.post.mockRejectedValueOnce(new Error('Only an administrator can replace what is in a shared folder.'));
      dlg.querySelector('[data-dmf-handled="a1"]').click();
      await vi.advanceTimersByTimeAsync(10);
      expect(dlg.querySelector('.dmf-error').textContent).toContain('Only an administrator');
      dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('damaged-files-dialog')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('says when the list can’t be read', async () => {
    api.get.mockRejectedValueOnce(new Error('Damaged files are shown to adults and administrators.'));
    const dlg = await D.openDamagedFiles();
    expect(dlg.querySelector('.dmf-error').textContent).toContain('adults and administrators');
    api.post.mockRejectedValueOnce(new Error('That damaged file is not in the list any more.'));
  });
});

describe('Drive Health and the links that lead to the list', () => {
  it('the checks card says what the last check found, with the way to the list', () => {
    const box = document.createElement('div');
    box.innerHTML = String(home.checksHtml(null, [], new Map(), FOUND, DATA));
    const line = box.querySelector('.dh-auto-damaged');
    expect(line.className).toContain('is-warn');
    expect(line.textContent).toMatch(/Damaged files found in the last check, (12 Dec|Dec 12): 3/);
    const one = { ...DATA, items: [FILE, { ...HOME, handled: true }] }; // a handled one (shown on asking) is not counted
    expect(home.damagedLine(one)[1]).toMatch(/: 1$/);
    expect(line.querySelector('[data-dh-damaged]').textContent).toBe('See the files');
    box.innerHTML = String(home.checksHtml({}, [], new Map(), FOUND, { checks: CHECKS, checked_at: FOUND, items: [] }));
    const none = box.querySelector('.dh-auto-damaged');
    expect(none.className).toContain('is-ok');
    expect(none.textContent).toMatch(/No damaged files found in the last check/);
    expect(none.querySelector('[data-dh-damaged]')).toBeNull();
    expect(home.damagedLine({ checks: [{ pool: 'md0', state: '' }], items: [] })).toBeNull();
    expect(home.damagedLine({ checks: [{ pool: 'tank', state: 'never' }], items: [] })[1]).toBe(
      'No check of the pools has run yet.'
    );
    expect(home.damagedLine({ checks: CHECKS, items: [FILE] })[1]).toBe('Damaged files found: 1');
    expect(String(home.checksHtml(null, [], new Map(), FOUND, null))).toBe('');
  });

  it('#/drives/damaged opens the list, and an alert entry names it', async () => {
    const { ROUTES } = await import('../router.js');
    const { eventPlace } = await import('../event-view.js');
    ROUTES['drives/damaged']();
    await vi.waitFor(() => expect(document.getElementById('damaged-files-dialog')).not.toBeNull());
    await flush();
    const place = eventPlace({ link: 'drives/damaged' });
    expect([place.route, place.name]).toEqual(['drives/damaged', 'Damaged files']);
  });

  it('kids and guests are not shown the way there', async () => {
    const { canOpen } = await import('../route-access.js');
    const adult = { role_id: 'share_user', scopes: ['shares:read', 'shares:user_write'] };
    expect(canOpen('drives/damaged', adult)).toBe(true);
    expect(canOpen('drives/damaged', { role_id: 'kid', scopes: ['shares:read'] })).toBe(false);
    expect(canOpen('drives/damaged', { role_id: 'guest', scopes: ['shares:read'] })).toBe(false);
  });
});

it('keeps unlocated errors visible beside a second pool’s files and never calls an interrupted check clean', () => {
  const data = {
    checks: [...CHECKS, { pool: 'Media', state: 'finished', unlocated: true }],
    checked_at: FOUND,
    items: [],
  };
  expect(D.summaryText(data)).toContain('errors in Media');
  expect(home.damagedLine(data)[0]).toBe('warn');
  const both = { ...data, items: [FILE] };
  expect(String(D.listHtml(both))).toContain('errors in Media');
  expect(String(D.listHtml(both))).toContain(FILE.name);
  expect(home.damagedLine(both)[2]).toBe('See the files');
  for (const state of ['running', 'paused', 'canceled']) {
    const interrupted = { ...data, checks: [...CHECKS, { pool: 'Media', state }] };
    expect(home.damagedLine(interrupted)[0]).toBe('warn');
    expect(D.summaryText(interrupted)).toContain('hasn’t finished for Media');
  }
});
