// Cameras on Frigate (mkt-n): the window shows what the server lets this person see, camera by
// camera; the live pictures ask again only while the window is in view; administrators pick, per
// camera, who else sees it; Start lists Cameras only for people the server says may see one.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      const found = answers[url];
      if (found instanceof Error) throw found;
      return found;
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return answers[`PUT ${url}`];
    },
  },
  signedUrl: (url) => `${url}${url.includes('?') ? '&' : '?'}kv=sig`,
}));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));

const cams = await import('../components/cameras-app.js');
const { mayList } = await import('../components/start/start-model.js');
const flush = () => new Promise((r) => setTimeout(r, 0));

const STATE = { installed: true, running: true, cameras: ['front_door', 'drive'], problem: '', admin: true };
const EVENTS = {
  events: [
    { id: 'e2', camera: 'drive', label: 'car', start: 1765800100, end: null, score: 0.8, zones: [] },
    { id: 'e1', camera: 'front_door', label: 'person', start: 1765800000, end: 1765800020, score: 0.91, zones: [] },
  ],
};
const VIEWERS = {
  cameras: ['drive', 'front_door'],
  people: [
    { username: 'admin', display_name: 'Ana', admin: true, kid_or_guest: false, cameras: [] },
    { username: 'alex', display_name: 'Alex', admin: false, kid_or_guest: false, cameras: ['drive'] },
    { username: 'den', display_name: 'Den', admin: false, kid_or_guest: true, cameras: [] },
  ],
};

describe('Cameras', () => {
  beforeEach(() => {
    calls.length = 0;
    answers = {
      '/api/cameras': STATE,
      '/api/cameras/events': EVENTS,
      '/api/cameras/events?label=car': { events: [EVENTS.events[0]] },
      '/api/cameras/viewers': VIEWERS,
      'PUT /api/cameras/viewers': VIEWERS,
    };
    document.body.innerHTML = '';
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] });
    vi.setSystemTime(new Date('2026-12-15T12:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('says why there is nothing to show', () => {
    expect(cams.stateLine(null)).toMatch(/not installed/);
    expect(cams.stateLine({ installed: true, running: false })).toMatch(/not running/);
    expect(cams.stateLine({ installed: true, running: true, problem: 'Frigate does not answer.' })).toBe(
      'Frigate does not answer.'
    );
    expect(cams.stateLine({ installed: true, running: true, cameras: [] })).toMatch(/no cameras yet/);
    expect(cams.stateLine(STATE)).toBe('');
    expect(cams.cameraName('front_door')).toBe('Front door');
    expect(cams.labelText('person')).toBe('A person');
    expect(cams.labelText('dog')).toBe('A dog');
    expect(cams.labelText('giraffe')).toBe('giraffe');
  });

  it('opens on the live pictures, signed, and asks again only while the window is in view', async () => {
    const win = await cams.openCamerasApp();
    const imgs = () => [...win.querySelectorAll('.cams-tile img')].map((i) => i.getAttribute('src'));
    expect(imgs()).toEqual([
      '/api/cameras/live/front_door?h=360&n=0&kv=sig',
      '/api/cameras/live/drive?h=360&n=0&kv=sig',
    ]);
    expect(win.querySelector('.cams-admin')?.hasAttribute('hidden')).toBe(false);
    vi.advanceTimersByTime(cams.LIVE_EVERY_MS);
    expect(imgs()[0]).toBe('/api/cameras/live/front_door?h=360&n=1&kv=sig');
    win.querySelector('[data-cams-big]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('.cams-tile')?.classList.contains('is-big')).toBe(true);
    win.querySelector('[data-camsw="min"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    vi.advanceTimersByTime(cams.LIVE_EVERY_MS * 3);
    expect(imgs()[0]).toBe('/api/cameras/live/front_door?h=360&n=1&kv=sig'); // out of view: not asked
    expect(cams.liveRound()).toBe(false);
    win.querySelector('[data-camsw="close"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.style.display).toBe('none');
  });

  it('lists what Frigate saw, filtered to cars on a click', async () => {
    const win = await cams.openCamerasApp();
    win.querySelector('[data-cams-tab="events"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    const rows = () => [...win.querySelectorAll('.cams-ev-what')].map((e) => e.textContent);
    expect(rows()).toEqual(['A car on Drive', 'A person on Front door']);
    expect(win.querySelector('.cams-thumb')?.getAttribute('src')).toBe('/api/cameras/events/e2/thumbnail?kv=sig');
    expect(win.querySelector('.cams-ev-when')?.textContent).toMatch(/80% sure/);
    win.querySelector('[data-cams-label="car"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    expect(calls.at(-1)).toEqual(['GET', '/api/cameras/events?label=car']);
    expect(rows()).toEqual(['A car on Drive']);
    expect(win.querySelector('[data-cams-label="car"]')?.getAttribute('aria-pressed')).toBe('true');
  });

  it('an administrator picks, camera by camera, who else sees it', async () => {
    const win = await cams.openCamerasApp();
    win.querySelector('[data-cams-tab="settings"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    const sets = [...win.querySelectorAll('.cams-cam-set legend')].map((l) => l.textContent);
    expect(sets).toEqual(['Drive', 'Front door']);
    expect(win.textContent).not.toContain('Ana'); // administrators see every camera: not a box to tick
    expect(win.textContent).toContain('(kid or guest)');
    const box = /** @type {HTMLInputElement} */ (win.querySelector('[data-cams-pick="front_door"][value="den"]'));
    box.checked = true;
    win.querySelector('[data-cams-save]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    expect(calls.at(-1)).toEqual(['PUT', '/api/cameras/viewers', { picks: { drive: ['alex'], front_door: ['den'] } }]);
    expect(win.querySelector('[data-cams-said]')?.textContent).toBe('Saved.');
  });

  it('someone picked for one camera gets no Settings tab; a refusal is said', async () => {
    answers['/api/cameras'] = { ...STATE, cameras: ['drive'], admin: false };
    const win = await cams.openCamerasApp();
    expect(win.querySelector('.cams-admin')?.hasAttribute('hidden')).toBe(true);
    expect(win.querySelectorAll('.cams-tile').length).toBe(1);
    answers['/api/cameras'] = Object.assign(new Error('An administrator chooses who sees each camera.'), {
      status: 403,
    });
    expect(await cams.refresh()).toBeNull();
    expect(win.querySelector('[data-cams-state]')?.textContent).toContain('chooses who sees');
    expect(win.querySelectorAll('.cams-tile').length).toBe(0);
  });

  it('Start lists Cameras only when the server says this person may see one', () => {
    const entry = { id: 'cameras', route: 'cameras' };
    const ctx = (user) => ({ user, canOpen: () => true, hasScope: () => true, hasLcd: () => true });
    expect(mayList(entry, ctx({ scopes: [], cameras: true }))).toBe(true);
    expect(mayList(entry, ctx({ scopes: ['*'], cameras: false }))).toBe(false);
    expect(mayList(entry, ctx({ scopes: ['*'] }))).toBe(false);
  });
});
