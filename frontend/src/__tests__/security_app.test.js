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
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete },
}));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap,
  bringToFront,
  makeDraggable,
  restoreWindowSnap,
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
});
