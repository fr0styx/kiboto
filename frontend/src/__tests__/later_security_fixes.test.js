// Security › Apps & Hardware › Suggested fixes (later-security): per app, worst first, what a newer image
// can fix (Update runs App Center's own update with its question), what the scanner says the app does not
// use, what has no fix yet and since when; one finding set aside for 90 days with a reason, shown again.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import axe from 'axe-core';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showPromptToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const { api } = await import('../api.js');
const { showPromptToast, showToast } = await import('../toast.js');
const fixes = await import('../components/security-app/app-fixes.js');

const finding = (id, severity, over = {}) => ({
  id,
  pkg: 'openssl',
  installed: '3.0.13',
  fixed: '3.0.15',
  severity,
  status: '',
  kev: false,
  first_seen: 1764720000,
  ...over,
});
const LIST = {
  on: true,
  days: 90,
  apps: [
    {
      name: 'photos-server',
      image: 'photos:1.118.2',
      worst: 'CRITICAL',
      total: 14,
      fixed: 12,
      serious: 3,
      update: { state: 'ready', facts: { from_tag: '1.118.2', to_tag: '1.120.0' } },
      suggestions: [
        { kind: 'update', fixes: 12, of: 14, update: 'ready' },
        { kind: 'nofix', count: 2, first_seen: 1764720000 },
      ],
      findings: [
        finding('CVE-2026-31337', 'CRITICAL', { kev: true }),
        finding('CVE-2026-40202', 'HIGH', { pkg: 'libexpat', fixed: '' }),
      ],
      more: 12,
      dismissed: [
        {
          id: 'CVE-2026-27450',
          pkg: 'perl',
          severity: 'MEDIUM',
          reason: 'Build time only',
          by: 'sam',
          until: 1772000000,
        },
      ],
    },
    {
      name: 'nextcloud',
      image: 'nextcloud:29.0.4',
      worst: 'HIGH',
      total: 7,
      fixed: 5,
      serious: 1,
      update: { state: 'none', facts: null },
      suggestions: [
        { kind: 'update', fixes: 5, of: 7, update: 'none' },
        { kind: 'unused', count: 1 },
      ],
      findings: [finding('CVE-2026-50001', 'MEDIUM', { pkg: 'perl', fixed: '', status: 'not_affected' })],
      more: 6,
      dismissed: [],
    },
    {
      name: 'home-db',
      image: 'postgres:16.3',
      worst: 'MEDIUM',
      total: 2,
      fixed: 2,
      serious: 0,
      update: { state: 'unknown', facts: null },
      suggestions: [{ kind: 'update', fixes: 2, of: 2, update: 'unknown' }],
      findings: [],
      more: 2,
      dismissed: [],
    },
  ],
};

const flush = () => new Promise((r) => setTimeout(r, 0));
let stamp = 100;

async function mounted(list = LIST) {
  vi.mocked(api.get).mockResolvedValue(structuredClone(list));
  const host = /** @type {HTMLElement} */ (document.getElementById('host'));
  fixes.mount(host, ++stamp);
  await vi.waitFor(() => expect(host.querySelector('.secfix-app')).not.toBeNull());
  return host;
}

const text = (el) => (el?.textContent || '').replace(/\s+/g, ' ').trim();

describe('suggested fixes', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="host"></div>';
    vi.mocked(api.get).mockReset();
    vi.mocked(api.post).mockReset();
    vi.mocked(showPromptToast).mockReset();
    vi.mocked(showToast).mockReset();
  });
  afterEach(() => {
    delete (/** @type {any} */ (window).openContainersManager);
  });

  it('groups by app, worst first, with what Kiboto can do or explain', async () => {
    const host = await mounted();
    expect(api.get).toHaveBeenCalledWith('/api/security-hub/app-fixes');
    const apps = [...host.querySelectorAll('.secfix-app')];
    expect(apps.map((a) => a.getAttribute('aria-label'))).toEqual(['photos-server', 'nextcloud', 'home-db']);
    const first = text(apps[0]);
    expect(first).toContain('Critical');
    expect(first).toContain('Findings: 14 · photos:1.118.2');
    expect(first).toContain('Fixed in a newer image: 12 of 14');
    expect(first).toContain('1.118.2 → 1.120.0 is out. Update asks first, the same as in App Center.');
    expect(first).toContain('No fix yet upstream: 2');
    expect(first).toMatch(/First seen .*2025\. They stay listed until a fix is out\./);
    expect(apps[0].querySelectorAll('[data-sf-act="update"]').length).toBe(1);
    const second = text(apps[1]);
    expect(second).toContain('Fixed upstream: 5 of 7');
    expect(second).toContain('No newer image of this app is out yet.');
    expect(second).toContain('Not used by the app: 1');
    expect(apps[1].querySelector('[data-sf-act="update"]')).toBeNull(); // no newer image: nothing to press
    expect(text(apps[2])).toContain("Kiboto hasn't found out yet whether a newer image of this app is out.");
    const { violations } = await axe.run(host);
    expect(violations).toEqual([]);
  });

  it("lists each finding with its package and fix, the scanner's word, and what was set aside", async () => {
    const host = await mounted();
    const [photos, cloud] = [...host.querySelectorAll('.secfix-app')];
    const rows = [...photos.querySelectorAll('[data-sf-fold^="findings:"] .secfix-row')].map(text);
    expect(rows[0]).toContain('CVE-2026-31337');
    expect(rows[0]).toContain('Known exploited');
    expect(rows[0]).toContain('openssl 3.0.13 · fixed in 3.0.15');
    expect(rows[1]).toMatch(/libexpat 3\.0\.13 · no fix yet · first seen /);
    expect(text(photos)).toContain('Not listed here: 12');
    expect(text(cloud.querySelector('[data-sf-fold^="findings:"]'))).toContain('not used by the app, the scanner says');
    const aside = text(photos.querySelector('[data-sf-fold="aside:photos-server"]'));
    expect(aside).toContain('Set aside (1)');
    expect(aside).toMatch(/“Build time only” · by sam · back on /);
    expect(photos.querySelector('[data-sf-act="restore"]')?.getAttribute('data-sf-pkg')).toBe('perl');
  });

  it('dismisses a finding for 90 days only with a reason, then reads the list again', async () => {
    const host = await mounted();
    vi.mocked(api.post).mockResolvedValue({ status: 'ok' });
    vi.mocked(showPromptToast).mockImplementation(() => {
      document.body.insertAdjacentHTML('beforeend', '<textarea id="prompt-toast-input" class="pmt-area"></textarea>');
    });
    /** @type {HTMLElement} */ (host.querySelector('[data-sf-id="CVE-2026-31337"][data-sf-act="dismiss"]')).click();
    expect(showPromptToast).toHaveBeenCalledTimes(1);
    // the reason is written in the page's letters, not the prompt's code font
    expect(document.getElementById('prompt-toast-input')?.classList.contains('secfix-reason')).toBe(true);
    const [title, msg, , onOk, , opts] = vi.mocked(showPromptToast).mock.calls[0];
    expect(title).toBe('Dismiss CVE-2026-31337 for 90 days?');
    expect(msg).toMatch(
      /It leaves the list of photos-server until .+, then comes back by itself\. Your reason is written in Activity\./
    );
    expect(opts).toMatchObject({ inputType: 'textarea', okText: 'Dismiss for 90 days', allowHtml: false });
    onOk('   ');
    expect(api.post).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith('Write why it can wait first.', 'error');
    vi.mocked(api.get).mockClear();
    onOk(' Not reachable from outside ');
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledTimes(1));
    expect(api.post).toHaveBeenCalledWith('/api/security-hub/app-fixes/dismiss', {
      app: 'photos-server',
      id: 'CVE-2026-31337',
      pkg: 'openssl',
      reason: 'Not reachable from outside',
    });
    expect(vi.mocked(showToast).mock.calls.at(-1)?.[1]).toBe('success');
  });

  it('shows a finding again, and says so when the server refuses', async () => {
    const host = await mounted();
    vi.mocked(api.post).mockResolvedValue({ status: 'ok', removed: true });
    /** @type {HTMLElement} */ (host.querySelector('[data-sf-act="restore"]')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Shown again.', 'success'));
    expect(api.post).toHaveBeenCalledWith('/api/security-hub/app-fixes/restore', {
      app: 'photos-server',
      id: 'CVE-2026-27450',
      pkg: 'perl',
    });
    vi.mocked(api.post).mockRejectedValue(new Error('That app has no such finding.'));
    await vi.waitFor(() => expect(host.querySelector('[data-sf-act="restore"]:not([disabled])')).not.toBeNull());
    /** @type {HTMLElement} */ (host.querySelector('[data-sf-act="restore"]')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('That app has no such finding.', 'error'));
  });

  it("Update hands the app to App Center's own update, and nothing updates by itself", async () => {
    const open = vi.fn();
    /** @type {any} */ (window).openContainersManager = open;
    const host = await mounted();
    expect(open).not.toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();
    /** @type {HTMLElement} */ (host.querySelector('[data-sf-act="update"]')).click();
    expect(open).toHaveBeenCalledWith({ view: 'installed', update: 'photos-server' });
    delete (/** @type {any} */ (window).openContainersManager);
    /** @type {HTMLElement} */ (host.querySelector('[data-sf-act="update"]')).click();
    expect(showToast).toHaveBeenCalledWith('App Center is not available here.', 'error');
  });

  it('keeps an open fold open when drawn again, reads again only after a new summary, and says what failed', async () => {
    const host = await mounted();
    const fold = /** @type {HTMLDetailsElement} */ (host.querySelector('[data-sf-fold="findings:photos-server"]'));
    fold.open = true;
    fold.dispatchEvent(new Event('toggle'));
    vi.mocked(api.get).mockClear();
    const again = document.createElement('div');
    document.body.appendChild(again);
    fixes.mount(again, stamp); // the same summary: drawn from what it has
    expect(api.get).not.toHaveBeenCalled();
    expect(
      /** @type {HTMLDetailsElement} */ (again.querySelector('[data-sf-fold="findings:photos-server"]')).open
    ).toBe(true);
    vi.mocked(api.get).mockResolvedValue({ on: true, days: 90, apps: [] });
    fixes.mount(again, ++stamp);
    await vi.waitFor(() => expect(text(again)).toContain('No app has findings to act on.'));
    vi.mocked(api.get).mockRejectedValue(new Error('offline'));
    await fixes.load();
    expect(text(again)).toContain('No app has findings to act on.'); // what it had stays
  });

  it('every severity has its words and an app with everything set aside says so', async () => {
    expect(['CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'UNKNOWN', 'x'].map(fixes.severityWord)).toEqual([
      'Critical',
      'High',
      'Medium',
      'Low',
      'Not rated',
      'Not rated',
    ]);
    const only = {
      ...LIST.apps[1],
      worst: '',
      total: 0,
      suggestions: [],
      findings: [],
      dismissed: [{ id: 'CVE-1', pkg: '', severity: 'LOW', reason: '', by: '', until: 1772000000 }],
    };
    const host = await mounted({ on: true, days: 90, apps: [only] });
    expect(text(host)).toContain('Every finding of this app is set aside.');
    expect(host.querySelector('[data-sf-fold^="findings:"]')).toBeNull();
  });

  it('clears cached findings on reset and auth:logout', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    const host = await mounted();
    expect(text(host)).toContain('photos-server');
    KibotoEventBus.emit('auth:logout');
    expect(String(fixes.fixesHtml())).toContain('Looking at the findings');
    expect(String(fixes.fixesHtml())).not.toContain('photos-server');
    // Mounting with the same stamp after reset triggers a fresh load
    vi.mocked(api.get).mockClear();
    fixes.mount(host, stamp);
    expect(api.get).toHaveBeenCalledTimes(1);
  });
});

describe('when the list cannot be read at first', () => {
  it('says so in the card', async () => {
    document.body.innerHTML = '<div id="host2"></div>';
    const host = /** @type {HTMLElement} */ (document.getElementById('host2'));
    vi.resetModules();
    const { api: freshApi } = await import('../api.js');
    const fresh = await import('../components/security-app/app-fixes.js');
    vi.mocked(freshApi.get).mockRejectedValue(new Error(''));
    fresh.mount(host, 1);
    await vi.waitFor(() => expect(text(host)).toContain('The suggested fixes could not be loaded.'));
    expect(host.querySelector('[role="alert"]')).not.toBeNull();
  });
});
