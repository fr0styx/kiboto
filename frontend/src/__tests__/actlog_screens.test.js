import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { api, ApiError } from '../api.js';
import * as toast from '../toast.js';
import {
  categoryLabel,
  triggerLabel,
  resultLabel,
  areaWord,
  entrySentence,
  isAddress,
  storedFields,
  whoLine,
  entryRow,
} from '../components/activity-rows.js';
import {
  SPANS,
  maySeeActivity,
  isAdmin,
  windowOf,
  activityParams,
  rangeLabel,
  renderActivityLog,
} from '../components/activity-log.js';
import { renderMyActivity, goToPassword, signOutOthers, goToDevices, CHIPS } from '../components/my-activity.js';
import {
  alertLabel,
  syslogStatus,
  syslogWhy,
  readSyslogForm,
  renderActivitySettings,
} from '../components/activity-settings.js';

const NOW = 1_796_400_000; // a fixed moment in December 2026

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  document.body.innerHTML = '';
});
beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = null;
});

const change = {
  key: 'c:7',
  source: 'change',
  ts: NOW - 60,
  kind: 'share_add',
  text: 'Added a shared folder',
  area: 'sharing',
  category: 'settings',
  person: 'mira',
  trigger: 'person',
  address: '192.0.2.14',
  device: 'Firefox on Linux',
  result: 'ok',
  fields: { method: 'POST', route: '/api/shares', path: '/api/shares' },
};
const signin = {
  key: 's:3',
  source: 'security',
  ts: NOW - 120,
  kind: 'auth.login.failure',
  person: 'tomas',
  category: 'signins',
  trigger: 'person',
  address: '198.51.100.7',
  result: 'failed',
  details: { reason: 'password' },
};

/** Picks an option of a drop-down as a person does (the change event bubbles to the view). */
function choose(select, value) {
  select.value = value;
  select.dispatchEvent(new Event('change', { bubbles: true }));
}

describe('activity rows', () => {
  it('names categories, triggers, results and areas', () => {
    expect(categoryLabel('storage')).toBe('Storage');
    expect(categoryLabel('odd')).toBe('odd');
    expect(categoryLabel('')).toBe('');
    expect(triggerLabel('schedule')).toBe('A schedule');
    expect(triggerLabel('kiboto')).toBe('Kiboto itself');
    expect(triggerLabel('x')).toBe('x');
    expect(resultLabel('refused')).toBe('Refused');
    expect(resultLabel('warning')).toBe('Needs a look');
    expect(resultLabel('')).toBe('');
    expect(areaWord('drives')).toBe('drives');
    expect(areaWord('nope')).toBe('nope');
  });

  it('writes each store as a sentence', () => {
    // the doer in front: "You …" in My activity, the person's name in the household's list
    expect(entrySentence(change, { mine: true }).text).toBe('You added a shared folder');
    expect(entrySentence(change).text).toBe('mira added a shared folder');
    expect(entrySentence({ ...change, kind: '', area: 'network' }, { mine: true }).text).toBe(
      'You changed network settings'
    );
    expect(entrySentence({ ...change, kind: '', area: 'other' }, { mine: true }).text).toBe('You changed something');
    // "system settings" is the area's word: the sentence does not say "settings" twice
    expect(entrySentence({ ...change, kind: '', area: 'system' }, { mine: true }).text).toBe(
      'You changed a system setting'
    );
    expect(entrySentence(signin).text).toContain('tomas');
    const file = entrySentence({
      source: 'file',
      kind: 'rename',
      fields: { path: '/Family/a.txt', target: '/Family/b.txt' },
    });
    expect(file.text).toBe('Renamed a.txt');
    expect(file.more).toBe('to b.txt');
    expect(entrySentence({ source: 'file', kind: 'delete', fields: { detail: 'via SMB' } }).more).toBe('via SMB');
    const ev = entrySentence({
      source: 'event',
      text: 'Backup done',
      event: { title: 'Backup done', message: 'All fine' },
    });
    expect(ev.text).toBe('Backup done');
    expect(ev.more).toBe('All fine');
  });

  it('knows a blockable address', () => {
    expect(isAddress('192.0.2.1')).toBe(true);
    expect(isAddress('2001:db8::1')).toBe(true);
    expect(isAddress('Kiboto itself')).toBe(false);
    expect(isAddress('')).toBe(false);
  });

  it('shows the stored fields without empty ones', () => {
    const out = storedFields({ ...signin, via: '' });
    expect(out.store).toBe('security');
    expect(out.details).toEqual({ reason: 'password' });
    expect('via' in out).toBe(false);
    expect('details' in storedFields({ ...change, details: {} })).toBe(false);
  });

  it('second line has who, device and address; mine leaves out the person', () => {
    expect(whoLine(change)).toBe('mira · Firefox on Linux · 192.0.2.14');
    expect(whoLine(change, { mine: true })).toBe('Firefox on Linux · 192.0.2.14');
    expect(whoLine({ trigger: 'schedule', via: 'nightly' })).toBe('A schedule · nightly');
    expect(whoLine({ trigger: 'app', person: 'photo-sync' })).toBe('photo-sync · An app or token');
  });

  it('a row opens its details and offers the actions', () => {
    const li = entryRow(signin, { admin: true });
    const line = /** @type {HTMLButtonElement} */ (li.querySelector('.actlog-line'));
    const details = /** @type {HTMLElement} */ (li.querySelector('.actlog-details'));
    expect(details.hidden).toBe(true);
    line.click();
    expect(details.hidden).toBe(false);
    expect(line.getAttribute('aria-expanded')).toBe('true');
    expect(li.querySelector('[data-act="block"]')).not.toBeNull();
    expect(li.querySelector('.kb-tag--crit')).toBeNull(); // a wrong password says so itself, in amber
    expect(li.querySelector('.actlog-ic.is-warn')).not.toBeNull();
    expect(li.querySelector('.actlog-json')?.textContent).toContain('"reason": "password"');
    line.click();
    expect(details.hidden).toBe(true);
    expect(entryRow(signin, { admin: false }).querySelector('[data-act="block"]')).toBeNull();
    // the reader's own address, the reverse proxy's and the NAS's can't be blocked: no button
    expect(entryRow({ ...signin, no_block: 'nas' }, { admin: true }).querySelector('[data-act="block"]')).toBeNull();
    expect(entryRow(signin, { actions: false }).querySelector('.actlog-actions')).toBeNull();
    expect(entryRow({ ...change, result: 'warning' }).querySelector('.kb-tag--warn')).not.toBeNull();
    const mine = entryRow(change, { mine: true });
    expect(mine.textContent).not.toContain('Who');
  });
});

describe('Activity screen', () => {
  it('only administrators and Auditors read it; only administrators block', () => {
    expect(maySeeActivity({ scopes: ['audit:read'] })).toBe(true);
    expect(maySeeActivity({ user: { scopes: ['*'] } })).toBe(true);
    expect(maySeeActivity({ scopes: ['files:read'] })).toBe(false);
    expect(maySeeActivity(null)).toBe(false);
    expect(isAdmin({ scopes: ['system:config'] })).toBe(true);
    expect(isAdmin({ scopes: ['audit:read'] })).toBe(false);
    expect(isAdmin(undefined)).toBe(false);
  });

  it('turns the filters into one query', () => {
    expect(windowOf('all', NOW)).toEqual({ since: null, until: null });
    expect(windowOf('day', NOW)).toEqual({ since: NOW - SPANS.day, until: NOW });
    const live = activityParams({ span: 'week', end: 0, person: ' mira ', category: 'files', q: '' }, NOW);
    expect(live.get('since')).toBe(String(NOW - SPANS.week));
    expect(live.has('until')).toBe(false);
    expect(live.get('person')).toBe('mira');
    expect(live.get('category')).toBe('files');
    expect(live.has('q')).toBe(false);
    const back = activityParams({ span: 'day', end: NOW - SPANS.day }, NOW);
    expect(back.get('until')).toBe(String(NOW - SPANS.day));
    expect(activityParams({ span: 'all' }, NOW).toString()).toBe('');
    expect(rangeLabel({ span: 'all' }, NOW)).toBe('Everything kept');
    expect(rangeLabel({ span: 'week', end: 0 }, NOW)).toContain('–');
  });

  it('draws the timeline with chips, faces, marks, Clear, paging, blocks and exports', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    const host = document.createElement('div');
    document.body.append(host);
    const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/activity/groups')) return { groups: [{ key: 'mira', count: 3, last: NOW }] };
      if (u.startsWith('/api/activity/summary'))
        return { counts: { signins: 4, new_devices: 1, failed_signins: 3, files: 2 } };
      if (u.startsWith('/api/activity/options'))
        return {
          readers: [
            { id: 'superadmin', name: 'SuperAdmin' },
            { id: 'storage_admin', name: 'StorageAdmin', files_only: true },
          ],
        };
      if (u.includes('cursor=')) return { items: [{ ...change, key: 'c:1', ts: NOW - 3 * 86400 }], next: null };
      return { items: [change, signin], next: 'x:1', retention: { signins: 365, files: 90, events: 90 } };
    });
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const down = vi.spyOn(api, 'downloadBlob').mockResolvedValue(undefined);
    vi.spyOn(toast, 'showDangerConfirm').mockImplementation((_t, _m, ok) => {
      ok();
      return /** @type {any} */ (undefined);
    });
    vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    const view = await renderActivityLog(host, { now: () => NOW });
    expect(host.querySelectorAll('.actlog-row')).toHaveLength(2);
    await vi.waitFor(() => expect(host.querySelector('.actlog-week')?.textContent).toContain('wrong passwords'));
    await vi.waitFor(() => expect(host.querySelector('[data-actlog-seen]')?.textContent).toContain('files only'));
    expect(host.querySelector('[data-actlog-kept]')?.textContent).toContain('a year'); // 365 days, in the words My activity uses too
    // older page
    const older = /** @type {HTMLButtonElement} */ (host.querySelector('.actlog-older'));
    expect(older.hidden).toBe(false);
    older.click();
    await vi.waitFor(() => expect(host.querySelectorAll('.actlog-row')).toHaveLength(3));
    // a person from the Who list, then Everyone again
    const who = await vi.waitFor(() => {
      const b = host.querySelector('[data-who-select]');
      if (!b) throw new Error('no people yet');
      return /** @type {HTMLSelectElement} */ (b);
    });
    expect(host.querySelector('.actlog-faces')?.textContent).toBe('M');
    choose(who, 'mira');
    await vi.waitFor(() => expect(String(get.mock.calls.at(-1)?.[0] || '')).toBeTruthy());
    expect(get.mock.calls.some(([u]) => String(u).includes('person=mira'))).toBe(true);
    expect(view?.filters.person).toBe('mira');
    /** @type {HTMLElement} */ (host.querySelector('.actlog-clear')).click();
    await vi.waitFor(() => expect(view?.filters.person).toBe(''));
    // only this address shows a mark that takes it off again
    /** @type {HTMLElement} */ (host.querySelector('[data-key="s:3"] [data-act="address"]')).click();
    await vi.waitFor(() => expect(host.querySelector('[data-unmark="address"]')).not.toBeNull());
    expect(get.mock.calls.some(([u]) => String(u).includes('address=198.51.100.7'))).toBe(true);
    /** @type {HTMLElement} */ (host.querySelector('[data-unmark="address"]')).click();
    await vi.waitFor(() => expect(view?.filters.address).toBe(''));
    // block
    /** @type {HTMLElement} */ (host.querySelector('[data-key="s:3"] [data-act="block"]')).click();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/security/ip-blocks', expect.objectContaining({ ip: '198.51.100.7' }))
    );
    // the When list and the Kind chips
    choose(/** @type {HTMLSelectElement} */ (host.querySelector('[data-when-select]')), 'month');
    await vi.waitFor(() =>
      expect(/** @type {HTMLSelectElement} */ (host.querySelector('[data-when-select]')).value).toBe('month')
    );
    expect(get.mock.calls.some(([u]) => String(u).includes(`since=${NOW - SPANS.month}`))).toBe(true);
    /** @type {HTMLElement} */ (host.querySelector('[data-cat="system"]')).click();
    await vi.waitFor(() => expect(get.mock.calls.some(([u]) => String(u).includes('category=system'))).toBe(true));
    expect(/** @type {HTMLElement} */ (host.querySelector('.actlog-clear')).hidden).toBe(false);
    // a text filter waits for typing to stop
    const q = /** @type {HTMLInputElement} */ (host.querySelector('.actlog-q'));
    q.value = 'share';
    q.dispatchEvent(new Event('input'));
    vi.advanceTimersByTime(350);
    await vi.waitFor(() => expect(get.mock.calls.some(([u]) => String(u).includes('q=share'))).toBe(true));
    await vi.waitFor(() => expect(host.querySelector('[data-unmark="q"]')).not.toBeNull());
    /** @type {HTMLElement} */ (host.querySelector('[data-unmark="q"]')).click();
    await vi.waitFor(() => expect(q.value).toBe(''));
    // export of the current filter
    /** @type {HTMLElement} */ (host.querySelector('[data-save="csv"]')).click();
    /** @type {HTMLElement} */ (host.querySelector('[data-save="json"]')).click();
    await vi.waitFor(() => expect(down).toHaveBeenCalledTimes(2));
    expect(String(down.mock.calls[0][0])).toContain('format=csv');
    expect(String(down.mock.calls[0][0])).toContain('category=system');
    expect(String(down.mock.calls[0][1])).toMatch(/^kiboto-activity-\d{4}-\d{2}-\d{2}\.csv$/);
  });

  it('says when nothing matches with a way further back, an error with Try again, and a 403 calmly', async () => {
    const host = document.createElement('div');
    vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    let answer = () => Promise.resolve({ items: [], next: null });
    const get = vi
      .spyOn(api, 'get')
      .mockImplementation((url) => (String(url).startsWith('/api/activity?') ? answer() : Promise.resolve({})));
    await renderActivityLog(host, { category: 'files', span: 'day', now: () => NOW });
    expect(host.querySelector('.actlog-state.is-empty')?.textContent).toContain('Nothing today.');
    expect(get.mock.calls.some(([u]) => String(u).includes('category=files'))).toBe(true);
    /** @type {HTMLElement} */ (host.querySelector('[data-state-act]')).click(); // look further back
    await vi.waitFor(() =>
      expect(/** @type {HTMLSelectElement} */ (host.querySelector('[data-when-select]')).value).toBe('week')
    );
    answer = () => Promise.reject(new Error('offline'));
    await renderActivityLog(host, { now: () => NOW });
    expect(host.querySelector('.actlog-state.is-error')?.textContent).toContain('offline');
    answer = () => Promise.resolve({ items: [signin], next: null });
    /** @type {HTMLElement} */ (host.querySelector('[data-state-act]')).click(); // Try again
    await vi.waitFor(() => expect(host.querySelectorAll('.actlog-row')).toHaveLength(1));
    answer = () => Promise.reject(new ApiError('no', { status: 403 }));
    await renderActivityLog(host, { now: () => NOW });
    expect(host.hidden).toBe(false);
    expect(host.querySelector('.actlog-state.is-denied')?.textContent).toContain('Only administrators and Viewers');
    expect(await renderActivityLog(null)).toBeNull();
  });

  it('a failed block or export is told in a toast', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    const host = document.createElement('div');
    vi.spyOn(api, 'get').mockResolvedValue({ items: [signin], next: null });
    vi.spyOn(api, 'post').mockRejectedValue(new Error('denied'));
    vi.spyOn(api, 'downloadBlob').mockRejectedValue(new Error('disk full'));
    vi.spyOn(toast, 'showDangerConfirm').mockImplementation((_t, _m, ok) => {
      ok();
      return /** @type {any} */ (undefined);
    });
    const shown = vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    await renderActivityLog(host, { now: () => NOW });
    /** @type {HTMLElement} */ (host.querySelector('[data-act="block"]')).click();
    await vi.waitFor(() => expect(String(shown.mock.calls.at(-1)?.[0])).toContain('denied'));
    /** @type {HTMLElement} */ (host.querySelector('[data-save="csv"]')).click();
    await vi.waitFor(() => expect(String(shown.mock.calls.at(-1)?.[0])).toContain('disk full'));
  });
});

describe('My activity', () => {
  it('asks the server for the own entries only and pages them', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    const answers = [
      { items: [change], next: 'c:7' },
      { items: [{ ...change, key: 'c:2', ts: NOW - 5 * 86400 }], next: null },
      { items: [], next: null },
    ];
    const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (!String(url).startsWith('/api/activity/mine?')) return {};
      const next = answers.shift();
      if (!next) throw new Error('offline');
      return next;
    });
    await renderMyActivity(host);
    const mine = () => get.mock.calls.map(([u]) => String(u)).filter((u) => u.startsWith('/api/activity/mine?'));
    expect(mine()[0]).not.toContain('person');
    expect(host.querySelectorAll('.actlog-row')).toHaveLength(1);
    expect(host.querySelector('.actlog-row [data-act]')).toBeNull();
    /** @type {HTMLButtonElement} */ (host.querySelector('.actlog-older')).click();
    await vi.waitFor(() => expect(host.querySelectorAll('.actlog-row')).toHaveLength(2));
    expect(mine()[1]).toContain('cursor=c%3A7');
    /** @type {HTMLElement} */ (host.querySelector('[data-cat="signins"]')).click();
    await vi.waitFor(() =>
      expect(host.querySelector('.actlog-state.is-empty')?.textContent).toContain('Nothing here for you in this time.')
    );
    expect(mine()[2]).toContain('category=signins');
    expect(host.querySelector('[data-cat="signins"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(/** @type {HTMLElement} */ (host.querySelector('.actlog-clear')).hidden).toBe(false);
    /** @type {HTMLElement} */ (host.querySelector('[data-cat="files"]')).click();
    await vi.waitFor(() => expect(host.querySelector('.actlog-state.is-error')?.textContent).toContain('offline'));
    expect(CHIPS.map(([v]) => v)).toEqual(['', 'signins', 'files', 'sharing', 'settings', 'apps', 'kib']);
    expect(await renderMyActivity(null)).toBeNull();
  });

  it('Change password (wrong passwords) leads to a new password; the go-buttons find My account', async () => {
    document.body.innerHTML =
      '<input id="sec-cur-pwd"><input id="sec-new-pwd"><button id="btn-revoke-all-sessions"></button><div id="users-pane-sessions"></div><div id="m"></div>';
    const revoke = vi.fn();
    document.getElementById('btn-revoke-all-sessions')?.addEventListener('click', revoke);
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      String(url).startsWith('/api/activity/mine/attention')
        ? { new_devices: [], wrong_passwords: { key: 'w:1', count: 3, ts: NOW, address: '10.0.0.2' } }
        : { items: [], next: null }
    );
    const host = /** @type {HTMLElement} */ (document.getElementById('m'));
    await renderMyActivity(host);
    const go = await vi.waitFor(() => {
      const b = host.querySelector('[data-go="password"]');
      if (!b) throw new Error('no card yet');
      return /** @type {HTMLElement} */ (b);
    });
    go.click();
    await vi.waitFor(() => expect(document.activeElement?.id).toBe('sec-cur-pwd'));
    expect(signOutOthers(document)).toBe(true);
    expect(revoke).toHaveBeenCalledTimes(1);
    const empty = document.implementation.createHTMLDocument('');
    expect(goToPassword(empty)).toBe(false);
    expect(signOutOthers(empty)).toBe(false);
    expect(goToDevices(empty)).toBe(false);
    expect(goToDevices(document)).toBe(true);
  });
});

describe('Syslog and alert settings', () => {
  const settings = {
    syslog: {
      enabled: true,
      host: 'logs.home.arpa',
      port: 6514,
      transport: 'tcp',
      tls: true,
      verify: true,
      categories: ['signins'],
      status: { sent: 4, last_ok_at: NOW },
    },
    alerts: { block_added: true },
    alert_kinds: ['signin_failed_outside', 'settings_by_non_admin', 'block_added', 'token_change'],
  };

  it('describes the sending state', () => {
    expect(syslogStatus({ syslog: { enabled: false } }).text).toBe('Off. Nothing leaves this NAS.');
    const bad = syslogStatus({
      syslog: {
        enabled: true,
        status: { last_error: '[Errno 61] Connection refused', last_error_kind: 'refused', queued: 1 },
      },
    });
    expect(bad.bad).toBe(true);
    expect(bad.text).toContain('waiting to go: 1');
    expect(bad.text).toContain('it refused the connection (check the port)'); // words, not the system's text (OS9-UI-23f)
    expect(bad.text).not.toContain('Errno');
    expect(syslogWhy('certificate')).toBe("its certificate isn't trusted");
    expect(syslogWhy('odd')).toBe('the connection failed');
    expect(syslogStatus(settings).text).toContain('Sent: 4;');
    expect(syslogStatus({ syslog: { enabled: true, status: {} } }).text).toContain('—');
    expect(alertLabel('token_change')).toBe('A change was made with an API token');
    expect(alertLabel('odd')).toBe('odd');
  });

  it('reads the form, saves, tests and saves the alerts', async () => {
    const host = document.createElement('div');
    vi.spyOn(api, 'get').mockResolvedValue(settings);
    const put = vi
      .spyOn(api, 'put')
      .mockImplementation(async (url, body) =>
        url.endsWith('syslog') ? { ...settings, syslog: { ...settings.syslog, ...body } } : settings
      );
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValueOnce({ ok: true })
      .mockResolvedValueOnce({ ok: false, error: 'timed out', error_kind: 'timeout' })
      .mockRejectedValueOnce(new Error('bad host'));
    const shown = vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    const out = await renderActivitySettings(host);
    const form = /** @type {HTMLFormElement} */ (out?.form);
    expect(readSyslogForm(form)).toEqual({
      enabled: true,
      host: 'logs.home.arpa',
      port: 6514,
      transport: 'tcp',
      tls: true,
      verify: true,
      categories: ['signins'],
    });
    /** @type {HTMLSelectElement} */ (form.querySelector('[name="transport"]')).value = 'udp';
    expect(readSyslogForm(form).tls).toBe(false);
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/activity/syslog', expect.objectContaining({ transport: 'udp' }))
    );
    await vi.waitFor(() => expect(shown).toHaveBeenCalledWith('Syslog settings saved', 'success'));
    const status = /** @type {HTMLElement} */ (form.querySelector('.actlog-status'));
    const test = /** @type {HTMLButtonElement} */ (form.querySelector('[data-act="test"]'));
    test.click();
    await vi.waitFor(() => expect(status.textContent).toContain('went out'));
    test.click();
    await vi.waitFor(() => expect(status.textContent).toContain("it didn't answer in time"));
    expect(status.classList.contains('is-crit')).toBe(true);
    test.click();
    await vi.waitFor(() => expect(status.textContent).toBe('bad host'));
    put.mockRejectedValueOnce(new Error('host not allowed'));
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(status.textContent).toBe('host not allowed'));
    const alerts = /** @type {HTMLFormElement} */ (out?.alerts);
    expect(/** @type {HTMLInputElement} */ (alerts.querySelector('[name="block_added"]')).checked).toBe(true);
    /** @type {HTMLInputElement} */ (alerts.querySelector('[name="token_change"]')).checked = true;
    alerts.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/activity/alerts', {
        alerts: { signin_failed_outside: false, settings_by_non_admin: false, block_added: true, token_change: true },
      })
    );
    put.mockRejectedValueOnce(new Error('nope'));
    alerts.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(String(shown.mock.calls.at(-1)?.[0])).toContain('nope'));
    expect(post).toHaveBeenCalledTimes(3);
  });

  it('stays hidden for someone who is not an administrator', async () => {
    const host = document.createElement('div');
    vi.spyOn(api, 'get').mockRejectedValue(new ApiError('no', { status: 403 }));
    expect(await renderActivitySettings(host)).toBeNull();
    expect(host.hidden).toBe(true);
    expect(await renderActivitySettings(null)).toBeNull();
  });
});
