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
    expect(entrySentence(change).text).toBe('Added a shared folder');
    expect(entrySentence({ ...change, kind: '', area: 'network' }).text).toBe('Changed network');
    expect(entrySentence(signin).text).toContain('tomas');
    const file = entrySentence({
      source: 'file',
      kind: 'rename',
      fields: { path: '/Family/a.txt', target: '/Family/b.txt' },
    });
    expect(file.text).toContain('/Family/a.txt');
    expect(file.more).toBe('→ /Family/b.txt');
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
    expect(li.querySelector('.kb-tag--crit')?.textContent).toBe('Failed');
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

  it('draws the timeline, filters, pages, groups, blocks and exports', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    const host = document.createElement('div');
    document.body.append(host);
    const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).startsWith('/api/activity/groups')) return { groups: [{ key: 'mira', count: 3, last: NOW }] };
      if (String(url).includes('cursor='))
        return { items: [{ ...change, key: 'c:1', ts: NOW - 3 * 86400 }], next: null };
      return { items: [change, signin], next: 'x:1' };
    });
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const down = vi.spyOn(api, 'downloadBlob').mockResolvedValue(undefined);
    vi.spyOn(toast, 'showDangerConfirm').mockImplementation((_t, _m, ok) => {
      ok();
      return /** @type {any} */ (undefined);
    });
    vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    const view = await renderActivityLog(host, { now: () => NOW });
    expect(host.querySelector('.kb-title')?.textContent).toBe('Activity');
    expect(host.querySelectorAll('.actlog-row')).toHaveLength(2);
    // older page
    const older = /** @type {HTMLButtonElement} */ (
      [...host.querySelectorAll('button')].find((b) => b.textContent === 'Older')
    );
    expect(older.hidden).toBe(false);
    older.click();
    await vi.waitFor(() => expect(host.querySelectorAll('.actlog-row')).toHaveLength(3));
    // only this person
    /** @type {HTMLElement} */ (host.querySelector('[data-key="c:7"] [data-act="person"]')).click();
    await vi.waitFor(() => expect(String(get.mock.calls.at(-1)?.[0])).toContain('person=mira'));
    expect(view?.bar.person.value).toBe('mira');
    /** @type {HTMLElement} */ (host.querySelector('[data-key="s:3"] [data-act="address"]')).click();
    await vi.waitFor(() => expect(String(get.mock.calls.at(-1)?.[0])).toContain('address=198.51.100.7'));
    // block
    /** @type {HTMLElement} */ (host.querySelector('[data-key="s:3"] [data-act="block"]')).click();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/security/ip-blocks', expect.objectContaining({ ip: '198.51.100.7' }))
    );
    // earlier / later
    const earlier = /** @type {HTMLButtonElement} */ (
      [...host.querySelectorAll('button')].find((b) => b.textContent === 'Earlier')
    );
    const later = /** @type {HTMLButtonElement} */ (
      [...host.querySelectorAll('button')].find((b) => b.textContent === 'Later')
    );
    expect(later.disabled).toBe(true);
    earlier.click();
    await vi.waitFor(() => expect(String(get.mock.calls.at(-1)?.[0])).toContain('until='));
    expect(later.disabled).toBe(false);
    later.click();
    await vi.waitFor(() => expect(later.disabled).toBe(true));
    // a text filter waits for typing to stop
    view?.bar.q.dispatchEvent(new Event('input'));
    view.bar.q.value = 'share';
    view?.bar.q.dispatchEvent(new Event('input'));
    vi.advanceTimersByTime(350);
    await vi.waitFor(() => expect(String(get.mock.calls.at(-1)?.[0])).toContain('q=share'));
    // span change
    view.bar.span.value = 'all';
    view?.bar.span.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(earlier.hidden).toBe(true));
    // grouping
    view.bar.group.value = 'person';
    view?.bar.group.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(host.querySelector('.actlog-group')?.textContent).toContain('Entries: 3'));
    /** @type {HTMLElement} */ (host.querySelector('.actlog-group button')).click();
    await vi.waitFor(() => expect(host.querySelectorAll('.actlog-row').length).toBeGreaterThan(0));
    expect(view?.bar.group.value).toBe('');
    // export
    /** @type {HTMLButtonElement} */ (
      [...host.querySelectorAll('button')].find((b) => b.textContent === 'Save as CSV')
    ).click();
    /** @type {HTMLButtonElement} */ (
      [...host.querySelectorAll('button')].find((b) => b.textContent === 'Save as JSON')
    ).click();
    await vi.waitFor(() => expect(down).toHaveBeenCalledTimes(2));
    expect(String(down.mock.calls[0][0])).toContain('format=csv');
    expect(String(down.mock.calls[0][1])).toMatch(/^kiboto-activity-\d{4}-\d{2}-\d{2}\.csv$/);
  });

  it('says when nothing matches, when loading fails, and hides for a 403', async () => {
    const host = document.createElement('div');
    vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({ items: [], next: null });
    await renderActivityLog(host, { compact: true, category: 'files', now: () => NOW });
    expect(host.querySelector('.kb-title')).toBeNull();
    expect(host.querySelector('.actlog-msg')?.textContent).toBe('Nothing in this period matches.');
    expect(String(get.mock.calls[0][0])).toContain('category=files');
    get.mockRejectedValueOnce(new Error('offline'));
    await renderActivityLog(host, { now: () => NOW });
    expect(host.querySelector('.actlog-msg')?.textContent).toContain('offline');
    get.mockRejectedValueOnce(new ApiError('no', { status: 403 }));
    await renderActivityLog(host, { now: () => NOW });
    expect(host.hidden).toBe(true);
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
    /** @type {HTMLButtonElement} */ (
      [...host.querySelectorAll('button')].find((b) => b.textContent === 'Save as CSV')
    ).click();
    await vi.waitFor(() => expect(String(shown.mock.calls.at(-1)?.[0])).toContain('disk full'));
  });
});

describe('My activity', () => {
  it('asks the server for the own entries only and pages them', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({ items: [change], next: 'c:7' })
      .mockResolvedValueOnce({ items: [{ ...change, key: 'c:2', ts: NOW - 5 * 86400 }], next: null })
      .mockResolvedValueOnce({ items: [], next: null })
      .mockRejectedValueOnce(new Error('offline'));
    await renderMyActivity(host);
    expect(String(get.mock.calls[0][0])).toMatch(/^\/api\/activity\/mine\?/);
    expect(String(get.mock.calls[0][0])).not.toContain('person');
    expect(host.querySelectorAll('.actlog-row')).toHaveLength(1);
    expect(host.querySelector('.actlog-row [data-act]')).toBeNull();
    /** @type {HTMLButtonElement} */ (host.querySelector('.actlog-older')).click();
    await vi.waitFor(() => expect(host.querySelectorAll('.actlog-row')).toHaveLength(2));
    expect(String(get.mock.calls[1][0])).toContain('cursor=c%3A7');
    /** @type {HTMLElement} */ (host.querySelector('[data-cat="signins"]')).click();
    await vi.waitFor(() =>
      expect(host.querySelector('.actlog-msg')?.textContent).toBe('Nothing recorded for you yet.')
    );
    expect(String(get.mock.calls[2][0])).toContain('category=signins');
    expect(host.querySelector('[data-cat="signins"]')?.getAttribute('aria-pressed')).toBe('true');
    /** @type {HTMLElement} */ (host.querySelector('[data-cat="files"]')).click();
    await vi.waitFor(() => expect(host.querySelector('.actlog-msg')?.textContent).toContain('offline'));
    expect(CHIPS).toHaveLength(4);
    expect(await renderMyActivity(null)).toBeNull();
  });

  it('"This wasn\'t me" leads to a new password and signing out the other devices', async () => {
    document.body.innerHTML =
      '<input id="sec-cur-pwd"><input id="sec-new-pwd"><button id="btn-revoke-all-sessions"></button><div id="users-pane-sessions"></div><div id="m"></div>';
    const revoke = vi.fn();
    document.getElementById('btn-revoke-all-sessions')?.addEventListener('click', revoke);
    vi.spyOn(api, 'get').mockResolvedValue({ items: [], next: null });
    const host = /** @type {HTMLElement} */ (document.getElementById('m'));
    await renderMyActivity(host);
    /** @type {HTMLElement} */ (host.querySelector('[data-go="password"]')).click();
    expect(document.activeElement?.id).toBe('sec-cur-pwd');
    /** @type {HTMLElement} */ (host.querySelector('[data-go="signout"]')).click();
    expect(revoke).toHaveBeenCalledTimes(1);
    /** @type {HTMLElement} */ (host.querySelector('[data-go="devices"]')).click();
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
