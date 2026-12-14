/**
 * The Activity boards (actui-b): who did it in the row's words, the phone's Filter fold with its
 * chips, and Activity → Settings as the board draws it (the bar's For me / Household and Find a
 * setting, the switches that save themselves, Advanced).
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { api } from '../api.js';
import * as i18n from '../i18n.js';
import * as toast from '../toast.js';
import { withDoer } from '../components/activity-rows.js';
import { signinSentence } from '../components/history-signins.js';
import { filterSumHtml, readersText, renderMyActivity } from '../components/my-activity.js';
import { keepHtml, renderActivitySettingsPage, whoSeesHtml } from '../components/activity-settings.js';

const ADMIN = { scopes: ['*'], role_id: 'superadmin', preferences: {} };
const OPTIONS = {
  retention: { signins: 365, files: 90, events: 90 },
  choices: { signins: [90, 365, 730, 0], files: [30, 90, 180] },
  show_system: false,
  readers: [
    { id: 'superadmin', name: 'SuperAdmin', people: ['Sam', 'Den'] },
    { id: 'auditor', name: 'Auditor', people: [] },
    { id: 'storage_admin', name: 'StorageAdmin', files_only: true, people: ['Alex'] },
  ],
};
const SETTINGS = {
  syslog: { enabled: false, host: '', port: 6514, transport: 'tcp', tls: true, categories: [], status: {} },
  alerts: { block_added: true },
  alert_kinds: ['signin_failed_outside', 'block_added'],
  record: { rows: 2500, cap: 10000, lost: 0, dropped_early: 0 },
  files: {},
  export_max: 20000,
};

beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = null;
});
afterEach(async () => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = null;
  await i18n.setLanguage('en', { remember: false });
});

describe('who did it', () => {
  it('reads "You …" and "<Name> …" in English, the verb small', () => {
    expect(withDoer('Renamed a.txt', { mine: true })).toBe('You renamed a.txt');
    expect(withDoer('Renamed a.txt', { name: 'Jo' })).toBe('Jo renamed a.txt');
    expect(withDoer('Renamed a.txt', {})).toBe('Renamed a.txt');
    expect(withDoer('SMB settings changed', { mine: true })).toBe('You SMB settings changed'); // a name stays as it is
  });

  it('keeps the capital where the language does', async () => {
    await i18n.setLanguage('de', { remember: false });
    expect(withDoer('Umbenannt', { mine: true })).toBe('Umbenannt');
    expect(withDoer('Umbenannt', { name: 'Jo' })).toBe('Jo: Umbenannt');
  });
});

describe('who else can see it, as the board says it', () => {
  it('administrators first, and never the reader, by username or display name', () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'admin', display_name: 'Sam' };
    const text = readersText([
      { id: 'auditor', name: 'Auditor', people: ['Vic'] },
      { id: 'storage_admin', name: 'StorageAdmin', files_only: true, people: ['Alex'] },
      { id: 'superadmin', name: 'SuperAdmin', people: ['Den', 'Sam'] },
    ]);
    expect(text).toMatch(/^Den \(.+\) can see all of it\. Vic \(.+\) can see all of it\. Alex \(.+\) sees only/);
    expect(text).not.toContain('Sam');
  });

  it('the account store a new install sets up is Kiboto’s doing, in words', () => {
    const said = signinSentence({ event_type: 'auth.migration.completed', actor_username: 'You' });
    expect(said).toBe('Kiboto set up the accounts');
  });
});

describe('the phone’s Filter fold', () => {
  it('names what is chosen, each with a × (the usual 7 days too: polish-b); everything kept has no chip', () => {
    const box = document.createElement('div');
    box.innerHTML = filterSumHtml({ span: 'week', category: '', q: '' });
    expect(box.querySelector('.actlog-fchip')?.firstChild?.textContent).toBe('7 days');
    expect(box.querySelector('[data-unset="when"]')?.getAttribute('aria-label')).toBe('Remove 7 days');
    box.innerHTML = filterSumHtml({ span: 'all', category: '', q: '' });
    expect(box.querySelector('.actlog-fchip')).toBeNull();
    box.innerHTML = filterSumHtml({ span: 'day', category: 'files', q: '' });
    expect([...box.querySelectorAll('.actlog-fchip')].map((c) => c.firstChild?.textContent)).toEqual([
      'Today',
      'Files',
    ]);
    expect([...box.querySelectorAll('[data-unset]')].map((b) => /** @type {HTMLElement} */ (b).dataset.unset)).toEqual([
      'when',
      'cat',
    ]);
  });

  it('opens the filters, and a × puts its choice back', async () => {
    /** @type {any} */ (globalThis).kibotoUser = ADMIN;
    const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/activity/mine?')) return { items: [], retention: { signins: 365, files: 90 } };
      if (u === '/api/auth/sessions') return { sessions: [] };
      return {};
    });
    const host = document.createElement('div');
    document.body.append(host);
    await renderMyActivity(host);
    const open = /** @type {HTMLButtonElement} */ (host.querySelector('.actlog-fphone [data-filter-open]'));
    open.click();
    expect(host.querySelector('.actlog-filters')?.classList.contains('is-open')).toBe(true);
    expect(open.getAttribute('aria-expanded')).toBe('true');
    /** @type {HTMLButtonElement} */ (host.querySelector('[data-cat="files"]')).click();
    await vi.waitFor(() => expect(host.querySelector('[data-unset="cat"]')).not.toBeNull());
    /** @type {HTMLButtonElement} */ (host.querySelector('[data-unset="cat"]')).click();
    await vi.waitFor(() => expect(host.querySelector('[data-unset="cat"]')).toBeNull());
    expect(String(get.mock.calls.at(-1)?.[0] || '')).not.toContain('category=');
    // the 7 days chip's × clears the time filter: everything kept, Clear brings the 7 days back
    expect(String(get.mock.calls.at(-1)?.[0] || '')).toContain('since=');
    /** @type {HTMLButtonElement} */ (host.querySelector('[data-unset="when"]')).click();
    await vi.waitFor(() => expect(host.querySelector('[data-unset="when"]')).toBeNull());
    expect(String(get.mock.calls.at(-1)?.[0] || '')).not.toContain('since=');
    expect(/** @type {HTMLElement} */ (host.querySelector('.actlog-clear')).hidden).toBe(false);
    // icons are drawn, never shown as their markup's text
    expect(host.querySelector('[data-filter-open] svg path')).not.toBeNull();
    expect(host.textContent).not.toContain('<svg');
    const lens = /** @type {HTMLButtonElement} */ (host.querySelector('[data-search-open]'));
    lens.click();
    expect(lens.parentElement?.classList.contains('is-searching')).toBe(true);
  });
});

describe('Activity → Settings as the board draws it', () => {
  it('names the people of each role, and how full the record is', () => {
    const box = document.createElement('div');
    box.innerHTML = whoSeesHtml(OPTIONS.readers);
    expect(box.textContent).toContain('Sam, Den');
    expect(box.textContent).toContain('Nobody has this role now.');
    expect(box.textContent).toContain('Alex. File changes in shared folders only');
    box.innerHTML = keepHtml(OPTIONS, true, { rows: 2500, cap: 10000 });
    expect(/** @type {HTMLProgressElement} */ (box.querySelector('progress')).value).toBe(25);
    expect(box.textContent).toContain('2,500 of 10,000 changes');
  });

  it('puts For me / Household and Find a setting in the bar; switches save themselves', async () => {
    /** @type {any} */ (globalThis).kibotoUser = ADMIN;
    vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    const put = vi.spyOn(api, 'put').mockImplementation(async (_url, body) => ({ ...SETTINGS, ...body }));
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u === '/api/activity/options') return OPTIONS;
      if (u === '/api/activity/settings') return SETTINGS;
      if (u === '/api/security/ip-blocks') return [{ ip: '192.0.2.1' }, { ip: '192.0.2.2' }];
      if (u === '/api/storage/shares') return { shares: [] };
      return {};
    });
    const tools = document.createElement('div');
    const host = document.createElement('div');
    document.body.append(tools, host);
    await renderActivitySettingsPage(host, { tools });
    expect(tools.querySelector('[data-set-part="home"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(host.querySelector('.actlog-tools')).toBeNull(); // the bar holds them
    expect(tools.querySelector('.actset-find svg path')).not.toBeNull();
    expect(host.textContent + tools.textContent).not.toContain('<svg');
    // Advanced: blocked addresses from Security, the download cap, nothing missing
    await vi.waitFor(() => expect(host.querySelector('.actset-adv')?.textContent).toContain('2 · Security'));
    expect(host.querySelector('.actset-adv')?.textContent).toContain('20,000');
    expect(host.querySelector('[data-adv="missing"]')?.textContent).toContain('No');
    // the keep card shows the record's fill once the admin data is in
    await vi.waitFor(() => expect(host.querySelector('.actset-keep-mount progress')).not.toBeNull());
    // an alert switch saves on its own
    const alert = /** @type {HTMLInputElement} */ (host.querySelector('.actlog-alerts [name="signin_failed_outside"]'));
    alert.checked = true;
    alert.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/activity/alerts', {
        alerts: { signin_failed_outside: true, block_added: true },
      })
    );
    // the syslog address saves when it is left; More… waits for its own Save
    const where = /** @type {HTMLInputElement} */ (host.querySelector('.actlog-syslog [name="host"]'));
    where.value = 'logs.home.arpa';
    where.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith(
        '/api/activity/syslog',
        expect.objectContaining({ host: 'logs.home.arpa', transport: 'tcp', tls: true })
      )
    );
    const calls = put.mock.calls.length;
    host.querySelector('.actlog-syslog [name="verify"]')?.dispatchEvent(new Event('change', { bubbles: true }));
    expect(put.mock.calls.length).toBe(calls);
    // Find a setting leaves the cards that hold the words
    const find = /** @type {HTMLInputElement} */ (tools.querySelector('.actset-find input'));
    find.value = 'log server';
    find.dispatchEvent(new Event('input'));
    const shown = [...host.querySelectorAll('.actset-card')].filter((c) => !(/** @type {HTMLElement} */ (c).hidden));
    expect(shown.map((c) => c.querySelector('.actset-h')?.textContent)).toEqual(['Copy to a log server']);
    find.value = '';
    find.dispatchEvent(new Event('input'));
    // For me hides the household's cards
    /** @type {HTMLButtonElement} */ (tools.querySelector('[data-set-part="me"]')).click();
    expect(/** @type {HTMLElement} */ (host.querySelector('.actset-home')).hidden).toBe(true);
    expect(tools.querySelector('[data-set-part="me"]')?.getAttribute('aria-pressed')).toBe('true');
  });
});
