/**
 * Unit + accessibility tests for the Wave 2 standalone Security Hub app.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLanguage } from '../i18n.js';
import { routeFromHash } from '../router.js';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const apiRequest = vi.fn();
const showToast = vi.fn();
const showDangerConfirm = vi.fn((_title, _msg, onConfirm) => onConfirm?.());
const applyWindowSnap = vi.fn((win) => {
  win.dataset.snapped = 'maximize';
});
const restoreWindowSnap = vi.fn((win) => {
  delete win.dataset.snapped;
});
const bringToFront = vi.fn();
const makeDraggable = vi.fn();
let mockCanOpen = true;
let mockUser = { role_id: 'admin', scopes: ['system:config'] };

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete, request: apiRequest },
}));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap,
  bringToFront,
  makeDraggable,
  restoreWindowSnap,
}));
const askRestart = vi.fn();
let restartHere = async () => null;
vi.mock('../components/management/power-switch.js', () => ({
  askRestart: (...a) => askRestart(...a),
  restartHere: () => restartHere(),
}));
vi.mock('../route-access.js', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    canOpen: vi.fn(() => mockCanOpen),
    currentUser: vi.fn(() => mockUser),
  };
});

function sampleSummary() {
  const now = 1734400000;
  return {
    posture: {
      status: 'attention',
      score: 78,
      grade: 'B',
      attention_count: 3,
      ransomware_frozen: true,
      quarantine_count: 1,
      issues_count: 1,
      evaluated_at: now,
    },
    overview: {
      advisor: {
        score: 78,
        grade: 'B',
        status: 'good',
        checks: [
          {
            id: 'https',
            name: 'HTTPS enabled',
            category: 'Network',
            passed: true,
            penalty: 0,
            severity: 'info',
            details: 'TLS active on port 443',
          },
          {
            id: 'admin_2fa',
            name: 'Admin 2FA',
            category: 'Identity',
            passed: false,
            penalty: 15,
            severity: 'high',
            details: 'Enable 2FA for admins',
          },
          {
            id: 'default_pw',
            name: 'Default password',
            category: 'Identity',
            passed: false,
            penalty: 30,
            severity: 'critical',
            details: 'Change the initial password',
          },
        ],
        issues: [{ id: 'sec-issue-admin-2fa', severity: 'high', title: 'Admin 2FA missing' }],
        evaluated_at: now,
      },
      alerts: [
        {
          id: 1,
          event_type: 'auth.lockout',
          status: 'blocked',
          actor_username: 'alice',
          actor_ip: '203.0.113.5',
          timestamp: now - 60,
          label: 'Sign-in locked after repeated failures',
          level: 'warning',
          details: {},
        },
      ],
      updates: {
        on: true,
        last: now - 300,
        kernel_without_zfs: '6.12.9',
        failed: false,
        from_copy: false,
        restart_needed: true,
        restart_packages: ['linux-image-amd64'],
      },
      mfa_required_roles: ['admin'],
    },
    ransomware: {
      guard: {
        enabled: true,
        canaries: true,
        rename_delete_limit: 25,
        suspicious_limit: 3,
        frozen: true,
        frozen_at: now - 120,
        reason: 'Canary file modified',
        source: { user: 'bob', ip: '192.168.1.40', example: '/shares/media/canary' },
        snapshots: ['pool/media@rg-1'],
        canary_count: 4,
        watch_mode: 'inotify',
      },
      events: [
        {
          id: 'state-99',
          event_type: 'guard_frozen',
          status: 'critical',
          actor_username: '',
          actor_ip: '',
          timestamp: now - 120,
          label: 'Canary file modified on media',
          level: 'critical',
          details: { key: 'guard_frozen' },
        },
      ],
    },
    malware: {
      scanner: {
        enabled: true,
        running: true,
        ready: true,
        signatures: 'ClamAV 1.4.0/27400',
        kinds: { upload_link: true, inbox: true, upload: false },
        scanned: 42,
        found: 1,
        skipped: 0,
        limit_mb: 25,
        quarantine: [
          {
            id: 'q-1',
            name: 'invoice.exe',
            threat: 'Eicar-Signature',
            path: '/shares/inbox/invoice.exe',
            at: now - 200,
          },
        ],
      },
    },
    network: {
      firewall: {
        enabled: true,
        outside: { web: false },
        possible: true,
        why_not: '',
        home: ['192.168.1.0/24'],
        rules: 'table inet kiboto {}',
        trial: { seconds_left: 45, timeout_sec: 90 },
        home_question: { ask: false, seen: [], public_home: [], chosen: true, home: [] },
      },
      ip_blocks: [{ ip: '203.0.113.5', reason: 'Repeated failures', since: now - 300, until: now + 3600 }],
      listening_ports: {
        supported: true,
        total_count: 2,
        exposed_count: 1,
        ports: [
          {
            protocol: 'tcp',
            address: '0.0.0.0',
            port: 443,
            exposure: 'all_interfaces',
            process: 'kiboto',
            pid: 100,
          },
          {
            protocol: 'tcp',
            address: '127.0.0.1',
            port: 8082,
            exposure: 'loopback',
            process: 'python',
            pid: 101,
          },
        ],
      },
      failed_signins: [
        {
          id: 3,
          event_type: 'auth.login.failed',
          status: 'failure',
          actor_username: 'eve',
          actor_ip: '198.51.100.22',
          timestamp: now - 90,
          label: 'auth.login.failed',
          level: 'warning',
          details: {},
        },
      ],
    },
    hardware: {
      host: {
        tpm_present: true,
        tpm_version: '2.0',
        tpm_devices: ['tpm0'],
        secure_boot: 'enabled',
        entropy_bits: 256,
        entropy_pool_bits: 256,
        hw_rng: 'tpm-rng-0',
        aes_ni: true,
        crypto_flags: ['aes', 'sha_ni', 'avx2'],
      },
      secure_boot_status: 'waiting',
      app_scan: {
        on: true,
        hour: 3,
        java: false,
        pinned: true,
        job: null,
        waiting: false,
        db_built_at: now - 7200,
        db_updated_at: now - 3600,
        last_error: '',
        apps: [
          { name: 'immich', image_id: 'img-1', serious: 2, kev: 1, look: 'red', sbom_at: now - 3600 },
          { name: 'jellyfin', image_id: 'img-2', serious: 0, kev: 0, look: '', sbom_at: now - 3600 },
        ],
      },
      exposed_ai_runtimes: ['ollama:11434'],
    },
  };
}

async function waitIdle(win) {
  await vi.waitFor(() => {
    const refreshBtn = win.querySelector('[data-sh-act="refresh"]');
    expect(refreshBtn?.hasAttribute('disabled')).toBe(false);
  });
  await Promise.resolve();
  await Promise.resolve();
}

describe('security-app', () => {
  let openSecurityApp;
  let closeSecurityApp;
  let WIN_ID;
  let DOCK_ID;
  let dockMock;

  beforeEach(async () => {
    document.body.innerHTML = '';
    mockCanOpen = true;
    mockUser = { role_id: 'admin', scopes: ['system:config'] };
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    showToast.mockReset();
    showDangerConfirm.mockClear();
    applyWindowSnap.mockClear();
    restoreWindowSnap.mockClear();
    dockMock = {
      windows: {},
      register: vi.fn((id, win) => {
        dockMock.windows[id] = { win };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn((id) => {
        delete dockMock.windows[id];
      }),
    };
    window.DockManager = dockMock;
    window.openManagementSection = vi.fn();

    const mod = await import('../components/security-app/security-app.js');
    openSecurityApp = mod.openSecurityApp;
    closeSecurityApp = mod.closeSecurityApp;
    WIN_ID = mod.WIN_ID;
    DOCK_ID = mod.DOCK_ID;
  });

  afterEach(async () => {
    closeSecurityApp?.();
    document.body.className = '';
    await setLanguage('en');
    delete window.DockManager;
    delete window.openManagementSection;
    vi.restoreAllMocks();
  });

  it('refuses to open when unauthenticated or lacking security-hub access', async () => {
    mockUser = null;
    await openSecurityApp();
    expect(document.getElementById(WIN_ID)).toBeNull();
    expect(apiGet).not.toHaveBeenCalled();

    mockUser = { role_id: 'kid', scopes: ['shares:read'] };
    mockCanOpen = false;
    await openSecurityApp();
    expect(document.getElementById(WIN_ID)).toBeNull();
    expect(apiGet).not.toHaveBeenCalled();
  });

  it('renders real advisor fields, all 5 tabs, keyboard nav without focus theft, and passes axe-core with 0 violations', async () => {
    apiGet.mockResolvedValue(sampleSummary());
    await openSecurityApp();

    const win = document.getElementById(WIN_ID);
    expect(win).not.toBeNull();
    expect(dockMock.register).toHaveBeenCalledWith(DOCK_ID, win, '#i-security-hub', 'Security', false);
    expect(dockMock.windows[DOCK_ID].onClose).toBe(closeSecurityApp);
    expect(win.textContent).toContain('78 B');
    expect(win.textContent).toContain('HTTPS enabled');
    expect(win.textContent).toContain('TLS active on port 443');
    expect(win.textContent).toContain('Passed');
    expect(win.textContent).toContain('High');
    expect(win.textContent).toContain('Critical');
    expect(win.textContent).toContain('linux-image-amd64');

    // Settings -> Security jump button uses real mgmt-pane-security id
    win.querySelector('[data-sh-act="open-settings"]').click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-security');

    // Quick jump from overview to hardware and back
    win.querySelector('[data-sh-jump="hardware"]').click();
    expect(win.textContent).toContain('TPM 2.0');
    win.querySelector('#sechub-tab-overview').click();

    // Axe audit on Overview
    let axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);

    // Keyboard ArrowRight switches tab and preserves focus on the tab strip
    const tablist = win.querySelector('#sechub-tablist');
    const overviewTab = win.querySelector('#sechub-tab-overview');
    overviewTab.focus();
    tablist.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(document.activeElement?.id).toBe('sechub-tab-ransomware');
    expect(win.textContent).toContain('Canary file modified');
    expect(win.textContent).toContain('192.168.1.40');
    axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);

    // ArrowRight -> Malware
    tablist.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(document.activeElement?.id).toBe('sechub-tab-malware');
    expect(win.textContent).toContain('invoice.exe');
    axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);

    // ArrowRight -> Network (verifies real ip_block.until expiry is rendered, not Permanent)
    tablist.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(document.activeElement?.id).toBe('sechub-tab-network');
    expect(win.textContent).toContain('203.0.113.5');
    expect(win.textContent).toContain('Until ');
    expect(win.textContent).toContain('198.51.100.22');
    axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);

    // End -> Hardware
    tablist.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    expect(document.activeElement?.id).toBe('sechub-tab-hardware');
    expect(win.textContent).toContain('TPM 2.0');
    expect(win.textContent).toContain('immich');
    expect(win.textContent).toContain('ollama:11434');
    axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);

    // ArrowLeft -> Network, then Home -> Overview
    tablist.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(document.activeElement?.id).toBe('sechub-tab-network');
    tablist.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    expect(document.activeElement?.id).toBe('sechub-tab-overview');
  });

  it('wires ransomware, malware (confirmed delete), firewall, IP block, port filter, and hardware actions correctly', async () => {
    apiGet.mockResolvedValue(sampleSummary());
    apiPost.mockResolvedValue({ status: 'ok' });
    apiPut.mockResolvedValue({ status: 'ok' });
    apiDelete.mockResolvedValue({ status: 'ok' });

    await openSecurityApp({ tab: 'ransomware' });
    const win = document.getElementById(WIN_ID);

    win.querySelector('[data-sh-act="rg-unfreeze"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/security/ransomware/unfreeze', {}));
    await waitIdle(win);
    expect(showDangerConfirm).toHaveBeenCalled();

    win.querySelector('[data-sh-act="rg-canaries-off"]').click();
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledWith('/api/security/ransomware', { canaries: false }));
    await waitIdle(win);

    win.querySelector('[data-sh-act="rg-disable"]').click();
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledWith('/api/security/ransomware', { enabled: false }));
    await waitIdle(win);

    win.querySelector('#sechub-tab-malware').click();
    win.querySelector('[data-sh-mw-restore="q-1"]').click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/security/malware-scan/quarantine/q-1/restore', {})
    );
    await waitIdle(win);

    // Confirmed quarantine delete passes { confirmed: true } to avoid double-prompting 428
    win.querySelector('[data-sh-mw-delete="q-1"]').click();
    await vi.waitFor(() =>
      expect(apiDelete).toHaveBeenCalledWith('/api/security/malware-scan/quarantine/q-1', { confirmed: true })
    );
    await waitIdle(win);

    const cb = win.querySelector('[data-sh-mw-kind="upload"]');
    cb.checked = true;
    cb.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledWith('/api/security/malware-scan', { upload: true }));
    await waitIdle(win);

    win.querySelector('[data-sh-act="mw-disable"]').click();
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledWith('/api/security/malware-scan', { enabled: false }));
    await waitIdle(win);

    win.querySelector('#sechub-tab-network').click();
    win.querySelector('[data-sh-act="fw-keep"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/security/firewall/keep', {}));
    await waitIdle(win);

    win.querySelector('[data-sh-act="fw-back"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/security/firewall/back', {}));
    await waitIdle(win);

    win.querySelector('[data-sh-act="fw-disable"]').click();
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/security/firewall', { enabled: false, outside: { web: false } })
    );
    await waitIdle(win);

    win.querySelector('[data-sh-port-filter="exposed"]').click();
    expect(win.querySelectorAll('.sechub-table tbody tr')).toHaveLength(1);

    win.querySelector('[data-sh-unblock="203.0.113.5"]').click();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/security/ip-blocks/203.0.113.5'));
    await waitIdle(win);

    win.querySelector('[data-sh-quick-block="198.51.100.22"]').click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/security/ip-blocks', {
        ip: '198.51.100.22',
        reason: 'Failed sign-ins',
        hours: 24,
      })
    );
    await waitIdle(win);

    const ipInput = win.querySelector('#sechub-block-form input[name="ip"]');
    ipInput.value = '198.51.100.99';
    ipInput.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('#sechub-block-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/security/ip-blocks', {
        ip: '198.51.100.99',
        reason: 'blocked by an admin',
        hours: 24,
      })
    );
    await waitIdle(win);

    win.querySelector('#sechub-tab-hardware').click();
    win.querySelector('[data-sh-act="ascan-now"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/docker/scan/now', {}));
    await waitIdle(win);

    win.querySelector('[data-sh-act="ascan-off"]').click();
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledWith('/api/docker/scan/settings', { on: false }));
    await waitIdle(win);

    win.querySelector('[data-shw="max"]').click();
    expect(applyWindowSnap).toHaveBeenCalledWith(win, 'maximize', DOCK_ID);
    win.querySelector('[data-shw="max"]').click();
    expect(restoreWindowSnap).toHaveBeenCalledWith(win, DOCK_ID);
    win.querySelector('[data-shw="min"]').click();
    expect(dockMock.minimize).toHaveBeenCalledWith(DOCK_ID);
    win.querySelector('[data-shw="close"]').click();
    expect(dockMock.unregister).toHaveBeenCalledWith(DOCK_ID);
    expect(document.getElementById(WIN_ID)).toBeNull();
  });

  it('handles load errors, zero-count hidden badges, and localized firewall why_not codes', async () => {
    apiGet.mockRejectedValueOnce(new Error('Network offline'));
    await openSecurityApp();
    const win = document.getElementById(WIN_ID);
    expect(win.textContent).toContain('Network offline');

    apiGet.mockResolvedValueOnce({
      posture: { status: 'ok', score: 100, grade: 'A', attention_count: 0, evaluated_at: 0 },
      overview: {
        advisor: { score: 100, grade: 'A', checks: [], issues: [], evaluated_at: 0 },
        alerts: [],
        updates: { on: false, last: null, kernel_without_zfs: '', failed: false, restart_needed: false },
        mfa_required_roles: [],
      },
      ransomware: { guard: { enabled: false, canaries: false, frozen: false, canary_count: 0 }, events: [] },
      malware: { scanner: { enabled: false, running: false, ready: false, quarantine: [], kinds: {} } },
      network: {
        firewall: { enabled: false, possible: false, why_not: 'host', home: [], trial: null },
        ip_blocks: [],
        listening_ports: { supported: false, total_count: 0, exposed_count: 0, ports: [] },
        failed_signins: [],
      },
      hardware: {
        host: { tpm_present: false, secure_boot: 'legacy_bios', aes_ni: false, crypto_flags: [] },
        secure_boot_status: 'off',
        app_scan: { on: false, pinned: false, job: null, apps: [], last_error: 'DB unreachable' },
        exposed_ai_runtimes: [],
      },
    });
    win.querySelector('[data-sh-act="refresh"]').click();
    await waitIdle(win);
    expect(win.textContent).toContain('No urgent security issues found.');

    // Zero-count tab badges have hidden attribute and .hidden class
    for (const badge of win.querySelectorAll('.sechub-tab-badge')) {
      expect(badge.hidden).toBe(true);
      expect(badge.classList.contains('hidden')).toBe(true);
      expect(badge.classList.contains('is-crit')).toBe(false);
      expect(badge.classList.contains('is-warn')).toBe(false);
    }

    // Firewall why_not='host' maps to human-readable message (not raw "host")
    win.querySelector('#sechub-tab-network').click();
    const fwBtn = win.querySelector('[data-sh-act="fw-enable"]');
    expect(fwBtn.hasAttribute('disabled')).toBe(true);
    expect(fwBtn.getAttribute('title')).toContain('Companion mode');

    // Unpinned container scan button is disabled with title
    win.querySelector('#sechub-tab-hardware').click();
    const scanBtn = win.querySelector('[data-sh-act="ascan-on"]');
    expect(scanBtn.hasAttribute('disabled')).toBe(true);
    expect(scanBtn.getAttribute('title')).toBeTruthy();
  });

  it('makes #/security-hub reachable via router and enforces admin-only route access while keeping #/security intact', async () => {
    expect(routeFromHash('#/security-hub')).toBe('security-hub');
    expect(routeFromHash('#/security')).toBe('security');

    const actualRouteAccess = await vi.importActual('../route-access.js');
    expect(actualRouteAccess.ROUTE_SCOPES['security-hub']).toEqual(['system:config']);
    expect(actualRouteAccess.ROUTE_ROLES_OUT['security-hub']).toEqual(['kid', 'guest', 'share_user']);
    expect(actualRouteAccess.canOpen('security-hub', { role_id: 'admin', scopes: ['system:config'] })).toBe(true);
    expect(actualRouteAccess.canOpen('security-hub', { role_id: 'kid', scopes: ['system:config'] })).toBe(false);
    expect(actualRouteAccess.canOpen('security-hub', { role_id: 'guest', scopes: ['shares:read'] })).toBe(false);
    expect(actualRouteAccess.canOpen('security-hub', { role_id: 'share_user', scopes: ['shares:read'] })).toBe(false);
    expect(actualRouteAccess.ROUTE_SCOPES.security).toEqual(['system:config']);
  });

  it('renders board canvas layout: top bar, verdict banner with single primary CTA, Needs a look, Protection areas, and right rail', async () => {
    apiGet.mockResolvedValue(sampleSummary());
    await openSecurityApp();

    const win = document.getElementById(WIN_ID);
    expect(win.querySelector('.sechub-h1')?.textContent).toBe('Security');
    expect(win.querySelector('.sechub-status-line')?.textContent).toContain(
      'Firewall and ransomware protection are on'
    );

    // Tablist watched by watchSideScroll
    const tablist = win.querySelector('#sechub-tablist');
    expect(tablist?.dataset.sideWatch).toBe('1');

    // Hero verdict banner shows plain Why / What to do and holds the single filled primary button on Overview
    const verdict = win.querySelector('#sechub-hero');
    expect(verdict?.classList.contains('sechub-verdict')).toBe(true);
    expect(verdict?.classList.contains('is-crit')).toBe(true);
    expect(verdict?.textContent).toContain('Why:');
    expect(verdict?.textContent).toContain('What to do:');
    const primaryBtns = win.querySelectorAll('.sechub-panel .sechub-btn.is-primary');
    expect(primaryBtns).toHaveLength(1);
    expect(primaryBtns[0].getAttribute('data-sh-jump')).toBe('ransomware');

    // Asymmetric 2-column canvas: Needs a look + Protection areas tiles + right rail At a glance & What Security watches
    expect(win.querySelector('.sechub-overview-grid')).not.toBeNull();
    expect(win.querySelectorAll('.sechub-need').length).toBeGreaterThan(0);
    expect(win.querySelectorAll('.sechub-area-tile')).toHaveLength(4);
    expect(win.querySelectorAll('.sechub-glance-item')).toHaveLength(4);
    expect(win.querySelectorAll('.sechub-watches-list li')).toHaveLength(4);

    // Clicking hero primary CTA jumps directly to top-priority Ransomware Guard tab and exposes protected snapshots disclosure
    primaryBtns[0].click();
    expect(win.querySelector('#sechub-tab-ransomware')?.getAttribute('aria-selected')).toBe('true');
    expect(win.querySelector('.sechub-details')?.textContent).toContain('pool/media@rg-1');

    // Malware quarantine uses .kb-datatable-wrap / .kb-datatable
    win.querySelector('#sechub-tab-malware').click();
    expect(win.querySelector('.kb-datatable-wrap .kb-datatable')).not.toBeNull();

    // Network firewall exposes expandable nftables rules disclosure and .kb-datatable ports table
    win.querySelector('#sechub-tab-network').click();
    expect(win.querySelector('.sechub-details')?.textContent).toContain('table inet kiboto');
    expect(win.querySelector('.kb-datatable-wrap .kb-datatable.sechub-table')).not.toBeNull();

    // Hardware tab exposes expandable TPM/RNG/crypto flags disclosure and .kb-datatable for vulnerable apps
    win.querySelector('#sechub-tab-hardware').click();
    expect(win.querySelector('.sechub-details')?.textContent).toContain('tpm-rng-0');
    expect(win.querySelector('.sechub-details')?.textContent).toContain('sha_ni');
    expect(win.querySelector('.kb-datatable-wrap .kb-datatable')).not.toBeNull();
  });

  it("says in the reader's language why the scan's database could not be downloaded", async () => {
    await setLanguage('de');
    const summary = sampleSummary();
    const error = 'Not enough room in the data folder.';
    const words = { last_error: error, last_error_id: 'ascan.no_room', last_error_params: { need: 5, free: 2 } };
    summary.hardware.app_scan = { on: true, pinned: true, job: null, apps: [], ...words };
    apiGet.mockResolvedValue(summary);
    await openSecurityApp();
    const win = document.getElementById(WIN_ID);
    await waitIdle(win);
    win.querySelector('#sechub-tab-hardware').click();
    const said = win.querySelector('.sechub-error').textContent;
    expect(said).toContain('Der Download braucht 5 GB, frei sind 2 GB.');
    expect(said).not.toContain(error);
  });

  it('shows suggested fixes under the container scan only while it is on, read again after each summary (later-security)', async () => {
    const summary = sampleSummary();
    summary.hardware.app_scan = { on: true, pinned: true, job: null, apps: [], last_error: '' };
    const fixes = {
      on: true,
      days: 90,
      apps: [
        {
          name: 'photos-server',
          image: 'photos:1.118.2',
          worst: 'HIGH',
          total: 1,
          fixed: 1,
          serious: 1,
          update: { state: 'none', facts: null },
          suggestions: [{ kind: 'update', fixes: 1, of: 1, update: 'none' }],
          findings: [],
          more: 1,
          dismissed: [],
        },
      ],
    };
    apiGet.mockImplementation((url) => Promise.resolve(url === '/api/security-hub/app-fixes' ? fixes : summary));
    await openSecurityApp();
    const win = document.getElementById(WIN_ID);
    await waitIdle(win);
    expect(apiGet).not.toHaveBeenCalledWith('/api/security-hub/app-fixes'); // not before its tab is shown
    win.querySelector('#sechub-tab-hardware').click();
    await vi.waitFor(() => expect(win.querySelector('#sechub-fixes-root .secfix-card')).not.toBeNull());
    expect(win.querySelector('#sechub-fixes-root').textContent).toContain('Fixed upstream: 1 of 1');
    const reads = () => apiGet.mock.calls.filter(([u]) => u === '/api/security-hub/app-fixes').length;
    expect(reads()).toBe(1);
    win.querySelector('#sechub-tab-overview').click();
    win.querySelector('#sechub-tab-hardware').click(); // drawn again from what it has
    expect(win.querySelector('#sechub-fixes-root .secfix-card')).not.toBeNull();
    expect(reads()).toBe(1);
    win.querySelector('[data-sh-act="refresh"]').click();
    await waitIdle(win);
    await vi.waitFor(() => expect(reads()).toBe(2));
    summary.hardware.app_scan.on = false;
    win.querySelector('[data-sh-act="refresh"]').click();
    await waitIdle(win);
    expect(win.querySelector('#sechub-fixes-root')).toBeNull();
  });

  it('renders calm healthy verdict, clean empty states, light mode, phone mode, and German copy with 0 axe violations', async () => {
    const healthySummary = {
      posture: { status: 'ok', score: 100, grade: 'A', attention_count: 0, evaluated_at: 1734400000 },
      overview: {
        advisor: { score: 100, grade: 'A', checks: [], issues: [], evaluated_at: 1734400000 },
        alerts: [],
        updates: { on: true, last: 1734400000, kernel_without_zfs: '', failed: false, restart_needed: false },
        mfa_required_roles: ['admin'],
      },
      ransomware: {
        guard: { enabled: true, canaries: true, frozen: false, canary_count: 4, watch_mode: 'inotify' },
        events: [],
      },
      malware: {
        scanner: { enabled: true, running: true, ready: true, scanned: 12, found: 0, quarantine: [], kinds: {} },
      },
      network: {
        firewall: { enabled: true, possible: true, why_not: '', home: ['192.168.1.0/24'], trial: null },
        ip_blocks: [],
        listening_ports: { supported: true, total_count: 1, exposed_count: 0, ports: [] },
        failed_signins: [],
      },
      hardware: {
        host: { tpm_present: true, tpm_version: '2.0', secure_boot: 'enabled', aes_ni: true, crypto_flags: ['aes'] },
        secure_boot_status: 'on',
        app_scan: { on: true, pinned: true, job: null, apps: [], last_error: '' },
        exposed_ai_runtimes: [],
      },
    };

    document.body.classList.add('theme-light', 'phone-shell', 'mobile-mode');
    apiGet.mockResolvedValue(healthySummary);
    await openSecurityApp();

    const win = document.getElementById(WIN_ID);
    const verdict = win.querySelector('#sechub-hero');
    expect(verdict?.classList.contains('is-ok')).toBe(true);
    expect(verdict?.textContent).toContain('Everything looks well protected.');
    expect(verdict?.textContent).toContain('No urgent security issues found.');
    expect(win.querySelectorAll('.sechub-need')).toHaveLength(0);

    // Clean empty quarantine copy
    win.querySelector('#sechub-tab-malware').click();
    expect(win.textContent).toContain('No quarantined files. Everything scanned came back clean.');

    // Axe audit in light + phone shell mode
    win.querySelector('#sechub-tab-overview').click();
    let axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);

    // German locale check + axe audit
    await setLanguage('de');
    win.querySelector('[data-sh-act="refresh"]').click();
    await waitIdle(win);
    expect(win.textContent).toContain('Alles sieht gut geschützt aus.');
    expect(win.textContent).toContain('Schutzbereiche');
    expect(win.textContent).toContain('Auf einen Blick');
    axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);
  });

  it('formats object-shaped ransomware snapshots, aligns verdict banner with pending needs, and updates tab labels on kiboto:lang-changed', async () => {
    const summary = sampleSummary();
    summary.posture = { status: 'ok', score: 100, grade: 'A', attention_count: 0, evaluated_at: 1734400000 };
    summary.overview.advisor = { score: 100, grade: 'A', checks: [], issues: [], evaluated_at: 1734400000 };
    summary.overview.updates = {
      on: true,
      last: 1734400000,
      kernel_without_zfs: '',
      failed: false,
      restart_needed: true,
      restart_packages: ['linux-image-amd64'],
    };
    summary.ransomware.guard.frozen = false;
    summary.ransomware.guard.snapshots = [
      { pool: 'tank', share: 'photos', name: 'tank/photos@rg-1', ok: true },
      { pool: 'backup', share: 'docs', ok: false, error: 'pool asleep' },
    ];
    summary.malware.scanner.quarantine = [];
    summary.network.firewall.trial = null;
    summary.hardware.secure_boot_status = 'on';
    summary.hardware.app_scan.apps = [];

    apiGet.mockResolvedValue(summary);
    await openSecurityApp();

    const win = document.getElementById(WIN_ID);
    const verdict = win.querySelector('#sechub-hero');
    expect(verdict?.classList.contains('is-warn')).toBe(true);
    expect(verdict?.classList.contains('is-ok')).toBe(false);
    expect(verdict?.textContent).toContain('1 thing needs a look');
    expect(verdict?.textContent).toContain('Needs review');
    expect(verdict?.textContent).not.toContain('Everything looks well protected.');

    // Object-shaped rg.snapshots render human-readable names and error details (never [object Object])
    win.querySelector('#sechub-tab-ransomware').click();
    const detailsText = win.querySelector('.sechub-details')?.textContent || '';
    expect(detailsText).toContain('tank/photos@rg-1');
    expect(detailsText).toContain('backup/docs — pool asleep');
    expect(detailsText).not.toContain('[object Object]');

    // Live language switch updates tab strip labels and window title via kiboto:lang-changed
    await setLanguage('de');
    window.dispatchEvent(new CustomEvent('kiboto:lang-changed', { detail: { lang: 'de' } }));
    expect(win.querySelector('#sechub-win-title')?.textContent).toBe('Sicherheit');
    expect(win.querySelector('#sechub-tab-overview .sechub-tab-label')?.textContent).toBe('Übersicht');
    expect(win.querySelector('#sechub-tab-network .sechub-tab-label')?.textContent).toBe('Netzwerk & Zugriff');
  });

  it('supports guided remediation, deep links, passed fold, baseline switch, snooze/resume, sparkline, scan, schedule, and export', async () => {
    const summary = sampleSummary();
    summary.overview.advisor = {
      score: 70,
      grade: 'C',
      status: 'warning',
      baseline: 'home',
      suppressed_count: 1,
      checks: [
        {
          id: 'https',
          name: 'HTTPS enabled',
          category: 'Network',
          passed: true,
          penalty: 0,
          severity: 'info',
          details: 'TLS active on port 443',
        },
        {
          id: 'smb_guest_access',
          name: 'SMB Guest Access',
          category: 'Storage & Shares',
          passed: false,
          penalty: 20,
          severity: 'high',
          details: 'Guest share open',
          remediation: 'Disable guest access on SMB shares.',
          fix: 'smb_guest_access',
          fix_label: 'Make them private',
          action_url: '#action:open-storage-shares',
        },
        {
          id: 'admin_mfa',
          name: 'Admin 2FA',
          category: 'Authentication',
          passed: false,
          penalty: 15,
          severity: 'high',
          details: 'Admin accounts lack 2FA',
          remediation: 'Enable 2FA in My Account.',
          action_url: '#action:open-users-mfa',
        },
        {
          id: 'stale_api_tokens',
          name: 'API Token Hygiene',
          category: 'Credentials',
          passed: false,
          suppressed: true,
          suppression: { reason: 'Legacy script', until: 1735000000, by: 'admin', at: 1734400000 },
          penalty: 0,
          severity: 'low',
          details: '1 stale token',
        },
      ],
      issues: [{ id: 'sec-issue-smb-guest', severity: 'high', title: 'SMB guest' }],
      evaluated_at: 1734400000,
    };
    summary.overview.history = [
      { ts: 1734300000, day: '2026-12-16', score: 65, grade: 'C', status: 'warn' },
      { ts: 1734400000, day: '2026-12-17', score: 70, grade: 'C', status: 'warn' },
    ];
    summary.overview.schedule = {
      enabled: false,
      interval_hours: 24,
      notify_on_drop: true,
      last_run_at: 1734350000,
    };

    apiGet.mockResolvedValue(summary);
    apiPost.mockResolvedValue({ status: 'ok' });
    apiPut.mockResolvedValue({ status: 'ok' });
    apiDelete.mockResolvedValue({ status: 'ok' });
    apiRequest.mockResolvedValue({
      ok: true,
      headers: new Headers({ 'content-disposition': 'attachment; filename="kiboto-security-report-2026-12-17.json"' }),
      blob: async () => new Blob(['{}'], { type: 'application/json' }),
    });
    const origCreateObjectURL = window.URL.createObjectURL;
    const origRevokeObjectURL = window.URL.revokeObjectURL;
    window.URL.createObjectURL = vi.fn(() => 'blob:mock-report');
    window.URL.revokeObjectURL = vi.fn();

    await openSecurityApp();
    const win = document.getElementById(WIN_ID);

    // Real remediation text, passed fold inside <details>, sparkline SVG with role="img", and suppressed check
    expect(win.textContent).toContain('Disable guest access on SMB shares.');
    expect(win.querySelector('.sechub-details')?.textContent).toContain('Passed checks (1)');
    expect(win.querySelector('svg.sechub-sparkline[role="img"]')).not.toBeNull();
    expect(win.textContent).toContain('+5');
    expect(win.textContent).toContain('Legacy script');

    // Deep link #action:open-users-mfa opens account pane
    win.querySelector('[data-sh-action-url="#action:open-users-mfa"]').click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-sec-system-group', 'mgmt-pane-account');

    // Direct one-click Fix now button posts to security-posture/fix/{id}
    win.querySelector('[data-sh-fix="smb_guest_access"]').click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/system/security-posture/fix/smb_guest_access', {})
    );
    await waitIdle(win);

    // Baseline switch Home -> Strict
    win.querySelector('[data-sh-baseline="strict"]').click();
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledWith('/api/security-hub/policy', { baseline: 'strict' }));
    await waitIdle(win);

    // Inline snooze drawer -> 30 days + reason
    win.querySelector('[data-sh-snooze-toggle="admin_mfa"]').click();
    win.querySelector('[data-sh-snooze-days="30"]').click();
    const reasonInput = win.querySelector('[data-sh-snooze-reason]');
    reasonInput.value = 'Rolling out passkeys';
    reasonInput.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('[data-sh-snooze-submit="admin_mfa"]').click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/security-hub/checks/admin_mfa/snooze', {
        days: 30,
        reason: 'Rolling out passkeys',
      })
    );
    await waitIdle(win);

    // Resume suppressed check
    win.querySelector('[data-sh-unsnooze="stale_api_tokens"]').click();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/security-hub/checks/stale_api_tokens/snooze'));
    await waitIdle(win);

    // Run check topbar button & Export JSON / Markdown
    win.querySelector('[data-sh-act="run-scan"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/security-hub/scan', {}));
    await waitIdle(win);

    win.querySelector('[data-sh-act="export-json"]').click();
    await vi.waitFor(() =>
      expect(apiRequest).toHaveBeenCalledWith('/api/security-hub/report?format=json', { method: 'GET' })
    );
    expect(window.URL.revokeObjectURL).not.toHaveBeenCalled();
    await waitIdle(win);

    win.querySelector('[data-sh-act="export-md"]').click();
    await vi.waitFor(() =>
      expect(apiRequest).toHaveBeenCalledWith('/api/security-hub/report?format=md', { method: 'GET' })
    );
    await waitIdle(win);
    window.URL.createObjectURL = origCreateObjectURL;
    window.URL.revokeObjectURL = origRevokeObjectURL;

    // Scheduled checks form submit
    const schedForm = win.querySelector('#sechub-schedule-form');
    schedForm.querySelector('input[name="enabled"]').checked = true;
    schedForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/security-hub/schedule', {
        enabled: true,
        interval_hours: 24,
        notify_on_drop: true,
      })
    );
    await waitIdle(win);

    const axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);
  });

  it('wires IP policy, allowlist, blocklist search/filter, active sessions, and ransomware threshold/test-alert controls', async () => {
    const summary = sampleSummary();
    mockUser = { id: 'u-admin', username: 'admin', role_id: 'admin', scopes: ['system:config'] };
    summary.network.ip_block_policy = {
      auto_block_enabled: true,
      fail_limit: 10,
      fail_window_minutes: 15,
      block_hours: 2,
    };
    summary.network.caller_ip = '192.168.1.50';
    summary.network.ip_allowlist = [
      { cidr: '10.99.0.0/24', note: 'KIBOTO_TRUSTED_IPS', source: 'env', readonly: true },
      { cidr: '198.51.100.0/24', note: 'Office', source: 'user', readonly: false },
    ];
    summary.network.ip_blocks = [
      { ip: '203.0.113.5', reason: 'Temp brute force', since: 1734399000, until: 1734403000 },
      { ip: '203.0.113.9', reason: 'Permanent ban', since: 1734399000, until: null },
    ];
    summary.network.active_sessions = [
      {
        id: '111111111111',
        user_id: 'u-admin',
        username: 'admin',
        role_id: 'admin',
        device: 'Chrome on Mac',
        ip_address: '192.168.1.50',
        last_active_at: 1734400000,
        is_current: true,
        can_revoke: false,
      },
      {
        id: '222222222222',
        user_id: 'u-admin',
        username: 'admin',
        role_id: 'admin',
        device: 'Safari on iPhone',
        ip_address: '192.168.1.51',
        last_active_at: 1734399000,
        is_current: false,
        can_revoke: true,
      },
      {
        id: '333333333333',
        user_id: 'u-kid',
        username: 'kid1',
        role_id: 'kid',
        device: 'Firefox on Linux',
        ip_address: '192.168.1.52',
        last_active_at: 1734398000,
        is_current: false,
        can_revoke: true,
      },
    ];

    apiGet.mockResolvedValue(summary);
    apiPost.mockResolvedValue({ status: 'ok' });
    apiPut.mockResolvedValue({ status: 'ok' });
    apiDelete.mockResolvedValue({ status: 'ok' });

    await openSecurityApp({ tab: 'network' });
    const win = document.getElementById(WIN_ID);

    // Env allowlist entry has disabled Remove button with title
    const envRm = win.querySelector('[data-sh-allowlist-remove="10.99.0.0/24"]');
    expect(envRm?.hasAttribute('disabled')).toBe(true);
    expect(envRm?.getAttribute('title')).toBeTruthy();

    // Allow my IP helper
    win.querySelector('[data-sh-allow-my-ip="192.168.1.50"]').click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/security/ip-allowlist', { cidr: '192.168.1.50', note: 'Admin IP' })
    );
    await waitIdle(win);

    // Remove user allowlist entry
    win.querySelector('[data-sh-allowlist-remove="198.51.100.0/24"]').click();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/security/ip-allowlist/198.51.100.0%2F24'));
    await waitIdle(win);

    // Save IP auto-block policy
    win.querySelector('#sechub-ip-policy-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/security/ip-block-policy', {
        auto_block_enabled: true,
        fail_limit: 10,
        fail_window_minutes: 15,
        block_hours: 2,
      })
    );
    await waitIdle(win);

    // Blocklist filter (Permanent only) & search
    win.querySelector('[data-sh-block-filter="perm"]').click();
    expect(win.textContent).toContain('203.0.113.9');
    expect(win.textContent).not.toContain('203.0.113.5');
    win.querySelector('[data-sh-block-filter="all"]').click();
    const search = win.querySelector('#sechub-block-search');
    search.value = 'Temp brute';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => {
      expect(win.textContent).toContain('203.0.113.5');
      expect(win.textContent).not.toContain('203.0.113.9');
    });

    // Active sessions: sign out another user (uses showDangerConfirm) & revoke other self sessions
    win.querySelector('[data-sh-revoke-session="333333333333"]').click();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/security-hub/sessions/333333333333'));
    await waitIdle(win);

    win.querySelector('[data-sh-act="revoke-other-sessions"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/security-hub/sessions/revoke-others', {}));
    await waitIdle(win);

    let axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);

    // Ransomware tab: Send test alert + Tune thresholds form
    win.querySelector('#sechub-tab-ransomware').click();
    win.querySelector('[data-sh-act="rg-test-alert"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/security/ransomware/test-alert', {}));
    await waitIdle(win);

    win
      .querySelector('#sechub-rg-thresholds-form')
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/security/ransomware', {
        rename_delete_limit: 25,
        suspicious_limit: 3,
      })
    );
    await waitIdle(win);

    axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);
  });

  it('preserves blocklist search input DOM identity and open disclosures, routes #action:open-apps-updates to openContainersManager, and renders https:// action_url as external links', async () => {
    const summary = sampleSummary();
    summary.ransomware.guard.frozen = false;
    summary.malware.scanner.quarantine = [];
    summary.overview.updates.failed = false;
    summary.overview.updates.restart_needed = false;
    summary.network.firewall.trial = null;
    summary.hardware.secure_boot_status = 'on';
    summary.hardware.app_scan.apps = [];
    summary.overview.advisor = {
      score: 75,
      grade: 'B',
      status: 'good',
      baseline: 'strict',
      suppressed_count: 0,
      checks: [
        {
          id: 'external_docs_check',
          name: 'External Guide Check',
          category: 'Network',
          passed: false,
          penalty: 15,
          severity: 'high',
          details: 'External guide required',
          remediation: 'Follow the setup docs.',
          action_url:
            'https://github.com/fr0styx/kiboto/blob/main/docs/REVERSE_PROXY.md#3b-https-at-home-without-a-proxy',
        },
        {
          id: 'https_transport',
          name: 'HTTPS Transport Encryption',
          category: 'Network',
          passed: false,
          penalty: 10,
          severity: 'medium',
          details: 'Plain HTTP active',
          remediation: 'Enable HTTPS.',
          action_url:
            'https://github.com/fr0styx/kiboto/blob/main/docs/REVERSE_PROXY.md#3b-https-at-home-without-a-proxy',
        },
        {
          id: 'app_scan',
          name: 'Known weaknesses in app images',
          category: 'Apps',
          passed: false,
          penalty: 5,
          severity: 'medium',
          details: '1 app needs update',
          remediation: 'Update affected apps.',
          action_url: '#action:open-apps-updates',
        },
      ],
      issues: [{ id: 'sec-issue-https-transport', severity: 'high', title: 'HTTP' }],
      evaluated_at: 1734400000,
    };
    summary.network.ip_blocks = [
      { ip: '203.0.113.5', reason: 'Temp brute force', since: 1734399000, until: 1734403000 },
      { ip: '203.0.113.9', reason: 'Permanent ban', since: 1734399000, until: null },
    ];

    window.openContainersManager = vi.fn();
    apiGet.mockResolvedValue(summary);

    await openSecurityApp();
    const win = document.getElementById(WIN_ID);

    // External https:// action_url renders real <a target="_blank" rel="noopener noreferrer"> in Verdict Banner & Needs
    const verdictLink = win.querySelector('#sechub-hero a.sechub-btn.is-primary');
    expect(verdictLink?.getAttribute('href')).toContain('REVERSE_PROXY.md');
    expect(verdictLink?.getAttribute('target')).toBe('_blank');
    expect(verdictLink?.getAttribute('rel')).toBe('noopener noreferrer');
    const needLink = win.querySelector('.sechub-need a.sechub-btn');
    expect(needLink?.getAttribute('href')).toContain('REVERSE_PROXY.md');

    // https_transport routes to built-in openHttpsGuideModal()
    const openHttps = vi.fn();
    window.openHttpsGuideModal = openHttps;
    win.querySelector('[data-sh-action-url="#action:open-https-guide"]').click();
    expect(openHttps).toHaveBeenCalledTimes(1);
    delete window.openHttpsGuideModal;

    // #action:open-apps-updates invokes window.openContainersManager({ view: 'updates' })
    win.querySelector('[data-sh-action-url="#action:open-apps-updates"]').click();
    expect(window.openContainersManager).toHaveBeenCalledWith({ view: 'updates' });
    delete window.openContainersManager;

    // Network tab: blocklist search & filter update ONLY #sechub-blocks-list, preserving input identity & open <details>
    win.querySelector('#sechub-tab-network').click();
    const fwDetails = win.querySelector('.sechub-details');
    fwDetails.open = true;
    const policyFailInput = win.querySelector('#sechub-ip-policy-form input[name="fail_limit"]');
    policyFailInput.value = '42';

    const searchInput = win.querySelector('#sechub-block-search');
    searchInput.value = 'Permanent';
    searchInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelector('#sechub-block-search')).toBe(searchInput);
    expect(fwDetails.open).toBe(true);
    expect(win.querySelector('#sechub-ip-policy-form input[name="fail_limit"]').value).toBe('42');
    await vi.waitFor(() => {
      expect(win.querySelector('#sechub-blocks-list')?.textContent).toContain('203.0.113.9');
      expect(win.querySelector('#sechub-blocks-list')?.textContent).not.toContain('203.0.113.5');
    });

    // Segmented block filter also preserves DOM identity
    win.querySelector('[data-sh-block-filter="temp"]').click();
    expect(win.querySelector('#sechub-block-search')).toBe(searchInput);
    expect(fwDetails.open).toBe(true);
  });

  it('aligns Overview tab badge, hero banner, Needs a look, and #action:open-people across Home, Strict, and deduplicated findings', async () => {
    const cleanBase = () => {
      const s = sampleSummary();
      s.ransomware.guard.frozen = false;
      s.malware.scanner.quarantine = [];
      s.overview.updates.failed = false;
      s.overview.updates.restart_needed = false;
      s.network.firewall.trial = null;
      s.hardware.secure_boot_status = 'on';
      s.hardware.app_scan.apps = [];
      return s;
    };

    // 1. Home baseline: 1 actionable high check + 1 info (penalty 0) check + 1 Home LAN HTTP (penalty 0) check
    const homeSummary = cleanBase();
    homeSummary.posture = {
      status: 'warn',
      score: 75,
      grade: 'B',
      attention_count: 1,
      ransomware_frozen: false,
      quarantine_count: 0,
      issues_count: 1,
      evaluated_at: 1734400000,
    };
    homeSummary.overview.advisor = {
      score: 75,
      grade: 'B',
      status: 'good',
      baseline: 'home',
      suppressed_count: 0,
      checks: [
        {
          id: 'admin_mfa',
          name: 'Administrator Two-Factor Authentication (2FA)',
          category: 'Authentication',
          passed: false,
          penalty: 25,
          severity: 'high',
          details: '1 administrator lacks 2FA',
          remediation: 'Enable 2FA in My Account.',
          action_url: '#action:open-users-mfa',
        },
        {
          id: 'sec_superadmin_redundancy',
          name: 'A second administrator',
          category: 'Authentication',
          passed: false,
          penalty: 0,
          severity: 'info',
          details: '1 administrator account(s) can manage this NAS',
          remediation: 'Add a second administrator account under Settings → People so you cannot lose access.',
          action_url: '#action:open-people',
        },
        {
          id: 'https_transport',
          name: 'HTTPS Transport Encryption',
          category: 'Network',
          passed: false,
          penalty: 0,
          severity: 'low',
          details: 'Plain HTTP on the home network',
        },
      ],
      issues: [
        {
          id: 'sec-issue-admin-mfa',
          check_id: 'admin_mfa',
          severity: 'high',
          title: 'Admin 2FA disabled',
          action_url: '#action:open-users-mfa',
        },
      ],
      evaluated_at: 1734400000,
    };

    apiGet.mockResolvedValueOnce(homeSummary);
    await openSecurityApp();
    const win = document.getElementById(WIN_ID);

    expect(win.querySelector('#sechub-tab-overview .sechub-tab-badge')?.textContent).toBe('1');
    expect(win.querySelector('#sechub-hero')?.textContent).toContain('1 thing needs a look');
    expect(win.querySelector('.sechub-count-chip')?.textContent).toBe('1');
    expect(win.querySelectorAll('.sechub-need')).toHaveLength(1);
    // the check is named as Settings → Security names it, with its level as a tag beside the name
    expect(win.querySelector('.sechub-need-title')?.textContent).toBe('Two-step sign-in for administrators');
    expect(win.querySelector('.sechub-need-head .sechub-pill')?.textContent).toContain('High');
    expect(win.querySelector('.sechub-need')?.textContent).not.toContain('Two-Factor');
    // the banner's Why gives the reason only: the card below already names the check
    expect(win.querySelector('#sechub-hero')?.textContent).toContain('1 administrator lacks 2FA');
    expect(win.querySelector('#sechub-hero')?.textContent).not.toContain('Two-step sign-in for administrators');
    // one main button: Run check is a plain button, and Scheduled checks is a fold card with no rule above it
    expect(win.querySelector('[data-sh-act="run-scan"]')?.classList.contains('is-primary')).toBe(false);
    expect(win.querySelector('.sechub-fold-card > details.sechub-details > summary')?.textContent).toContain(
      'Scheduled checks'
    );

    const homePeopleLink = win.querySelector('[data-sh-action-url="#action:open-people"]');
    expect(homePeopleLink?.textContent).toContain('People settings');
    homePeopleLink.click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-sec-system-group', 'mgmt-pane-users');

    // 2. Strict baseline: sec_superadmin_redundancy becomes penalty 5 / low -> 2 across all counts, button says People settings
    const strictSummary = cleanBase();
    strictSummary.posture = {
      status: 'warn',
      score: 70,
      grade: 'C',
      attention_count: 2,
      ransomware_frozen: false,
      quarantine_count: 0,
      issues_count: 2,
      evaluated_at: 1734400000,
    };
    strictSummary.overview.advisor = {
      score: 70,
      grade: 'C',
      status: 'warning',
      baseline: 'strict',
      suppressed_count: 0,
      checks: [
        {
          id: 'admin_mfa',
          name: 'Administrator Two-Factor Authentication (2FA)',
          category: 'Authentication',
          passed: false,
          penalty: 25,
          severity: 'high',
          details: '1 administrator lacks 2FA',
          remediation: 'Enable 2FA in My Account.',
          action_url: '#action:open-users-mfa',
        },
        {
          id: 'sec_superadmin_redundancy',
          name: 'A second administrator',
          category: 'Authentication',
          passed: false,
          penalty: 5,
          severity: 'low',
          details: '1 administrator account(s) can manage this NAS',
          remediation: 'Add a second administrator account under Settings → People so you cannot lose access.',
          action_url: '#action:open-people',
        },
      ],
      issues: [
        {
          id: 'sec-issue-admin-mfa',
          check_id: 'admin_mfa',
          severity: 'high',
          title: 'Admin 2FA disabled',
          action_url: '#action:open-users-mfa',
        },
        {
          id: 'sec-issue-superadmin-redundancy',
          check_id: 'sec_superadmin_redundancy',
          severity: 'low',
          title: 'Only one administrator account exists',
          action_url: '#action:open-people',
        },
      ],
      evaluated_at: 1734400000,
    };

    window.openManagementSection.mockClear();
    apiGet.mockResolvedValueOnce(strictSummary);
    win.querySelector('[data-sh-act="refresh"]').click();
    await waitIdle(win);

    expect(win.querySelector('#sechub-tab-overview .sechub-tab-badge')?.textContent).toBe('2');
    expect(win.querySelector('#sechub-hero')?.textContent).toContain('2 things need a look');
    expect(win.querySelector('.sechub-count-chip')?.textContent).toBe('2');
    const strictNeeds = Array.from(win.querySelectorAll('.sechub-need'));
    expect(strictNeeds).toHaveLength(2);
    const secondAdminCard = strictNeeds.find((el) => el.textContent.includes('A second administrator'));
    expect(secondAdminCard).toBeTruthy();
    const peopleBtn = secondAdminCard.querySelector('[data-sh-action-url="#action:open-people"]');
    expect(peopleBtn?.textContent.trim()).toBe('People settings');
    expect(secondAdminCard.textContent).not.toContain('Two-step sign-in settings');
    peopleBtn.click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-sec-system-group', 'mgmt-pane-users');

    // 3. Non-advisor attention items count in Overview tab badge & deduplicate serious apps against advisor app_scan
    const nonAdvisorSummary = cleanBase();
    nonAdvisorSummary.posture = {
      status: 'warn',
      score: 96,
      grade: 'A',
      attention_count: 3,
      ransomware_frozen: false,
      quarantine_count: 0,
      issues_count: 0,
      evaluated_at: 1734400000,
    };
    nonAdvisorSummary.overview.advisor = {
      score: 96,
      grade: 'A',
      status: 'secure',
      baseline: 'home',
      checks: [],
      issues: [],
      evaluated_at: 1734400000,
    };
    nonAdvisorSummary.overview.updates.failed = true;
    nonAdvisorSummary.hardware.secure_boot_status = 'waiting';
    nonAdvisorSummary.hardware.app_scan.apps = [{ name: 'immich', image_id: 'img-1', serious: 2, kev: 1 }];

    apiGet.mockResolvedValueOnce(nonAdvisorSummary);
    win.querySelector('[data-sh-act="refresh"]').click();
    await waitIdle(win);

    expect(win.querySelector('#sechub-tab-overview .sechub-tab-badge')?.textContent).toBe('3');
    expect(win.querySelector('#sechub-hero')?.textContent).toContain('3 things need a look');
    expect(win.querySelector('.sechub-count-chip')?.textContent).toBe('3');
    expect(win.querySelectorAll('.sechub-need')).toHaveLength(3);

    const dedupSummary = structuredClone(nonAdvisorSummary);
    dedupSummary.overview.advisor.checks = [
      {
        id: 'app_scan',
        name: 'Known weaknesses in app images',
        category: 'Apps',
        passed: false,
        penalty: 10,
        severity: 'medium',
        details: 'immich has fixable findings',
        remediation: 'Update affected apps.',
        action_url: '#action:open-apps-updates',
      },
    ];
    dedupSummary.overview.advisor.issues = [
      { id: 'sec-issue-app-scan', check_id: 'app_scan', severity: 'medium', title: 'App weaknesses' },
    ];
    dedupSummary.posture.issues_count = 1;
    dedupSummary.posture.attention_count = 3;

    apiGet.mockResolvedValueOnce(dedupSummary);
    win.querySelector('[data-sh-act="refresh"]').click();
    await waitIdle(win);

    expect(win.querySelector('#sechub-tab-overview .sechub-tab-badge')?.textContent).toBe('3');
    expect(win.querySelector('#sechub-hero')?.textContent).toContain('3 things need a look');
    expect(win.querySelector('.sechub-count-chip')?.textContent).toBe('3');
    expect(win.querySelectorAll('.sechub-need')).toHaveLength(3);
  });

  it('names a check as Settings does and words its reason from the parameters the server sent', async () => {
    const s = sampleSummary();
    s.ransomware.guard.frozen = false;
    s.malware.scanner.quarantine = [];
    s.overview.updates.failed = false;
    s.overview.updates.restart_needed = false;
    s.network.firewall.trial = null;
    s.hardware.secure_boot_status = 'on';
    s.hardware.app_scan.apps = [];
    s.posture = { ...s.posture, status: 'warn', attention_count: 1, issues_count: 1 };
    s.overview.advisor = {
      score: 90,
      grade: 'A',
      status: 'good',
      baseline: 'home',
      suppressed_count: 0,
      checks: [
        {
          id: 'snapshots_off',
          params: { folders: 'Photos, Household' },
          name: 'Snapshots (server English)',
          category: 'Data',
          passed: false,
          penalty: 10,
          severity: 'medium',
          details: 'Photos, Household: server English',
        },
      ],
      issues: [],
      evaluated_at: 1734400000,
    };
    apiGet.mockResolvedValueOnce(s);
    await openSecurityApp();
    const win = document.getElementById(WIN_ID);
    const need = win.querySelector('.sechub-need');
    expect(need?.querySelector('.sechub-need-title')?.textContent).toBe('Some shared folders have no snapshots');
    expect(need?.textContent).toContain(
      'A deleted or overwritten file in Photos, Household cannot be brought back from a snapshot.'
    );
    expect(need?.textContent).not.toContain('server English');
  });

  it('translates advisor check items, renders issue descriptions, routes updates/restart/ransomware inline, shows quarantine kind+who, schedule pill, 150/10 fallbacks, and scan toast without redundant summary refetch', async () => {
    const s = sampleSummary();
    s.overview.updates.failed = true;
    s.overview.updates.restart_needed = true;
    s.overview.updates.restart_packages = ['openssl'];
    s.overview.schedule = {
      enabled: true,
      interval_hours: 24,
      notify_on_drop: true,
      last_run_at: Math.floor(Date.now() / 1000) - 3600,
      last_score: 90,
    };
    s.overview.advisor = {
      score: 70,
      grade: 'C',
      status: 'warn',
      baseline: 'strict',
      suppressed_count: 0,
      checks: [
        {
          id: 'snapshots_off',
          params: { folders: 'Photos' },
          name: 'Snapshots server English',
          category: 'Data',
          passed: false,
          penalty: 10,
          severity: 'medium',
          details: 'Photos server English',
          remediation: 'Turn on snapshots.',
        },
        {
          id: 'ransomware_guard_off',
          name: 'Ransomware Guard Protection',
          category: 'Ransomware',
          passed: false,
          penalty: 15,
          severity: 'high',
          details: 'Ransomware Guard is turned off',
          remediation: 'Enable Ransomware Guard.',
          action_url: '#tab:ransomware',
        },
      ],
      issues: [
        {
          id: 'sec-issue-snapshots-off',
          check_id: 'snapshots_off',
          severity: 'medium',
          title: 'Snapshots off',
          description: 'Plain-English impact explanation for missing snapshots.',
        },
        {
          id: 'sec-issue-ransomware-guard-off',
          check_id: 'ransomware_guard_off',
          severity: 'high',
          title: 'Guard off',
          description: 'Ransomware Guard is disabled under Work / Strict baseline.',
        },
      ],
      evaluated_at: 1734400000,
    };
    s.ransomware.guard.rename_delete_limit = 0;
    s.ransomware.guard.suspicious_limit = 0;
    s.malware.scanner.quarantine = [
      {
        id: 'q111111111111111',
        name: 'invoice.pdf.exe',
        path: '/shares/inbox/invoice.pdf.exe',
        threat: 'Win.Test.EICAR',
        kind: 'upload_link',
        who: 'guest-link',
        at: 1734400000,
      },
    ];

    apiGet.mockResolvedValue(s);
    apiPost.mockResolvedValue({ status: 'ok', posture: s.posture, overview: s.overview });

    await openSecurityApp();
    const win = document.getElementById(WIN_ID);

    // Advisor check item uses localized title/why AND renders plain-English issue description
    const checkItems = [...win.querySelectorAll('.sechub-check-item')];
    const snapItem = checkItems.find((el) => el.textContent.includes('Some shared folders have no snapshots'));
    expect(snapItem).toBeTruthy();
    expect(snapItem.textContent).not.toContain('Snapshots server English');
    expect(snapItem.textContent).toContain('Plain-English impact explanation for missing snapshots.');

    // Direct routing for updates.failed & updates.restart_needed + inline Turn on guard on ransomware_guard_off
    expect(win.querySelector('[data-sh-action-url="#action:open-updates"]')).not.toBeNull();
    expect(win.querySelector('[data-sh-action-url="#action:open-restart"]')).not.toBeNull();
    // each opens the page that does it: Updates is a page of its own, no longer a part of About
    win.querySelector('[data-sh-action-url="#action:open-updates"]').click();
    expect(window.openManagementSection).toHaveBeenLastCalledWith('settings/system/updates', undefined);
    win.querySelector('[data-sh-action-url="#action:open-restart"]').click();
    expect(window.openManagementSection).toHaveBeenLastCalledWith('settings/system/restart', undefined);
    expect(win.querySelector('[data-sh-act="rg-enable"]')).not.toBeNull();

    // Collapsed Scheduled Checks header shows On + Next run pill
    const schedSum = win.querySelector('.sechub-sched-summary');
    expect(schedSum?.textContent).toContain('On');
    expect(schedSum?.textContent).toContain('Next:');

    // Run check shows accurate toast and does NOT call GET /api/security-hub/summary again
    const getsBefore = apiGet.mock.calls.filter((c) => c[0] === '/api/security-hub/summary').length;
    win.querySelector('[data-sh-act="run-scan"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/security-hub/scan', {}));
    await waitIdle(win);
    const getsAfter = apiGet.mock.calls.filter((c) => c[0] === '/api/security-hub/summary').length;
    expect(getsAfter).toBe(getsBefore);

    // Ransomware threshold fallbacks are 150 and 10
    win.querySelector('#sechub-tab-ransomware').click();
    expect(win.querySelector('input[name="rename_delete_limit"]')?.value).toBe('150');
    expect(win.querySelector('input[name="suspicious_limit"]')?.value).toBe('10');

    // Malware quarantine rows render kind + who
    win.querySelector('#sechub-tab-malware').click();
    expect(win.textContent).toContain('Upload link');
    expect(win.textContent).toContain('by guest-link');
    expect((await axe.run(win)).violations).toEqual([]);
  });

  it('puts the restart beside its notice where it works from here, and else only the page', async () => {
    const s = sampleSummary();
    s.updates = { ...s.updates, restart_needed: true, restart_packages: ['linux-image-amd64'] };
    apiGet.mockResolvedValue(s);
    mockUser = { role_id: 'admin', scopes: ['system:config', 'system:power'] };
    try {
      await openSecurityApp(); // nothing here can restart this machine
      await vi.waitFor(() =>
        expect(document.querySelector(`#${WIN_ID} [data-sh-action-url="#action:open-restart"]`)).not.toBeNull()
      );
      expect(document.querySelector('[data-sh-action-url="#action:restart-now"]')).toBeNull();
      restartHere = async () => ({ machines: 0 });
      document.querySelector(`#${WIN_ID} [data-sh-act="refresh"]`).click();
      const win = document.getElementById(WIN_ID);
      const beside = () => win.querySelector('.sechub-banner [data-sh-action-url="#action:restart-now"]');
      await vi.waitFor(() => expect(beside()).not.toBeNull());
      expect(beside().textContent).toContain('Restart now');
      expect(win.querySelector('[data-sh-action-url="#action:open-restart"]')).toBeNull();
      beside().click();
      await vi.waitFor(() => expect(askRestart).toHaveBeenCalledTimes(1));
    } finally {
      restartHere = async () => null;
      mockUser = { role_id: 'admin', scopes: ['system:config'] };
    }
  });

  it('offers the restart at 03:00 beside it, and says so once it is planned', async () => {
    const s = sampleSummary();
    s.overview.updates = { ...s.overview.updates, restart_needed: true, restart_packages: ['linux-image-amd64'] };
    let phase = 'offer';
    apiGet.mockImplementation(async (url) =>
      url === '/api/system/night-restart' ? { needed: true, phase, tonight: true } : s
    );
    apiPost.mockResolvedValue({ needed: true, phase: 'planned', tonight: true });
    restartHere = async () => ({ machines: 0 });
    mockUser = { role_id: 'admin', scopes: ['system:config', 'system:power'] };
    try {
      await openSecurityApp();
      const win = document.getElementById(WIN_ID);
      const night = () => win.querySelector('.sechub-need [data-sh-action-url="#action:restart-tonight"]');
      await vi.waitFor(() => expect(night()).not.toBeNull());
      const row = night().closest('.sechub-need');
      expect([...row.querySelectorAll('.sechub-need-acts button')].map((b) => b.textContent.trim())).toEqual([
        'Tonight at 03:00',
        'Restart now',
      ]);
      apiPost.mockRejectedValueOnce(new Error('It cannot be done that night.'));
      night().click();
      await vi.waitFor(() => expect(night()).not.toBeNull());
      night().click();
      await vi.waitFor(() => expect(night()).toBeNull());
      expect(apiPost).toHaveBeenLastCalledWith('/api/system/night-restart', { tonight: true });
      const said = 'Restarts at 03:00. You can call it off in Settings, Updates.';
      expect(win.querySelector('.sechub-needs').textContent).toContain(said);
      const left = [...win.querySelectorAll('.sechub-need')].find((r) => r.textContent.includes(said));
      const buttons = [...left.querySelectorAll('.sechub-need-acts button')];
      expect(buttons.map((b) => b.textContent.trim())).toEqual(['Open Updates', 'Restart now']);
      expect(document.activeElement).toBe(buttons[0]);
      phase = 'called_off'; // in the bell or in Updates, while Security is open
      document.dispatchEvent(new CustomEvent('kiboto:night-restart'));
      await vi.waitFor(() => expect(night()).not.toBeNull());
      expect(win.querySelector('.sechub-needs').textContent).not.toContain(said);
    } finally {
      restartHere = async () => null;
      mockUser = { role_id: 'admin', scopes: ['system:config'] };
    }
  });
});
