// lookfix-10: the replacement guide built to its board (DriveReplace): the front of this Kiboto with the
// drive to pull and the ones to keep in, the warning when a drive holds the only copy, the cards beside
// the step (files, a free bay or the old drive kept, bigger is fine) and the steps still to come as cards.
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/chassis-visualizer.js', () => ({ triggerLocateDisk: vi.fn(async () => {}) }));

const { api } = await import('../api.js');
const rg = await import('../components/drive-replace-guide.js');
const home = await import('../components/drive-health-home.js');
const { triggerLocateDisk } = await import('../components/chassis-visualizer.js');

const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const GUIDE = {
  dev: 'sdb',
  serial: 'ZA9F8E7D',
  model: 'Example 8T',
  size_bytes: 8e12,
  verdict: 'soon',
  bay: { kind: 'bay', slot: 2, label: '', mapped: true },
  take_out: { how: 'hot_swap', host_says: true },
  rebuild: { low_s: 7 * 3600, high_s: 12 * 3600, bytes: 2.8e12, basis: 'pool_rebuild' },
  pool: { id: 'tank', name: 'Tank' },
  replaceable: true,
  managed: true,
  redundancy: { key: 'one_left', can_lose: 1 },
  others: [{ dev: 'sda', verdict: 'ok', bay: { kind: 'bay', slot: 1, label: '' } }],
  spares: [],
  used_drives: 0,
  progress: { running: false, percent: null },
  out: { out: false, since: null, can: true, why: '', may: true },
  checked_at: 1796256000.5,
};
const OUT = { ...GUIDE, out: { ...GUIDE.out, out: true, since: 1796250000, can: false } };
const CONFIG = {
  bays: [1, 2, 3, 4, 5].map((n) => ({
    slot_index: n,
    is_populated: n !== 5,
    disk: n === 5 ? null : { dev: `sd${'abcd'[n - 1]}` },
  })),
  nvme_slots: [
    { slot_index: 1, disk: { dev: 'nvme0n1' } },
    { slot_index: 2, disk: null },
  ],
};
const DRIVES = ['sda', 'sdb', 'sdc', 'sdd', 'nvme0n1'].map((dev) => ({ dev, model: 'M', verdict: 'ok' }));
const front = (marks) => String(home.guideFrontHtml(DRIVES, CONFIG, new Map(), marks));
const box = (shown) => {
  const el = document.createElement('div');
  el.innerHTML = String(shown);
  return el;
};
const words = (el) => el.textContent.replace(/\s+/g, ' ').trim();

afterEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('the front of this Kiboto on the bay step', () => {
  it('marks the drive to pull and the pool’s other drive as the only copy, or just kept in', () => {
    const marks = rg.frontMarks(GUIDE);
    expect(marks.get('sdb')).toEqual({ cls: 'is-pull', word: 'Pull this one' });
    expect(marks.get('sda')).toEqual({ cls: 'is-keep', word: 'Keep in · only copy' });
    const two = { ...GUIDE, others: [...GUIDE.others, { dev: 'sdc', verdict: 'ok', bay: null }] };
    expect(rg.frontMarks(two).get('sda').word).toBe('Keep in');
    expect(rg.frontMarks({ ...GUIDE, redundancy: { key: 'more_left', can_lose: 2 } }).get('sda').word).toBe('Keep in');
  });

  it('draws a tile per bay, an empty one dashed, an M.2 slot only with a drive, and says it in its label', () => {
    const pic = box(front(rg.frontMarks(GUIDE))).querySelector('.rg-bays-grid');
    const tiles = [...pic.querySelectorAll('.rg-bay')];
    expect(tiles.map((t) => t.className.replace('rg-bay ', ''))).toEqual([
      'is-keep',
      'is-pull',
      'is-drive',
      'is-drive',
      'is-empty',
      'is-drive',
    ]);
    expect(words(tiles[1])).toBe('Bay 2 Pull this one');
    expect(words(tiles[4])).toBe('Bay 5 Empty');
    expect(words(tiles[5])).toBe('M.2 slot 1');
    expect(pic.getAttribute('role')).toBe('img');
    expect(pic.getAttribute('aria-label')).toBe('Bay 1: Keep in · only copy. Bay 2: Pull this one. Bay 5: Empty');
  });

  it('gives a marked drive in no bay a tile of its own, and draws nothing when no marked drive is known', () => {
    const marks = new Map([['sdz', { cls: 'is-pull', word: 'Pull this one' }]]);
    const tiles = box(front(marks)).querySelectorAll('.rg-bay');
    expect(words(tiles[tiles.length - 1])).toBe('sdz Pull this one');
    expect(String(home.guideFrontHtml([], null, new Map(), new Map()))).toBe('');
  });

  it('names the first free bay, none without one or without a bay map', () => {
    expect(home.freeBay(CONFIG)).toBe('Bay 5');
    expect(home.freeBay({ bays: [{ slot_index: 1, is_populated: true, disk: { dev: 'sda' } }] })).toBe('');
    expect(home.freeBay(null)).toBe('');
  });

  it('shows the picture in a card with the light, and the out-of-use line in its foot once out', () => {
    const bays = vi.fn(front);
    let el = box(rg.bodyHtml(GUIDE, [], 3, { bays, free: 'Bay 5' }));
    expect(bays).toHaveBeenCalledWith(rg.frontMarks(GUIDE));
    const card = el.querySelector('[data-rg-key="bay"] .rg-front');
    expect(card.querySelector('.rg-bay.is-pull')).not.toBeNull();
    expect(words(card.querySelector('.rg-front-foot'))).toBe('Example 8T · ZA9F8E7D, 8 TB Light its bay');
    expect(words(el.querySelector('.rg-lead'))).toBe('Light its bay so you pull the right drive.');
    expect(el.querySelector('[data-rg-out]')).not.toBeNull(); // still offered under the card
    el = box(rg.bodyHtml(OUT, [], 3, { bays: front, free: '' }));
    const foot = el.querySelector('.rg-front-foot.rg-out.is-out');
    expect(words(foot)).toMatch(/^Bay 2 out of use since .* · Tank keeps working from Bay 1 Light its bay$/);
    expect(words(el.querySelector('.rg-lead'))).toContain('Kiboto has stopped using Bay 2, so it is safe to take out.');
    expect(el.querySelector('[data-rg-key="bay"] [data-rg-in]')).toBeNull(); // Back does it
    // a string still works (an older caller), and a bay unknown says so
    el = box(rg.bodyHtml({ ...GUIDE, bay: null }, [], 3, { bays: '<p class="x">front</p>' }));
    expect(el.querySelector('.rg-front .x')).not.toBeNull();
    expect(words(el)).toContain('Kiboto does not know its bay.');
  });

  it('lights the bay with the tile in the picture, so it blinks with the light', async () => {
    const win = document.createElement('div');
    win.id = 'drive-health-window';
    win.innerHTML = '<div class="dh-body"></div>';
    document.body.append(win);
    vi.mocked(api.get).mockImplementation(async (url) => (url.includes('/replace-guide') ? GUIDE : { drives: [] }));
    const dlg = await rg.openReplaceGuide('sdb', { bays: front, free: 'Bay 5' });
    expect(dlg.className).toBe('rg-view rg-replace');
    dlg.querySelector('.rg-rail [data-rg-step="3"]').click();
    await flush();
    dlg.querySelector('[data-rg-locate]').click();
    await flush();
    expect(triggerLocateDisk).toHaveBeenCalledWith('sdb', dlg.querySelector('.rg-bay.is-pull'));
    dlg.querySelector('[data-rg-close]').click();
  });
});

describe('the warning when a drive holds the only copy', () => {
  it('names the drive that holds it, or says the pool has none to spare', () => {
    expect(rg.onlyCopySaid(GUIDE)).toEqual({
      strong: 'Until the rebuild finishes, Bay 1 is the only copy.',
      rest: 'Don’t pull Bay 1, don’t erase or format any drive, and keep this Kiboto on power.',
    });
    const many = { ...GUIDE, others: [...GUIDE.others, { dev: 'sdc', verdict: 'ok', bay: { kind: 'bay', slot: 3 } }] };
    expect(rg.onlyCopySaid(many).strong).toBe('Until the rebuild finishes, Bay 1, Bay 3 hold the only copy.');
    const one = rg.onlyCopySaid({ ...GUIDE, redundancy: { key: 'no_copy' } });
    expect(one.strong).toBe('Bay 2 holds the only copy of its files.');
    expect(one.rest).toContain('check your backup before you pull it');
    expect(rg.onlyCopySaid({ ...GUIDE, redundancy: { key: 'none_left' } }).strong).toBe(
      'This pool has no copy to spare right now.'
    );
    expect(rg.onlyCopySaid({ ...GUIDE, redundancy: { key: 'more_left', can_lose: 2 } })).toBeNull();
    expect(rg.onlyCopySaid({ ...GUIDE, others: [] })).toBeNull();
    expect(rg.onlyCopySaid({ ...GUIDE, pool: null, redundancy: { key: 'no_pool' } })).toBeNull();
  });

  it('stands across the bay and swap steps, in the window and in the dialog, and nowhere else', () => {
    for (const view of [{ bays: '' }, null]) {
      for (const [step, shown] of [
        [0, false],
        [3, true],
        [4, true],
        [6, false],
      ]) {
        const el = box(rg.bodyHtml(GUIDE, [], step, view));
        const warn = el.querySelector('.rg-step:not([hidden]) [data-rg-only]');
        expect(Boolean(warn), `${step} ${Boolean(view)}`).toBe(shown);
        if (warn) expect(warn.getAttribute('role')).toBe('note');
      }
    }
  });
});

describe('the cards beside the step and under it', () => {
  const side = (guide, step, free = 'Bay 5') =>
    [...box(rg.bodyHtml(guide, [], step, { bays: '', free })).querySelectorAll('.rg-side .rg-tip')].map(words);

  it('says the files stay usable, offers the free bay, and that bigger is fine', () => {
    expect(side(GUIDE, 3)).toEqual([
      'Your files stay usable From Bay 1 while Bay 2 is out and during the rebuild, a little slower.',
      'Got a new drive already in Bay 5? Then skip the swap: Kiboto can copy straight onto it and keep Bay 2 in until the end.',
      'Bigger is fine A bigger drive works; the extra room is used only once every drive of the pool is that big.',
    ]);
    // the swap step: keep the old drive; no free bay or a pool Kiboto does not replace: no middle card
    expect(side(GUIDE, 4)[1]).toBe('Keep the old drive Don’t erase it until the rebuild is done.');
    expect(side(GUIDE, 3, '')).toHaveLength(2);
    expect(side({ ...GUIDE, replaceable: false }, 3)).toHaveLength(2);
    expect(side(GUIDE, 6)).toHaveLength(2);
  });

  it('warns in the files card when the pool keeps no copy, and keeps the out-of-use card first', () => {
    expect(side({ ...GUIDE, redundancy: { key: 'no_copy' } }, 0)[0]).toMatch(/^No second copy This pool keeps no/);
    expect(side({ ...GUIDE, redundancy: { key: 'none_left' } }, 0)[0]).toMatch(/^No copy to spare /);
    expect(side({ ...GUIDE, pool: null, redundancy: { key: 'no_pool' } }, 0)[0]).toMatch(/^In no pool /);
    expect(side({ ...GUIDE, redundancy: { key: 'more_left', can_lose: 2 } }, 0)[0]).toBe(
      'Your files stay usable The pool can lose 2 drives and still keep every file.'
    );
    const el = box(rg.bodyHtml(OUT, [], 0, { bays: '' }));
    expect(el.querySelector('.rg-side .rg-card.is-warn').textContent).toContain('Bay 2 out of use since');
  });

  it('shows the next three steps with what each does, the swap and rebuild saying how and how long', () => {
    const next = (guide, step) =>
      [...box(rg.bodyHtml(guide, [], step, { bays: '' })).querySelectorAll('.rg-next-list li')].map(words);
    expect(next(GUIDE, 3)).toEqual([
      '5 Swap (while this Kiboto runs) Keep the old drive. Don’t erase it until the rebuild is done.',
      '6 Pick the new drive Only empty drives of 8 TB or more are offered.',
      '7 Rebuild (about 7–12 h) You get a notice when Tank has every copy again.',
    ]);
    expect(next(GUIDE, 0)).toEqual([
      '2 Check the others See whether the pool’s other drives show warning signs.',
      '3 Size rules 8 TB or bigger, a drive made for a NAS.',
      '4 Light up the bay Light up Bay 2 so you pull the right drive.',
    ]);
    const off = { ...GUIDE, take_out: { how: 'power_off', host_says: null }, bay: null, rebuild: null };
    expect(next(off, 2)[0]).toBe('4 Light up the bay Match the serial number on its label.');
    expect(next(off, 2)[1]).toMatch(/^5 Swap \(after a shutdown\) /);
    expect(next({ ...off, take_out: undefined }, 3)[0]).toMatch(/^5 Swap Keep/);
    expect(next(off, 5)).toEqual(['7 Rebuild You get a notice when Tank has every copy again.']);
    expect(next({ ...GUIDE, pool: null, managed: false, rebuild: null }, 5)).toEqual([
      '7 Rebuild Kiboto notices the new drive and reads its health once.',
    ]);
    expect(next(GUIDE, 6)).toEqual([]);
    // none in the dialog
    expect(box(rg.bodyHtml(GUIDE, [], 3)).querySelector('.rg-next')).toBeNull();
  });

  it('puts the swap step’s first sentence and its taking out in a card, and Next says the new drive is in', () => {
    const el = box(rg.bodyHtml(GUIDE, [], 4, { bays: '' }));
    expect(words(el.querySelector('[data-rg-key="swap"] .rg-lead'))).toMatch(/^Put the new drive in a free bay/);
    expect(el.querySelector('.rg-panel .rg-take-out')).not.toBeNull();
    expect(words(el.querySelector('.rg-nav .is-primary'))).toBe('The new drive is in · next');
    const plain = box(rg.bodyHtml(GUIDE, [], 4));
    expect(plain.querySelector('.rg-panel')).toBeNull();
    expect(words(plain.querySelector('[data-rg-key="swap"]'))).toContain('Put the new drive in a free bay');
    expect(words(box(rg.bodyHtml({ ...GUIDE, replaceable: false }, [], 4)).querySelector('.rg-nav .is-primary'))).toBe(
      'Next'
    );
  });
});
