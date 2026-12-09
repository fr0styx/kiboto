/**
 * The Activity redesign (actui-a): rows in plain words with icons and merged repeats, Needs a look,
 * the signed-in devices, a kid's plain list with a week on top, Household's week card and who-sees
 * line, Activity → Settings (For me, Household, per-folder recording) and the way in from My account.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { api } from '../api.js';
import * as toast from '../toast.js';
import {
  atHome,
  placeWord,
  iconOf,
  timeText,
  mergeRepeats,
  subLine,
  folderOf,
  nameOf,
  dayHeading,
  drawDays,
  entrySentence,
  entryRow,
  stateHtml,
} from '../components/activity-rows.js';
import {
  seenByText,
  weekFigures,
  weekCardHtml,
  kindChips,
  wider,
  mayReadAll,
  maySeeActivity,
} from '../components/activity-log.js';
import {
  attentionItems,
  devicesHtml,
  mineKeptText,
  kidWeekHtml,
  isKid,
  myPrefs,
  saveMyPrefs,
  readersText,
  renderMyActivity,
  renderMyActivityLink,
  signOutDevice,
} from '../components/my-activity.js';
import {
  mayManageShares,
  forMeHtml,
  recordedHtml,
  keepHtml,
  whoSeesHtml,
  foldersHtml,
  renderActivitySettingsPage,
} from '../components/activity-settings.js';

const NOW = 1_796_400_000;
const ADMIN = { scopes: ['*'], role_id: 'superadmin' };
const KID = { scopes: ['shares:read'], role_id: 'kid' };
const VIEWER = { scopes: ['system:view', 'audit:read'], role_id: 'auditor' };
const STORAGE = { scopes: ['storage:*', 'shares:*', 'activity:files'], role_id: 'storage_admin' };

const silence = () => {
  vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
  return vi.spyOn(toast, 'showDangerConfirm').mockImplementation((_t, _m, ok) => {
    ok();
    return /** @type {any} */ (undefined);
  });
};

beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = null;
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = null;
});

describe('rows in plain words', () => {
  it('says at home or from outside, never the address, to a person', () => {
    expect(atHome('192.168.1.20')).toBe(true);
    expect(atHome('172.20.0.3')).toBe(true);
    expect(atHome('100.80.1.1')).toBe(true); // a VPN of the household
    expect(atHome('fd12::1')).toBe(true);
    expect(atHome('198.51.100.7')).toBe(false);
    expect(placeWord('10.0.0.4')).toBe('at home');
    expect(placeWord('198.51.100.7')).toBe('from outside the home');
    const row = { person: 'sam', device: 'Mozilla/5.0 (X11; Linux x86_64) Firefox/120.0', address: '198.51.100.7' };
    expect(subLine(row, { mine: true })).not.toContain('198.51.100.7');
    expect(subLine(row, { admin: true })).toContain('198.51.100.7');
    expect(subLine(row, { mine: true, plain: true })).toBe('');
    expect(subLine({ ...row, trigger: 'schedule', count: 3 })).toContain('Times: 3');
  });

  it('gives each kind an icon, folders and names from paths, and friendly times today', () => {
    expect(iconOf({ category: 'signins' })).toBe('i-key');
    expect(iconOf({ source: 'file', category: 'files' })).toBeTruthy();
    expect(folderOf('/Family/Photos/a.jpg')).toBe('Family › Photos');
    expect(nameOf('/Family/Photos/a.jpg')).toBe('a.jpg');
    expect(nameOf('')).toBe('');
    const now = NOW * 1000;
    expect(timeText(NOW - 20, true, now)).toBe('just now');
    expect(timeText(NOW - 600, true, now)).toBe('10 min ago');
    expect(timeText(NOW - 600, false, now)).not.toContain('ago');
  });

  it('merges the same thing in a row into one entry that counts them', () => {
    const a = { key: 's:1', source: 'security', kind: 'auth.login.success', person: 'jo', device: 'd', ts: NOW };
    const merged = mergeRepeats([a, { ...a, key: 's:2', ts: NOW - 60 }, { ...a, key: 's:3', person: 'den' }]);
    expect(merged).toHaveLength(2);
    expect(merged[0].count).toBe(2);
    expect(merged[0].keys).toEqual(['s:1', 's:2']);
  });

  it('draws day headings once and a merged row shows how many', () => {
    const list = document.createElement('ol');
    const a = { key: 'c:1', source: 'change', kind: 's_shares', area: 'sharing', category: 'settings', ts: NOW };
    drawDays(list, [a, { ...a, key: 'c:2', ts: NOW - 30 }], { mine: true });
    drawDays(list, [{ ...a, key: 'c:3', ts: NOW - 40 }], { mine: true }); // the same day: no second heading
    expect(list.querySelectorAll('.actlog-day')).toHaveLength(1);
    expect(list.querySelector('.actlog-count')?.textContent).toBe('2');
    expect(dayHeading(NOW, new Date(NOW * 1000)).querySelector('.actlog-day-t')?.textContent).toBeTruthy();
  });

  it('a file row names the file and its folder, never the whole path', () => {
    const r = entrySentence({ source: 'file', kind: 'write', fields: { path: '/Family/Docs/tax.pdf' } });
    expect(r.text).toContain('tax.pdf');
    expect(r.more).toBe('in Family › Docs');
  });

  it('a non-admin never gets the stored route', () => {
    const row = {
      key: 'c:9',
      source: 'change',
      kind: '',
      area: 'other',
      category: 'settings',
      person: 'sam',
      fields: { route: '/api/x', method: 'PUT', correlation_id: 'abc' },
      ts: NOW,
    };
    const li = entryRow(row, { mine: true, actions: false });
    expect(li.querySelector('.actlog-what')?.textContent).toBe('Changed something');
    expect(li.textContent).not.toContain('/api/x');
    expect(li.textContent).not.toContain('abc');
  });

  it('a state has its words and, when asked, one button', () => {
    const box = document.createElement('div');
    box.innerHTML = stateHtml('error', 'Nope', 'Try again');
    expect(box.querySelector('.actlog-state.is-error')?.textContent).toContain('Nope');
    expect(box.querySelector('[data-state-act]')?.textContent).toBe('Try again');
    box.innerHTML = stateHtml('loading', 'Wait');
    expect(box.querySelector('[data-state-act]')).toBeNull();
  });
});

describe('Household: who reads it, the week, the kinds', () => {
  it('who may read: everything with audit:read, file changes with activity:files', () => {
    expect(mayReadAll(VIEWER)).toBe(true);
    expect(mayReadAll(STORAGE)).toBe(false);
    expect(maySeeActivity(STORAGE)).toBe(true);
    expect(maySeeActivity(KID)).toBe(false);
  });

  it('says who sees it, Storage admins apart', () => {
    const names = (r) => r.name;
    const line = seenByText(
      [
        { id: 'superadmin', name: 'Administrator' },
        { id: 'storage_admin', name: 'Storage admin', files_only: true },
      ],
      names
    );
    expect(line).toContain('Administrator');
    expect(line).toContain('Storage admin: file changes only');
    expect(seenByText([], names)).toBe('');
  });

  it('the week card counts and marks wrong passwords', () => {
    const figs = weekFigures({ signins: 4, failed_signins: 3, files: 2 });
    expect(figs.length).toBeGreaterThan(0);
    const box = document.createElement('div');
    box.innerHTML = weekCardHtml({ signins: 4, failed_signins: 3, files: 2 });
    expect(box.textContent).toContain('wrong passwords');
    expect(box.querySelector('li.is-warn')).not.toBeNull();
    expect(weekCardHtml(null)).toBe('');
  });

  it('System is a kind of its own; wider looks further back', () => {
    expect(kindChips(true).map(([v]) => v)).toContain('system');
    expect(kindChips(false).map(([v]) => v)).not.toContain('system');
    expect(wider('day')).toBe('week');
    expect(wider('week')).toBe('month');
    expect(wider('all')).toBe('all');
  });
});

describe('My activity', () => {
  it('Needs a look: new devices and wrong passwords, minus what was marked "This was me"', () => {
    const att = {
      new_devices: [{ key: 's:1', ts: NOW, device: 'Firefox on Linux', address: '198.51.100.7', outside: true }],
      wrong_passwords: { key: 'w:2', count: 4, ts: NOW, device: 'Safari on iPhone', address: '10.0.0.2' },
    };
    const items = attentionItems(att);
    expect(items.map((i) => i.kind)).toEqual(['device', 'wrong']);
    expect(items[0].sub).toContain('from outside the home');
    expect(items[1].title).toBe('Wrong passwords for your account: 4');
    expect(items[1].sub).toContain('at home');
    expect(attentionItems(att, ['s:1', 'w:2'])).toEqual([]);
    const plain = attentionItems(att, [], { plain: true });
    expect(plain[0].device).toBe('');
    expect(plain[0].sub).not.toContain('outside');
    expect(attentionItems(null)).toEqual([]);
  });

  it('the devices panel: this one, a Sign out for each other, and everywhere else', () => {
    const box = document.createElement('div');
    box.innerHTML = devicesHtml([
      { session_id_hash: 'h1', is_current: true, user_agent: 'Mozilla/5.0 Firefox/120.0', ip_address: '10.0.0.2' },
      { session_id_hash: 'h2', user_agent: 'Mozilla/5.0 (iPhone) Safari/604.1', ip_address: '198.51.100.9' },
    ]);
    expect(box.querySelector('.actlog-this')?.textContent).toBe('This one');
    expect(box.querySelector('[data-signout="h2"]')).not.toBeNull();
    expect(box.querySelector('[data-signout-others]')).not.toBeNull();
    expect(box.textContent).not.toContain('198.51.100.9');
    expect(devicesHtml([])).toBe('');
  });

  it('says how long things are kept in words, from the real numbers', () => {
    expect(mineKeptText({ signins: 365, files: 90 })).toBe(
      'Sign-ins and settings are kept for a year, file changes for 90 days. Your home folder is never recorded.'
    );
    expect(mineKeptText({ signins: 0, files: 30 })).toContain('until deleted');
    expect(mineKeptText({ signins: 730, files: 180 })).toContain('two years');
  });

  it('who else sees it says Storage admins see file changes only', () => {
    const text = readersText([
      { id: 'superadmin', name: 'Administrator' },
      { id: 'storage_admin', name: 'StorageAdmin', files_only: true },
    ]);
    expect(text).toContain('Administrator');
    expect(text).toContain('Storage admin see only your file changes in shared folders.');
  });

  it('a person’s own settings come with defaults and are saved with their account', async () => {
    expect(myPrefs(null)).toMatchObject({ open: 'mine', times: 'friendly', mail_new_device: false, ok: [] });
    const user = { preferences: { activity: { times: 'exact' } } };
    expect(myPrefs(user).times).toBe('exact');
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await saveMyPrefs({ mail_new_device: true }, user);
    expect(put).toHaveBeenCalledWith('/api/auth/me/preferences', {
      activity: expect.objectContaining({ times: 'exact', mail_new_device: true }),
    });
    expect(user.preferences.activity.mail_new_device).toBe(true);
    expect(isKid(KID)).toBe(true);
    expect(isKid(ADMIN)).toBe(false);
  });

  it('draws Needs a look, the devices and who sees it; "This was me" remembers, a device signs out', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { ...VIEWER, preferences: {} };
    const asks = silence();
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    const del = vi.spyOn(api, 'delete').mockResolvedValue({});
    const sessions = [
      { session_id_hash: 'h1', is_current: true, user_agent: 'Mozilla/5.0 Firefox/120.0' },
      { session_id_hash: 'h2', user_agent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1' },
    ];
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u === '/api/activity/mine/attention')
        return {
          new_devices: [{ key: 's:5', ts: NOW, device: 'Safari on iPhone', outside: true }],
          wrong_passwords: { key: 'w:6', count: 3, ts: NOW },
        };
      if (u === '/api/auth/sessions') return { sessions };
      return {
        items: [],
        next: null,
        readers: [{ id: 'superadmin', name: 'Administrator' }],
        retention: { signins: 365, files: 90 },
      };
    });
    const host = document.createElement('div');
    document.body.append(host);
    await renderMyActivity(host);
    await vi.waitFor(() => expect(host.querySelectorAll('.actlog-look-item')).toHaveLength(2));
    await vi.waitFor(() => expect(host.querySelector('.actlog-devices')).not.toBeNull());
    expect(host.querySelector('[data-actlog-readers]')?.textContent).toContain('Administrator');
    expect(host.querySelector('[data-actlog-kept]')?.textContent).toContain('a year');
    /** @type {HTMLElement} */ (host.querySelector('[data-ok="w:6"]')).click();
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/auth/me/preferences', {
        activity: expect.objectContaining({ ok: ['w:6'] }),
      })
    );
    expect(host.querySelectorAll('.actlog-look-item')).toHaveLength(1);
    /** @type {HTMLElement} */ (host.querySelector('[data-signout="h2"]')).click();
    await vi.waitFor(() => expect(del).toHaveBeenCalledWith('/api/auth/sessions/h2'));
    expect(asks).not.toHaveBeenCalled();
  });

  it('"Sign out that device" asks, then signs out every session of that device', async () => {
    const asks = silence();
    const del = vi.spyOn(api, 'delete').mockResolvedValue({});
    vi.spyOn(api, 'get').mockResolvedValue({
      sessions: [
        { session_id_hash: 'a', user_agent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1' },
        { session_id_hash: 'b', user_agent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1' },
        { session_id_hash: 'c', is_current: true, user_agent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1' },
      ],
    });
    const { deviceName } = await import('../device-name.js');
    const name = deviceName('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1');
    const after = vi.fn();
    expect(await signOutDevice(name, after)).toBe(2);
    expect(asks).toHaveBeenCalledTimes(1);
    expect(del.mock.calls.map(([u]) => u)).toEqual(['/api/auth/sessions/a', '/api/auth/sessions/b']);
    expect(after).toHaveBeenCalled();
    expect(await signOutDevice('A toaster')).toBe(0); // gone already: told, nothing asked
  });

  it('a kid gets a plain list: a week on top, no devices, places or "This wasn’t me"', async () => {
    /** @type {any} */ (globalThis).kibotoUser = KID;
    const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u === '/api/activity/mine/summary') return { counts: { signins: 2, files: 5, settings: 1 } };
      if (u === '/api/activity/mine/attention') return { new_devices: [{ key: 's:1', ts: NOW, outside: true }] };
      return {
        items: [
          { key: 's:9', source: 'security', kind: 'auth.login.success', person: 'jo', category: 'signins', ts: NOW },
        ],
        next: null,
      };
    });
    const host = document.createElement('div');
    await renderMyActivity(host);
    await vi.waitFor(() => expect(host.querySelector('.actlog-week.is-kid')).not.toBeNull());
    expect(host.querySelector('.actlog-week')?.textContent).toContain('8');
    expect(host.classList.contains('is-kid')).toBe(true);
    expect(host.querySelector('.actlog-notme')).toBeNull();
    expect(get.mock.calls.some(([u]) => String(u) === '/api/auth/sessions')).toBe(false);
    await vi.waitFor(() => expect(host.querySelector('.actlog-look-item')).not.toBeNull());
    expect(host.querySelector('[data-signout-device]')).toBeNull();
    expect(host.querySelector('.actlog-look')?.textContent).not.toContain('outside');
    expect(kidWeekHtml(null)).toBe('');
  });

  it('My account only leads to the app', async () => {
    const host = document.createElement('div');
    host.id = 'my-activity-mount';
    document.body.append(host);
    expect(renderMyActivityLink()).toBe(host);
    expect(host.textContent).toContain('Activity app');
    expect(renderMyActivityLink(null)).toBeNull();
  });
});

describe('Activity → Settings', () => {
  const OPTIONS = {
    retention: { signins: 365, files: 90, events: 90 },
    choices: { signins: [90, 365, 730, 0], files: [30, 90, 180] },
    show_system: false,
    readers: [
      { id: 'superadmin', name: 'SuperAdmin' },
      { id: 'storage_admin', name: 'StorageAdmin', files_only: true },
    ],
  };

  it('its parts: For me, what is recorded, keep times, who sees, folders', () => {
    const box = document.createElement('div');
    box.innerHTML = forMeHtml({ open: 'household', times: 'exact', mail_new_device: true }, true);
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[name="open"][value="household"]')).checked).toBe(true);
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[name="times"][value="exact"]')).checked).toBe(true);
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[name="mail_new_device"]')).checked).toBe(true);
    box.innerHTML = forMeHtml({ open: 'mine', times: 'friendly', mail_new_device: false }, false);
    expect(box.querySelector('[name="open"]')).toBeNull();
    box.innerHTML = recordedHtml(OPTIONS, false);
    expect(box.textContent).toContain('Never');
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[name="show_system"]')).disabled).toBe(true);
    box.innerHTML = keepHtml(OPTIONS, true);
    expect(/** @type {HTMLSelectElement} */ (box.querySelector('[name="signins"]')).value).toBe('365');
    expect([...box.querySelectorAll('[name="files"] option')].map((o) => o.textContent)).toEqual([
      '30 days',
      '90 days',
      '180 days',
    ]);
    box.innerHTML = whoSeesHtml(OPTIONS.readers);
    expect(box.textContent).toContain('Files only');
    box.innerHTML = foldersHtml(
      [
        { name: 'Family', on: true, reads: true },
        { name: 'homes', private: true },
      ],
      false
    );
    expect(box.textContent).toContain('Changes and openings');
    expect(box.textContent).toContain('Private to each person');
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[data-share="Family"]')).disabled).toBe(true);
    expect(box.querySelector('[data-share-more]')).toBeNull();
    expect(mayManageShares(STORAGE)).toBe(true);
    expect(mayManageShares(VIEWER)).toBe(false);
  });

  it('an administrator saves For me, keep times and a folder’s recording', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { ...ADMIN, preferences: {} };
    silence();
    const put = vi.spyOn(api, 'put').mockImplementation(async (url, body) => ({ ...body }));
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u === '/api/activity/options') return OPTIONS;
      if (u === '/api/storage/shares') return { shares: [{ name: 'Family' }] };
      if (u === '/api/storage/shares/Family/activity') return { name: 'Family', on: false, reads: false, ignore: [] };
      if (u === '/api/activity/settings')
        return { syslog: { enabled: false, categories: [] }, alerts: {}, alert_kinds: [], losses: {} };
      return {};
    });
    const host = document.createElement('div');
    document.body.append(host);
    const res = await renderActivitySettingsPage(host);
    expect(res?.household).toBe(true);
    const times = /** @type {HTMLInputElement} */ (host.querySelector('[name="times"][value="exact"]'));
    times.checked = true;
    times.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/auth/me/preferences', {
        activity: expect.objectContaining({ times: 'exact' }),
      })
    );
    const keep = /** @type {HTMLSelectElement} */ (host.querySelector('[name="files"]'));
    keep.value = '180';
    keep.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/activity/options', { files: 180 }));
    const sys = /** @type {HTMLInputElement} */ (host.querySelector('[name="show_system"]'));
    sys.checked = true;
    sys.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/activity/options', { show_system: true }));
    const fold = await vi.waitFor(() => {
      const el = host.querySelector('[data-share="Family"]');
      if (!el) throw new Error('folders not drawn yet');
      return /** @type {HTMLInputElement} */ (el);
    });
    fold.checked = true;
    fold.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/storage/shares/Family/activity', { on: true, reads: false, ignore: [] })
    );
  });

  it('a refused save puts the folder switch back and says why', async () => {
    /** @type {any} */ (globalThis).kibotoUser = STORAGE;
    silence();
    vi.spyOn(api, 'put').mockRejectedValue(new Error('busy'));
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u === '/api/activity/options') return OPTIONS;
      if (u === '/api/storage/shares') return { shares: [{ name: 'Media' }] };
      return { name: 'Media', on: false, reads: false, ignore: [] };
    });
    const host = document.createElement('div');
    await renderActivitySettingsPage(host);
    expect(/** @type {HTMLInputElement} */ (host.querySelector('[name="signins"]')).disabled).toBe(true); // not an admin
    expect(host.querySelector('#actset-admin')?.childElementCount).toBe(0); // syslog and alerts: admins
    const fold = await vi.waitFor(() => {
      const el = host.querySelector('[data-share="Media"]');
      if (!el) throw new Error('folders not drawn yet');
      return /** @type {HTMLInputElement} */ (el);
    });
    fold.checked = true;
    fold.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(fold.checked).toBe(false));
    expect(vi.mocked(toast.showToast).mock.calls.at(-1)?.[0]).toContain('busy');
  });

  it('a family member gets For me only; the options failing to load says so', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['shares:read'], role_id: 'family' };
    const host = document.createElement('div');
    expect((await renderActivitySettingsPage(host))?.household).toBe(false);
    expect(host.querySelector('.actset-home')).toBeNull();
    expect(host.querySelector('[name="open"]')).toBeNull();
    /** @type {any} */ (globalThis).kibotoUser = VIEWER;
    vi.spyOn(api, 'get').mockRejectedValue(new Error('offline'));
    await renderActivitySettingsPage(host);
    expect(host.querySelector('.actset-opts [role="alert"]')?.textContent).toContain('offline');
    expect(await renderActivitySettingsPage(null)).toBeNull();
  });
});
