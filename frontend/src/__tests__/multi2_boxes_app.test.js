// multi-2 (ADR 0030): the Boxes window (components/boxes/boxes-app.js), read-only. The server says what each
// box showed and when; the window draws it, greys a box that is away, and offers no action.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), request: vi.fn() },
  ApiError: class extends Error {},
}));

const { api } = await import('../api.js');
const X = await import('../components/boxes/boxes-app.js');

const flush = async (n = 6) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const NOW = 1797828000;
const OVERVIEW = {
  manage_v: 1,
  name: 'cellar',
  version: '2.2.0',
  uptime: 90000,
  now: { cpu_pct: 12.5, cpu_temp: 47, mem_pct: 41 },
  pools: [{ name: 'tank', state: 'HEALTHY', size: 4000, used: 1000 }],
  drives: [
    { name: 'sda', bay: 3, m2: false, model: 'WDC WD40EFRX', verdict: 'ok', temp: 38, asleep: false },
    { name: 'sdb', bay: 1, m2: false, model: '', verdict: 'soon_replace', temp: null, asleep: true },
    { name: 'nvme0n1', bay: 1, m2: true, model: '', verdict: 'unknown', temp: 40, asleep: false },
  ],
  apps: [
    { name: 'immich', state: 'running', update: true },
    { name: 'paperless', state: 'exited', update: false },
  ],
  machines: [{ name: 'Windows', kind: 'vm', os: 'windows', state: 'running' }],
  kiboto_update: { waiting: true, latest: '2.2.1' },
  backups: [{ name: 'Cloud', last_backup: NOW - 3600, last_result: 'ok' }],
  ha_role: 'first',
  addresses: ['https://cellar.example.ts.net'],
  unread: [],
};
const ALERTS = {
  ok: false,
  items: [
    { id: 'drive:sdb', level: 'warning', kind: 'drive_warning', subject: 'sdb', acked: 0 },
    { id: 'pool:tank:damaged', level: 'critical', kind: 'damaged_files', subject: 'tank', detail: '1' },
    { id: 'x', level: 'info', kind: 'timezone_unset' },
  ],
};
const CELLAR = {
  id: 'eeeeeeeeeeeeeeee',
  name: 'cellar',
  state: 'ok',
  at: NOW - 20,
  checked_at: NOW - 20,
  version: '2.2.0',
  overview: OVERVIEW,
  alerts: ALERTS,
};
const THIS = {
  id: '1111111111111111',
  state: 'ok',
  overview: { ...OVERVIEW, name: 'attic', apps: [], machines: [], kiboto_update: { waiting: false } },
  alerts: { ok: true, items: [] },
};
const LIST = { enabled: true, this: THIS, boxes: [CELLAR] };

beforeEach(() => {
  vi.spyOn(Date, 'now').mockReturnValue(NOW * 1000);
});

afterEach(() => {
  /** @type {HTMLButtonElement | null} */ (document.querySelector('#boxes-dialog [data-bxv-close]'))?.click();
  document.querySelector('#boxes-dialog')?.remove();
  vi.clearAllMocks();
  vi.mocked(Date.now).mockRestore();
});

describe('the words', () => {
  it('gives each box a light in words, never colour alone', () => {
    expect(X.light(CELLAR)).toEqual({ tone: 'crit', word: 'Urgent' });
    expect(X.light({ state: 'ok', alerts: { items: [ALERTS.items[0]] } })).toEqual({
      tone: 'warn',
      word: 'Needs a look',
    });
    expect(X.light({ state: 'ok', alerts: { items: [] } })).toEqual({ tone: 'ok', word: 'All good' });
    expect(X.light({ state: 'away', away_since: NOW - 3600 }).word).toMatch(/^Away since /);
    expect(X.light({ state: 'away' }).tone).toBe('warn');
    expect(X.light({ state: 'not_watched' }).word).toBe('Doesn’t show its health here');
    expect(X.light({ state: 'off' }).word).toBe('No longer allows this');
    expect(X.light({ state: 'old', name: 'cellar' }).word).toBe('Update cellar to see it here');
    expect(X.light({ state: 'clock' }).word).toContain('agree on the time');
    expect(X.light({ state: 'busy' }).word).toContain('Busy');
    expect(X.light({}).word).toBe('Not asked yet');
    expect(X.light({ state: 'refused' }).word).toBe('Can’t be reached');
  });

  it('adds up the room and words states, verdicts and alerts', () => {
    expect(X.room(OVERVIEW)).toEqual({ used: 1000, size: 4000 });
    expect(X.room({ storage: [{ total: 10, used: 4 }] })).toEqual({ used: 4, size: 10 });
    expect(X.room(undefined)).toEqual({ used: 0, size: 0 });
    expect(X.stateWord('running')).toBe('Running');
    expect(X.stateWord('exited')).toBe('Stopped');
    expect(X.stateWord('paused')).toBe('Paused');
    expect(X.stateWord('restarting')).toBe('restarting');
    expect(X.verdictWord('soon_replace')).toBe('Replace soon');
    expect(X.verdictWord('nonsense')).toBe('Not read yet');
    expect(X.alertText(ALERTS.items[0])).toBe('Drive sdb');
    expect(X.alertText(ALERTS.items[1])).toBe('Storage tank'); // a bare count says nothing alone
    expect(X.alertText({ kind: 'on_battery' })).toBe('Power');
    expect(X.alertText({ kind: 'backup_overdue', subject: 'Cloud', detail: 'Two days late' })).toBe(
      'Backup Cloud: Two days late'
    );
    expect(X.alertText({ kind: 'something_new', subject: 'x' })).toBe('x');
    expect(X.looks(CELLAR).map((i) => i.id)).toEqual(['drive:sdb', 'pool:tank:damaged']);
  });
});

describe('the window', () => {
  it('lists this box first, then the others as cards with no buttons inside, and offers no action', async () => {
    api.get.mockResolvedValue(LIST);
    const dlg = await X.openBoxes();
    const cards = [...dlg.querySelectorAll('.bxv-card')];
    expect(cards.map((c) => c.querySelector('.bxv-name')?.textContent)).toEqual(['attic', 'cellar']);
    expect(cards[0].textContent).toContain('This box');
    expect(cards[1].textContent).toContain('Urgent');
    expect(cards[1].textContent).toContain('Update waiting');
    expect(cards[1].textContent).toContain('2 alerts');
    expect(cards.every((c) => c.tagName === 'BUTTON' && !c.querySelector('button'))).toBe(true);
    expect(dlg.querySelector('meter')?.getAttribute('max')).toBe('4000');
    expect(api.post).not.toHaveBeenCalled();
    expect(api.get).toHaveBeenCalledWith('/api/boxes');
  });

  it('draws the storage bar green until the box is nearly full, the views as one row and a footer bar', async () => {
    // boxlook-1: the warning colour from 90 % on, the shared "storage full" mark
    expect(String(X.roomHtml(1000, 4000))).not.toContain('is-full');
    expect(String(X.roomHtml(3599, 4000))).not.toContain('is-full');
    expect(String(X.roomHtml(3600, 4000))).toContain('bxv-meter is-full');
    expect(String(X.roomHtml(0, 0))).not.toContain('is-full');
    api.get.mockImplementation((url) => Promise.resolve(url === '/api/boxes' ? LIST : CELLAR));
    const dlg = await X.openBoxes();
    expect(dlg.querySelectorAll('.bxv-views [role="tab"]').length).toBe(3);
    expect(dlg.querySelector('.bxv-foot [data-bxv-close]')).not.toBeNull();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-bxv-open="${CELLAR.id}"]`)).click();
    await flush();
    const back = dlg.querySelector('[data-bxv-back]');
    expect(back?.classList.contains('is-ghost')).toBe(true);
    expect(back?.querySelector('svg[aria-hidden="true"] path')).not.toBeNull(); // the chevron
    expect(back?.textContent?.trim()).toBe('All boxes');
  });

  it('opens a box on its Health page and moves through its tabs, asking only GETs', async () => {
    api.get.mockImplementation((url) => Promise.resolve(url === '/api/boxes' ? LIST : CELLAR));
    const dlg = await X.openBoxes();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-bxv-open="${CELLAR.id}"]`)).click();
    await flush();
    expect(api.get).toHaveBeenCalledWith(`/api/boxes/${CELLAR.id}`);
    expect(document.activeElement?.hasAttribute('data-bxv-back')).toBe(true);
    const text = dlg.textContent || '';
    expect(text).toContain('Bay 3');
    expect(text).toContain('WDC WD40EFRX');
    expect(text).toContain('Asleep');
    expect(text).toContain('M.2 slot 1');
    expect(text).toContain('Replace soon');
    expect(text).toContain('Processor 13 %');
    expect(text).toContain('The first box of a standby pair');
    expect(text).toContain('Cloud');
    expect(dlg.querySelectorAll('[role="tab"]').length).toBe(5);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="apps"]')).click();
    expect(dlg.textContent).toContain('immich');
    expect(dlg.textContent).toContain('Stopped');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="machines"]')).click();
    expect(dlg.textContent).toContain('Windows');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="updates"]')).click();
    expect(dlg.textContent).toContain('Kiboto 2.2.1 is ready to install.');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="alerts"]')).click();
    expect(dlg.textContent).toContain('Storage tank');
    expect(dlg.textContent).toContain('Deal with it on cellar itself.');
    expect(dlg.querySelector('[data-bxv-tab="alerts"]')?.getAttribute('aria-selected')).toBe('true');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-back]')).click();
    expect(dlg.querySelectorAll('.bxv-card').length).toBe(2);
    expect(api.post).not.toHaveBeenCalled();
  });

  it('opens this box from the list without asking the server for it as another box', async () => {
    api.get.mockResolvedValue(LIST);
    const dlg = await X.openBoxes();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-bxv-open="${THIS.id}"]`)).click();
    await flush();
    expect(api.get).not.toHaveBeenCalledWith(`/api/boxes/${THIS.id}`);
    expect(dlg.querySelector('.bxv-page-name')?.textContent).toBe('attic');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="apps"]')).click();
    expect(dlg.textContent).toContain('No apps.');
    expect(document.activeElement?.getAttribute('data-bxv-tab')).toBe('apps');
  });

  it('shows All alerts and All updates with their box', async () => {
    api.get.mockResolvedValue(LIST);
    const dlg = await X.openBoxes();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-view="alerts"]')).click();
    expect(dlg.querySelectorAll('.bxv-row').length).toBe(2);
    expect(dlg.textContent).toContain('cellar · Drive sdb');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-view="updates"]')).click();
    expect(dlg.textContent).toContain('cellar · Kiboto 2.2.1 is ready to install.');
    expect(dlg.textContent).toContain('immich');
    expect(String(X.allAlertsHtml({ this: THIS, boxes: [] }))).toContain('Nothing needs a look.');
    expect(String(X.allUpdatesHtml({ this: THIS, boxes: [] }))).toContain('No updates waiting.');
  });

  it('greys a box that is away and tells what to do for one that does not show its health', async () => {
    const away = { ...CELLAR, state: 'away', away_since: NOW - 4000 };
    const hidden = { id: 'ffffffffffffffff', name: 'shed', state: 'not_watched' };
    api.get.mockResolvedValue({ ...LIST, boxes: [away, hidden] });
    const dlg = await X.openBoxes();
    expect(dlg.querySelector(`[data-bxv-open="${CELLAR.id}"]`)?.classList.contains('is-away')).toBe(true);
    api.get.mockImplementation((url) =>
      Promise.resolve(url === '/api/boxes' ? { ...LIST, boxes: [away, hidden] } : hidden)
    );
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-open="ffffffffffffffff"]')).click();
    await flush();
    expect(dlg.textContent).toContain('tick Show its health there for this box');
    expect(dlg.querySelectorAll('[role="tab"]').length).toBe(0);
  });

  it('leaves out Apps and Machines when the server sent none for this person', () => {
    const card = { ...CELLAR, overview: { ...OVERVIEW, apps: undefined, machines: undefined } };
    expect(X.tabsOf(card)).toEqual(['health', 'updates', 'alerts']);
    expect(String(X.pageHtml(card, 'apps'))).toContain('aria-selected="true" data-bxv-tab="health"');
  });

  it('says when Manage several boxes is off and leads to Away from home', async () => {
    api.get.mockResolvedValue({ enabled: false, this: null, boxes: [] });
    const dlg = await X.openBoxes();
    expect(dlg.textContent).toContain('Manage several boxes is off on this box.');
    expect(dlg.querySelector('.bxv-card')).toBeNull();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-settings]')).click();
    expect(window.location.hash).toBe('#/away');
    expect(document.querySelector('#boxes-dialog')).toBeNull();
    window.location.hash = '';
  });

  it('says when no other box is linked yet, and when the list could not be read', async () => {
    api.get.mockResolvedValue({ enabled: true, this: THIS, boxes: [] });
    const dlg = await X.openBoxes();
    expect(dlg.textContent).toContain('No other box of this household is linked yet.');
    api.get.mockRejectedValue(new Error('offline'));
    const again = await X.openBoxes();
    expect(again.querySelector('.bxv-bad[role="alert"]')?.textContent).toContain('Could not load: offline');
  });

  it('closes with Escape', async () => {
    api.get.mockResolvedValue(LIST);
    const dlg = await X.openBoxes();
    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.querySelector('#boxes-dialog')).toBeNull();
  });
});

describe('where it is opened from', () => {
  it('is a route for those who may see the system, in Start and in the bell', async () => {
    const { ROUTE_SCOPES } = await import('../route-access.js');
    expect(ROUTE_SCOPES.boxes).toEqual(['system:view']);
    const { APPS } = await import('../app-registry.js');
    const entry = APPS.find((a) => a.id === 'boxes');
    expect(entry?.route).toBe('boxes');
    expect(entry?.title()).toBe('Boxes');
    const { eventPlace } = await import('../event-view.js');
    expect(eventPlace({ link: 'boxes' }).route).toBe('boxes');
  });
});
