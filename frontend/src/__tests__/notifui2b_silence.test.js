/** notifui-2b: what a silence includes, judged as the server judges it (tests/silence_cases.json); Settings'
 *  tile leaves it out; Change ends at the list whatever takes the focus meanwhile; the menu keeps the focus
 *  after a press on its heading; a full list says where to make room. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import silenceCases from '../../../tests/silence_cases.json';

const answers = {};
vi.mock('../api.js', async (orig) => {
  const api = {
    get: vi.fn(async (path) => {
      if (path in answers) return typeof answers[path] === 'function' ? answers[path]() : answers[path];
      throw new Error('not here');
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({ changed: 1 })),
    delete: vi.fn(async () => ({ silenced: {} })),
  };
  return { ...(await orig()), api, default: api };
});
const [toast, actionToast] = [vi.fn(), vi.fn()];
vi.mock('../toast.js', () => ({
  showToast: (...a) => toast(...a),
  showActionToast: (...a) => actionToast(...a),
  showDangerConfirm: vi.fn(),
}));
vi.mock('../components/push-card.js', () => ({ renderPushCard: vi.fn() }));

const { api } = await import('../api.js');
const { state } = await import('../state.js');
const { noteServerDate } = await import('../signed-url.js');
const bell = await import('../components/dock/notifications.js');
const settings = await import('../components/notif-center/settings.js');
const { alertsTile } = await import('../components/management/settings-home.js');
const { initWindowKeyboardShortcuts } = await import('../components/dock/shortcuts.js');

const { cases } = silenceCases;
const NOW = new Date(2026, 11, 28, 20, 0).getTime() / 1000;
const DAY = 86400;
const SDC = 'c'.repeat(16);
const DRIVE = { id: 3, ts: NOW - 99, level: 'error', title: 'Drive sdc: replace soon', group: SDC, link: 'drives' };
Object.assign(DRIVE, { about: 'sdc', week: true });

const w = /** @type {any} */ (globalThis);
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const titles = () => [...document.querySelectorAll('.ncx-card-title')].map((c) => c.firstChild?.textContent?.trim());
const signedIn = (silenced = {}) =>
  (w.kibotoUser = { username: 'sam', role_id: 'superadmin', scopes: ['*'], preferences: { silenced } });

async function open(events, silenced = {}) {
  signedIn(silenced);
  answers['/api/notifications/notifications/me/news'] = { items: [], silenced };
  state.latestStats = { events };
  document.body.innerHTML = `<button id="page">page</button>
    <div id="os-dock"><button class="dock-notif-btn"><span id="dock-notif-badge"></span></button></div>
    <div id="notif-center-panel" style="display:none"><div id="notif-center-list"></div></div>`;
  bell.followReader(w.kibotoUser);
  w.toggleNotificationCenter();
  await vi.waitFor(() => expect($('#notif-center-list').childElementCount).toBeGreaterThan(0));
  await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW * 1000);
  vi.clearAllMocks();
  localStorage.clear();
  document.body.className = '';
  bell.closeNotificationCenter();
  bell.resetCheckedEventsState();
  noteServerDate(new Date(NOW * 1000).toUTCString());
  for (const k of Object.keys(answers)) delete answers[k];
});
afterEach(() => {
  vi.useRealTimers();
  delete w.kibotoUser;
});

describe('what a silence includes', () => {
  it.each(cases)('$name', (c) => {
    const at = NOW - c.made + 0.4;
    const silence = { at, until: c.length ? at + c.length : 0, rank: c.rank, week: Boolean(c.week) };
    signedIn({ g: silence });
    const e = { id: 1, group: 'g', level: c.level, ts: c.reported === null ? undefined : NOW - c.reported };
    expect(bell.hiddenFromBell(e)).toBe(c.silent);
  });

  it('is judged by the server’s clock: a phone whose own is ten minutes behind silences too', () => {
    signedIn({ g: { at: NOW, until: NOW + DAY, rank: 2, week: false } });
    vi.setSystemTime((NOW - 600) * 1000);
    noteServerDate(new Date(NOW * 1000).toUTCString());
    expect(bell.hiddenFromBell({ group: 'g', level: 'error', ts: NOW - 60 })).toBe(true);
  });

  it('an old, worse report goes with the card; the same reported again is back, and counted', async () => {
    const old = { ...DRIVE, id: 2, ts: NOW - 7200, level: 'critical', title: 'Drive sdc: replace now' };
    const silenced = { [SDC]: { at: NOW - 60, until: NOW + DAY, rank: 2, week: true, title: 'x', text: {} } };
    await open([DRIVE, old], silenced);
    expect(titles()).toEqual([]);
    expect($('#dock-notif-badge').textContent).toBe('');
    state.latestStats = { events: [{ ...old, id: 4, ts: NOW - 5 }, DRIVE, old] };
    bell.updateNotificationBadge();
    await bell.renderNotificationCenter();
    expect(titles()).toEqual(['Drive sdc: replace now']);
    expect($('#dock-notif-badge').textContent).toBe('1');
  });

  it('is not on the Alerts tile of Settings', () => {
    signedIn({ [SDC]: { at: NOW - 60, until: 0, rank: 2, week: true } });
    const other = { id: 9, ts: NOW - 50, level: 'warning', title: 'Jellyfin keeps restarting', group: 'j' };
    expect(alertsTile([DRIVE, other], NOW)).toMatchObject({ warn: true, big: '1 alert this week' });
    expect(alertsTile([DRIVE], NOW)).toMatchObject({ big: 'Nothing new this week' });
    signedIn();
    expect(alertsTile([DRIVE, other], NOW).big).toBe('2 alerts this week');
  });
});

describe('the menu', () => {
  it('has the focus after a press on its heading: Esc closes it alone, the arrows go on', async () => {
    initWindowKeyboardShortcuts();
    await open([DRIVE]);
    const press = (key) =>
      document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
    const more = () => $('.ncx-more');
    more().click();
    const menu = $('.ncx-menu');
    expect(menu.tabIndex).toBe(-1);
    expect(document.getElementById(menu.getAttribute('aria-describedby') || '')?.textContent).toBe(
      'Only for sdc. If it gets worse, you still hear of it.'
    );
    menu.focus(); // where a browser puts it after a press on words inside it
    press('ArrowUp');
    expect(/** @type {HTMLElement} */ (document.activeElement).dataset.span).toBe('ever');
    menu.focus();
    press('ArrowDown');
    expect(/** @type {HTMLElement} */ (document.activeElement).dataset.span).toBe('day');
    menu.focus();
    press('Escape');
    expect($('.ncx-menu')).toBeNull();
    expect($('#notif-center-panel').style.display).toBe('flex');
    expect(document.activeElement).toBe(more());
  });

  it('a full list is said, with the way to it', async () => {
    await open([DRIVE]);
    vi.mocked(api.put).mockRejectedValueOnce(Object.assign(new Error('60 …'), { status: 409 }));
    $('.ncx-more').click();
    $('.ncx-mi[data-span="day"]').click();
    await vi.waitFor(() => expect(actionToast).toHaveBeenCalled());
    const [words, button, act, , type] = actionToast.mock.calls[0];
    expect(words).toContain('list of silenced alerts is full');
    expect([button, type]).toEqual(['Open the list', 'error']);
    expect(toast).not.toHaveBeenCalled();
    expect(titles()).toEqual(['Drive sdc: replace soon']);
    Element.prototype.scrollIntoView = vi.fn();
    await act();
    expect($('#notif-center-panel').style.display).toBe('none');
    expect(document.activeElement).toBe($('#ncs-sil-h'));
  });
});

describe('Change', () => {
  /** Opens the settings at the list; `meanwhile` happens while the cards are being read. */
  async function change(meanwhile) {
    document.body.innerHTML = '<button id="page">page</button>';
    signedIn();
    const shown = vi.fn();
    Element.prototype.scrollIntoView = shown;
    let ready = (_v) => {};
    answers['/api/notifications/notifications/me/silenced'] = () => new Promise((r) => (ready = r));
    const opened = settings.openNotifSettings('silenced');
    await vi.waitFor(() => expect($('#ncs-sil-h')).not.toBeNull());
    const back = $('#notif-settings-window [data-ncs="back"], .ncs [data-ncs="back"]');
    back.focus(); // the window's own, on its first button
    shown.mockClear();
    meanwhile(back);
    ready({ items: [] });
    await opened;
    return { back, shown };
  }

  it('ends at the list although the window put the focus on its Back button', async () => {
    const { shown } = await change(() => {});
    expect(document.activeElement).toBe($('#ncs-sil-h'));
    expect(shown).toHaveBeenCalled();
  });

  it('finds the list again when the page was drawn anew meanwhile', async () => {
    await change(
      () => ($('.ncs-silenced').outerHTML = '<section class="ncs-silenced"><h3 id="ncs-sil-h" tabindex="-1">')
    );
    expect(document.activeElement).toBe($('#ncs-sil-h'));
  });

  it.each(['keydown', 'pointerdown', 'wheel', 'touchmove'])('leaves a person where they went: %s', async (kind) => {
    const { back, shown } = await change((el) => el.dispatchEvent(new Event(kind, { bubbles: true })));
    expect(document.activeElement).toBe(back);
    expect(shown).not.toHaveBeenCalled();
  });

  it('stops listening for that, also when opening fails', async () => {
    const added = vi.spyOn(document, 'addEventListener');
    const removed = vi.spyOn(document, 'removeEventListener');
    const wheels = (/** @type {any} */ spy) => spy.mock.calls.filter(([kind]) => kind === 'wheel').length;
    await change(() => {});
    expect([wheels(added), wheels(removed)]).toEqual([1, 1]);
    const failing = vi.spyOn(DOMTokenList.prototype, 'remove').mockImplementation(() => {
      throw new Error('no window');
    });
    await expect(settings.openNotifSettings('silenced')).rejects.toThrow('no window');
    failing.mockRestore();
    expect([wheels(added), wheels(removed)]).toEqual([2, 2]);
    added.mockRestore();
    removed.mockRestore();
  });
});
