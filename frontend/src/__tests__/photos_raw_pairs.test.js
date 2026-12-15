/** RAW + JPEG pairs in Photos: the grid's "RAW" badge, the viewer's JPEG / RAW switch, both files in
 *  Details, a turn of the pair, and Delete's question "Both files / Only the JPEG / Only the RAW". */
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
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
}));

const grid = await import('../components/photos-app/grid.js');
const timeline = await import('../components/photos-app/timeline.js');
const pair = await import('../components/photos-app/raw-pair.js');
const pv = await import('../components/photos-app/viewer.js');
const info = await import('../components/photos-app/viewer-info.js');
const sel = await import('../components/photos-app/select.js');
const toast = await import('../toast.js');

const DIR = '/mnt/user/Photos/2026/October';
const RAW = { path: `${DIR}/IMG_1.NEF`, name: 'IMG_1.NEF', file_id: 11, size: 25165824, mtime: 1700000001 };
const photo = (n, extra = {}) => ({
  path: `${DIR}/IMG_${n}.JPG`,
  name: `IMG_${n}.JPG`,
  file_id: n,
  thumb: true,
  thumb_edge: 512,
  mtime: 1700000000 + n,
  size: 3355443,
  width: 4032,
  height: 3024,
  taken_at: `2026-10-0${n}T16:42:00`,
  ...extra,
});
const paired = () => photo(1, { raw: { ...RAW } });
const refresh = vi.fn();
const host = () => {
  document.body.innerHTML = `<div id="photos-window" class="pa-window"><button id="tile">t</button></div>`;
  return /** @type {HTMLElement} */ (document.getElementById('photos-window'));
};
const vw = () => /** @type {HTMLElement} */ (document.querySelector('.pa-vw'));
const side = (s) => /** @type {HTMLElement} */ (vw().querySelector(`[data-vw-side="${s}"]`));
const ask = () => /** @type {HTMLElement|null} */ (document.querySelector('.pa-rawask'));
const pick = (value) => {
  const input = /** @type {HTMLInputElement} */ (document.querySelector(`.pa-rawask input[value="${value}"]`));
  input.checked = true;
  /** @type {HTMLFormElement} */ (ask()).requestSubmit();
};
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  undo.length = 0;
  answers = { 'GET /api/fs/photo/meta': {} };
  sel.useHooks({ overview: () => ({ can_album: true, can_link: true, can_name: true }), refresh });
  refresh.mockClear();
  toast.showDangerConfirm.mockClear();
});
afterEach(() => {
  const back = document.querySelector('.pa-vw [data-vw-act="back"]');
  if (back) /** @type {HTMLElement} */ (back).click();
  sel.stopSelect?.();
});

describe('the files a choice moves', () => {
  it('names the leading file and moves both, one or the other', () => {
    expect(pair.kindOf('IMG_1.HEIC')).toBe('HEIC');
    expect(pair.kindOf('IMG_1.jpg')).toBe('JPEG');
    const items = [paired(), photo(2)];
    expect(pair.pathsFor(items, 'both')).toEqual([`${DIR}/IMG_1.JPG`, RAW.path, `${DIR}/IMG_2.JPG`]);
    expect(pair.pathsFor(items, 'lead')).toEqual([`${DIR}/IMG_1.JPG`, `${DIR}/IMG_2.JPG`]);
    expect(pair.pathsFor(items, 'raw')).toEqual([RAW.path, `${DIR}/IMG_2.JPG`]); // a photo of one file goes
  });
});

describe('the grid', () => {
  it('puts a small RAW on a pair, and says so to a screen reader', () => {
    const tile = String(grid.tileHtml(paired(), 0));
    expect(tile).toContain('pa-tile-raw');
    expect(tile).toContain('aria-label="IMG_1.JPG, with a RAW file"');
    expect(String(grid.tileHtml(photo(2), 1))).not.toContain('pa-tile-raw');
    expect(String(timeline.jtileHtml(paired(), 0, null))).toContain('>RAW</span>');
    expect(grid.tileLabel({ ...paired(), asleep: true })).toBe('IMG_1.JPG, with a RAW file, on a drive that is asleep');
  });
});

describe('the question', () => {
  it('asks Both files by default, names both files, and Escape or Cancel keeps them', async () => {
    host();
    const back = /** @type {HTMLElement} */ (document.getElementById('tile'));
    back.focus();
    let answer = pair.askPairDelete([paired()]);
    expect(ask().getAttribute('role')).toBe('alertdialog');
    expect(ask().textContent).toContain('IMG_1.JPG and IMG_1.NEF');
    expect(ask().textContent).toContain('Only the JPEG');
    expect(/** @type {HTMLInputElement} */ (document.activeElement).value).toBe('both');
    ask().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(await answer).toBeNull();
    expect(ask()).toBeNull();
    expect(document.activeElement).toBe(back);

    answer = pair.askPairDelete([paired(), photo(2, { raw: { ...RAW, path: `${DIR}/IMG_2.NEF` } })]);
    expect(ask().textContent).toContain('(a RAW file beside each): 2');
    /** @type {HTMLElement} */ (document.querySelector('[data-rawask-cancel]')).click();
    expect(await answer).toBeNull();

    answer = pair.askPairDelete([paired()]);
    /** @type {HTMLFormElement} */ (ask()).requestSubmit();
    expect(await answer).toBe('both');
    answer = pair.askPairDelete([photo(3, { name: 'IMG_3.HEIC', raw: { ...RAW } })]);
    expect(ask().textContent).toContain('Only the HEIC');
    /** @type {HTMLElement} */ (document.querySelector('.pa-rawask-back')).click();
    expect(await answer).toBeNull();
  });
});

describe('the viewer', () => {
  it('loads the photos either side once the one shown is in, each once, never a RAW (A11-PERF-22)', () => {
    /** @type {string[]} */ const started = [];
    vi.stubGlobal(
      'Image',
      class {
        set src(/** @type {string} */ v) {
          started.push(v);
        }
      }
    );
    try {
      host();
      const video = { ...photo(4), name: 'CLIP.MP4', path: `${DIR}/CLIP.MP4` };
      pv.openViewer([photo(2), paired(), photo(3), video], 1);
      expect(started).toEqual([]); // nothing ahead before the photo shown has loaded
      const img = /** @type {HTMLImageElement} */ (vw().querySelector('[data-vw-img]'));
      img.dispatchEvent(new Event('load'));
      expect(started).toHaveLength(2);
      expect(started[0]).toContain(encodeURIComponent('IMG_3.JPG'));
      expect(started[0]).toContain('/api/fs/preview/image');
      expect(started[1]).toContain(encodeURIComponent('IMG_2.JPG'));
      img.dispatchEvent(new Event('load')); // loaded again (a turn): no second request
      expect(started).toHaveLength(2);
      side('raw').click();
      img.dispatchEvent(new Event('load'));
      expect(started).toHaveLength(2);
      // next: IMG_3 shown; the video after it is not a picture, IMG_1's JPEG before it is new
      vw()
        .querySelector('[data-vw-go="2"]')
        .dispatchEvent(new MouseEvent('click', { bubbles: true }));
      img.dispatchEvent(new Event('load'));
      expect(started).toHaveLength(3);
      expect(started[2]).toContain(encodeURIComponent('IMG_1.JPG'));
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('loads nothing ahead on a connection that saves data, costs money or is slow', () => {
    const list = [photo(1), photo(2), photo(3)];
    expect(pv.aheadOf(list, 1, {}).map((p) => p.name)).toEqual(['IMG_3.JPG', 'IMG_1.JPG']);
    expect(pv.aheadOf(list, 2, { connection: { type: 'wifi' } }).map((p) => p.name)).toEqual(['IMG_2.JPG']);
    expect(pv.aheadOf(list, 1, { connection: { saveData: true } })).toEqual([]);
    expect(pv.aheadOf(list, 1, { connection: { type: 'cellular' } })).toEqual([]);
    expect(pv.aheadOf(list, 1, { connection: { effectiveType: 'slow-2g' } })).toEqual([]);
  });

  it('switches between the JPEG and the RAW of a pair, and lists both files', async () => {
    host();
    pv.openViewer([paired(), photo(2)], 0);
    const sides = /** @type {HTMLElement} */ (vw().querySelector('[data-vw-sides]'));
    expect(sides.hidden).toBe(false);
    expect(side('lead').textContent).toBe('JPEG');
    expect(side('lead').getAttribute('aria-pressed')).toBe('true');
    const img = /** @type {HTMLImageElement} */ (vw().querySelector('[data-vw-img]'));
    expect(img.getAttribute('src')).toContain(encodeURIComponent('IMG_1.JPG'));
    side('raw').click();
    expect(side('raw').getAttribute('aria-pressed')).toBe('true');
    expect(img.getAttribute('src')).toContain(encodeURIComponent('IMG_1.NEF'));
    side('raw').click(); // already shown: nothing changes
    side('lead').click();
    expect(img.getAttribute('src')).toContain(encodeURIComponent('IMG_1.JPG'));
    vw()
      .querySelector('[data-vw-go="1"]')
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(sides.hidden).toBe(true); // a photo of one file has no switch

    const lines = String(info.pairLines(paired(), null));
    expect(lines).toContain('IMG_1.JPG · 3.2 MB');
    expect(lines).toContain('IMG_1.NEF · 24 MB');
    expect(info.pairLines(photo(2), null)).toBe('');
  });

  it('turns the RAW shown in its sidecar, and both files of the pair with Undo', async () => {
    host();
    vi.useFakeTimers();
    try {
      answers['POST /api/fs/image/rotate'] = { method: 'sidecar', undo: { token: 'u1' } };
      pv.openViewer([paired()], 0);
      side('raw').click();
      /** @type {HTMLElement} */ (vw().querySelector('[data-vw-act="turn"]')).click();
      await vi.advanceTimersByTimeAsync(1000);
      expect(calls.filter((c) => c[1] === '/api/fs/image/rotate').map((c) => c[2].path)).toEqual([RAW.path]);
      const img = /** @type {HTMLImageElement} */ (vw().querySelector('[data-vw-img]'));
      expect(img.getAttribute('src')).toContain(encodeURIComponent('IMG_1.NEF')); // the RAW stays shown
      answers['POST /api/fs/image/rotate/undo'] = {};
      await undo[0][1]();
      expect(calls.find((c) => c[1] === '/api/fs/image/rotate/undo')[2]).toEqual({ path: RAW.path, token: 'u1' });
    } finally {
      vi.useRealTimers();
    }
  });

  it('asks which files of a pair go to the Recycle Bin, and shows what is left', async () => {
    host();
    const moved = [];
    answers['POST /api/fs/delete'] = (url, body) => {
      moved.push(body.path);
      return { trash_id: `t${moved.length}` };
    };
    pv.openViewer([paired(), photo(2)], 0);
    /** @type {HTMLElement} */ (vw().querySelector('[data-vw-act="bin"]')).click();
    await vi.waitFor(() => expect(ask()).not.toBeNull());
    pick('lead');
    await vi.waitFor(() => expect(moved).toEqual([`${DIR}/IMG_1.JPG`]));
    // the RAW file is left: the photo now, on its own, with no switch
    await vi.waitFor(() => expect(vw().querySelector('[data-vw-sides]').hidden).toBe(true));
    expect(vw().querySelector('[data-vw-img]').getAttribute('src')).toContain(encodeURIComponent('IMG_1.NEF'));
    expect(refresh).not.toHaveBeenCalled();

    btnBack();
    moved.length = 0;
    pv.openViewer([paired(), photo(2)], 0);
    vw().dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true }));
    await vi.waitFor(() => expect(ask()).not.toBeNull());
    pick('raw');
    await vi.waitFor(() => expect(moved).toEqual([RAW.path]));
    await vi.waitFor(() => expect(vw().querySelector('[data-vw-sides]').hidden).toBe(true));

    btnBack();
    moved.length = 0;
    pv.openViewer([paired(), photo(2)], 0);
    /** @type {HTMLElement} */ (vw().querySelector('[data-vw-act="bin"]')).click();
    await vi.waitFor(() => expect(ask()).not.toBeNull());
    pick('both');
    await vi.waitFor(() => expect(moved).toEqual([`${DIR}/IMG_1.JPG`, RAW.path]));
    await vi.waitFor(() => expect(vw().querySelector('[data-vw-when]').textContent).toContain('Oct 2'));

    /** @type {HTMLElement} */ (vw().querySelector('[data-vw-act="back"]')).click();
    moved.length = 0;
    pv.openViewer([paired()], 0);
    /** @type {HTMLElement} */ (vw().querySelector('[data-vw-act="bin"]')).click();
    await vi.waitFor(() => expect(ask()).not.toBeNull());
    /** @type {HTMLElement} */ (document.querySelector('[data-rawask-cancel]')).click();
    await flush();
    expect(moved).toEqual([]);
    expect(vw()).not.toBeNull();
  });
});

const btnBack = () => /** @type {HTMLElement} */ (vw().querySelector('[data-vw-act="back"]')).click();

describe('selecting', () => {
  it('asks once for ticked pairs and says why a file was refused', async () => {
    const win = host();
    win.insertAdjacentHTML('beforeend', '<div class="pa-selbar"></div>');
    const bar = /** @type {HTMLElement} */ (win.querySelector('.pa-selbar'));
    answers['POST /api/fs/delete'] = (url, body) => ({
      results: body.paths.map((p) =>
        p.endsWith('.NEF')
          ? { path: p, ok: false, detail: 'You have read-only access to this folder.' }
          : { path: p, ok: true }
      ),
    });
    sel.startSelect();
    sel.mark([paired(), photo(2)], true);
    const run = sel.runAction('bin', bar);
    await vi.waitFor(() => expect(ask()).not.toBeNull());
    expect(win.contains(ask())).toBe(true);
    pick('both');
    await run;
    await vi.waitFor(() => expect(toasts.length).toBeGreaterThan(1));
    const body = calls.find((c) => c[1] === '/api/fs/delete')[2];
    expect(body.paths).toEqual([`${DIR}/IMG_1.JPG`, RAW.path, `${DIR}/IMG_2.JPG`]);
    expect(toasts).toContainEqual(['Moved to the Recycle Bin: 2', 'success']);
    expect(toasts).toContainEqual([
      'Photos that could not be changed: 1. You have read-only access to this folder.',
      'warn',
    ]);
    expect(toast.showDangerConfirm).not.toHaveBeenCalled();

    sel.startSelect();
    sel.mark([photo(2)], true);
    await sel.runAction('bin', bar);
    expect(toast.showDangerConfirm).toHaveBeenCalled(); // no pair: the usual question
  });
});
