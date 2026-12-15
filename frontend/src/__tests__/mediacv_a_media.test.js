// Videos and Photos drawn to their boards (mediacv-a): a show's episode rows with their air date,
// TMDb's summary (hidden while Hide spoilers is on), the length the indexer read and a coloured
// state word; Resume with the minutes left and Mark season as watched beside it; the picture size
// chip; Home's row notes and See all on New episodes; the phone's Up next card; and Photos' years
// down the rail at rest and the search icon in the sidebar field. Made-up titles only.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showConfirmToast: vi.fn(),
}));

const showMod = await import('../components/videos/videos-show.js');
const meta = await import('../components/videos/videos-meta.js');
const tiles = await import('../components/videos/videos-tiles.js');
const home = await import('../components/videos/videos-home.js');
const rows = await import('../components/videos/videos-rows.js');
const scrub = await import('../components/photos-app/scrubber.js');
const nav = await import('../components/photos-app/nav.js');

const VCSS = readFileSync(resolve(__dirname, '../styles/videos-lazy.css'), 'utf8');
const PCSS = readFileSync(resolve(__dirname, '../styles/photos-app-lazy.css'), 'utf8');
const rule = (css, sel) => {
  const at = css.indexOf(`\n${sel} {`);
  return at < 0 ? '' : css.slice(at, css.indexOf('}', at));
};

const SHOW = '/mnt/user/media/TV/The Long Harbour';
const ep = (n, over = {}) => ({
  path: `${SHOW}/Season 4/The Long Harbour S04E0${n}.mkv`,
  name: `The Long Harbour S04E0${n}.mkv`,
  kind: 'episode',
  show: 'The Long Harbour',
  show_key: 'thelongharbour',
  season: 4,
  episode: n,
  title: '',
  ep_title: ['', 'Low Tide', 'Second Light', 'The Survey', 'Fog Bell'][n],
  progress: null,
  ...over,
});
const row = (e, spoilers = false) => {
  const box = document.createElement('ol');
  box.innerHTML = String(showMod.episodeHtml(e, spoilers));
  return /** @type {HTMLElement} */ (box.firstElementChild);
};

afterEach(() => {
  document.body.innerHTML = '';
});

describe("a show's episode rows", () => {
  it('number and title with the length and air date, the summary under them, the state word at the right', () => {
    const watched = row(
      ep(1, {
        progress: { position: 2880, duration: 2880, finished: true },
        aired: '2023-03-12',
        summary: 'Nora signs the boatyard papers.',
      })
    );
    expect(watched.querySelector('.vapp-ep-title')?.textContent).toBe('1 · Low Tide');
    expect(showMod.airedText('2023-03-12')).toMatch(/^(12 Mar 2023|Mar 12, 2023)$/); // the reader's own order
    expect(watched.querySelector('.vapp-sub')?.textContent).toBe(`48 min · ${showMod.airedText('2023-03-12')}`);
    expect(watched.querySelector('.vapp-ep-plot')?.textContent).toBe('Nora signs the boatyard papers.');
    expect(watched.querySelector('.vapp-ep-state.is-done')?.textContent).toBe('Watched');

    const started = row(ep(2, { progress: { position: 1980, duration: 3060 }, aired: '2023-03-19' }));
    expect(started.querySelector('.vapp-ep-state.is-left')?.textContent).toBe('18 min left');
    expect(started.querySelector('.vapp-fill')?.getAttribute('data-pct')).toBe('60');

    // nobody played it yet: the length the indexer read; New while it came with the newest batch
    const fresh = row(ep(4, { secs: 2940, aired: '2023-04-02', new: true }));
    expect(fresh.querySelector('.vapp-sub')?.textContent).toBe(`49 min · ${showMod.airedText('2023-04-02')}`);
    expect(fresh.querySelector('.vapp-ep-state.is-new')?.textContent).toBe('New');
    expect(fresh.querySelector('.vapp-ep-plot')).toBeNull(); // no summary known: nothing to hide either

    const plain = row(ep(3, { aired: 'soon' }));
    expect(plain.querySelector('.vapp-ep-state')).toBeNull();
    expect(plain.querySelector('.vapp-sub')).toBeNull();
    expect(showMod.airedText('2023-13')).toBe('');
  });

  it('Hide spoilers hides the summary of an episode not watched yet, never of a watched one', () => {
    const story = 'The family gathers at the pier house as the storm cuts the road.';
    const hidden = row(ep(3, { summary: story }), true);
    expect(hidden.textContent).not.toContain(story);
    expect(hidden.querySelector('.vapp-ep-plot.is-hidden')?.textContent).toBe('Summary hidden until you watch it.');
    expect(hidden.querySelector('.vapp-poster.is-spoiler')).not.toBeNull();
    const seen = row(ep(1, { summary: story, progress: { position: 10, duration: 10, finished: true } }), true);
    expect(seen.querySelector('.vapp-ep-plot:not(.is-hidden)')?.textContent).toBe(story);
  });

  it('Resume says the minutes left; Mark season as watched sits beside it; the picture size is a chip', () => {
    const next = ep(2, { progress: { position: 1980, duration: 3060 } });
    expect(showMod.nextLabel({ next, next_how: 'resume' })).toBe('Resume S4 E2 · 18 min left');
    expect(showMod.nextLabel({ next: ep(3), next_how: 'next' })).toBe('Play S4 E3');
    const show = {
      key: 'thelongharbour',
      name: 'The Long Harbour',
      year: 2018,
      rating: 'TV-14',
      resolution: '1080p',
      seasons: [{ season: 4, episodes: [ep(1, { progress: { finished: true, duration: 1, position: 1 } }), next] }],
      next,
      next_how: 'resume',
    };
    const box = document.createElement('div');
    box.innerHTML = String(showMod.showHtml(show, 4));
    const buttons = [...box.querySelectorAll('.vapp-actions.is-head > button')];
    expect(buttons.map((b) => b.textContent?.trim())).toEqual([
      'Resume S4 E2 · 18 min left',
      'Mark season as watched',
      '',
    ]);
    expect(buttons[1].getAttribute('data-vapp-season-mark')).toBe('watched');
    expect([...box.querySelectorAll('.vapp-rating')].map((c) => c.textContent)).toEqual(['TV-14', '1080p']);
    const allSeen = { ...show, seasons: [{ season: 4, episodes: [ep(1, { progress: { finished: true } })] }] };
    box.innerHTML = String(showMod.showHtml(allSeen, 4));
    expect(box.querySelector('[data-vapp-season-mark]')?.getAttribute('data-vapp-season-mark')).toBe('unwatched');
    box.innerHTML = String(showMod.showHtml({ ...show, resolution: '', rating: null, seasons: [] }, 4));
    expect(box.querySelector('[data-vapp-season-mark]')).toBeNull();
    expect(box.querySelector('.vapp-rating')).toBeNull();
    expect(String(meta.metaLineHtml([], null, [], '4K'))).toContain('is-size');
    expect(String(meta.metaLineHtml([], null, [], ''))).toBe('');
  });
});

describe('Home rows', () => {
  it('Up next and New episodes say how they are built; New episodes has See all to TV shows', () => {
    const up = [{ ...ep(2), progress: { position: 1980, duration: 3060 } }];
    const groups = [
      { key: 'lanternstreet', name: 'Lantern Street', count: 3, unwatched: 3, first: { season: 1, episode: 7 } },
    ];
    const box = document.createElement('div');
    box.innerHTML = String(home.homeHtml({ up_next: up, new_shows: groups, indexed: true }));
    const notes = [...box.querySelectorAll('.vapp-row-note')].map((n) => n.textContent);
    expect(notes).toEqual(['One card per show, newest first', 'Grouped by show']);
    const head = box.querySelector('#vapp-h-new-shows')?.parentElement;
    expect(head?.querySelector('[data-vapp-go="shows"]')?.textContent).toBe('See all');
    expect(String(tiles.rowHtml('x', 'Plain', ['<li></li>']))).not.toContain('vapp-row-note');
  });

  it('a row moves among the tiles that are drawn (the phone card leaves out Up next’s first)', () => {
    const ul = document.createElement('ul');
    ul.innerHTML =
      '<li><button class="vapp-card" id="a"></button></li><li><button class="vapp-card" id="b"></button></li>';
    document.body.append(ul);
    const [a, b] = /** @type {HTMLElement[]} */ ([...ul.querySelectorAll('.vapp-card')]);
    expect(rows.cardsOf(ul)).toEqual([a, b]); // no layout at all: every tile
    b.getClientRects = () => /** @type {any} */ ([{ width: 10 }]);
    expect(rows.cardsOf(ul)).toEqual([b]);
    expect(rows.rove(ul)).toBe(b);
    expect(b.tabIndex).toBe(0);
  });

  it('on a phone the banner is a card with the art on top, and Up next starts after its video', () => {
    const narrow = VCSS.slice(VCSS.indexOf('@container vapp (max-width: 519px) {'));
    const block = narrow.slice(0, narrow.indexOf('\n}'));
    expect(block).toContain('.vapp-spot { flex-direction: column;');
    expect(block).toContain('.vapp-spot-art { position: relative; width: auto; height: 170px; }');
    expect(block).toContain('.vapp-spot-btn.is-primary { flex: 1 1 auto; justify-content: center; min-height: 44px; }');
    expect(block).toContain('.vapp-row-note { display: none; }');
    const skip = VCSS.slice(VCSS.indexOf('@container vapp (max-width: 519px) and (min-height: 301px)'));
    expect(skip.slice(0, skip.indexOf('\n}'))).toContain(
      '.vapp-row[data-vapp-row="up"] > .vapp-item:first-child { display: none; }'
    );
    // a short window has no card, so the tile stays
    expect(VCSS.indexOf('@container vapp (max-height: 300px)')).toBeGreaterThan(-1);
  });

  it('episode rows sit between lines and their words take the theme colours', () => {
    expect(rule(VCSS, '.vapp-ep')).toContain('border-bottom: 1px solid var(--kb-line-8)');
    expect(rule(VCSS, '.vapp-ep-state.is-done')).toContain('var(--ok)');
    expect(rule(VCSS, '.vapp-ep-state.is-new')).toContain('var(--kb-badge-new)');
    expect(VCSS).not.toContain('.vapp-tick');
    expect(VCSS).not.toContain('!important');
  });
});

describe('Photos', () => {
  it('the years stay down the rail at rest, the one shown in accent', () => {
    const host = document.createElement('div');
    document.body.append(host);
    const months = [
      { key: '2026-10', top: 0, height: 900 },
      { key: '2025-12', top: 900, height: 400 },
      { key: '2019-12', top: 1300, height: 300 },
    ];
    const ctl = new AbortController();
    const rail = scrub.mountScrubber(host, {
      months: () => months,
      total: () => 1600,
      title: (k) => k,
      jump: () => {},
      toMonth: () => {},
      signal: ctl.signal,
    });
    rail.marks();
    const years = () => [...host.querySelectorAll('.pa-scrub-year')];
    expect(years().map((y) => y.textContent)).toEqual(['2026', '2025', '2019']);
    rail.at(1, 950);
    expect(
      years()
        .filter((y) => y.classList.contains('is-now'))
        .map((y) => y.textContent)
    ).toEqual(['2025']);
    rail.at(0, 0);
    expect(
      years()
        .filter((y) => y.classList.contains('is-now'))
        .map((y) => y.textContent)
    ).toEqual(['2026']);
    ctl.abort();
    expect(rule(PCSS, '.pa-scrub-year')).not.toContain('opacity: 0');
    expect(rule(PCSS, '.pa-scrub-year.is-now')).toContain('var(--kb-text-accent)');
    expect(rule(PCSS, '.pa-vt')).toContain('margin-right: 40px');
  });

  it('the sidebar search field has its icon inside', () => {
    const box = document.createElement('div');
    box.innerHTML = String(nav.navHtml());
    const form = box.querySelector('[data-pa-search]');
    const ic = form?.querySelector('.pa-search-ic');
    expect(ic?.getAttribute('aria-hidden')).toBe('true');
    expect(ic?.nextElementSibling?.classList.contains('pa-input')).toBe(true);
    expect(rule(PCSS, '.pa-search-ic + .pa-input')).toContain('padding-left: 34px');
  });
});
