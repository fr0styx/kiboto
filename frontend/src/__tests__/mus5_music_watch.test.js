// music-5: how Kiboto's own music library keeps up with the Music folders, for administrators in Cinema
// settings › Music: changes seen as they happen (the folders watched), or the hourly look and why, the
// nightly check of every song, the last change brought in and the last look. Drawn by music-watch.js
// (its own words) into the spot music-own.js leaves.
import { describe, it, expect, afterEach } from 'vitest';

const watch = await import('../components/music-watch.js');
const own = await import('../components/music-own.js');

const ADMIN = {
  on: true,
  admin: true,
  may_use: true,
  user: 'alex',
  folders: ['Music'],
  songs: 12,
  albums: 2,
  scanned_at: 1765800000,
  walked_at: 1765803600,
  scanning: false,
  watch: {
    state: 'watching',
    reason: '',
    folders: 5120,
    cap: 0,
    wanted: 0,
    unwatched: [],
    pending: 0,
    changed_at: 1765803000,
  },
};

afterEach(() => {
  document.body.innerHTML = '';
});

describe('the music library’s watch line', () => {
  it('tells an administrator that changes are seen as they happen, the night’s check and the last times', () => {
    const text = String(watch.watchHtml(ADMIN));
    expect(text).toContain('Changes are seen as they happen');
    expect(text).toMatch(/Folders watched: 5[,.\u202f\u00a0]?120/);
    expect(text).toContain('Each night every song is checked again');
    expect(text).toContain('Last change brought in:');
    expect(text).toContain('Last look for changes:');
    expect(text).not.toContain('data-mwatch-why');
  });

  it('says why the hourly look does the work, and which Music folders are not watched', () => {
    const hourly = (w) => String(watch.watchHtml({ ...ADMIN, walked_at: null, watch: { ...ADMIN.watch, ...w } }));
    expect(hourly({ state: 'walk', reason: 'unsupported' })).toContain('can’t watch folders');
    expect(hourly({ state: 'walk', reason: 'no_watches' })).toContain('fs.inotify.max_user_watches');
    const many = hourly({ state: 'walk', reason: 'too_many', wanted: 300000, cap: 100000 });
    expect(many).toContain('Kiboto looks for changes every hour.');
    expect(many).toMatch(/more folders \(300[,.\u202f\u00a0]?000\) than Kiboto may watch \(100[,.\u202f\u00a0]?000\)/);
    const net = hourly({ reason: 'network', unwatched: ['Music'] });
    expect(net).toContain('Looked through every hour instead: Music');
    expect(net).toContain('network drive');
    expect(hourly({ reason: 'asleep', unwatched: ['Songs'] })).toContain('watched once the drive is awake');
    const off = hourly({ state: 'off', reason: '', changed_at: null });
    expect(off).toContain('Kiboto looks for changes every hour.');
    expect(off).not.toContain('Last change');
    expect(off).not.toContain('Last look');
    expect(watch.whyText({})).toBe('');
    expect(String(watch.watchHtml({ admin: true }))).toContain('every hour');
  });

  it('is drawn into the settings card for administrators only, while the server is on', async () => {
    expect(String(own.ownCardHtml(ADMIN))).toContain('data-mwatch');
    expect(String(own.ownCardHtml({ ...ADMIN, on: false }))).not.toContain('data-mwatch');
    expect(String(own.ownCardHtml({ ...ADMIN, admin: false }))).not.toContain('data-mwatch');
    document.body.innerHTML = String(own.ownCardHtml(ADMIN));
    expect(await own.fillWatch(document.body, ADMIN)).toBe(true);
    expect(document.querySelector('[data-mwatch-state]')?.textContent).toContain('Changes are seen as they happen');
    expect(await own.fillWatch(document.body, { ...ADMIN, admin: false })).toBe(false);
    expect(await own.fillWatch(null, ADMIN)).toBe(false);
    const spot = document.querySelector('[data-mwatch]');
    if (spot) spot.innerHTML = '';
    watch.fill(document.body, { ...ADMIN, admin: false });
    expect(document.querySelector('[data-mwatch-state]')).toBeNull();
    watch.fill(document.body, null);
    // fillConv draws it too, beside the converted songs' spot
    await own.fillConv(document.body, ADMIN);
    await new Promise((r) => setTimeout(r, 0));
    expect(document.querySelector('[data-mwatch-state]')).not.toBeNull();
  });
});
