// The Apps rebuild (3 Dec), the cards view: what one card shows (state and reason, Open, the main
// action, notes, an update), drawing the cards again only when something but the load changed,
// and the live tick that patches the line and the numbers in place.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { appsView, saveAppsView, cardInner, renderCards, patchCards, patchCard } from '../components/apps-cards.js';
import { recordLoad, loadNotes, _resetNotesForTesting } from '../components/app-more.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const cond = (kind, more = {}) => ({ kind, params: {}, exit_code: null, dismissed: false, ...more });
const box = (name, kind = 'running', more = {}) => ({
  id: `${name}-id`,
  name,
  image: `lscr.io/x/${name}:1`,
  state: ['running', 'unhealthy', 'restarting'].includes(kind) ? 'running' : 'exited',
  status: 'Up 2 days',
  condition: cond(kind),
  cpu_pct: 1,
  mem_used: 50 * 1024 * 1024,
  ...more,
});
const card = (c, host = 'nas.local', info = null) => {
  const el = document.createElement('article');
  el.innerHTML = cardInner(c, host, info);
  return el;
};

beforeEach(() => {
  _resetNotesForTesting();
  localStorage.removeItem('kiboto_apps_view');
});
afterEach(() => vi.restoreAllMocks());

describe('the view choice', () => {
  it('is the table unless cards were chosen, and a browser that keeps nothing gets the table', () => {
    saveAppsView('cards');
    expect(appsView()).toBe('cards');
    saveAppsView('anything');
    expect(appsView()).toBe('table');
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('private window');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('private window');
    });
    expect(() => saveAppsView('cards')).not.toThrow();
    expect(appsView()).toBe('table');
  });
});

describe('one card', () => {
  it('a running app with a page: Open on this host, its badges, the update and its load', () => {
    const el = card(
      box('sonarr', 'running', {
        webui_url: 'http://[HOST]:8989',
        hardware_badges: [{ id: 'gpu', label: 'GPU' }],
        mem_used: 2 * 1024 ** 3,
      }),
      'nas.local',
      { has_update: true }
    );
    expect(el.querySelector('a.cw-open-btn')?.getAttribute('href')).toBe('http://nas.local:8989');
    expect(el.querySelector('a.cw-open-btn')?.getAttribute('aria-label')).toBe('Open sonarr');
    expect(el.querySelector('.docker-hw-badge')?.textContent).toBe('GPU');
    expect(el.querySelector('[data-action="update-single"]')?.textContent).toContain('Update');
    expect(el.querySelector('.telem-cpu')?.textContent).toBe('1.0%');
    expect(el.querySelector('.telem-mem')?.textContent).toBe('2.0 GB');
    expect(el.querySelector('.cw-main-act')?.getAttribute('data-action')).toBe('restart');
    expect(el.querySelector('.cw-main-act')?.getAttribute('aria-label')).toBe('Restart: sonarr');
    expect(el.querySelector('.cw-spark')?.getAttribute('aria-label')).toBe('CPU 1.0%, memory 2.0 GB');
    expect(el.querySelector('.btn-docker-notes')).toBeNull(); // this server keeps no notes
    expect(el.querySelector('.cw-more-btn')?.getAttribute('data-image')).toBe('lscr.io/x/sonarr:1');
  });

  it('a stopped app: no Open, a dash for its load, Start, and the reason in words', () => {
    const el = card(
      box('db', 'crashed', { condition: cond('crashed', { exit_code: 1 }), webui_url: 'http://[HOST]:1', image: '' })
    );
    expect(el.querySelector('.cw-open-btn')).toBeNull();
    expect(el.querySelector('.cw-dash')?.textContent).toBe('—');
    expect(el.querySelector('.cw-spark')?.getAttribute('aria-label')).toBe('Not running');
    expect(el.querySelector('.cw-main-act')?.getAttribute('data-action')).toBe('start');
    expect(el.querySelector('.cw-card-why')?.textContent).toBe('It ended by itself with error 1.');
    expect(el.querySelector('.docker-condition')?.className).toContain('is-crit');
    expect(el.querySelector('.cw-more-btn')?.getAttribute('data-image')).toBe('');
  });

  it('a page that is not a web address gets no Open; a dismissed stop is marked Seen', () => {
    expect(card(box('x', 'running', { webui_url: 'ftp://[HOST]/' })).querySelector('.cw-open-btn')).toBeNull();
    const seen = card(box('dead', 'crashed', { condition: cond('crashed', { exit_code: 1, dismissed: true }) }));
    expect(seen.querySelector('.cw-seen-tag')?.textContent).toBe('Seen');
    expect(seen.querySelector('.docker-condition')?.className).toContain('is-muted');
  });

  it('shows the notes of an app on a server that keeps them', async () => {
    _resetNotesForTesting(true);
    vi.spyOn(api, 'get').mockResolvedValue({ text: 'admin password is in the safe' });
    await loadNotes('arr');
    const el = card(box('sonarr', 'running', { stack: 'arr' }));
    expect(el.querySelector('.cw-card-note')?.textContent).toBe('📝 admin password is in the safe');
    expect(el.querySelector('.btn-docker-notes')?.getAttribute('aria-label')).toBe('Notes for sonarr');
  });
});

describe('the cards', () => {
  const ctx = (info = {}) => ({ host: 'nas.local', updateInfo: (c) => info[c.name] || null, draggable: true });

  it('says so when nothing matches, and needs a grid', () => {
    const grid = document.createElement('div');
    renderCards(null, [box('a')], ctx());
    patchCards(null, new Map());
    renderCards(grid, [], ctx());
    expect(grid.textContent).toBe('No apps match your search or filter.');
  });

  it('keeps a card whose state is the same and patches only its load', () => {
    const grid = document.createElement('div');
    renderCards(grid, [box('a'), box('b', 'running', { stack: 'arr' })], ctx());
    const cards = /** @type {NodeListOf<HTMLElement>} */ (grid.querySelectorAll('.cw-card'));
    expect(cards).toHaveLength(2);
    expect(cards[1].dataset.dragKey).toBe('arr');
    expect(cards[0].draggable).toBe(true);
    expect(cards[0].tabIndex).toBe(-1); // its own controls are the Tab stop (appui-b)
    expect(cards[0].getAttribute('aria-label')).toBe('a');
    const name = cards[0].querySelector('.cw-card-name');
    recordLoad([box('a', 'running', { cpu_pct: 10 }), box('a-off', 'stopped_by_you'), null]);
    recordLoad([box('a', 'running', { cpu_pct: 30, mem_used: 0 })]);
    renderCards(grid, [box('a', 'running', { cpu_pct: 30, mem_used: 0 }), box('b')], {
      ...ctx(),
      draggable: false,
    });
    const again = /** @type {HTMLElement} */ (grid.querySelector('.cw-card'));
    expect(again.querySelector('.cw-card-name')).toBe(name); // not drawn again
    expect(again.draggable).toBe(false);
    expect(again.querySelector('.telem-cpu')?.textContent).toBe('30.0%');
    expect(again.querySelector('.telem-mem')?.textContent).toBe('--');
    expect(again.querySelector('.cw-spark-line')?.getAttribute('points')).not.toBe('');
    expect(/** @type {HTMLElement} */ (grid.querySelectorAll('.cw-card')[1]).dataset.dragKey).toBe('b');
  });

  it('draws a card again when its state or its update changes', () => {
    const grid = document.createElement('div');
    renderCards(grid, [box('a')], ctx());
    const name = grid.querySelector('.cw-card-name');
    renderCards(grid, [box('a')], ctx({ a: { has_update: true } }));
    expect(grid.querySelector('.cw-card-name')).not.toBe(name);
    expect(grid.querySelector('[data-action="update-single"]')).not.toBeNull();
    renderCards(grid, [box('a', 'crashed', { condition: cond('crashed', { exit_code: 2 }) })], ctx());
    expect(grid.querySelector('.cw-card-why')?.textContent).toBe('It ended by itself with error 2.');
    expect(grid.querySelector('[data-action="update-single"]')).toBeNull();
  });

  it('the live tick patches the cards it knows and leaves the rest', () => {
    const grid = document.createElement('div');
    renderCards(grid, [box('a'), box('b')], ctx());
    patchCards(grid, new Map([['a-id', box('a', 'running', { cpu_pct: 77.25, mem_used: 300 * 1024 * 1024 })]]));
    const [a, b] = grid.querySelectorAll('.cw-card');
    expect(a.querySelector('.telem-cpu')?.textContent).toBe('77.3%');
    expect(a.querySelector('.telem-mem')?.textContent).toBe('300 MB');
    expect(a.querySelector('.cw-spark')?.getAttribute('aria-label')).toBe('CPU 77.3%, memory 300 MB');
    expect(b.querySelector('.telem-cpu')?.textContent).toBe('1.0%');
    // a card drawn while stopped has no numbers to patch; a stopped app leaves them alone
    const off = card(box('c', 'stopped_by_you'));
    patchCard(off, box('c', 'running'));
    expect(off.querySelector('.telem-cpu')).toBeNull();
    patchCard(a, box('a', 'stopped_by_you'));
    expect(a.querySelector('.telem-cpu')?.textContent).toBe('77.3%');
    expect(a.querySelector('.cw-spark')?.getAttribute('aria-label')).toBe('Not running');
    // a bare element: nothing to patch, nothing thrown
    expect(() => patchCard(document.createElement('div'), box('a'))).not.toThrow();
  });
});
