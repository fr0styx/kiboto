/** notifui-2: the ••• of a notification silences that alert about that one thing, for the person alone:
 *  its menu says which, a week at most for the serious ones; a silenced card is counted nowhere, a worse
 *  one shows; the row at the end and Silenced for me lead back. Time is frozen. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const answers = {};
const SILENCED = '/api/notifications/notifications/me/silenced';
vi.mock('../api.js', async (orig) => {
  const api = {
    get: vi.fn(async (path) => {
      if (path in answers) return answers[path];
      throw new Error('not here');
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({ changed: 1 })),
    delete: vi.fn(async () => ({ silenced: {} })),
  };
  return { ...(await orig()), api, default: api };
});
const toast = vi.fn();
vi.mock('../toast.js', () => ({ showToast: (...a) => toast(...a), showDangerConfirm: vi.fn() }));
vi.mock('../components/push-card.js', () => ({ renderPushCard: vi.fn() }));

const { api } = await import('../api.js');
const { state } = await import('../state.js');
const bell = await import('../components/dock/notifications.js');
const settings = await import('../components/notif-center/settings.js');
const { sentences, silenceOf } = await import('../components/notif-center/silence.js');
const { initWindowKeyboardShortcuts } = await import('../components/dock/shortcuts.js');

const NOW = new Date(2026, 11, 28, 20, 0).getTime() / 1000;
const DAY = 86400;
const [HOT, JELLY, SDC, MINE] = ['a', 'b', 'c', 'd'].map((c) => c.repeat(16));
const CPU = { id: 1, ts: NOW - 60, level: 'critical', title: 'The processor got hot', group: HOT, link: 'hardware' };
const APP = { id: 2, ts: NOW - 90, level: 'warning', title: 'Jellyfin keeps restarting', group: JELLY, link: 'apps' };
APP.about = 'Jellyfin';
const DRIVE = { id: 3, ts: NOW - 99, level: 'error', title: 'Drive sdc: replace soon', group: SDC, link: 'drives' };
Object.assign(DRIVE, { about: 'sdc', week: true });
const FILES = { id: 'me-1', ts: NOW - 30, level: 'info', title: 'Files received', message: 'A file came in.' };
Object.assign(FILES, { group: MINE, about: 'Scans', link: 'files', details: { alert: 'files_upload' } });

const w = /** @type {any} */ (globalThis);
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const $$ = (sel) => /** @type {HTMLElement[]} */ ([...document.querySelectorAll(sel)]);
const flush = () => new Promise((r) => setTimeout(r, 0));
const titles = () => $$('.ncx-card-title').map((c) => c.firstChild?.textContent?.trim());
const menu = () => $('#notif-center-panel .ncx-menu');
const items = () => $$('.ncx-mi').map((b) => b.dataset.span);
const more = (group) => $(`.ncx-more[data-key="${group}"]`);
const key = (k) =>
  document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
const silence = (until, more = {}) => ({ at: NOW, until, rank: 1, week: false, title: 'x', text: {}, ...more });

async function open(events, { preferences = {}, news = [], signins = null, phone = false, user = {} } = {}) {
  document.body.className = phone ? 'phone-shell' : '';
  w.kibotoUser = { username: 'sam', role_id: 'superadmin', scopes: ['*'], preferences, ...user };
  answers['/api/notifications/notifications/me/news'] = { items: news, signins, silenced: preferences.silenced || {} };
  state.latestStats = { events };
  document.body.innerHTML = `<p id="page">page</p>
    <div id="os-dock"><button class="dock-notif-btn"><span id="dock-notif-badge"></span></button></div>
    <div id="notif-center-panel" style="display:none"><div id="notif-center-list"></div></div>`;
  bell.followReader(w.kibotoUser);
  w.toggleNotificationCenter();
  await vi.waitFor(() => expect($('#notif-center-list').childElementCount).toBeGreaterThan(0));
  await flush();
  await flush();
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW * 1000);
  vi.clearAllMocks();
  localStorage.clear();
  bell.closeNotificationCenter();
  bell.resetCheckedEventsState();
  for (const k of Object.keys(answers)) delete answers[k];
});
afterEach(() => {
  vi.useRealTimers();
  delete w.kibotoUser;
});

describe('the ••• of a card', () => {
  it('says which alert it silences, and offers a day, a week or until it is turned back on', async () => {
    await open([CPU, APP]);
    expect(more(JELLY).getAttribute('aria-label')).toBe('Silence “Jellyfin keeps restarting”');
    more(JELLY).click();
    expect(menu().getAttribute('role')).toBe('menu');
    expect(menu().textContent).toContain('Only for Jellyfin. If it gets worse, you still hear of it.');
    expect(items()).toEqual(['day', 'week', 'ever']);
    expect(more(JELLY).getAttribute('aria-expanded')).toBe('true');
    more(HOT).click(); // another card's: one menu at a time
    expect($$('.ncx-menu')).toHaveLength(1);
    expect(menu().textContent).toContain('Every time it happens.');
    expect(menu().textContent).not.toContain('If it gets worse'); // critical: nothing is worse
    more(HOT).click(); // its own again closes it
    expect(menu()).toBeNull();
    await open([{ ...APP, about: '', exact: true }]);
    more(JELLY).click();
    expect(menu().textContent).toContain('Only with exactly these words.');
  });

  it('puts sentences in a row: no space after a Chinese full stop, nothing for none', () => {
    expect(sentences('Only for sdd.', '', 'You hear of it.')).toBe('Only for sdd. You hear of it.');
    expect(sentences('仅限 sdd。', '仍会通知你。')).toBe('仅限 sdd。仍会通知你。');
    expect(sentences('', '')).toBe('');
  });

  it('silences for the time picked: the card goes, every number agrees and the row at the end names it', async () => {
    await open([CPU, APP]);
    expect($('#dock-notif-badge').textContent).toBe('2');
    vi.mocked(api.put).mockResolvedValueOnce({ silenced: { [JELLY]: silence(0, { title: APP.title }) } });
    more(JELLY).click();
    $('.ncx-mi[data-span="ever"]').click();
    await vi.waitFor(() => expect(titles()).toEqual(['The processor got hot']));
    expect(api.put).toHaveBeenCalledWith(`${SILENCED}/${JELLY}`, { span: 'ever' });
    expect($('.ncx-pill').textContent).toBe('Needs you: 1');
    expect($('#dock-notif-badge').textContent).toBe('1');
    expect(bell.bellCards()).toHaveLength(1);
    expect($('.ncx-silenced').textContent).toContain('Jellyfin keeps restarting · Until I turn it back on');
    expect($('#notif-center-panel').contains(document.activeElement)).toBe(true);
  });

  it('a failing drive: a week at most, and the menu says so', async () => {
    await open([DRIVE]);
    more(SDC).click();
    const ever = $('.ncx-mi[data-span="ever"]');
    expect(ever.getAttribute('aria-disabled')).toBe('true');
    expect(ever.textContent).toContain('A week at most for a failing drive');
    expect($('.ncx-mi[data-span="week"]').textContent).toContain('Not counted, no push');
    ever.click();
    expect(menu()).not.toBeNull(); // nothing happens, the reason stays readable
    expect(api.put).not.toHaveBeenCalled();
    $('.ncx-mi[data-span="week"]').click();
    expect(api.put).toHaveBeenCalledWith(`${SILENCED}/${SDC}`, { span: 'week' });
  });

  it('works by the keyboard: arrows, Home and End; Esc closes the menu and not the panel', async () => {
    initWindowKeyboardShortcuts();
    await open([APP]);
    more(JELLY).focus();
    more(JELLY).click();
    const at = () => /** @type {HTMLElement} */ (document.activeElement).dataset.span;
    expect(at()).toBe('day');
    key('ArrowUp');
    expect(at()).toBe('ever');
    key('ArrowDown');
    expect(at()).toBe('day');
    key('End');
    expect(at()).toBe('ever');
    key('Home');
    expect(at()).toBe('day');
    key('Escape');
    expect(menu()).toBeNull();
    expect($('#notif-center-panel').style.display).toBe('flex');
    expect(document.activeElement).toBe(more(JELLY));
    more(JELLY).click();
    $('.ncx-head').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
    expect(menu()).toBeNull(); // a press beside it
  });

  it('stays open and marked when the panel is drawn again, and closes when its card went', async () => {
    await open([APP]);
    more(JELLY).click();
    state.latestStats = { events: [CPU, APP] };
    await bell.renderNotificationCenter();
    expect(menu()).not.toBeNull();
    expect(more(JELLY).getAttribute('aria-expanded')).toBe('true');
    state.latestStats = { events: [CPU] };
    await bell.renderNotificationCenter();
    expect(menu()).toBeNull();
  });

  it('what could not be saved is said, and the card stays', async () => {
    await open([APP]);
    vi.mocked(api.put).mockRejectedValueOnce(new Error('offline'));
    more(JELLY).click();
    $('.ncx-mi[data-span="day"]').click();
    await vi.waitFor(() => expect(toast).toHaveBeenCalledWith('That could not be saved. Try again.', 'error'));
    expect(titles()).toEqual(['Jellyfin keeps restarting']);
  });
});

describe('what is silenced', () => {
  it('comes through when it gets worse, and by itself when its time is over', async () => {
    const until = NOW + DAY;
    await open([CPU, APP], {
      preferences: { silenced: { [HOT]: silence(until, { rank: 2, at: NOW - 3600 }), [JELLY]: silence(until) } },
    });
    expect(titles()).toEqual(['The processor got hot']); // silenced as an error, critical now
    vi.setSystemTime((until + 1) * 1000);
    bell.updateNotificationBadge();
    await bell.renderNotificationCenter();
    expect(titles()).toEqual(['The processor got hot', 'Jellyfin keeps restarting']);
    expect($('.ncx-silenced')).toBeNull();
    await open([CPU], { preferences: { silenced: { [HOT]: silence(0, { rank: 3 }) } } });
    expect(titles()).toEqual([]);
  });

  it('on another device goes here with the next look at the account', async () => {
    await open([APP]);
    answers['/api/notifications/notifications/me/news'] = { items: [], silenced: { [JELLY]: silence(0) } };
    await bell.loadMyNews(true);
    await vi.waitFor(() => expect(titles()).toEqual([]));
    expect($('#dock-notif-badge').textContent).toBe('');
  });

  it('is named with how many more, and Change opens where it is turned back on', async () => {
    const two = { [JELLY]: silence(NOW + DAY, { title: 'Jellyfin', at: NOW }), [HOT]: silence(0, { at: NOW - 5 }) };
    await open([], { preferences: { silenced: two } });
    expect($('.ncx-silenced').textContent).toContain('Jellyfin and 1 more');
    answers[SILENCED] = {
      items: [
        { ...two[JELLY], group: JELLY, about: 'Jellyfin', since: 12 },
        { ...silence(NOW + 3600), group: 'signin.device', since: null, week: true },
      ],
    };
    const shown = vi.fn();
    Element.prototype.scrollIntoView = shown;
    $('[data-ncx="silenced"]').click();
    await vi.waitFor(() => expect($$('.ncs-sil')).toHaveLength(2));
    // again once the list and the cards above it are there: they had moved it out of sight
    await vi.waitFor(() => expect(shown.mock.calls.length).toBeGreaterThan(1));
    expect(document.activeElement).toBe($('#ncs-sil-h'));
    expect($('.ncs-sil').textContent).toContain('Only for Jellyfin · Since then: 12');
    expect($$('.ncs-sil')[1].textContent).toContain('New devices on your account');
    expect($$('.ncs-sil-until')[1].textContent).toMatch(/^Until 0?9:00/);
    answers[SILENCED] = { items: [] };
    $('[data-ncs-again]').click();
    await vi.waitFor(() => expect($('.ncs-silenced').textContent).toContain('Nothing is silenced.'));
    expect(api.delete).toHaveBeenCalledWith(`${SILENCED}/${JELLY}`);
    expect(w.kibotoUser.preferences.silenced).toEqual({});
    delete answers[SILENCED];
    await settings.drawSilenced($('#ncs-alerts'));
    expect($('.ncs-silenced').textContent).toContain('The list could not be read.');
  });

  it('saving the other choices never writes the silences', async () => {
    await open([APP], { preferences: { silenced: { [HOT]: silence(0) } } });
    $('[data-ncx="quiet-hours"]').click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(Object.keys(vi.mocked(api.put).mock.calls[0][1])).toEqual(['notif']);
    expect(w.kibotoUser.preferences.silenced[HOT]).toBeTruthy();
  });
});

describe('a person’s own', () => {
  it('news about files that came in: silenced, it is read and stays under Earlier', async () => {
    const kid = { role_id: 'kid', scopes: ['shares:read'] };
    await open([], { news: [structuredClone(FILES)], user: kid });
    more(MINE).click();
    expect(menu().textContent).toContain('Only for Scans.');
    expect(menu().textContent).toContain('Still under Earlier.');
    expect(menu().textContent).not.toContain('gets worse');
    vi.mocked(api.put).mockResolvedValueOnce({
      silenced: { [MINE]: silence(0, { rank: 0, title: 'Files received' }) },
    });
    $('.ncx-mi[data-span="ever"]').click();
    await vi.waitFor(() => expect(titles()).toEqual([]));
    expect($('.ncx-grp').textContent).toContain('Files');
  });

  it('a shared folder and an invitation come once: no •••, nor has what the server did not group', () => {
    for (const alert of ['files_shared', 'calendar_invite'])
      expect(silenceOf({ ...FILES, mine: true, details: { alert } }, null, 't')).toBeNull();
    expect(silenceOf({ id: 1, title: 't' }, null, 't')).toBeNull();
  });

  it('strange sign-in: every new device of the account, a week at most, and it is not counted', async () => {
    const device = { key: 's:1', ts: NOW - 50, device: 'Firefox on Linux', address: '192.0.2.7', outside: true };
    await open([], { signins: { new_devices: [{ ...device, session: '' }], wrong_passwords: null } });
    await vi.waitFor(() => expect($$('.ncx-card')).toHaveLength(1));
    expect($('#dock-notif-badge').textContent).toBe('1');
    $('.ncx-more').click();
    expect(menu().textContent).toContain('Silence “New devices on your account”');
    expect($('.ncx-mi[data-span="ever"]').getAttribute('aria-disabled')).toBe('true');
    const until = NOW + 7 * DAY;
    vi.mocked(api.put).mockResolvedValueOnce({
      silenced: { 'signin.device': silence(until, { rank: 0, week: true }) },
    });
    $('.ncx-mi[data-span="week"]').click();
    await vi.waitFor(() => expect($$('.ncx-card')).toHaveLength(0));
    expect(api.put).toHaveBeenCalledWith(`${SILENCED}/signin.device`, { span: 'week' });
    expect($('#dock-notif-badge').textContent).toBe('');
    expect($('.ncx-silenced').textContent).toContain('New devices on your account');
  });
});

describe('a helper', () => {
  it('is offered nothing the server would refuse them: no •••, no list', async () => {
    await open([APP], { user: { role_id: 'helper', scopes: ['system:read'] } });
    expect($$('.ncx-card')).toHaveLength(1);
    expect($$('.ncx-more')).toHaveLength(0);
    document.body.insertAdjacentHTML('beforeend', '<div id="box"></div>');
    await settings.drawForMe($('#box'));
    expect($('#box .ncs-g-table')).not.toBeNull();
    expect($('#box .ncs-silenced')).toBeNull();
  });
});

describe('on a phone', () => {
  it('the menu is a sheet with an hour too, by the ••• or the swipe, and Back closes it first', async () => {
    await open([APP], { phone: true });
    expect($('.ncx-swipe').textContent.replace(/\s+/g, ' ').trim()).toMatch(/^Silence ?Done$/);
    $('.ncx-swipe [data-ncx-act="silence"]').click();
    expect($('.ncx-menu-host').classList.contains('is-sheet')).toBe(true);
    expect(items()).toEqual(['hour', 'day', 'week', 'ever']);
    const panel = /** @type {any} */ ($('#notif-center-panel'));
    expect(panel.pageBack()).toBe(true);
    expect(menu()).toBeNull();
    expect(panel.pageBack()).toBe(false);
    more(JELLY).click();
    $('.ncx-menu-host').click(); // beside the sheet
    expect(menu()).toBeNull();
    more(JELLY).click();
    bell.closeNotificationCenter(); // the menu goes with the panel
    expect(menu()).toBeNull();
  });
});
