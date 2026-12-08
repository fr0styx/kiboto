/**
 * File Explorer's Transfers button (and its menu entry, which presses it) opens the top bar's ⇅
 * panel on the person's own running work and keeps its count. A copy that takes a while no longer
 * pops a window open after 0.7 s: the ⇅ button pulses instead.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(async () => ({ active: [], history: [] })), post: vi.fn(async () => ({})) },
  auth: {},
}));
vi.mock('../components/dock.js', () => ({
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

const jobs = await import('../components/jobs-centre.js');
const { transferCenter } = await import('../components/transfer-center.js');
const { openMenu } = await import('../components/fm-toolbar-menus.js');

const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const w = /** @type {any} */ (globalThis);
const copy = (id) => ({
  id,
  owner: 'den',
  status: 'running',
  action: 'copy',
  sources: ['/a'],
  destination: '/b',
  created_at: 1,
});

beforeEach(() => {
  jobs._resetJobsCentreForTesting();
  transferCenter.tasks.clear();
  transferCenter.watch.clear();
  document.body.innerHTML = `<div class="suite-telemetry-pills"></div>
    <div class="fm-toolbar"><button class="fm-btn-transfers-toggle"><span class="fm-transfers-count-badge"></span></button></div>`;
  $('.fm-btn-transfers-toggle').addEventListener('click', () => transferCenter.toggle());
  w.kibotoUser = { username: 'Den', scopes: ['*'] };
  jobs.initJobsCentre();
});
afterEach(() => {
  jobs.closeJobsCentre();
  vi.useRealTimers();
  delete w.kibotoUser;
});

const shown = () => {
  const win = document.getElementById('jobs-centre-window');
  return Boolean(win && !win.hidden);
};

describe("File Explorer's Transfers button", () => {
  it('opens the ⇅ panel on Now and Mine, and pressed again closes it', async () => {
    $('.fm-btn-transfers-toggle').click();
    expect(shown()).toBe(true);
    expect($('#jobs-tab-now').getAttribute('aria-selected')).toBe('true');
    expect($('[data-jobs-scope="mine"]').getAttribute('aria-pressed')).toBe('true');
    expect($('.fm-btn-transfers-toggle').classList.contains('active')).toBe(true);
    $('.fm-btn-transfers-toggle').click();
    expect(shown()).toBe(false);
    expect($('.fm-btn-transfers-toggle').classList.contains('active')).toBe(false);
  });

  it('shows whether the panel is open, also when the top bar opened or closed it', () => {
    const btn = $('.fm-btn-transfers-toggle');
    $('#topbar-jobs-btn').click();
    expect(btn.classList.contains('active')).toBe(true);
    jobs.closeJobsCentre();
    expect(btn.classList.contains('active')).toBe(false);
  });

  it('its menu entry does the same, with the count', () => {
    transferCenter.update(copy('t1'));
    transferCenter.render();
    expect($('.fm-transfers-count-badge').textContent).toBe('1'); // the badge stays
    const menu = openMenu($('.fm-toolbar'), document.createElement('button'), 'more');
    const item = [...(menu?.querySelectorAll('.fm-menu-item') || [])].find((b) => b.textContent?.includes('Transfers'));
    expect(item?.textContent).toContain('(1)');
    /** @type {HTMLElement} */ (item).click();
    expect(shown()).toBe(true);
  });
});

describe('a copy that takes a while', () => {
  it('makes the ⇅ button pulse; no window opens by itself', () => {
    vi.useFakeTimers();
    transferCenter.follow(copy('t2'));
    vi.advanceTimersByTime(800);
    expect($('#topbar-jobs-btn').classList.contains('is-pulse')).toBe(true);
    expect(shown()).toBe(false);
    expect(document.getElementById('fm-transfers-cockpit')).toBeNull();
    vi.advanceTimersByTime(2000);
    expect($('#topbar-jobs-btn').classList.contains('is-pulse')).toBe(false);
  });

  it('a quick one does not', () => {
    vi.useFakeTimers();
    transferCenter.follow(copy('t3'));
    transferCenter.update({ id: 't3', status: 'completed' });
    vi.advanceTimersByTime(800);
    expect($('#topbar-jobs-btn').classList.contains('is-pulse')).toBe(false);
  });
});
