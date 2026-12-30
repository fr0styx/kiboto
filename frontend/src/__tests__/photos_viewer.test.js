/** Photos' own viewer (the PhotosViewer board): the whole window, the buttons by what the person may
 *  do, keys, the filmstrip, zoom, Delete with Undo, Turn, Details with people, place and folder. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
const answer = async (method, url, body) => {
  calls.push([method, url, body]);
  const path = url.split('?')[0];
  const found = answers[`${method} ${path}`] ?? answers[path];
  if (found instanceof Error) throw found;
  return typeof found === 'function' ? found(url, body) : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: (url) => answer('GET', url),
    put: (url, body) => answer('PUT', url, body),
    post: (url, body) => answer('POST', url, body),
    delete: (url) => answer('DELETE', url),
  },
}));
const toasts = [];
const undo = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, type) => toasts.push([msg, type]),
  showActionToast: (msg, action, fn) => undo.push([msg, fn]),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));
const quickLook = vi.fn();
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: quickLook }));
const shareSheet = vi.fn();
vi.mock('../components/file-manager.js', () => ({ openShareLinkModal: shareSheet }));

const grid = await import('../components/photos-app/grid.js');
const pv = await import('../components/photos-app/viewer.js');
const info = await import('../components/photos-app/viewer-info.js');
const sel = await import('../components/photos-app/select.js');
const toast = await import('../toast.js');

const flush = () => new Promise((r) => setTimeout(r, 0));
const photo = (n, extra = {}) => ({
  path: `/mnt/user/Photos/2026/October/p${n}.jpg`,
  name: `p${n}.jpg`,
  file_id: n,
  thumb: true,
  mtime: 1700000000 + n,
  size: 3355443,
  width: 4032,
  height: 3024,
  taken_at: `2026-10-0${n}T16:42:00`,
  place: n === 1 ? 'Porto' : '',
  ...extra,
});
const refresh = vi.fn();
let overview = {};
const host = (phone = false) => {
  document.body.innerHTML = `<div id="photos-window" class="pa-window${phone ? ' pa-is-tabs' : ''}"><button id="tile">t</button></div>`;
  return /** @type {HTMLElement} */ (document.getElementById('photos-window'));
};
const vw = () => /** @type {HTMLElement} */ (document.querySelector('.pa-vw'));
const btn = (act) => /** @type {HTMLElement|null} */ (vw().querySelector(`[data-vw-act="${act}"]`));
const key = (k, target = vw()) => target.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  undo.length = 0;
  answers = {};
  overview = { is_admin: true, can_link: true, can_name: true, can_album: true };
  sel.useHooks({ overview: () => overview, refresh });
  refresh.mockClear();
  quickLook.mockClear();
  shareSheet.mockClear();
  toast.showConfirmToast.mockClear();
});
afterEach(() => {
  document.querySelector('.pa-vw') && btn('back')?.click();
  delete window.openFileManager;
});

describe('words and sizes', () => {
  it('titles the photo by the camera’s own clock, never the reader’s zone', () => {
    expect(pv.whenText(photo(8))).toBe('Thu, Oct 8, 2026 · 04:42 PM');
    expect(pv.whenText({ name: 'x.jpg', path: '/x.jpg' })).toBe('x.jpg');
    expect(pv.whenText({ name: 'x.jpg', path: '/x.jpg', mtime: 0, taken_at: null })).toBe('x.jpg');
  });

  it('shows up to twelve photos on each side in the filmstrip, each in its own shape', () => {
    expect(pv.stripRange(5, 2)).toEqual({ from: 0, to: 4 });
    expect(pv.stripRange(100, 50)).toEqual({ from: 38, to: 62 });
    expect(pv.stripRange(100, 99)).toEqual({ from: 75, to: 99 });
    expect(pv.stripWidth({ width: 4032, height: 3024 })).toBe(64);
    expect(pv.stripWidth({ width: 3024, height: 4032 })).toBe(36);
    expect(pv.stripWidth({ width: 9000, height: 1000 })).toBe(96);
    expect(pv.stripWidth({})).toBe(64);
  });

  it('writes the camera, the file and a short folder on one line each', () => {
    const exif = { camera: 'iPhone 15', focal_length: '24 mm', aperture: 'f/1.8', shutter_speed: '1/250 s' };
    expect(info.cameraLine(exif)).toBe('iPhone 15 · 24 mm · f/1.8 · 1/250 s');
    expect(info.cameraLine(null)).toBe('');
    expect(info.fileLine(photo(1), null)).toBe('p1.jpg · 3.2 MB · 4032 × 3024');
    expect(info.fileLine({ name: 'a.jpg' }, { size: 0 })).toBe('a.jpg');
    expect(info.shortFolder('/mnt/user/Photos/2026/October/p1.jpg')).toBe('Photos/2026/October');
    expect(info.shortFolder('/p1.jpg')).toBe('/');
  });

  it('puts the place on a map only with a location, cut to the area around it', () => {
    expect(info.placeOf({ item: photo(2) })).toBeNull();
    expect(info.placeOf({ item: photo(1) })).toEqual({ name: 'Porto', lat: null, lon: null });
    const gps = info.placeOf({ item: photo(2), meta: { exif: { gps: { lat: 44.6, lon: -63.6 } } } });
    expect(gps).toEqual({ name: '', lat: 44.6, lon: -63.6 });
    const ins = { place: { name: 'Point Pleasant Park', country: 'Canada', lat: 44.62, lon: -63.57 } };
    expect(info.placeOf({ item: photo(1), insights: ins }).name).toBe('Point Pleasant Park, Canada');
    const svg = info.placeMapSvg(44.6, -63.6);
    expect(svg).toContain('viewBox="86 33 60 24"');
    expect(svg).toContain('r="0.9"');
    expect(info.placeMapSvg(89, 179)).toContain('viewBox="300 0 60 24"');
  });
});

describe('opening from the grid', () => {
  it('opens a picture in Photos’ own viewer and a video in the video player', async () => {
    host();
    await grid.openPhoto([photo(1), photo(2)], 1);
    expect(vw()).not.toBeNull();
    expect(vw().closest('#photos-window')).not.toBeNull(); // inside the Photos window, not over the desktop
    expect(quickLook).not.toHaveBeenCalled();
    btn('back').click();
    const clip = photo(3, { name: 'clip.mp4', path: '/mnt/user/Photos/clip.mp4' });
    await grid.openPhoto([photo(1), clip], 1);
    expect(quickLook).toHaveBeenCalledWith(clip.path, 'clip.mp4', null, expect.any(Array));
    expect(document.querySelector('.pa-vw')).toBeNull();
  });

  it('opens nothing without the Photos window', () => {
    expect(pv.openViewer([photo(1)], 0, null)).toBeNull();
    expect(pv.viewerOpen()).toBe(false);
  });
});

describe('the viewer', () => {
  it('asks for the HDR picture only on a screen that shows HDR', () => {
    const saved = window.matchMedia;
    try {
      host();
      pv.openViewer([photo(1)], 0);
      expect(vw().querySelector('[data-vw-img]').getAttribute('src')).not.toContain('hdr=1');
      btn('back').click();
      window.matchMedia = /** @type {any} */ ((q) => ({ matches: q === '(dynamic-range: high)' }));
      host();
      pv.openViewer([photo(1)], 0);
      expect(vw().querySelector('[data-vw-img]').getAttribute('src')).toMatch(/max_dim=\d+.*&hdr=1$/);
      btn('back').click();
    } finally {
      window.matchMedia = saved;
    }
  });

  it('shows the date and place, the words of the board and the arrows that lead somewhere', async () => {
    host();
    document.getElementById('tile').focus();
    pv.openViewer([photo(1), photo(2), photo(3)], 0);
    expect(pv.viewerOpen()).toBe(true);
    expect(vw().querySelector('[data-vw-when]').textContent).toBe('Thu, Oct 1, 2026 · 04:42 PM');
    expect(vw().querySelector('[data-vw-where]').textContent).toBe('Porto');
    expect([...vw().querySelectorAll('.pa-vw-act:not([hidden])')].map((b) => b.textContent.trim())).toEqual([
      'Slideshow',
      'Favourite',
      'Share',
      'Turn',
      'Info',
      'Delete',
    ]);
    expect(document.activeElement).toBe(btn('back'));
    expect(btn('prev').hidden).toBe(true);
    expect(btn('next').hidden).toBe(false);
    expect(vw().querySelectorAll('.pa-vw-thumb')).toHaveLength(3);
    expect(vw().querySelector('.pa-vw-thumb.is-current').getAttribute('aria-current')).toBe('true');
    expect(vw().querySelector('[data-vw-img]').getAttribute('src')).toContain('/api/fs/preview/image?path=');
    expect(calls.some((c) => c[1].startsWith('/api/fs/photo/marks'))).toBe(true); // the favourite mark

    key('ArrowRight');
    expect(vw().querySelector('[data-vw-when]').textContent).toBe('Fri, Oct 2, 2026 · 04:42 PM');
    expect(vw().querySelector('[data-vw-where]').textContent).toBe('');
    vw().querySelector('[data-vw-go="2"]').click();
    expect(btn('next').hidden).toBe(true);
    key('ArrowRight'); // the last: nothing after it
    expect(vw().querySelector('.pa-vw-thumb.is-current').dataset.vwGo).toBe('2');
    key('ArrowLeft');
    btn('prev').click();
    expect(btn('prev').hidden).toBe(true);
    key('x'); // other keys go on

    key('Escape');
    expect(document.querySelector('.pa-vw')).toBeNull();
    expect(document.activeElement?.id).toBe('tile'); // focus back where the photo was opened
    expect(refresh).not.toHaveBeenCalled(); // nothing changed
  });

  it('gives a guest and a person without links only what they may do', () => {
    host();
    overview = { can_album: false, can_link: false, can_name: false };
    pv.openViewer([photo(1)], 0);
    expect([...vw().querySelectorAll('.pa-vw-act:not([hidden])')].map((b) => b.dataset.vwAct)).toEqual(['info']);
    key('Delete');
    expect(toast.showConfirmToast).not.toHaveBeenCalled();
  });

  it('marks a favourite and says so on the button', async () => {
    host();
    answers['GET /api/fs/photo/marks'] = { favourite: false };
    answers['PUT /api/fs/photo/marks'] = (url, body) => ({ ...body });
    pv.openViewer([photo(1)], 0);
    await flush();
    expect(btn('fav').getAttribute('aria-pressed')).toBe('false');
    btn('fav').click();
    await flush();
    expect(calls.find((c) => c[0] === 'PUT')).toEqual([
      'PUT',
      `/api/fs/photo/marks?path=${encodeURIComponent(photo(1).path)}`,
      { favourite: true },
    ]);
    expect(btn('fav').getAttribute('aria-pressed')).toBe('true');
    answers['PUT /api/fs/photo/marks'] = new Error('refused');
    btn('fav').click();
    await flush();
    expect(toasts.at(-1)[1]).toBe('error');
    btn('back').click();
    expect(refresh).toHaveBeenCalledWith('fav'); // the view behind shows the mark
  });

  it('moves a photo to the Recycle Bin at once from the button, and asks first from the Delete key', async () => {
    host();
    answers['POST /api/fs/delete'] = (url, body) => ({ trash_id: `t-${body.path.slice(-6)}` });
    pv.openViewer([photo(1), photo(2), photo(3)], 1);
    btn('bin').click();
    await vi.waitFor(() => expect(vw().querySelectorAll('.pa-vw-thumb')).toHaveLength(2));
    expect(toast.showConfirmToast).not.toHaveBeenCalled();
    expect(vw().querySelector('[data-vw-when]').textContent).toContain('Oct 3'); // the next one shows
    expect(undo).toHaveLength(1); // with Undo
    answers['POST /api/fs/trash/restore'] = { ok: true };
    await undo[0][1]();
    expect(calls.some((c) => c[1] === '/api/fs/trash/restore')).toBe(true);
    expect(refresh).toHaveBeenCalledWith('bin');
    refresh.mockClear();

    key('Delete');
    expect(toast.showConfirmToast).toHaveBeenCalled();
    await vi.waitFor(() => expect(vw().querySelectorAll('.pa-vw-thumb')).toHaveLength(1));
    btn('bin').click();
    await vi.waitFor(() => expect(document.querySelector('.pa-vw')).toBeNull()); // none left: back to the view
    expect(refresh).toHaveBeenCalledWith('bin');
  });

  it('keeps the photo when the Recycle Bin refuses it', async () => {
    host();
    answers['POST /api/fs/delete'] = Object.assign(new Error('no'), { message: 'Read-only' });
    pv.openViewer([photo(1), photo(2)], 0);
    btn('bin').click();
    await vi.waitFor(() => expect(toasts.some((x) => x[1] === 'error')).toBe(true));
    expect(vw().querySelectorAll('.pa-vw-thumb')).toHaveLength(2);
  });

  it('opens File Explorer’s share sheet for the photo', async () => {
    host();
    pv.openViewer([photo(1)], 0);
    btn('share').click();
    await vi.waitFor(() => expect(shareSheet).toHaveBeenCalled());
    expect(shareSheet.mock.calls[0].slice(0, 2)).toEqual([photo(1).path, 'p1.jpg']);
  });

  it('turns the picture at once and saves a few quick turns as one, with Undo', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      host();
      answers['POST /api/fs/image/rotate'] = { width: 3024, height: 4032, undo: { token: 'u1' } };
      pv.openViewer([photo(1), photo(2)], 0);
      btn('turn').click();
      btn('turn').click();
      expect(vw().querySelector('[data-vw-img]').style.transform).toContain('rotate(180deg)');
      vi.advanceTimersByTime(1000);
      await vi.waitFor(() => expect(undo).toHaveLength(1));
      expect(calls.filter((c) => c[1] === '/api/fs/image/rotate')).toEqual([
        ['POST', '/api/fs/image/rotate', { path: photo(1).path, turns: 2 }],
      ]);
      expect(vw().querySelector('[data-vw-img]').getAttribute('src')).toContain('&v=k'); // the turned file, not a cached one
      answers['POST /api/fs/image/rotate/undo'] = {};
      await undo[0][1]();
      expect(calls.some((c) => c[1] === '/api/fs/image/rotate/undo')).toBe(true);

      answers['POST /api/fs/image/rotate'] = Object.assign(new Error('no'), { message: 'Read-only' });
      btn('turn').click();
      btn('next').click(); // moving on saves the turn first
      await vi.waitFor(() => expect(toasts.some((x) => x[1] === 'error')).toBe(true));
    } finally {
      vi.useRealTimers();
    }
    btn('back').click();
    expect(refresh).toHaveBeenCalledWith('turn');
  });

  it('zooms with a double-click and the wheel, and back to fit with another double-click', () => {
    host();
    pv.openViewer([photo(1)], 0);
    const stage = vw().querySelector('[data-vw-stage]');
    stage.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, clientX: 0, clientY: 0 }));
    expect(stage.classList.contains('is-zoomed')).toBe(true);
    stage.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(stage.classList.contains('is-zoomed')).toBe(false);
    stage.dispatchEvent(new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: -200 }));
    expect(stage.classList.contains('is-zoomed')).toBe(true);
    btn('next').dispatchEvent(new MouseEvent('dblclick', { bubbles: true })); // not on a button
    expect(stage.classList.contains('is-zoomed')).toBe(true);
  });

  it('shows a video’s picture with Play, which opens the video player', async () => {
    host();
    const clip = photo(2, { name: 'clip.mp4', path: '/mnt/user/Photos/clip.mp4' });
    pv.openViewer([photo(1), clip], 1);
    expect(vw().classList.contains('is-video')).toBe(true);
    expect(vw().querySelector('.pa-vw-img')?.getAttribute('src')).toContain('w=512');
    btn('play').click();
    await vi.waitFor(() => expect(quickLook).toHaveBeenCalledWith(clip.path, 'clip.mp4', null, expect.any(Array)));
  });
});

describe('Details', () => {
  const preview = {
    size: 3355443,
    dimensions: '4032 × 3024',
    exif: {
      camera: 'iPhone 15',
      focal_length: '24 mm',
      aperture: 'f/1.8',
      shutter_speed: '1/250 s',
      gps: { lat: 44.62, lon: -63.57 },
    },
  };

  it('draws the caption, people, place, camera, file and folder as each arrives', async () => {
    host();
    answers['GET /api/fs/photo/marks'] = { caption: 'At the park' };
    answers['PUT /api/fs/photo/marks'] = (url, body) => body;
    answers['/api/fs/preview'] = preview;
    answers['/api/fs/photo/insights'] = {
      place: { name: 'Point Pleasant Park', country: 'Canada', lat: 44.62, lon: -63.57 },
    };
    answers['/api/photos/photo-people'] = {
      enabled: true,
      people: [
        { person_id: 4, name: 'Sam', box: [0.1, 0.1, 0.2, 0.2] },
        { person_id: 5, name: '', box: [0.5, 0.1, 0.2, 0.2] },
      ],
    };
    answers['PUT /api/photos/people/5'] = { person_id: 5, name: 'Ana', merged: false };
    window.openFileManager = vi.fn();
    pv.openViewer([photo(1)], 0);
    await flush();
    const aside = vw().querySelector('[data-vw-info]');
    expect(aside.hidden).toBe(true);
    btn('info').click();
    expect(btn('info').getAttribute('aria-pressed')).toBe('true');
    expect(aside.hidden).toBe(false);
    await vi.waitFor(() => expect(aside.querySelector('.pa-vi-map svg')).not.toBeNull());
    expect(calls.some((c) => c[1] === '/api/photos/photo-people?file_id=1')).toBe(true);
    const text = aside.textContent.replace(/\s+/g, ' ');
    expect(text).toContain('Details');
    expect(text).toContain('Point Pleasant Park, Canada');
    expect(text).toContain('iPhone 15 · 24 mm · f/1.8 · 1/250 s');
    expect(text).toContain('p1.jpg · 3.2 MB · 4032 × 3024');
    expect(text).toContain('Photos/2026/October');
    expect(aside.querySelector('.pa-vi-caption').value).toBe('At the park');
    expect([...aside.querySelectorAll('.pa-vi-pname')].map((e) => e.textContent)).toEqual(['Sam', 'Add a name']);
    expect(aside.querySelector('.pa-vi-face').style.backgroundImage).toContain('/api/media/thumbnail/1');

    const caption = aside.querySelector('.pa-vi-caption');
    caption.value = ' By the sea ';
    caption.dispatchEvent(new Event('change'));
    await flush();
    expect(calls.find((c) => c[0] === 'PUT' && c[1].startsWith('/api/fs/photo/marks'))[2]).toEqual({
      caption: 'By the sea',
    });

    aside.querySelector('[data-vi-files]').click();
    expect(window.openFileManager).toHaveBeenCalledWith('/mnt/user/Photos/2026/October');

    aside.querySelector('[data-vi-name="5"]').click();
    const form = aside.querySelector('.pa-vi-name-form');
    form.querySelector('input').value = 'Ana';
    answers['/api/photos/photo-people'] = {
      enabled: true,
      people: [
        { person_id: 5, name: 'Ana', box: [0.5, 0.1, 0.2, 0.2] },
        { person_id: 4, name: 'Sam', box: [0.1, 0.1, 0.2, 0.2] },
      ],
    };
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() =>
      expect([...aside.querySelectorAll('.pa-vi-pname')].map((e) => e.textContent)).toEqual(['Ana', 'Sam'])
    );
    expect(calls.some((c) => c[0] === 'PUT' && c[1] === '/api/photos/people/5')).toBe(true);

    aside.querySelector('[data-vi-close]').click();
    expect(aside.hidden).toBe(true);
  });

  it('leaves the map out without a location, and a name form closes with Escape without closing the viewer', async () => {
    host();
    answers['/api/fs/preview'] = { size: 10, exif: {} };
    answers['/api/photos/photo-people'] = { enabled: true, people: [{ person_id: 7, name: '', box: null }] };
    pv.openViewer([photo(2)], 0);
    btn('info').click();
    await vi.waitFor(() => expect(vw().querySelector('[data-vi-name="7"]')).not.toBeNull());
    expect(vw().querySelector('.pa-vi-map')).toBeNull();
    expect(vw().querySelector('[data-vi="place"]').textContent).toBe('');
    vw().querySelector('[data-vi-name="7"]').click();
    vw().querySelector('[data-vi-name="7"]').click(); // one form at a time
    expect(vw().querySelectorAll('.pa-vi-name-form')).toHaveLength(1);
    key('Escape', vw().querySelector('.pa-vi-name-form input'));
    expect(vw().querySelector('.pa-vi-name-form')).toBeNull();
    expect(pv.viewerOpen()).toBe(true);
    vw().querySelector('[data-vi-name="7"]').click();
    vw().querySelector('[data-name-cancel]').click();
    expect(vw().querySelector('.pa-vi-name-form')).toBeNull();
  });

  it('names the albums that hold the photo, as the server lists them for this person (polish-b)', async () => {
    host();
    answers['/api/fs/preview'] = { size: 10, exif: {} };
    answers['/api/photos/in-albums'] = (url) =>
      url.includes('p1.jpg')
        ? {
            albums: [
              { id: 'a', title: 'Autumn 2026' },
              { id: 'b', title: 'Family' },
            ],
          }
        : { albums: [] };
    pv.openViewer([photo(1), photo(2)], 0);
    btn('info').click();
    const facts = () => /** @type {HTMLElement} */ (vw().querySelector('[data-vi="facts"]'));
    await vi.waitFor(() => expect(facts().textContent).toContain('Autumn 2026, Family'));
    expect(calls.some((c) => c[1] === `/api/photos/in-albums?path=${encodeURIComponent(photo(1).path)}`)).toBe(true);
    expect([...facts().querySelectorAll('.pa-vi-k')].map((k) => k.textContent)).toContain('Albums');
    key('ArrowRight');
    await vi.waitFor(() =>
      expect(
        calls.some((c) => String(c[1]).includes('in-albums?path=%2Fmnt%2Fuser%2FPhotos%2F2026%2FOctober%2Fp2.jpg'))
      ).toBe(true)
    );
    await flush();
    expect(facts().textContent).not.toContain('Albums'); // in none: no row
  });

  it('shows a guest the caption as words, and a kid the people without "Add a name"', async () => {
    host();
    overview = { can_album: false, can_link: false, can_name: false };
    answers['GET /api/fs/photo/marks'] = { caption: 'Picnic' };
    answers['/api/photos/photo-people'] = { enabled: true, people: [{ person_id: 7, name: '', box: null }] };
    pv.openViewer([photo(1)], 0);
    btn('info').click();
    await vi.waitFor(() => expect(vw().querySelector('.pa-vi-pname')).not.toBeNull());
    await vi.waitFor(() => expect(vw().querySelector('[data-vi="caption"]').textContent).toContain('Picnic'));
    expect(vw().querySelector('.pa-vi-caption')).toBeNull();
    expect(vw().querySelector('[data-vi-name]')).toBeNull();
    expect(vw().querySelector('.pa-vi-pname').textContent).toBe('Unnamed');
  });

  it('on a phone: Escape closes Details first, then the viewer; a swipe down closes it too', () => {
    host(true);
    pv.openViewer([photo(1), photo(2)], 0);
    btn('info').click();
    key('Escape');
    expect(vw().querySelector('[data-vw-info]').hidden).toBe(true);
    key('Escape');
    expect(document.querySelector('.pa-vw')).toBeNull();
    // a caption being typed: Escape leaves the field, not the viewer
    pv.openViewer([photo(1)], 0);
    btn('info').click();
    const input = document.createElement('input');
    vw().querySelector('[data-vw-info]').appendChild(input);
    input.focus();
    key('Escape', input);
    expect(pv.viewerOpen()).toBe(true);
    key('ArrowRight', input); // arrows type in the field
    expect(vw().querySelector('.pa-vw-thumb.is-current').dataset.vwGo).toBe('0');
  });

  it('a second open takes over from the first', () => {
    host();
    pv.openViewer([photo(1)], 0);
    pv.openViewer([photo(2), photo(3)], 1);
    expect(document.querySelectorAll('.pa-vw')).toHaveLength(1);
    expect(vw().querySelectorAll('.pa-vw-thumb')).toHaveLength(2);
  });
});

describe('in-browser slideshow', () => {
  it('toggles with P or button, auto-advances every 4s, pauses on Space, and stops on first Escape', () => {
    vi.useFakeTimers();
    try {
      host();
      const api = pv.openViewer([photo(1), photo(2), photo(3)], 0);
      expect(api?.isSlideshow()).toBe(false);
      key('p');
      expect(api?.isSlideshow()).toBe(true);
      expect(btn('slideshow')?.getAttribute('aria-pressed')).toBe('true');
      vi.advanceTimersByTime(pv.SLIDESHOW_MS);
      expect(api?.index()).toBe(1);
      vi.advanceTimersByTime(pv.SLIDESHOW_MS * 2);
      expect(api?.index()).toBe(0); // wraps around
      // First Escape exits slideshow without closing viewer
      key('Escape');
      expect(api?.isSlideshow()).toBe(false);
      expect(vw()).not.toBeNull();
      // Button restarts; Space pauses
      btn('slideshow')?.click();
      expect(api?.isSlideshow()).toBe(true);
      vw().dispatchEvent(new KeyboardEvent('keydown', { key: ' ', code: 'Space', bubbles: true }));
      expect(api?.isSlideshow()).toBe(false);
      // Hidden tab pauses slideshow automatically
      btn('slideshow')?.click();
      expect(api?.isSlideshow()).toBe(true);
      Object.defineProperty(document, 'hidden', { configurable: true, value: true });
      document.dispatchEvent(new Event('visibilitychange'));
      expect(api?.isSlideshow()).toBe(false);
      Object.defineProperty(document, 'hidden', { configurable: true, value: false });
      // Second Escape closes viewer
      key('Escape');
      expect(vw()).toBeNull();
    } finally {
      Object.defineProperty(document, 'hidden', { configurable: true, value: false });
      vi.useRealTimers();
    }
  });
});
