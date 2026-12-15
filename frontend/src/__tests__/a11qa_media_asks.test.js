// A11-QA-24: Photos' Select → Share link asks before it wakes a sleeping drive, as Download and
// Favourite do; Videos' offline copies "Off" asks while copies are on, also when the only ones are
// still being made (used_bytes 0), since Off stops them.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
vi.mock('../api.js', () => ({
  api: {
    get: async () => ({}),
    post: async () => ({}),
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return {};
    },
    delete: async () => ({}),
  },
}));
const asked = [];
let answerYes = false;
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showPromptToast: vi.fn(),
  showConfirmToast: vi.fn((title, msg, ok) => {
    asked.push(['confirm', title, msg]);
    if (answerYes) ok();
  }),
  showDangerConfirm: vi.fn((title, msg, ok) => {
    asked.push(['danger', title, msg]);
    if (answerYes) ok();
  }),
}));
const opened = [];
vi.mock('../components/file-manager.js', () => ({
  openShareLinkModal: vi.fn((path, name) => opened.push([path, name])),
}));

const sel = await import('../components/photos-app/select.js');
const off = await import('../components/videos/videos-offline.js');

beforeEach(() => {
  asked.length = 0;
  opened.length = 0;
  calls.length = 0;
  answerYes = false;
});

const photo = (over = {}) => ({ path: '/mnt/user/Photos/IMG_1.JPG', name: 'IMG_1.JPG', file_id: 1, ...over });

describe('Photos Select → Share link (A11-QA-24)', () => {
  it('asks first when the photo is on a sleeping drive, and opens the sheet only on yes', async () => {
    const bar = document.createElement('div');
    sel.startSelect();
    sel.mark([photo({ asleep: true })], true);
    await sel.runAction('link', bar);
    expect(asked.map((a) => a[0])).toEqual(['confirm']);
    expect(opened).toEqual([]);
    answerYes = true;
    await sel.runAction('link', bar);
    await vi.waitFor(() => expect(opened).toEqual([['/mnt/user/Photos/IMG_1.JPG', 'IMG_1.JPG']]));
    sel.stopSelect();
  });

  it('opens the sheet at once when the drive is awake', async () => {
    sel.startSelect();
    sel.mark([photo()], true);
    await sel.runAction('link', document.createElement('div'));
    await vi.waitFor(() => expect(opened.length).toBe(1));
    expect(asked).toEqual([]);
    sel.stopSelect();
  });
});

describe('Videos offline copies Off (A11-QA-24)', () => {
  const page = (ov) => {
    const body = document.createElement('div');
    body.innerHTML = String(off.roomHtml({ choices_mb: [0, 10240], cap_bytes: 10240 * 1048576, ...ov }));
    const host = { body, reload: vi.fn(), say: vi.fn() };
    const bound = off.bindOfflineSettings(host);
    const select = /** @type {HTMLSelectElement} */ (body.querySelector('[data-voff-cap]'));
    select.value = '0';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    bound.destroy();
    return host;
  };

  it('asks while copies are on even when none is finished yet (only being made)', () => {
    const host = page({ enabled: true, used_bytes: 0, jobs: [{ status: 'running' }] });
    expect(asked.map((a) => a[0])).toEqual(['danger']);
    expect(calls).toEqual([]); // nothing saved until yes
    expect(host.reload).not.toHaveBeenCalled();
  });

  it('saves at once when copies were already off', async () => {
    page({ enabled: false, used_bytes: 0, cap_bytes: 0 });
    expect(asked).toEqual([]);
    await vi.waitFor(() => expect(calls).toEqual([['PUT', '/api/videos/offline/settings', { cap_mb: 0 }]]));
  });
});
