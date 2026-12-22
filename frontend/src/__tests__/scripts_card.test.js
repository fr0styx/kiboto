// Settings › System › Scheduled tasks: "Your own scripts" (sched-1: no switch for all scripts, a pause
// switch on each row, the password on save, a sheet per script).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { withElevationPassword } from '../components/elevation-password.js';
import {
  renderScriptsCard,
  resetScriptsCardForTesting,
  scheduleSaid,
  lastRunSaid,
  runsNode,
  stateOf,
  SHOW_RUNS,
} from '../components/management/scripts-card.js';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn(), showDangerConfirm: vi.fn() }));
vi.mock('../components/elevation-password.js', () => ({ withElevationPassword: vi.fn() }));

const NIGHT = {
  id: 'a1',
  name: 'Night copy',
  body: 'echo hi',
  schedule: { kind: 'daily', at: '03:30' },
  enabled: true,
  limit_folder: '/mnt/user/Downloads',
  timeout_min: 30,
  next_run: 1795000000,
  running: null,
  last_run: { started: 1794990000, ok: true, exit_code: 0 },
};
const view = (over = {}) => ({ can_limit: true, max_scripts: 20, max_timeout_min: 720, scripts: [NIGHT], ...over });
const flush = () => new Promise((r) => setTimeout(r, 0));
const card = () => document.getElementById('sec-scripts');
const sheet = () => document.getElementById('scripts-sheet');
const press = async (node) => {
  node.click();
  await flush();
  await flush();
};
/** The password is typed: the request goes again with it. */
const typed = () => vi.mocked(withElevationPassword).mockImplementation((send) => send({ current_password: 'pw' }));

describe('your own scripts', () => {
  beforeEach(() => {
    resetScriptsCardForTesting();
    sessionStorage.clear();
    document.body.innerHTML = '<div id="sec-advisor-card"></div><div id="sec-outside-checks"></div>';
    vi.mocked(withElevationPassword).mockReset();
  });
  afterEach(() => {
    resetScriptsCardForTesting();
    vi.restoreAllMocks();
    vi.mocked(showToast).mockClear();
    vi.mocked(showDangerConfirm).mockClear();
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('says a schedule, a last run and how a script stands in words', () => {
    expect(scheduleSaid({ schedule: { kind: 'hourly', minute: 5 } })).toBe('Every hour at xx:05');
    expect(scheduleSaid({ schedule: { kind: 'daily', at: '03:30' } })).toBe('Every day at 03:30');
    expect(scheduleSaid({ schedule: { kind: 'weekly', at: '22:00', days: [0, 2] } })).toBe('Mon, Wed at 22:00');
    expect(scheduleSaid({})).toBe('Runs only when you press Run');
    expect(lastRunSaid({})).toBe('Has not run yet');
    expect(lastRunSaid({ running: { started: 1794990000 } })).toMatch(/^Running since /);
    expect(lastRunSaid({ last_run: { started: 1, exit_code: 3 } })).toMatch(/ended with an error \(code 3\)$/);
    expect(lastRunSaid({ last_run: { started: 1, timed_out: true } })).toMatch(/stopped at its time limit$/);
    expect(lastRunSaid({ last_run: { started: 1, stopped: true } })).toMatch(/stopped by hand$/);
    expect(lastRunSaid({ last_run: { started: 1, limit_failed: true } })).toMatch(/folder limit could not be set up$/);
    expect(stateOf(NIGHT)[1]).toBe('ok');
    expect(stateOf({ ...NIGHT, last_run: { started: 1, exit_code: 2 } })[1]).toBe('warn');
    expect(stateOf({ ...NIGHT, last_run: null })[1]).toBe('idle');
    expect(stateOf({ ...NIGHT, enabled: false })).toEqual(['Paused: it does not run on its schedule', 'idle']);
    expect(stateOf({ ...NIGHT, held: true, enabled: false })[1]).toBe('warn');
    expect(stateOf({ ...NIGHT, running: { started: 1 } })[1]).toBe('ok');
  });

  it("takes the page head's Settings back to the Overview", async () => {
    document.body.insertAdjacentHTML('afterbegin', '<button id="scx-crumb">Settings</button>');
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('no'), { status: 403 }));
    await renderScriptsCard();
    await renderScriptsCard(); // wired once
    /** @type {HTMLElement} */ (document.getElementById('scx-crumb')).click();
    expect(open.mock.calls).toEqual([['settings/overview']]);
    delete (/** @type {any} */ (window).openManagementSection);
  });

  it('says whose it is to anyone the server refuses, and needs its place on the page', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('no'), { status: 403 }));
    expect(await renderScriptsCard()).toBe(false);
    expect(card().hidden).toBe(false);
    expect(card().textContent).toContain('Only the main administrator sees and changes scheduled scripts.');
    vi.mocked(api.get).mockRejectedValue(new Error('gone'));
    expect(await renderScriptsCard()).toBe(false);
    expect(card().hidden).toBe(true); // an older server: nothing
    document.body.innerHTML = '';
    expect(await renderScriptsCard()).toBe(false);
  });

  it('is always there: empty, it offers New script, and there is no switch for all scripts', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(view({ scripts: [] }));
    expect(await renderScriptsCard()).toBe(true);
    await renderScriptsCard(); // drawn again: one card, bound once
    expect(document.querySelectorAll('#sec-scripts').length).toBe(1);
    expect(card().previousElementSibling.id).toBe('sec-outside-checks');
    expect(card().querySelector('h3.sth-h').textContent).toBe('Your own scripts');
    expect(card().textContent).toContain('No scripts yet.');
    expect(card().textContent).toContain('Nothing runs until you save a script');
    expect(card().textContent).toContain("A script runs with Kiboto's rights");
    const add = card().querySelector('#scripts-add');
    expect(add.textContent).toBe('New script');
    expect(add.classList.contains('is-primary')).toBe(true); // the one main action of an empty list
    expect(card().querySelector('#scripts-toggle')).toBe(null);
    expect(card().querySelector('[role="switch"]')).toBe(null);
  });

  it('lists a script as a row with its schedule, its last run and its pause switch at the end', async () => {
    const weekly = { ...NIGHT, id: 'w1', name: 'Weekly tidy', schedule: { kind: 'weekly', at: '04:00', days: [6] } };
    const byHand = { ...NIGHT, id: 'm1', name: 'By hand', schedule: { kind: 'manual' }, last_run: null };
    vi.spyOn(api, 'get').mockResolvedValue(view({ scripts: [NIGHT, weekly, byHand] }));
    await renderScriptsCard();
    const row = card().querySelector('[data-script-row="a1"]');
    expect(row.querySelector('.sth-pool strong').textContent).toBe('Night copy');
    expect(row.querySelector('.sth-pool-head .sth-muted').textContent).toBe('Every day at 03:30');
    expect(row.querySelector('.sth-pool-state').textContent).toMatch(/finished well$/);
    expect(row.querySelector('.sth-pool-state').dataset.tone).toBe('ok');
    expect(row.textContent).not.toContain('/mnt/user'); // no paths in a row
    const sw = row.lastElementChild;
    expect(sw.getAttribute('role')).toBe('switch');
    expect(sw.checked).toBe(true);
    expect(sw.getAttribute('aria-label')).toBe('Run it on its schedule: Night copy');
    expect(card().querySelector('[data-script-row="w1"] .sth-muted').textContent).toBe('Sun at 04:00');
    expect(card().querySelector('[data-script-row="m1"] [role="switch"]')).toBe(null); // nothing to pause
    expect(card().querySelector('#scripts-add').classList.contains('is-primary')).toBe(false);
  });

  it('pauses a script without the password, and lets it run again', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(view());
    const put = vi.spyOn(api, 'put').mockResolvedValue(view({ scripts: [{ ...NIGHT, enabled: false }] }));
    vi.mocked(withElevationPassword).mockImplementation((send) => send({})); // the server asks for nothing
    await renderScriptsCard();
    const sw = card().querySelector('[data-script-pause="a1"]');
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    await flush();
    expect(put).toHaveBeenCalledWith('/api/scripts/a1/paused', { paused: true });
    expect(showToast).toHaveBeenCalledWith('Paused. It no longer runs on its schedule.', 'success');
    vi.mocked(api.get).mockResolvedValue(view({ scripts: [{ ...NIGHT, enabled: false }] }));
    await renderScriptsCard();
    expect(card().querySelector('[data-script-row="a1"] .sth-pool-state').textContent).toBe(
      'Paused: it does not run on its schedule'
    );
    const off = card().querySelector('[data-script-pause="a1"]');
    off.checked = true;
    off.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    await flush();
    expect(put).toHaveBeenLastCalledWith('/api/scripts/a1/paused', { paused: false });
    expect(showToast).toHaveBeenLastCalledWith('It runs on its schedule again.', 'success');
  });

  it('asks the password to let a script run again that was off before the update', async () => {
    const held = { ...NIGHT, enabled: false, held: true, next_run: null };
    vi.spyOn(api, 'get').mockResolvedValue(view({ scripts: [held] }));
    const put = vi.spyOn(api, 'put').mockResolvedValue(view());
    typed();
    await renderScriptsCard();
    const state = card().querySelector('[data-script-row="a1"] .sth-pool-state');
    expect(state.textContent).toContain('Off since the update');
    expect(state.dataset.tone).toBe('warn');
    const sw = card().querySelector('[data-script-pause="a1"]');
    expect(sw.checked).toBe(false);
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    await flush();
    const words = vi.mocked(withElevationPassword).mock.calls[0][1];
    expect(words.body).toBe('This script was off before the update. Type your password to let it run again.');
    expect(put).toHaveBeenCalledWith('/api/scripts/a1/paused', { paused: false, current_password: 'pw' });
    // cancelled: nothing said, the switch drawn as it stands
    vi.mocked(withElevationPassword).mockRejectedValue(Object.assign(new Error('x'), { error: 'cancelled' }));
    vi.mocked(showToast).mockClear();
    const again = card().querySelector('[data-script-pause="a1"]');
    again.checked = true;
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    await flush();
    expect(showToast).not.toHaveBeenCalled();
  });

  it('adds a script in a sheet, with the password asked before it is saved', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(view({ scripts: [] }));
    const post = vi.spyOn(api, 'post').mockResolvedValue(view());
    typed();
    await renderScriptsCard();
    await press(card().querySelector('#scripts-add'));
    expect(sheet().classList.contains('kb-sheet')).toBe(true);
    expect(sheet().querySelector('.kb-sheet-title').textContent).toBe('New script');
    const form = sheet().querySelector('form[data-script-form="new"]');
    const q = (name) => form.querySelector(`[name="${name}"]`);
    const shown = (name) => !q(name).closest('.oa-field').hidden;
    expect(shown('at')).toBe(true); // a new script starts as "every day"
    expect(shown('minute')).toBe(false);
    expect(shown('folder')).toBe(false);
    q('kind').value = 'hourly';
    q('kind').dispatchEvent(new Event('change'));
    expect(shown('minute')).toBe(true);
    q('kind').value = 'weekly';
    q('kind').dispatchEvent(new Event('change'));
    form.querySelectorAll('[name="day"]')[0].checked = true;
    form.querySelectorAll('[name="day"]')[6].checked = true;
    q('scope').value = 'folder';
    q('scope').dispatchEvent(new Event('change'));
    expect(shown('folder')).toBe(true);
    q('name').value = 'Weekly tidy';
    q('body').value = 'find . -name "*.tmp" -delete';
    q('at').value = '04:15';
    q('folder').value = ' /mnt/user/Downloads ';
    q('timeout').value = '45';
    expect(q('enabled')).toBe(null); // no switch in the form: a new script runs on its schedule
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    const words = vi.mocked(withElevationPassword).mock.calls[0][1];
    expect(words.body).toBe("A script runs with Kiboto's rights. Type your password to save it.");
    expect(words.title).toBe('Confirm with your password');
    expect(post).toHaveBeenCalledWith('/api/scripts', {
      name: 'Weekly tidy',
      body: 'find . -name "*.tmp" -delete',
      schedule: { kind: 'weekly', at: '04:15', days: [0, 6] },
      limit_folder: '/mnt/user/Downloads',
      timeout_min: 45,
      current_password: 'pw',
    });
    expect(showToast).toHaveBeenCalledWith('Saved.', 'success');
    expect(sheet()).toBe(null);
    expect(card().querySelector('[data-script-row="a1"]')).not.toBe(null);
  });

  it('steps the sheet aside for the password prompt, and brings it back when it is cancelled', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(view({ scripts: [] }));
    const asked = Object.assign(new Error('Confirm with your password'), { error: 'elevation_needs_password' });
    const post = vi.spyOn(api, 'post').mockRejectedValue(asked);
    let hiddenWhileAsked = null;
    vi.mocked(withElevationPassword).mockImplementation(async (send) => {
      await send({}).catch(() => {});
      hiddenWhileAsked = !sheet().hasAttribute('open');
      throw Object.assign(new Error('cancelled'), { error: 'cancelled' });
    });
    await renderScriptsCard();
    await press(card().querySelector('#scripts-add'));
    sheet().querySelector('[name="name"]').value = 'Half done';
    sheet()
      .querySelector('form')
      .dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    expect(post).toHaveBeenCalledTimes(1);
    expect(hiddenWhileAsked).toBe(true); // the page overlay is reachable while it asks
    expect(sheet().hasAttribute('open')).toBe(true);
    expect(sheet().querySelector('[name="name"]').value).toBe('Half done'); // as it was
    expect(showToast).not.toHaveBeenCalled();
  });

  it('keeps the sheet and says what is wrong when the server refuses it, and Cancel closes it', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(view({ scripts: [], can_limit: false }));
    vi.spyOn(api, 'post').mockRejectedValue(new Error('The script is empty.'));
    typed();
    await renderScriptsCard();
    await press(card().querySelector('#scripts-add'));
    const form = sheet().querySelector('form');
    expect(form.querySelector('[name="scope"] option[value="folder"]').disabled).toBe(true);
    expect(form.textContent).toContain('This system cannot limit a script to a folder.');
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    expect(sheet().querySelector('[role="alert"]').textContent).toBe('The script is empty.');
    sheet().querySelector('form button[type="button"]').click();
    expect(sheet()).toBe(null);
  });

  it('opens a script in its sheet: how it stands, Run now, Edit and back, Delete asks first', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(view());
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'started' });
    await renderScriptsCard();
    await press(card().querySelector('[data-script-open="a1"]'));
    expect(sheet().querySelector('.kb-sheet-title').textContent).toBe('Night copy');
    expect(sheet().querySelector('.kb-sheet-sub').textContent).toBe('Every day at 03:30');
    expect(sheet().textContent).toContain('May change files only in /mnt/user/Downloads');
    expect(sheet().textContent).toContain('Next: ');
    vi.mocked(api.get).mockResolvedValue(view({ scripts: [{ ...NIGHT, running: { started: 1795000100 } }] }));
    await press(sheet().querySelector('[data-script-act="run"]'));
    expect(post).toHaveBeenCalledWith('/api/scripts/a1/run', {});
    expect(showToast).toHaveBeenCalledWith('Started.', 'success');
    expect(sheet().querySelector('[data-script-act="stop"]')).not.toBe(null); // the sheet follows
    vi.mocked(api.get).mockResolvedValue(view());
    await press(sheet().querySelector('[data-script-act="edit"]'));
    expect(sheet().querySelector('.kb-sheet-title').textContent).toBe('Change “Night copy”');
    expect(sheet().querySelector('[name="folder"]').value).toBe('/mnt/user/Downloads');
    sheet().querySelector('form button[type="button"]').click(); // Cancel: back to the script
    expect(sheet().querySelector('form')).toBe(null);
    const del = vi.spyOn(api, 'delete').mockResolvedValue(view({ scripts: [] }));
    await press(sheet().querySelector('[data-script-act="delete"]'));
    expect(sheet()).toBe(null); // asked on the page, not over the sheet
    expect(del).not.toHaveBeenCalled();
    const [title, msg, yes] = vi.mocked(showDangerConfirm).mock.calls[0];
    expect(title).toBe('Delete the script');
    expect(msg).toBe('Delete the script “Night copy”? The record of its runs goes too.');
    vi.mocked(api.get).mockResolvedValue(view({ scripts: [] }));
    await yes();
    await flush();
    expect(del).toHaveBeenCalledWith('/api/scripts/a1');
    expect(card().querySelector('[data-script-row="a1"]')).toBe(null);
  });

  it('opens beside the list, at the right of the window, and puts the X in focus (lookfix-3)', async () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="management-window"><div class="management-window-body"></div></div>'
    );
    const body = /** @type {HTMLElement} */ (document.querySelector('.management-window-body'));
    body.getBoundingClientRect = () => /** @type {DOMRect} */ ({ top: 52, right: 1000, width: 900, height: 700 });
    vi.spyOn(api, 'get').mockResolvedValue(view());
    await renderScriptsCard();
    await press(card().querySelector('[data-script-open="a1"]'));
    expect(sheet().classList.contains('is-side')).toBe(true);
    expect(sheet().style.getPropertyValue('--scx-top')).toBe('52px');
    expect(sheet().style.getPropertyValue('--scx-h')).toBe('700px');
    expect(sheet().style.getPropertyValue('--scx-right')).toBe(`${Math.max(0, window.innerWidth - 1000)}px`);
    await press(sheet().querySelector('[data-script-act="edit"]'));
    expect(sheet().querySelector('.scx-when select[name="kind"]')).not.toBe(null);
    expect(sheet().querySelector('.scx-timeout input[name="timeout"]')).not.toBe(null);
  });

  it('a held script cannot be run from its sheet until it is allowed again', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(view({ scripts: [{ ...NIGHT, held: true, enabled: false }] }));
    await renderScriptsCard();
    await press(card().querySelector('[data-script-open="a1"]'));
    expect(sheet().querySelector('[data-script-act="run"]')).toBe(null);
    expect(sheet().textContent).toContain('Off since the update');
    expect(sheet().textContent).not.toContain('Next: ');
  });

  it('shows the last runs with what they printed, and Jobs opens them', async () => {
    const runs = {
      running: null,
      runs: [
        {
          started: 1794990000,
          ok: true,
          exit_code: 0,
          how: 'schedule',
          who: '',
          output: 'copied 3\n',
          output_bytes: 9,
        },
        { started: 1794900000, ok: false, exit_code: 2, how: 'by_hand', who: 'sam', output: '', output_bytes: 0 },
        { started: 1794800000, ok: true, exit_code: 0, how: 'by_hand', who: '', output: 'tail', output_bytes: 90000 },
      ],
    };
    const node = runsNode(NIGHT, runs);
    expect(node.querySelectorAll('pre').length).toBe(3);
    expect(node.querySelectorAll('pre')[1].textContent).toBe('It printed nothing.');
    expect(node.textContent).toContain('started by sam');
    expect(node.textContent).toContain('started by ?');
    expect(node.textContent).toContain('Only the end of what it printed is kept.');
    expect(runsNode(NIGHT, null).textContent).toContain('No runs on record.');

    vi.spyOn(api, 'get').mockImplementation(async (path) => (path.endsWith('/runs') ? runs : view()));
    sessionStorage.setItem(SHOW_RUNS, 'a1'); // Jobs' "See what it printed"
    await renderScriptsCard();
    await flush();
    expect(sessionStorage.getItem(SHOW_RUNS)).toBe(null); // used once
    expect(api.get).toHaveBeenCalledWith('/api/scripts/a1/runs');
    const details = sheet().querySelector('details.scx-runs');
    expect(details.open).toBe(true);
    expect(details.querySelector('[data-script-runs="a1"] pre').textContent).toBe('copied 3\n');
  });

  it('looks again only while a script is running, and stops when the card is gone', async () => {
    vi.useFakeTimers();
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValue(view({ scripts: [{ ...NIGHT, running: { started: 1795000100 } }] }));
    await renderScriptsCard();
    expect(get).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(3100);
    expect(get).toHaveBeenCalledTimes(2);
    get.mockResolvedValue(view()); // it finished
    await vi.advanceTimersByTimeAsync(3100);
    expect(get).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(9000);
    expect(get).toHaveBeenCalledTimes(3); // nothing runs: nothing is asked
    get.mockResolvedValue(view({ scripts: [{ ...NIGHT, running: { started: 1795000100 } }] }));
    await renderScriptsCard();
    card().remove();
    await vi.advanceTimersByTimeAsync(7000);
    expect(get).toHaveBeenCalledTimes(4); // the card left the page: the looking stops
  });

  it('does not redraw a sheet under someone who is typing', async () => {
    vi.useFakeTimers();
    vi.spyOn(api, 'get').mockResolvedValue(view({ scripts: [{ ...NIGHT, running: { started: 1795000100 } }] }));
    await renderScriptsCard();
    card().querySelector('[data-script-open="a1"]').click();
    sheet().querySelector('[data-script-act="edit"]').click();
    sheet().querySelector('[name="name"]').value = 'half typed';
    await vi.advanceTimersByTimeAsync(3100);
    expect(sheet().querySelector('[name="name"]').value).toBe('half typed');
  });
});
