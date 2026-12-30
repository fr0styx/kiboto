/**
 * Photos' Play on TV, bursts and photo rules (photos-10: later-cast-slides, later-bursts): the TV
 * question and the slideshow's bar, a stacked burst's tile and its sheet with Keep only this one,
 * and the rules in Photo settings' Bursts and rules card.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn((_t, _m, ok) => ok()),
  showConfirmToast: vi.fn(),
}));

import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { showDangerConfirm, showToast } from '../toast.js';
import * as C from '../components/photos-app/cast-slides.js';
import * as B from '../components/photos-app/bursts.js';
import * as R from '../components/photos-app/rules.js';
import * as W from '../components/photos-app/later-words.js';
import { barHtml as selBarHtml } from '../components/photos-app/select.js';
import { jtileHtml } from '../components/photos-app/timeline.js';

const TV = { id: 'cc-1', name: 'Living Room TV', kind: 'chromecast', model: 'Chromecast', photos: true };
const SPEAKER = { id: 'cc-2', name: 'Kitchen speaker', kind: 'chromecast', model: 'Nest Audio', photos: false };
const SHOW = {
  id: 's1',
  device: TV,
  state: 'showing',
  paused: false,
  position: 3,
  total: 40,
  interval: 10,
  shuffle: false,
  title: 'Holiday',
  name: 'b.jpg',
  mine: true,
};
const flush = () => new Promise((r) => setTimeout(r, 0));
const win = () => /** @type {HTMLElement} */ (document.getElementById('photos-window'));

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML =
    '<div id="photos-window" class="open"><main class="pa-main"><div class="pa-selbar" data-pa-selbar hidden></div></main></div>';
});
afterEach(() => C.forget());

describe('Play on TV: the question', () => {
  it('offers the button only while casting is on and there are photos, in lists and the selection', () => {
    expect(W.tvButtonHtml({ cast: false }, 3)).toBe('');
    expect(W.tvButtonHtml({ cast: true }, 0)).toBe('');
    expect(String(W.tvButtonHtml({ cast: true }, 3))).toContain('data-pa-tv');
    expect(String(selBarHtml(2, { cast: true }))).toContain('data-sel-act="tv"');
    expect(String(selBarHtml(2, { cast: false }))).not.toContain('data-sel-act="tv"');
  });

  it('leaves videos out, each photo once, at most a slideshow’s most', () => {
    expect(C.photosOnly(['/a.jpg', '/b.MP4', '/a.jpg', '', '/c.heic'])).toEqual(['/a.jpg', '/c.heic']);
    expect(C.photosOnly(Array.from({ length: 1200 }, (_, i) => `/p${i}.jpg`))).toHaveLength(C.MAX_PHOTOS);
  });

  it('greys a TV that shows films only and says when none was found', () => {
    document.body.innerHTML = String(C.dialogHtml([SPEAKER, TV], 12));
    const radios = [...document.querySelectorAll('input[name="pa-tv"]')];
    expect(radios.map((r) => /** @type {HTMLInputElement} */ (r).disabled)).toEqual([true, false]);
    expect(/** @type {HTMLInputElement} */ (radios[1]).checked).toBe(true);
    expect(document.body.textContent).toContain('Shows films only');
    expect(document.body.textContent).toContain('12 photos. Videos are skipped.');
    expect(document.querySelectorAll('[data-tv-interval] option')).toHaveLength(C.INTERVALS.length);
    document.body.innerHTML = String(C.dialogHtml([SPEAKER], 1));
    expect(/** @type {HTMLButtonElement} */ (document.querySelector('[type="submit"]')).disabled).toBe(true);
    document.body.innerHTML = String(C.dialogHtml([], 1));
    expect(document.body.textContent).toContain('No TV found on the home network.');
    document.body.innerHTML = String(C.dialogHtml([], 1, true));
    expect(document.body.textContent).toContain('Looking for TVs…');
  });

  it('starts the slideshow on the TV picked, then the bar follows it', async () => {
    vi.useFakeTimers();
    api.get.mockResolvedValueOnce({ devices: [SPEAKER, TV] });
    api.post.mockResolvedValueOnce({ ...SHOW, state: 'starting', position: 0 });
    const done = C.playOnTv(['/p/a.jpg', '/p/b.jpg', '/p/clip.mp4'], { title: 'Holiday', host: win() });
    await vi.waitFor(() => expect(document.querySelector('input[value="cc-1"]')).not.toBeNull());
    expect(api.get).toHaveBeenCalledWith('/api/cast/devices?look=true', { dedupe: false });
    const form = /** @type {HTMLFormElement} */ (document.querySelector('.pa-tv-ask'));
    /** @type {HTMLSelectElement} */ (form.querySelector('[data-tv-interval]')).value = '30';
    /** @type {HTMLInputElement} */ (form.querySelector('[data-tv-shuffle]')).checked = true;
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    const show = await done;
    expect(show.id).toBe('s1');
    expect(api.post).toHaveBeenCalledWith('/api/cast/slideshows', {
      device: 'cc-1',
      paths: ['/p/a.jpg', '/p/b.jpg'],
      interval: 30,
      shuffle: true,
      title: 'Holiday',
    });
    expect(document.querySelector('.pa-tv-ask')).toBeNull();
    const bar = /** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]'));
    expect(bar.hidden).toBe(false);
    expect(bar.nextElementSibling?.hasAttribute('data-pa-selbar')).toBe(true);
    expect(bar.textContent).toContain('Sending to Living Room TV…');
    api.get.mockResolvedValueOnce(SHOW);
    await vi.advanceTimersByTimeAsync(C.POLL_MS);
    expect(bar.textContent).toContain('Photo 3 of 40 on Living Room TV');
    vi.useRealTimers();
  });

  it('looks again on the network, says a refusal and closes on Escape', async () => {
    api.get.mockResolvedValueOnce({ devices: [TV] });
    const done = C.playOnTv(['/p/a.jpg'], { host: win() });
    await vi.waitFor(() => expect(document.querySelector('input[value="cc-1"]')).not.toBeNull());
    api.get.mockRejectedValueOnce(new Error('Casting is off.'));
    /** @type {HTMLElement} */ (document.querySelector('[data-tv-look]')).click();
    await flush();
    expect(api.get).toHaveBeenLastCalledWith('/api/cast/devices?refresh=true', { dedupe: false });
    expect(showToast).toHaveBeenCalledWith('Casting is off.', 'error');
    api.post.mockRejectedValueOnce(new Error('This TV or speaker can’t show photos from Kiboto.'));
    document.querySelector('.pa-tv-ask')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('This TV or speaker can’t show photos from Kiboto.', 'error');
    document
      .querySelector('.pa-rawask-back')
      ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(await done).toBeNull();
    expect(document.querySelector('.pa-rawask-back')).toBeNull();
  });

  it('says so when there is no photo to show', async () => {
    expect(await C.playOnTv(['/p/clip.mov'], { host: win() })).toBeNull();
    expect(showToast).toHaveBeenCalledWith('No photos to show here.', 'warn');
  });
});

describe('Play on TV: the bar', () => {
  it('says the photo of how many on which TV, and paused', () => {
    expect(C.stateText(SHOW)).toBe('Photo 3 of 40 on Living Room TV');
    expect(C.stateText({ ...SHOW, paused: true })).toBe('Photo 3 of 40 on Living Room TV · Paused');
    expect(C.stateText({ ...SHOW, state: 'lost' })).toContain('stopped answering');
    expect(C.stateText({ ...SHOW, state: 'ended' })).toBe('The slideshow on Living Room TV ended.');
    expect(C.everyText(5)).toBe('Every 5 seconds');
    expect(C.everyText(60)).toBe('Every minute');
    document.body.innerHTML = String(C.barHtml(SHOW));
    expect([...document.querySelectorAll('[data-tv-act]')].map((b) => b.getAttribute('data-tv-act'))).toEqual([
      'previous',
      'pause',
      'next',
      'stop',
    ]);
    document.body.innerHTML = String(C.barHtml({ ...SHOW, paused: true }));
    expect(document.querySelector('[data-tv-act="play"]')).not.toBeNull();
  });

  it('sends the buttons, keeps focus on Pause turned Play, and Stop takes the bar away', async () => {
    C.follow(SHOW, win());
    const bar = /** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]'));
    /** @type {HTMLElement} */ (bar.querySelector('[data-tv-act="pause"]')).focus();
    api.post.mockResolvedValueOnce({ ...SHOW, paused: true, state: 'paused' });
    /** @type {HTMLElement} */ (bar.querySelector('[data-tv-act="pause"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/cast/slideshows/s1/control', { action: 'pause' });
    expect(document.activeElement?.getAttribute('data-tv-act')).toBe('play');
    api.post.mockRejectedValueOnce(new Error('The TV did not take that.'));
    await C.control('next');
    expect(showToast).toHaveBeenLastCalledWith('The TV did not take that.', 'error');
    api.delete.mockResolvedValueOnce({ stopped: true });
    await C.control('stop');
    expect(api.delete).toHaveBeenCalledWith('/api/cast/slideshows/s1');
    expect(bar.hidden).toBe(true);
    expect(showToast).toHaveBeenLastCalledWith('Slideshow stopped', 'success');
  });

  it('ends when the TV ended it or the show is gone', async () => {
    C.follow(SHOW, win());
    api.get.mockResolvedValueOnce({ ...SHOW, state: 'lost' });
    await C.poll();
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]')).hidden).toBe(true);
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('stopped answering'), 'info');
    C.follow(SHOW, win());
    api.get.mockRejectedValueOnce(Object.assign(new Error('gone'), { status: 404 }));
    await C.poll();
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]')).hidden).toBe(true);
    api.post.mockRejectedValueOnce(Object.assign(new Error('gone'), { status: 404 }));
    C.follow(SHOW, win());
    await C.control('next');
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]')).hidden).toBe(true);
  });

  it('comes back when Photos opens while a show of this person’s runs', async () => {
    api.get.mockResolvedValueOnce({
      slideshows: [{ ...SHOW, id: 'x', mine: false }, { ...SHOW, id: 'old', state: 'ended' }, SHOW],
    });
    expect((await C.resume(win()))?.id).toBe('s1');
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]')).hidden).toBe(false);
    expect((await C.resume(win()))?.id).toBe('s1'); // followed already: not asked again
    expect(api.get).toHaveBeenCalledTimes(1);
    C.forget();
    api.get.mockRejectedValueOnce(new Error('off'));
    expect(await C.resume(win())).toBeNull();
  });

  it('stops polling when Photos closes, on 401/403, and on auth:logout', async () => {
    vi.useFakeTimers();
    try {
      // Closing window (removing .open) stops polling without issuing a request
      C.follow(SHOW, win());
      win().classList.remove('open');
      await vi.advanceTimersByTimeAsync(C.POLL_MS * 2);
      expect(api.get).not.toHaveBeenCalled();

      // 401 and 403 stop polling and hide bar
      for (const status of [401, 403]) {
        win().classList.add('open');
        C.follow(SHOW, win());
        api.get.mockRejectedValueOnce(Object.assign(new Error('auth'), { status }));
        await C.poll();
        expect(/** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]')).hidden).toBe(true);
        api.get.mockClear();
        await vi.advanceTimersByTimeAsync(C.POLL_MS * 2);
        expect(api.get).not.toHaveBeenCalled();
      }

      // auth:logout forgets the show, hides the bar, and stops timers
      win().classList.add('open');
      C.follow(SHOW, win());
      KibotoEventBus.emit('auth:logout');
      expect(/** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]')).hidden).toBe(true);
      await vi.advanceTimersByTimeAsync(C.POLL_MS * 2);
      expect(api.get).not.toHaveBeenCalled();

      // photos:close forgets the show and stops timers
      C.follow(SHOW, win());
      KibotoEventBus.emit('photos:close');
      expect(/** @type {HTMLElement} */ (document.querySelector('[data-pa-castbar]')).hidden).toBe(true);
      await vi.advanceTimersByTimeAsync(C.POLL_MS * 2);
      expect(api.get).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('bursts', () => {
  const ITEMS = [
    { file_id: 1, path: '/p/IMG_0.jpg', name: 'IMG_0.jpg', thumb: true, taken_at: '2024-05-04T10:00:00' },
    { file_id: 2, path: '/p/IMG_1.jpg', name: 'IMG_1.jpg', thumb: true, taken_at: '2024-05-04T10:00:00' },
    { file_id: 3, path: '/p/IMG_2.jpg', name: 'IMG_2.jpg', thumb: false, taken_at: '2024-05-04T10:00:01' },
  ];
  const cover = (/** @type {number} */ id) => `/c/${id}`;

  it('shows a stacked burst as its first photo with the count', () => {
    const tile = String(jtileHtml({ ...ITEMS[0], burst: { key: 'k', count: 4 } }, 0, null));
    expect(tile).toContain('pa-tile-burst');
    expect(tile).toContain('Burst of 4 photos');
    expect(String(jtileHtml(ITEMS[0], 0, null))).not.toContain('pa-tile-burst');
    expect(W.burstBadgeHtml({})).toBe('');
  });

  it('draws the sheet: the picked photo big, the strip, and what Keep only this one does', () => {
    document.body.innerHTML = String(B.sheetHtml(ITEMS, 1, cover));
    expect(document.querySelector('.pa-burst-big img')?.getAttribute('src')).toBe('/c/2');
    expect(document.querySelector('[data-burst-i="1"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(document.querySelector('#pa-burst-title')?.textContent).toBe('Burst of 3 photos');
    expect(document.body.textContent).toContain('IMG_1.jpg · taken 10:00:00');
    expect(document.body.textContent).toContain('moves 2 other photos to the Trash');
    expect(B.othersOf(ITEMS, 1)).toEqual(['/p/IMG_0.jpg', '/p/IMG_2.jpg']);
    expect(B.othersOf([...ITEMS, { path: '/p/.RecycleBin/x.jpg' }], 0)).toEqual(['/p/IMG_1.jpg', '/p/IMG_2.jpg']);
    expect(B.timeOf({})).toBe('');
    expect(document.querySelector('.pa-burst-big img')?.getAttribute('decoding')).toBe('async');
    expect(document.querySelector('[data-burst-keep]')?.textContent).toBe('Keep this & bin the rest');
    document.body.innerHTML = String(B.sheetHtml([ITEMS[0]], 0, cover));
    const dis = /** @type {HTMLButtonElement} */ (document.querySelector('[data-burst-keep]'));
    expect(dis.disabled).toBe(true);
    expect(dis.getAttribute('title')).toContain('only one photo');
  });

  it('opens from its key, picks by click and arrow keys, and keeps only the one picked', async () => {
    api.get.mockResolvedValueOnce({ key: 'k', items: ITEMS });
    const toBin = vi.fn().mockResolvedValue(null);
    const openPhoto = vi.fn();
    const done = B.openBurst('0123456789abcdef', { host: win(), coverUrl: cover, openPhoto, toBin });
    await vi.waitFor(() => expect(document.querySelector('.pa-burst')).not.toBeNull());
    expect(api.get).toHaveBeenCalledWith('/api/photos/bursts/0123456789abcdef', { dedupe: false });
    /** @type {HTMLElement} */ (document.querySelector('[data-burst-i="2"]')).click();
    expect(document.activeElement?.getAttribute('data-burst-i')).toBe('2');
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(document.querySelector('[data-burst-i="1"]')?.getAttribute('aria-pressed')).toBe('true');
    /** @type {HTMLElement} */ (document.querySelector('[data-burst-keep]')).click();
    expect(showDangerConfirm).toHaveBeenCalledWith(
      'Keep only this one?',
      'Photos that go to the Trash: 2. They can be restored there.',
      expect.any(Function)
    );
    expect(await done).toBe('kept');
    expect(toBin).toHaveBeenCalledWith(['/p/IMG_0.jpg', '/p/IMG_2.jpg']);
    expect(document.querySelector('.pa-burst')).toBeNull();
  });

  it('opens the picked photo in the viewer, closes on Escape, and says a burst that is gone', async () => {
    api.get.mockResolvedValue({ key: 'k', items: ITEMS });
    const openPhoto = vi.fn();
    const deps = { host: win(), coverUrl: cover, openPhoto, toBin: vi.fn() };
    let done = B.openBurst('k', deps);
    await vi.waitFor(() => expect(document.querySelector('[data-burst-open]')).not.toBeNull());
    /** @type {HTMLElement} */ (document.querySelector('[data-burst-open]')).click();
    expect(await done).toBe('open');
    expect(openPhoto).toHaveBeenCalledWith(ITEMS, 0);
    done = B.openBurst('k', deps);
    await vi.waitFor(() => expect(document.querySelector('.pa-burst')).not.toBeNull());
    document
      .querySelector('.pa-rawask-back')
      ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(await done).toBeNull();
    api.get.mockRejectedValueOnce(new Error('No such burst.'));
    expect(await B.openBurst('k', deps)).toBeNull();
    expect(showToast).toHaveBeenCalledWith('No such burst.', 'error');
  });
});

describe('photo rules', () => {
  const CHOICES = {
    me: 'sam',
    folders: [{ path: '/mnt/pool/Photos/Trips', name: 'Trips' }],
    albums: [{ id: 'a1', title: 'Holiday' }],
    people: [
      { person_id: 7, name: 'Den' },
      { person_id: 8, name: '' },
    ],
    users: [{ username: 'jo', name: 'Jo' }],
  };

  it('says each rule in words, with what it matched and its note', () => {
    const r = (/** @type {any} */ x) => ({ id: 'r', value: '', target: '', matched: 0, ...x });
    expect(R.ruleText(r({ when: 'screenshot', then: 'hide' }))).toBe('A screenshot → hide from the Library');
    expect(R.ruleText(r({ when: 'folder', value: '/mnt/pool/Photos/Trips', then: 'favourite' }))).toBe(
      'In Trips → mark as favourite'
    );
    expect(R.ruleText(r({ when: 'phone', value: 'sam', then: 'album', target_name: 'Holiday' }), 'sam')).toBe(
      'From my phone → add to Holiday'
    );
    expect(R.ruleText(r({ when: 'phone', value: 'jo', then: 'album' }), 'sam')).toBe(
      'From jo’s phone → add to an album'
    );
    expect(R.ruleText(r({ when: 'person', value_name: 'Den', then: 'hide' }))).toContain('Shows Den');
    expect(R.ruleText(r({ when: 'person', then: 'hide' }))).toContain('Shows a person');
    expect(R.noteText(r({ note: 'album_gone' }))).toContain('not there any more');
    expect(R.noteText(r({ note: 'favourites_full' }))).toContain('favourites are full');
    expect(R.noteText(r({}))).toBe('');
    document.body.innerHTML = String(R.listHtml([r({ when: 'screenshot', then: 'hide', matched: 12 })]));
    expect(document.body.textContent).toContain('12 photos matched');
    expect(document.querySelector('[data-rule-del]')?.getAttribute('aria-label')).toBe(
      'Delete rule: A screenshot → hide from the Library'
    );
    document.body.innerHTML = String(R.listHtml([]));
    expect(document.body.textContent).toContain('never deletes one');
  });

  it('offers what each kind of rule needs, and only when it can be made', () => {
    expect(R.valueOptions('folder', CHOICES)).toEqual([['/mnt/pool/Photos/Trips', 'Trips']]);
    expect(R.valueOptions('phone', CHOICES)).toEqual([
      ['sam', 'Me'],
      ['jo', 'Jo'],
    ]);
    expect(R.valueOptions('person', CHOICES)).toEqual([['7', 'Den']]); // only named people
    expect(R.valueOptions('screenshot', CHOICES)).toEqual([]);
    const draw = (/** @type {any} */ f, c = CHOICES) => {
      document.body.innerHTML = String(R.formHtml(c, { value: '', target: '', ...f }));
      return /** @type {HTMLButtonElement} */ (document.querySelector('[type="submit"]')).disabled;
    };
    expect(draw({ when: 'screenshot', then: 'hide' })).toBe(false);
    expect(document.querySelector('[data-rule-value]')).toBeNull();
    expect(draw({ when: 'folder', then: 'album' })).toBe(false);
    expect(document.querySelector('[data-rule-target]')).not.toBeNull();
    expect(draw({ when: 'person', then: 'favourite' }, { ...CHOICES, people: [] })).toBe(true);
    expect(document.body.textContent).toContain('Name someone in People first.');
    expect(draw({ when: 'screenshot', then: 'album' }, { ...CHOICES, albums: [] })).toBe(true);
    expect(R.refusedText({ body: { error: 'rule_album' } })).toBe('Choose one of your shared albums.');
    expect(R.refusedText({ error: 'rule_folder' })).toBe('Choose a folder you can open.');
    expect(R.refusedText({ error: 'rule_too_many' })).toContain('20 rules');
    expect(R.refusedText({ error: 'rule_guest' })).toContain('Guests');
    expect(R.refusedText({ message: 'Odd.' })).toBe('Odd.');
    expect(R.WHEN()).toHaveLength(4);
    expect(R.THEN()).toHaveLength(3);
  });

  it('lists, makes and deletes rules in its slot', async () => {
    const slot = document.createElement('div');
    document.body.appendChild(slot);
    const answers = /** @type {Record<string, any>} */ ({
      '/api/photos/rules': { rules: [] },
      '/api/photos/overview': { me: 'sam' },
      '/api/photos/folders?limit=1': { folders: [{ path: '/mnt/pool/Photos', name: 'Photos' }] },
      '/api/photos/folders?path=%2Fmnt%2Fpool%2FPhotos&limit=1': {
        folders: [{ path: '/mnt/pool/Photos/Trips', name: 'Trips' }],
      },
      '/api/photos/shared-albums': { albums: [{ id: 'a1', title: 'Holiday' }] },
      '/api/photos/invitees': { users: [] },
    });
    api.get.mockImplementation((url) =>
      url in answers ? Promise.resolve(answers[url]) : Promise.reject(new Error('People in photos is off.'))
    );
    await R.fillRules(slot);
    expect(slot.textContent).toContain('No rules yet.');
    /** @type {HTMLElement} */ (slot.querySelector('[data-rule-add]')).click();
    await vi.waitFor(() => expect(slot.querySelector('[data-rule-form]')).not.toBeNull());
    const when = /** @type {HTMLSelectElement} */ (slot.querySelector('[data-rule-when]'));
    when.value = 'folder';
    when.dispatchEvent(new Event('change'));
    const folders = [...slot.querySelectorAll('[data-rule-value] option')].map((o) => o.textContent);
    expect(folders).toEqual(['Photos', 'Photos › Trips']);
    const value = /** @type {HTMLSelectElement} */ (slot.querySelector('[data-rule-value]'));
    value.value = '/mnt/pool/Photos/Trips';
    value.dispatchEvent(new Event('change'));
    const then = /** @type {HTMLSelectElement} */ (slot.querySelector('[data-rule-then]'));
    then.value = 'album';
    then.dispatchEvent(new Event('change'));
    const made = {
      id: 'r1',
      when: 'folder',
      value: '/mnt/pool/Photos/Trips',
      then: 'album',
      target: 'a1',
      target_name: 'Holiday',
      matched: 0,
    };
    api.post.mockResolvedValueOnce({ rules: [made] });
    slot.querySelector('[data-rule-form]')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/photos/rules', {
      when: 'folder',
      value: '/mnt/pool/Photos/Trips',
      then: 'album',
      target: 'a1',
    });
    expect(slot.textContent).toContain('In Trips → add to Holiday');
    expect(showToast).toHaveBeenCalledWith('Rule made. It acts on new photos from now on.', 'success');
    api.post.mockRejectedValueOnce({ error: 'rule_too_many' });
    /** @type {HTMLElement} */ (slot.querySelector('[data-rule-add]')).click();
    await vi.waitFor(() => expect(slot.querySelector('[data-rule-form]')).not.toBeNull());
    slot.querySelector('[data-rule-form]')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('You can keep up to 20 rules. Delete one first.', 'error');
    /** @type {HTMLElement} */ (slot.querySelector('[data-rule-cancel]')).click();
    api.delete.mockResolvedValueOnce({ rules: [] });
    /** @type {HTMLElement} */ (slot.querySelector('[data-rule-del="r1"]')).click();
    await flush();
    expect(showDangerConfirm).toHaveBeenLastCalledWith(
      'Delete this rule?',
      'Photos it already changed stay as they are.',
      expect.any(Function)
    );
    expect(api.delete).toHaveBeenCalledWith('/api/photos/rules/r1');
    expect(slot.textContent).toContain('No rules yet.');
  });

  it("names the person's own phone as theirs before the form is opened", async () => {
    const slot = document.createElement('div');
    document.body.appendChild(slot);
    const phone = { id: 'r2', when: 'phone', value: 'sam', then: 'hide', target: '', matched: 4 };
    api.get.mockResolvedValueOnce({ rules: [phone, { ...phone, id: 'r3', value: 'jo' }], me: 'sam' });
    await R.fillRules(slot);
    const rows = [...slot.querySelectorAll('.pa-rule .pa-set-label')].map((e) => e.textContent);
    expect(rows).toEqual(['From my phone → hide from the Library', 'From jo’s phone → hide from the Library']);
  });

  it('says why the list could not be read', async () => {
    const slot = document.createElement('div');
    api.get.mockRejectedValueOnce(new Error('Sign in again.'));
    await R.fillRules(slot);
    expect(slot.querySelector('[role="alert"]')?.textContent).toBe('Sign in again.');
  });
});
