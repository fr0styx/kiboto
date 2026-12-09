// Rights and failures on Settings cards (setui-c): a refusal is a calm sentence, a real failure says
// so with Try again, and no card hides itself on an error; a card someone may read but not change
// draws its controls switched off; Diagnostics for support is drawn for administrators only; turning
// off the app check asks first.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { api, ApiError } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import * as toast from '../toast.js';
import { cardTrouble, lookOnly, refused } from '../components/management/card-state.js';

const here = dirname(fileURLToPath(import.meta.url));
const flush = () => new Promise((r) => setTimeout(r, 10));
const VIEWER = { id: 'v', role_id: 'viewer', scopes: ['system:view', 'hardware:read', 'storage:read'] };
const STORAGE = { id: 's', role_id: 'storage_admin', scopes: ['storage:*', 'shares:*', 'system:view'] };
const ADMIN = { id: 'a', role_id: 'admin', scopes: ['*'] };
const FAMILY = { id: 'f', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write', 'system:view'] };
const as = (user) => KibotoEventBus.emit('session:user', user);
const denied = () => new ApiError('Forbidden', { status: 403 });
const broken = () => new ApiError('The server is busy', { status: 500 });

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
  as(null);
});

describe('cardTrouble', () => {
  it('a refusal is a calm note, shown, with no Try again', () => {
    document.body.innerHTML = '<div id="c" hidden>old</div>';
    const box = /** @type {HTMLElement} */ (document.getElementById('c'));
    const retry = vi.fn();
    cardTrouble(box, denied(), retry, 'Firewall');
    expect(refused(denied())).toBe(true);
    expect(box.hidden).toBe(false);
    expect(box.querySelector('.sec-row').textContent).toBe('Firewall');
    const note = box.querySelector('.state-block');
    expect(note.getAttribute('role')).toBe('note');
    expect(note.textContent).toBe('Only an administrator can see and change this.');
    expect(box.querySelector('[data-try-again]')).toBeNull();
  });

  it('a failure says why, and Try again reads again', () => {
    document.body.innerHTML = '<div id="c"></div>';
    const box = /** @type {HTMLElement} */ (document.getElementById('c'));
    const retry = vi.fn();
    cardTrouble(box, broken(), retry);
    const block = box.querySelector('.state-block');
    expect(block.getAttribute('role')).toBe('alert');
    expect(block.textContent).toContain('This could not be read: The server is busy');
    /** @type {HTMLElement} */ (box.querySelector('[data-try-again]')).click();
    expect(retry).toHaveBeenCalledOnce();
  });
});

describe('cards that hid themselves on any error', () => {
  it('two-step rule: a failed read stays on the page with Try again', async () => {
    document.body.innerHTML = '<div id="sec-advisor-card"></div>';
    const get = vi.spyOn(api, 'get').mockRejectedValueOnce(broken());
    const { renderMfaPolicy } = await import('../components/management/mfa-policy.js');
    await renderMfaPolicy();
    const box = /** @type {HTMLElement} */ (document.getElementById('sec-mfa-policy'));
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain('Require two-step sign-in');
    get.mockResolvedValueOnce({ required_roles: [], roles: [] });
    /** @type {HTMLElement} */ (box.querySelector('[data-try-again]')).click();
    await flush();
    expect(get).toHaveBeenCalledTimes(2);
  });

  it('firewall and the sign-in list say a refusal calmly', async () => {
    document.body.innerHTML = '<div id="sec-advisor-card"></div><section id="firewall-card" hidden></section>';
    vi.spyOn(api, 'get').mockRejectedValue(denied());
    const { renderFirewallCard } = await import('../components/firewall-card.js');
    const { renderLoginChooser } = await import('../components/management/login-chooser.js');
    await renderFirewallCard();
    await renderLoginChooser();
    for (const id of ['firewall-card', 'sec-login-chooser']) {
      const card = /** @type {HTMLElement} */ (document.getElementById(id));
      expect(card.hidden).toBe(false);
      expect(card.querySelector('.state-block.is-readonly')).toBeTruthy();
    }
  });
});

describe('look but not change', () => {
  it('lookOnly switches the controls off for whoever lacks the scope, once', () => {
    document.body.innerHTML = '<div id="m"><button>Save</button><input type="checkbox"></div>';
    const m = /** @type {HTMLElement} */ (document.getElementById('m'));
    expect(lookOnly(m, 'system:power', ADMIN)).toBe(false);
    expect(m.querySelector('button').disabled).toBe(false);
    expect(lookOnly(m, 'system:power', VIEWER)).toBe(true);
    expect(lookOnly(m, 'system:power', VIEWER)).toBe(true);
    expect(m.querySelectorAll('.state-block.is-readonly')).toHaveLength(1);
    expect([...m.querySelectorAll('button, input')].every((el) => el.disabled)).toBe(true);
  });

  it('Power: a viewer sees the night switch-off but cannot press Save', async () => {
    as(VIEWER);
    document.body.innerHTML = '<section id="power-schedule-card" hidden></section>';
    vi.spyOn(api, 'get').mockResolvedValue({
      enabled: false,
      off_at: '01:00',
      wake_at: '07:00',
      days: [0, 1, 2, 3, 4, 5, 6],
      last_note: '',
      wake_possible: true,
    });
    const { renderPowerScheduleCard } = await import('../components/power-schedule-card.js');
    await renderPowerScheduleCard();
    const card = /** @type {HTMLElement} */ (document.getElementById('power-schedule-card'));
    expect(card.hidden).toBe(false);
    expect(/** @type {HTMLButtonElement} */ (card.querySelector('#ps-save')).disabled).toBe(true);
    expect(card.textContent).toContain('only an administrator can change it');
  });

  it('Drive care: a storage admin sees drive sleep but cannot change it', async () => {
    as(STORAGE);
    document.body.innerHTML = '<section id="drive-sleep-card" hidden></section>';
    vi.spyOn(api, 'get').mockResolvedValue({ applies: true, minutes: 30, choices: [0, 30, 60] });
    const put = vi.spyOn(api, 'put');
    const { renderDriveSleepCard } = await import('../components/drive-sleep-card.js');
    await renderDriveSleepCard();
    const pick = /** @type {HTMLSelectElement} */ (document.getElementById('ds-minutes'));
    expect(pick.disabled).toBe(true);
    pick.dispatchEvent(new Event('change'));
    expect(put).not.toHaveBeenCalled();
  });

  it('heat switch-off: a viewer gets no working switch', async () => {
    as(VIEWER);
    document.body.innerHTML = '<section id="heat-shutdown-card" hidden></section>';
    vi.spyOn(api, 'get').mockResolvedValue({ enabled: false, limit_c: 70, last: null });
    const { renderHeatShutdownCard } = await import('../components/heat-shutdown-card.js');
    await renderHeatShutdownCard();
    const toggle = /** @type {HTMLButtonElement | null} */ (document.querySelector('#heat-toggle'));
    expect(toggle?.disabled).toBe(true);
  });
});

describe('Diagnostics for support', () => {
  it('is marked for administrators and hidden for anyone else when About opens', async () => {
    const page = readFileSync(join(here, '../windows/management-window.html'), 'utf8');
    expect(page).toMatch(/id="about-diagnostics" data-admin-only/);
    document.body.innerHTML = '<div id="mgmt-pane-about"><div id="about-diagnostics" data-admin-only></div></div>';
    const { loadAboutPane } = await import('../components/management/admin-panes.js');
    as(FAMILY);
    expect(loadAboutPane()).toBe(false);
    expect(document.getElementById('about-diagnostics').hidden).toBe(true);
    document.getElementById('about-diagnostics').hidden = false;
    as(ADMIN);
    expect(loadAboutPane()).toBe(true);
    expect(document.getElementById('about-diagnostics').hidden).toBe(false);
  });
});

describe('the app check', () => {
  it('asks before it is turned off', async () => {
    document.body.innerHTML = '<div id="sec-advisor-card"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ on: true, pinned: true, hour: 3, java: false, apps: [] });
    const put = vi.spyOn(api, 'put').mockResolvedValue({ on: false, pinned: true });
    const ask = vi.spyOn(toast, 'showDangerConfirm').mockImplementation(() => {});
    const { renderAppScan } = await import('../components/management/app-scan.js');
    await renderAppScan();
    /** @type {HTMLElement} */ (document.querySelector('[data-ascan="off"]')).click();
    expect(ask).toHaveBeenCalledOnce();
    expect(ask.mock.calls[0][0]).toBe('Turn off the app check?');
    expect(put).not.toHaveBeenCalled();
    ask.mock.calls[0][2]();
    await flush();
    expect(put).toHaveBeenCalled();
  });
});
