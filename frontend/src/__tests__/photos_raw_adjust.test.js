/** Adjusting a RAW photo (rawcv-b batch 4): the panel's draft address, what is sent, white balance
 *  presets, saving with Undo, Reset, Cancel, and the viewer's Adjust button. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
const answer = async (method, url, body) => {
  calls.push([method, url, body]);
  const path = url.split('?')[0];
  const found = answers[`${method} ${path}`];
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
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const ra = await import('../components/photos-app/raw-adjust.js');
const pv = await import('../components/photos-app/viewer.js');
const sel = await import('../components/photos-app/select.js');

const RAW = {
  path: '/mnt/user/Photos/2026/DSC_1.NEF',
  name: 'DSC_1.NEF',
  mtime: 1700000001,
  width: 6000,
  height: 4000,
};
const state = (extra = {}) => ({
  status: 'ok',
  path: RAW.path,
  can_adjust: true,
  undo: null,
  adjust: {
    exposure: 0,
    white_balance: 'As Shot',
    temperature: null,
    tint: null,
    crop: null,
    adjusted: false,
    ...extra,
  },
});
const flush = () => new Promise((r) => setTimeout(r, 0));
const panel = () => /** @type {HTMLElement} */ (document.querySelector('.pa-ra'));
const q = (s) => /** @type {any} */ (panel().querySelector(s));

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  undo.length = 0;
  answers = { 'GET /api/fs/photo/raw-adjust': state(), 'GET /api/fs/photo/marks': {} };
  document.body.innerHTML = '<div id="host"></div>';
});
afterEach(() => {
  const back = document.querySelector('.pa-vw [data-vw-act="back"]');
  if (back) /** @type {HTMLElement} */ (back).click();
});

describe('what the panel asks and sends', () => {
  it('asks for a draft with the exposure and white balance, never the crop', () => {
    const a = {
      exposure: 1.5,
      white_balance: 'Custom',
      temperature: 3200,
      tint: -4,
      crop: { x: 0.1, y: 0, w: 0.5, h: 1 },
    };
    expect(ra.draftAddress(RAW.path, a)).toBe(
      `/api/fs/photo/raw-adjust/draft?path=${encodeURIComponent(RAW.path)}&exposure=1.5&white_balance=Custom&size=1600&temperature=3200&tint=-4`
    );
    expect(ra.draftAddress('/a.nef', { ...a, white_balance: 'As Shot' })).not.toContain('temperature');
  });

  it('sends a whole-photo crop as no crop, and temperature only for a preset or Custom', () => {
    expect(
      ra.bodyOf({
        exposure: 0.333,
        white_balance: 'Auto',
        temperature: 5000,
        tint: 3,
        crop: { x: 0, y: 0, w: 1, h: 1 },
      })
    ).toEqual({
      exposure: 0.33,
      white_balance: 'Auto',
      temperature: null,
      tint: null,
      crop: null,
    });
    const body = ra.bodyOf({
      exposure: 0,
      white_balance: 'Shade',
      temperature: 7500,
      tint: 10,
      crop: { x: 0.25, y: 0.1, w: 0.5, h: 0.5 },
    });
    expect(body.temperature).toBe(7500);
    expect(body.crop).toEqual({ x: 0.25, y: 0.1, w: 0.5, h: 0.5 });
  });

  it('brings a preset’s temperature and tint, and keeps the last ones for Custom', () => {
    const a = { exposure: 0, white_balance: 'As Shot', temperature: null, tint: null, crop: null };
    expect(ra.pickWhite(a, 'Tungsten')).toMatchObject({ temperature: 2850, tint: 0 });
    expect(ra.pickWhite({ ...a, temperature: 4100, tint: 7 }, 'Custom')).toMatchObject({ temperature: 4100, tint: 7 });
    expect(ra.pickWhite(a, 'Custom')).toMatchObject({ temperature: 5500, tint: 0 });
  });
});

describe('the panel', () => {
  it('saves the adjustments with Undo, and draws a draft after a change', async () => {
    const host = /** @type {HTMLElement} */ (document.getElementById('host'));
    answers['PUT /api/fs/photo/raw-adjust'] = (url, body) => ({
      ...state({ ...body, adjusted: true }),
      undo: { token: 'tok-12345' },
    });
    answers['POST /api/fs/photo/raw-adjust/undo'] = state();
    const changed = vi.fn();
    const done = ra.openAdjust(host, RAW, { onChanged: changed, wait: 0 });
    await flush();
    expect(q('[data-ra-img]').getAttribute('src')).toContain('white_balance=As%20Shot');
    const exposure = q('[data-ra="exposure"]');
    exposure.value = '1.2';
    exposure.dispatchEvent(new Event('input', { bubbles: true }));
    expect(q('[data-ra-out="exposure"]').textContent).toBe('+1.20');
    const wb = q('[data-ra="white_balance"]');
    wb.value = 'Daylight';
    wb.dispatchEvent(new Event('change', { bubbles: true }));
    expect(q('[data-ra-row="temperature"]').hidden).toBe(false);
    await new Promise((r) => setTimeout(r, 5));
    expect(q('[data-ra-img]').getAttribute('src')).toContain('exposure=1.2&white_balance=Daylight');
    q('[data-ra-act="crop"]').click();
    expect(q('[data-ra-crop]').hidden).toBe(false);
    q('[data-ra-act="save"]').click();
    const res = await done;
    const put = calls.find((c) => c[0] === 'PUT');
    expect(put[2]).toEqual({ exposure: 1.2, white_balance: 'Daylight', temperature: 5500, tint: 10, crop: null });
    expect(res.adjust.adjusted).toBe(true);
    expect(document.querySelector('.pa-ra')).toBe(null);
    expect(undo[0][0]).toBe('Saved. The RAW file is unchanged.');
    await undo[0][1]();
    expect(calls.at(-1)).toEqual(['POST', '/api/fs/photo/raw-adjust/undo', { path: RAW.path, token: 'tok-12345' }]);
    expect(changed).toHaveBeenCalledTimes(2);
  });

  it('resets, cancels with Escape, and says when the photo can’t be adjusted', async () => {
    const host = /** @type {HTMLElement} */ (document.getElementById('host'));
    answers['DELETE /api/fs/photo/raw-adjust'] = state();
    let done = ra.openAdjust(host, RAW, { wait: 0 });
    await flush();
    q('[data-ra-act="reset"]').click();
    await done;
    expect(calls.some((c) => c[0] === 'DELETE')).toBe(true);
    expect(toasts.at(-1)).toEqual(['Adjustments taken out.', 'success']);

    done = ra.openAdjust(host, RAW, { wait: 0 });
    await flush();
    panel().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(await done).toBe(null);
    expect(calls.filter((c) => c[0] === 'PUT')).toEqual([]);

    answers['GET /api/fs/photo/raw-adjust'] = { ...state(), can_adjust: false };
    expect(await ra.openAdjust(host, RAW)).toBe(null);
    expect(toasts.at(-1)).toEqual(["Kiboto can't write in this folder.", 'info']);
  });

  it('shows a saved crop on the photo as shown', async () => {
    const host = /** @type {HTMLElement} */ (document.getElementById('host'));
    answers['GET /api/fs/photo/raw-adjust'] = state({ crop: { x: 0.1, y: 0.2, w: 0.5, h: 0.4 }, adjusted: true });
    const done = ra.openAdjust(host, RAW, { wait: 0 });
    await flush();
    expect(q('[data-ra-crop]').hidden).toBe(false);
    expect(q('[data-ra-act="crop"]').getAttribute('aria-pressed')).toBe('true');
    q('[data-ra-act="whole"]').click();
    expect(q('[data-ra-crop]').hidden).toBe(true);
    q('[data-ra-act="cancel"]').click();
    await done;
  });
});

describe('the viewer', () => {
  it('offers Adjust on a RAW file only where the household develops RAW photos', async () => {
    let develops = true;
    sel.useHooks({
      overview: () => ({ can_album: true, can_link: true, can_name: true, raw_develop: develops }),
      refresh: vi.fn(),
    });
    document.body.innerHTML = '<div id="photos-window" class="pa-window"></div>';
    pv.openViewer(
      [
        { ...RAW, file_id: 1 },
        { path: '/mnt/user/Photos/2026/IMG_2.JPG', name: 'IMG_2.JPG', file_id: 2 },
      ],
      0
    );
    const btn = /** @type {HTMLElement} */ (document.querySelector('.pa-vw [data-vw-act="adjust"]'));
    expect(btn.hidden).toBe(false);
    btn.click();
    await vi.waitFor(() => expect(document.querySelector('.pa-vw .pa-ra')).not.toBe(null));
    q('[data-ra-act="cancel"]').click();
    await flush();
    /** @type {HTMLElement} */ (document.querySelector('.pa-vw [data-vw-go="1"]')).click();
    expect(btn.hidden).toBe(true); // a JPEG
    /** @type {HTMLElement} */ (document.querySelector('.pa-vw [data-vw-act="back"]')).click();
    develops = false;
    document.body.innerHTML = '<div id="photos-window" class="pa-window"></div>';
    pv.openViewer([{ ...RAW, file_id: 1 }], 0);
    expect(/** @type {HTMLElement} */ (document.querySelector('.pa-vw [data-vw-act="adjust"]')).hidden).toBe(true);
  });
});
