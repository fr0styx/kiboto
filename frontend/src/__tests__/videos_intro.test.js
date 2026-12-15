// Skip intro (vidcv-f): the player's button follows an intro marked by hand (which wins), a chapter
// named as the intro, or one found by comparing a season's episodes; an episode's page marks it with
// "Mark the intro…"; administrators turn finding intros on in Video settings once it can run. Made-up
// titles only; the API is faked.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
const answer = (key) => {
  const found = answers[key];
  if (found instanceof Error) throw found;
  return typeof found === 'function' ? found() : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      return answer(url);
    },
    post: async (url, body) => {
      calls.push(['POST', url, body]);
      return answer(`POST ${url}`) ?? {};
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return answer(`PUT ${url}`) ?? {};
    },
    delete: async (url) => {
      calls.push(['DELETE', url]);
      return answer(`DELETE ${url}`) ?? {};
    },
  },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showDangerConfirm: (_title, _msg, ok) => ok(),
  showPromptToast: vi.fn(),
  showConfirmToast: vi.fn(),
}));

const { introAt } = await import('../components/player/timeline.js');
const intro = await import('../components/videos/videos-intro.js');
const detail = await import('../components/videos/videos-detail.js');
const settings = await import('../components/videos/videos-settings.js');
const homeMod = await import('../components/videos/videos-home.js');

const PATH = '/mnt/user/media/TV/Lantern Bay/Season 1/Lantern Bay S01E02.mkv';
const EPISODE = {
  path: PATH,
  name: 'Lantern Bay S01E02.mkv',
  kind: 'episode',
  show: 'Lantern Bay',
  show_key: 'lantern bay',
  season: 1,
  episode: 2,
  title: 'The Fog',
};

beforeEach(() => {
  calls.length = 0;
  answers = {};
  document.body.innerHTML = '';
});
afterEach(() => {
  document.body.innerHTML = '';
});

describe('the player’s Skip intro', () => {
  const CHAPTERS = [
    { start: 0, end: 30, title: 'Opening' },
    { start: 30, end: 1200, title: 'Part one' },
  ];

  it('follows a chapter named as the intro, else an intro that was found', () => {
    expect(introAt(CHAPTERS, 10)).toEqual(CHAPTERS[0]);
    const found = { start: 40, end: 95, source: 'found' };
    expect(introAt(CHAPTERS, 10, found)).toEqual(CHAPTERS[0]); // the chapter first
    expect(introAt(CHAPTERS, 50, found)).toBe(found);
    expect(introAt([], 50, found)).toBe(found);
    expect(introAt([], 94.5, found)).toBeNull(); // too close to the end to skip
    expect(introAt([], 20, found)).toBeNull();
    expect(introAt([], 50, { start: 90, end: 40, source: 'found' })).toBeNull();
    expect(introAt([], 50, null)).toBeNull();
  });

  it('an intro marked by hand is the only one', () => {
    const marked = { start: 45, end: 100, source: 'marked' };
    expect(introAt(CHAPTERS, 10, marked)).toBeNull(); // the "Opening" chapter no longer counts
    expect(introAt(CHAPTERS, 60, marked)).toBe(marked);
  });
});

describe('marking the intro', () => {
  it('reads minutes:seconds and checks the range as the NAS does', () => {
    expect(intro.parseClock('1:05')).toBe(65);
    expect(intro.parseClock(' 1:02:05 ')).toBe(3725);
    expect(intro.parseClock('42.5')).toBe(42.5);
    for (const bad of ['', 'a:10', '1::2', '1:2:3:4', '-5']) expect(intro.parseClock(bad)).toBeNaN();
    expect(intro.validRange(0, 65)).toBe(true);
    expect(intro.validRange(30, 30.5)).toBe(false);
    expect(intro.validRange(60, 30)).toBe(false);
    expect(intro.validRange(0, 601)).toBe(false);
    expect(intro.validRange(NaN, 30)).toBe(false);
  });

  it('the dialog says what was found and offers removing only a mark', () => {
    const box = document.createElement('div');
    box.innerHTML = String(intro.introHtml('The Fog', { start: 42, end: 112, source: 'found' }));
    expect(box.textContent).toContain('Found by comparing the season’s episodes: 0:42–1:52.');
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[data-vintro-start]')).value).toBe('0:42');
    expect(box.querySelector('[data-vintro-clear]')).toBeNull();
    box.innerHTML = String(intro.introHtml('The Fog', { start: 42, end: 112, source: 'marked' }));
    expect(box.querySelector('[data-vintro-clear]')).not.toBeNull();
    box.innerHTML = String(intro.introHtml('The Fog', null));
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[data-vintro-end]')).value).toBe('');
  });

  it('saves the times in seconds, refuses a wrong range and removes a mark', async () => {
    const root = document.createElement('div');
    document.body.append(root);
    const opener = document.createElement('button');
    document.body.append(opener);
    const done = vi.fn();
    answers[`PUT /api/videos/intro`] = { intro: { start: 42, end: 112, source: 'marked' } };
    intro.openIntro({ root, path: PATH, title: 'The Fog', intro: null, opener, done });
    const box = /** @type {HTMLElement} */ (root.querySelector('.vapp-dialog'));
    expect(document.activeElement?.matches('[data-vintro-start]')).toBe(true);
    const start = /** @type {HTMLInputElement} */ (box.querySelector('[data-vintro-start]'));
    const end = /** @type {HTMLInputElement} */ (box.querySelector('[data-vintro-end]'));
    start.value = '1:52';
    end.value = '0:42';
    /** @type {HTMLElement} */ (box.querySelector('[data-vintro-save]')).click();
    expect(box.querySelector('[data-vintro-said]')?.textContent).toContain('minutes:seconds');
    expect(calls).toEqual([]);
    start.value = '0:42';
    end.value = '1:52';
    end.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await vi.waitFor(() => expect(done).toHaveBeenCalledWith({ start: 42, end: 112, source: 'marked' }));
    expect(calls).toEqual([['PUT', '/api/videos/intro', { path: PATH, start: 42, end: 112 }]]);
    expect(root.querySelector('.vapp-dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);

    intro.openIntro({ root, path: PATH, title: 'The Fog', intro: { start: 42, end: 112, source: 'marked' }, done });
    /** @type {HTMLElement} */ (root.querySelector('[data-vintro-clear]')).click();
    await vi.waitFor(() => expect(done).toHaveBeenLastCalledWith(null));
    expect(calls.at(-1)).toEqual(['DELETE', `/api/videos/intro?path=${encodeURIComponent(PATH)}`]);
  });

  it('says why a save failed and closes on Escape', async () => {
    const root = document.createElement('div');
    document.body.append(root);
    answers[`PUT /api/videos/intro`] = new Error('No such video');
    intro.openIntro({ root, path: PATH, title: 'The Fog', intro: { start: 0, end: 40, source: 'found' } });
    const box = /** @type {HTMLElement} */ (root.querySelector('.vapp-dialog'));
    /** @type {HTMLElement} */ (box.querySelector('[data-vintro-save]')).click();
    await vi.waitFor(() =>
      expect(box.querySelector('[data-vintro-said]')?.textContent).toBe('It could not be saved: No such video')
    );
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(root.querySelector('.vapp-dialog')).toBeNull();
    intro.openIntro({ root, path: PATH, title: 'The Fog', intro: null });
    /** @type {HTMLElement} */ (root.querySelector('[data-vintro-close]')).click();
    expect(root.querySelector('.vapp-dialog')).toBeNull();
  });
});

describe('an episode’s page', () => {
  it('offers Mark the intro… for episodes only and lists the intro under Details', () => {
    const d = { item: EPISODE, folder: '/mnt/user/media/TV/Lantern Bay/Season 1', lists: [] };
    expect(detail.detailEntries(d, []).map((e) => e.act)).toContain('intro');
    const film = { ...d, item: { ...EPISODE, kind: 'film' } };
    expect(detail.detailEntries(film, []).map((e) => e.act)).not.toContain('intro');
    const box = document.createElement('div');
    box.innerHTML = String(
      detail.detailHtml({ ...d, intro: { start: 42, end: 112, source: 'found' } }, null, { asleep: true }, [], {})
    );
    const facts = [...box.querySelectorAll('.vapp-fact')].map((f) => f.textContent);
    expect(facts).toContain('Intro0:42–1:52');
  });

  it('marks the intro from the ⋯ menu and reads the page again', async () => {
    const root = document.createElement('div');
    root.innerHTML = `<button data-back hidden></button><h2></h2><input class="s"><button data-lib></button>
      <nav><button data-vapp-tab="home"></button></nav><div class="body"></div>`;
    document.body.append(root);
    const host = {
      root,
      body: /** @type {HTMLElement} */ (root.querySelector('.body')),
      heading: /** @type {HTMLElement} */ (root.querySelector('h2')),
      back: /** @type {HTMLElement} */ (root.querySelector('[data-back]')),
      search: /** @type {HTMLInputElement} */ (root.querySelector('.s')),
      tabs: /** @type {HTMLElement} */ (root.querySelector('nav')),
      settings: /** @type {HTMLElement} */ (root.querySelector('[data-lib]')),
      open: vi.fn(),
      files: vi.fn(),
      download: vi.fn(),
    };
    const h = homeMod.createHome(host);
    answers['/api/videos/lists'] = { lists: [] };
    answers[`/api/videos/item?path=${encodeURIComponent(PATH)}`] = {
      item: EPISODE,
      folder: '/mnt/user/media/TV/Lantern Bay/Season 1',
      asleep: true,
      lists: [],
      intro: null,
    };
    answers[`PUT /api/videos/intro`] = { intro: { start: 42, end: 112, source: 'marked' } };
    await h.detail(PATH);
    await vi.waitFor(() => expect(host.body.getAttribute('aria-busy')).toBe('false'));
    /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-detail-more]')).click();
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="intro"]')).click();
    await vi.waitFor(() => expect(host.root.querySelector('.vapp-dialog')).not.toBeNull());
    expect(host.root.querySelector('.vapp-dialog')?.textContent).toContain('Intro of');
    /** @type {HTMLInputElement} */ (host.root.querySelector('[data-vintro-start]')).value = '0:42';
    /** @type {HTMLInputElement} */ (host.root.querySelector('[data-vintro-end]')).value = '1:52';
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vintro-save]')).click();
    const reads = () => calls.filter((c) => c[0] === 'GET' && c[1].startsWith('/api/videos/item')).length;
    await vi.waitFor(() => expect(reads()).toBe(2));
    h.destroy();
  });
});

describe('Video settings', () => {
  const LIB = { folders: [], excluded: [], reading: { active: false }, why: '', can_manage: true };

  it('offer finding intros only to administrators, and only once it can run here', () => {
    const ids = (lib) => settings.sectionsFor({ lib }).house.map((s) => s.id);
    const ix = { on: false, ready: true, found: 0, marked: 0 };
    expect(ids({ ...LIB, can_set_online: true, intros: ix })).toContain('intros');
    expect(ids({ ...LIB, can_set_online: true, intros: { ...ix, ready: false } })).not.toContain('intros');
    expect(ids({ ...LIB, can_set_online: false, intros: null })).not.toContain('intros');
    const box = document.createElement('div');
    box.innerHTML = String(settings.introsHtml({ ...ix, on: true, found: 12 }));
    expect(box.textContent).toContain('Intros found: 12');
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[data-vset-intros]')).checked).toBe(true);
  });

  it('the box turns it on, and goes back when the NAS refuses', async () => {
    const box = document.createElement('div');
    box.dataset.vsetSec = 'intros'; // the card it sits in
    box.innerHTML = String(settings.introsHtml({ on: false, ready: true, found: 0, marked: 0 }));
    const check = /** @type {HTMLInputElement} */ (box.querySelector('[data-vset-intros]'));
    check.checked = true;
    await settings.saveIntros(check);
    expect(calls.at(-1)).toEqual(['PUT', '/api/videos/intros', { on: true }]);
    expect(box.querySelector('[data-vset-intros-said]')?.textContent).toBe('Saved.');
    answers['PUT /api/videos/intros'] = new Error('Not allowed');
    check.checked = false;
    await settings.saveIntros(check);
    expect(check.checked).toBe(true);
    expect(box.querySelector('[data-vset-intros-said]')?.textContent).toBe('Not allowed');
  });

  it('the page saves the box when it changes', async () => {
    const body = document.createElement('div');
    document.body.append(body);
    const lib = { ...LIB, can_set_online: true, intros: { on: false, ready: true, found: 0, marked: 0 } };
    body.innerHTML = String(settings.settingsHtml({ lib }));
    const bound = settings.bindSettings({ body, get: async () => lib, data: { lib }, reload: vi.fn() });
    const check = /** @type {HTMLInputElement} */ (body.querySelector('[data-vset-intros]'));
    check.checked = true;
    check.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(calls.some((c) => c[0] === 'PUT' && c[1] === '/api/videos/intros')).toBe(true));
    bound.destroy();
  });
});
