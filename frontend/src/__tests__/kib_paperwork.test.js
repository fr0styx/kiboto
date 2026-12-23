// later-paperwork, the KibPaperwork boards: Kib's Paperwork view. Bills, receipts, contracts and
// statements with the date and total found, a folder offered inside the shared or own folder (moved only
// when the person chooses), kinds, year and month as filters, totals per month; kids look but don't file;
// a tab of the Kib window only while the person's own switch is on.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = vi.hoisted(() => ({ get: [], post: [], answer: /** @type {any} */ (null), fail: '' }));
vi.mock('../api.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  api: {
    get: vi.fn(async (url) => {
      calls.get.push(url);
      return calls.answer;
    }),
    post: vi.fn(async (url, body) => {
      calls.post.push([url, body]);
      if (calls.fail && url === calls.fail) throw new Error('Folder already exists');
      return { status: 'ok' };
    }),
  },
}));

const m = await import('../components/management/kib-paperwork.js');

const ITEMS = [
  {
    id: 1,
    path: '/mnt/user/Documents/scan/power.pdf',
    name: 'power.pdf',
    kind: 'bill',
    date: '2026-03-14',
    year: '2026',
    amount: 84.2,
    currency: 'EUR',
    sender: 'Green Power',
    category: 'utilities',
    root: '/mnt/user/Documents',
    folder: 'scan',
    changed: 1,
  },
  {
    id: 2,
    path: '/mnt/user/Documents/Paperwork/2026/Insurance/home.pdf',
    name: 'home.pdf',
    kind: 'contract',
    date: '2026-01-02',
    year: '2026',
    amount: null,
    currency: '',
    sender: '',
    category: 'insurance',
    root: '/mnt/user/Documents',
    folder: 'Paperwork/2026/Insurance',
    changed: 1,
  },
];
const ANSWER = {
  on: true,
  may_move: true,
  items: ITEMS,
  months: [{ month: '2026-03', count: 1, totals: [{ currency: 'EUR', amount: 84.2 }] }],
  counts: { bill: 1, statement: 0, contract: 1 },
  years: ['2026'],
};

beforeEach(() => {
  calls.get.length = 0;
  calls.post.length = 0;
  calls.fail = '';
  calls.answer = structuredClone(ANSWER);
  m._resetForTesting();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = { id: 'u1', preferences: { kib: { paperwork: true } } };
});

describe('Kib › Paperwork', () => {
  it('lists each document with its kind, date, total and the folder offered', async () => {
    const pane = Object.assign(document.createElement('div'), { id: m.PANE });
    document.body.appendChild(pane);
    m.bindPaperwork(pane);
    await m.drawPaperwork(pane);
    expect(calls.get).toEqual(['/api/ai/paperwork']);
    const first = /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-id="1"]'));
    expect(first.textContent).toContain('Bills and receipts · Green Power');
    expect(first.textContent).toContain('Suggested: Paperwork › 2026 › Utilities');
    expect(first.querySelector('[data-kpw-move="1"]')).toBeTruthy();
    expect(first.querySelector('.kpw-amount')?.textContent).toMatch(/84[.,]20/);
    // one already in the folder offered says so, with nothing to press
    const filed = /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-id="2"]'));
    expect(filed.textContent).toContain('Filed in Paperwork › 2026 › Insurance');
    expect(filed.querySelector('[data-kpw-move]')).toBeNull();
    expect(pane.querySelector('.kpw-month')?.textContent).toContain('Documents: 1');
    expect(pane.textContent).toContain('Nothing moves until you choose Move there.');
  });

  it('filters by kind, year and month on the server', async () => {
    const pane = Object.assign(document.createElement('div'), { id: m.PANE });
    document.body.appendChild(pane);
    m.bindPaperwork(pane);
    await m.drawPaperwork(pane);
    /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-kind="contract"]')).click();
    await vi.waitFor(() => expect(calls.get.at(-1)).toBe('/api/ai/paperwork?kind=contract'));
    /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-month="2026-03"]')).click();
    await vi.waitFor(() => expect(calls.get.at(-1)).toBe('/api/ai/paperwork?kind=contract&month=2026-03'));
    const year = /** @type {HTMLSelectElement} */ (pane.querySelector('[data-kpw="year"]'));
    year.value = '2026';
    year.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(calls.get.at(-1)).toBe('/api/ai/paperwork?kind=contract&year=2026'));
  });

  it('moves only when the person says so, folder by folder, through Files', async () => {
    const pane = Object.assign(document.createElement('div'), { id: m.PANE });
    document.body.appendChild(pane);
    m.bindPaperwork(pane);
    await m.drawPaperwork(pane);
    expect(calls.post).toEqual([]);
    calls.fail = '/api/mkdir'; // the folders are there already: fine
    /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-move="1"]')).click();
    await vi.waitFor(() => expect(calls.post.at(-1)?.[0]).toBe('/api/fs/transfer'));
    expect(calls.post.map((c) => c[1].path).filter(Boolean)).toEqual([
      '/mnt/user/Documents/Paperwork',
      '/mnt/user/Documents/Paperwork/2026',
      '/mnt/user/Documents/Paperwork/2026/Utilities',
    ]);
    expect(calls.post.at(-1)?.[1]).toEqual({
      sources: ['/mnt/user/Documents/scan/power.pdf'],
      destination_dir: '/mnt/user/Documents/Paperwork/2026/Utilities',
      action: 'move',
      collision_policy: 'keep_both',
    });
    await vi.waitFor(() => expect(pane.querySelector('[data-kpw-id="1"]')?.textContent).toContain('Filed in'));
  });

  it('lets the person change the folder first, and refuses a folder outside', async () => {
    const pane = Object.assign(document.createElement('div'), { id: m.PANE });
    document.body.appendChild(pane);
    m.bindPaperwork(pane);
    await m.drawPaperwork(pane);
    /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-change="1"]')).click();
    const box = /** @type {HTMLInputElement} */ (pane.querySelector('#kpw-to-1'));
    expect(box.value).toBe('Paperwork/2026/Utilities');
    box.value = '../../etc';
    /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-move-to="1"]')).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(calls.post).toEqual([]);
    box.value = ' Energy / 2026 ';
    /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-move-to="1"]')).click();
    await vi.waitFor(() => expect(calls.post.at(-1)?.[1].destination_dir).toBe('/mnt/user/Documents/Energy/2026'));
    /** @type {HTMLElement} */ (pane.querySelector('[data-kpw-change="1"]'))?.click();
  });

  it('kids look but are offered no move', async () => {
    calls.answer = { ...structuredClone(ANSWER), may_move: false };
    const pane = Object.assign(document.createElement('div'), { id: m.PANE });
    await m.drawPaperwork(pane);
    expect(pane.querySelector('[data-kpw-move]')).toBeNull();
    expect(pane.querySelector('[data-kpw-change]')).toBeNull();
    expect(pane.textContent).toContain('In: scan');
    expect(pane.textContent).not.toContain('Nothing moves until');
  });

  it('says when it is off, empty, or could not be read', async () => {
    const pane = document.createElement('div');
    calls.answer = { on: false };
    await m.drawPaperwork(pane);
    expect(pane.textContent).toContain('Paperwork is off');
    calls.answer = { ...structuredClone(ANSWER), items: [], months: [] };
    await m.drawPaperwork(pane);
    expect(pane.textContent).toContain('Kib has not found bills');
    expect(pane.textContent).toContain('No dates found yet.');
    const { api } = await import('../api.js');
    vi.mocked(api.get).mockRejectedValueOnce(new Error('boom'));
    await m.drawPaperwork(pane);
    expect(pane.querySelector('[role="alert"]')?.textContent).toContain('boom');
    expect(await m.drawPaperwork(null)).toBeNull();
  });

  it('words: folders, money, days and months', () => {
    expect(m.cleanFolder('/a//b/')).toBe('a/b');
    expect(m.cleanFolder('a/./b')).toBe('');
    expect(m.cleanFolder('')).toBe('');
    expect(m.suggestedFolder({ year: '', category: 'nope' }, new Date(2026, 5, 1))).toBe('Paperwork/2026/Other');
    expect(m.money(null, 'EUR')).toBe('');
    expect(m.money(12.5, '')).toMatch(/12[.,]50/);
    expect(m.money(3, 'NOTACURRENCY')).toContain('NOTACURRENCY');
    expect(m.dayWords('')).toBe('No date found');
    expect(m.dayWords('2026-03-14')).toMatch(/2026/);
    expect(m.monthWords('2026-03')).toMatch(/2026/);
    expect(m.monthWords('x')).toBe('x');
    expect(m.subjectWord('tax')).toBe('Tax');
  });
});

describe('the tab and the switch', () => {
  function kibWindow() {
    document.body.innerHTML = `<div id="kib-window"><div class="kibw-tabs"></div><div class="kibw-phone-top"><button data-kibw="phone-settings"></button></div><div class="kib-window-body"></div></div>`;
    return /** @type {HTMLElement} */ (document.getElementById('kib-window'));
  }

  it('the tab is there only while the person has it on', () => {
    const win = kibWindow();
    const show = vi.fn();
    expect(m.syncPaperTab(win, show)).toBe(true);
    const tab = /** @type {HTMLElement} */ (win.querySelector('[data-kib-tab="kib-pane-paper"]'));
    expect(tab.textContent).toBe('Paperwork');
    expect(document.getElementById(m.PANE)).toBeTruthy();
    tab.click();
    expect(show).toHaveBeenCalledWith(m.PANE);
    // a phone has no tab row: a button beside the settings opens it, and goes back to the chat when pressed
    const btn = /** @type {HTMLElement} */ (win.querySelector('#kib-phone-paper'));
    expect(btn.nextElementSibling?.getAttribute('data-kibw')).toBe('phone-settings');
    expect(btn.getAttribute('aria-label')).toBe('Paperwork');
    btn.click();
    expect(show).toHaveBeenLastCalledWith(m.PANE);
    btn.setAttribute('aria-pressed', 'true');
    btn.click();
    expect(show).toHaveBeenLastCalledWith('mgmt-pane-ai-chat');
    expect(m.syncPaperTab(win, show)).toBe(true);
    expect(win.querySelectorAll('#kib-phone-paper')).toHaveLength(1);
    tab.setAttribute('aria-selected', 'true');
    /** @type {any} */ (globalThis).kibotoUser.preferences.kib.paperwork = false;
    expect(m.syncPaperTab(win, show)).toBe(false);
    expect(win.querySelector('[data-kib-tab="kib-pane-paper"]')).toBeNull();
    expect(document.getElementById(m.PANE)).toBeNull();
    expect(win.querySelector('#kib-phone-paper')).toBeNull();
    expect(show).toHaveBeenLastCalledWith('mgmt-pane-ai-chat');
  });

  it('the switch in Kib’s settings is off unless turned on, and saves', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { preferences: {} };
    const box = document.createElement('div');
    box.innerHTML = '<div data-kibs-paper></div>';
    const save = vi.fn(async () => ({}));
    const after = vi.fn();
    expect(m.mountPaperSwitch(box, save, after)).toBe(true);
    const input = /** @type {HTMLInputElement} */ (box.querySelector('#kibs-paper'));
    expect(input.checked).toBe(false);
    input.checked = true;
    input.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(after).toHaveBeenCalled());
    expect(save).toHaveBeenCalledWith({ paperwork: true });
    save.mockRejectedValueOnce(new Error('no'));
    input.checked = false;
    input.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(input.checked).toBe(true));
    expect(m.mountPaperSwitch(document.createElement('div'), save)).toBe(false);
  });

  it('clears cached filters and last results on auth:logout', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    const pane = Object.assign(document.createElement('div'), { id: m.PANE });
    document.body.appendChild(pane);
    m.bindPaperwork(pane);
    await m.drawPaperwork(pane);
    /** @type {HTMLButtonElement} */ (pane.querySelector('[data-kpw-kind="bill"]')).click();
    await vi.waitFor(() => expect(calls.get.at(-1)).toBe('/api/ai/paperwork?kind=bill'));
    KibotoEventBus.emit('auth:logout');
    await m.drawPaperwork(pane);
    expect(calls.get.at(-1)).toBe('/api/ai/paperwork');
  });

  it('uses actual returned destination path on keep_both collision', async () => {
    const { api } = await import('../api.js');
    /** @type {any} */ (api.post).mockImplementationOnce(async () => ({ status: 'ok' }));
    /** @type {any} */ (api.post).mockImplementationOnce(async () => ({ status: 'ok' }));
    /** @type {any} */ (api.post).mockImplementationOnce(async () => ({ status: 'ok' }));
    /** @type {any} */ (api.post).mockImplementationOnce(async () => ({
      status: 'ok',
      destinations: {
        '/mnt/user/Documents/scan/power.pdf': '/mnt/user/Documents/Paperwork/2026/Utilities/power (1).pdf',
      },
    }));
    const item = structuredClone(ITEMS[0]);
    const landed = await m.moveTo(item, 'Paperwork/2026/Utilities');
    expect(landed).toBe('/mnt/user/Documents/Paperwork/2026/Utilities/power (1).pdf');
  });
});
