/** Photo settings opens inside the Photos app area (under the title bar), and still opens when a
 *  window has no app area. */
import { describe, it, expect, vi } from 'vitest';

const ME = {
  start: 'timeline',
  order: 'newest',
  group: 'day',
  people: false,
  hidden_people: [],
  on_this_day: true,
  year_albums: false,
  skip_dates: [],
  map: true,
  map_detail: 'normal',
  my_uploads: true,
  link_days: 30,
  link_password: false,
};
vi.mock('../api.js', () => ({
  api: { get: async () => ({ is_admin: false, me: ME }), put: async () => ({}), post: async () => ({}) },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showDangerConfirm: vi.fn() }));

const settings = await import('../components/photos-app/settings.js');

describe('where Photo settings opens', () => {
  it('inside the app area, not over the title bar', async () => {
    document.body.innerHTML =
      '<div class="pa-window"><div class="os-window-header"></div><div class="pa-layout"></div></div>';
    const win = /** @type {HTMLElement} */ (document.querySelector('.pa-window'));
    await settings.openSettings(win);
    const sheet = win.querySelector('[data-pa-settings]');
    expect(sheet?.parentElement?.classList.contains('pa-layout')).toBe(true);
  });

  it('in the window itself when it has no app area', async () => {
    document.body.innerHTML = '<div class="pa-window"></div>';
    const win = /** @type {HTMLElement} */ (document.querySelector('.pa-window'));
    await settings.openSettings(win);
    expect(win.querySelector('[data-pa-settings]')?.parentElement).toBe(win);
  });
});
