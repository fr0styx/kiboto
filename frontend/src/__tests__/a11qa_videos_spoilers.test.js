// A11-QA-11: Hide spoilers is kept on Videos Home too: the Up next banner, the Up next row and the
// New episodes row show no plot and no frame of an episode the person has not watched yet.
import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: async () => ({}), post: async () => ({}) } }));

const { homeHtml } = await import('../components/videos/videos-home.js');
const { spotHtml, cardHtml, newShowHtml } = await import('../components/videos/videos-tiles.js');

const ep = (over = {}) => ({
  path: '/mnt/user/tv/Lighthouse/S01E03.mkv',
  name: 'S01E03.mkv',
  kind: 'episode',
  title: 'The keeper',
  show: 'Lighthouse',
  show_key: 'lighthouse',
  season: 1,
  episode: 3,
  plot: 'The keeper finds the letter.',
  poster_url: '/api/videos/poster?p=frame3',
  art: 'frame',
  progress: { position: 60, duration: 1800, finished: false },
  ...over,
});
const show = (over = {}) => ({
  key: 'lighthouse',
  kind: 'show',
  name: 'Lighthouse',
  count: 2,
  unwatched: 2,
  first: { season: 1, episode: 3 },
  last: { season: 1, episode: 4 },
  seen: 1,
  poster_url: '/api/videos/poster?p=frame3',
  art: 'frame',
  ...over,
});

describe('Hide spoilers on Videos Home (A11-QA-11)', () => {
  it('the banner hides an unwatched episode plot and its own frame', () => {
    const out = String(spotHtml(ep(), true));
    expect(out).not.toContain('The keeper finds the letter.');
    expect(out).not.toContain('frame3');
    expect(out).toContain('Summary hidden until you watch it.');
  });

  it('the banner is unchanged with the switch off, for a watched episode and for a show poster', () => {
    expect(String(spotHtml(ep(), false))).toContain('The keeper finds the letter.');
    const watched = ep({ progress: { position: 1800, duration: 1800, finished: true } });
    expect(String(spotHtml(watched, true))).toContain('The keeper finds the letter.');
    const poster = String(spotHtml(ep({ art: 'poster', poster_url: '/api/videos/poster?p=show' }), true));
    expect(poster).toContain('p=show');
    expect(poster).not.toContain('The keeper finds the letter.');
  });

  it('the Up next and New episodes tiles blur an unwatched episode frame', () => {
    const page = String(
      homeHtml({ up_next: [ep(), ep({ path: '/x/S01E04.mkv' })], new_shows: [show()], indexed: true }, true)
    );
    const box = document.createElement('div');
    box.innerHTML = page;
    const up = box.querySelector('[data-vapp-row="up"] .vapp-poster');
    expect(up?.classList.contains('is-spoiler')).toBe(true);
    const fresh = box.querySelector('[data-vapp-row="new-shows"] .vapp-poster');
    expect(fresh?.classList.contains('is-spoiler')).toBe(true);
    expect(box.querySelector('[data-vapp-spot]')?.textContent).not.toContain('The keeper finds the letter.');
  });

  it('nothing is blurred with the switch off, or for a show poster, a watched batch or a film', () => {
    const off = document.createElement('div');
    off.innerHTML = String(homeHtml({ up_next: [ep()], new_shows: [show()], indexed: true }));
    expect(off.querySelector('.is-spoiler')).toBeNull();
    expect(String(newShowHtml(show({ art: 'poster' }), true))).not.toContain('is-spoiler');
    expect(String(newShowHtml(show({ unwatched: 0 }), true))).not.toContain('is-spoiler');
    const film = { path: '/f/Amber.mkv', name: 'Amber.mkv', kind: 'film', poster_url: '/p', art: 'frame' };
    expect(String(cardHtml(film, '', { shape: 'wide', spoilers: true }))).not.toContain('is-spoiler');
    const backdrop = ep({ backdrop_url: '/api/videos/backdrop?s=1' });
    expect(String(cardHtml(backdrop, '', { shape: 'wide', spoilers: true }))).not.toContain('is-spoiler');
  });
});
