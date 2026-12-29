/**
 * Wave 1 — System, Admin, Ops & Hardware Apps Polish tests:
 * 1. Security Hub: Calm "All Clear" collapsible overview (.sec-audit-fold) vs expanded on warnings
 * 2. Drive Health: Pool fault-tolerance & blast-radius pill + Scrutiny-style Critical-5 predictor strip
 * 3. Monitor & Cooling: Calm 1-line Right Now narrative + inline fan mode switcher + fan curve safety clamps & live dot
 * 4. Terminal: Privilege-tinted pane/tab headers + Curated Read-Only "Safe Diagnostics" snippets pack
 * 5. Activity & Jobs: Free-text search + opt-in Live-Tail toggle with teardown + Jobs Coming-up schedule overlap badge
 * 6. Front Screen: Interactive State Preview Simulator (Live / Night / Warning / Idle) without real alerts
 * 7. Damaged Files & Containers: Filter pills + sequential non-destructive bulk restore + Log severity chips + OOMKill hint
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const { api } = await import('../api.js');
const { state } = await import('../state.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { showToast } = await import('../toast.js');

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  document.body.className = '';
  /** @type {any} */ (window).kibotoUser = { username: 'admin', role_id: 'admin', role: 'admin', scopes: ['*'] };
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('1. Security Hub — Calm All-Clear collapsible overview', () => {
  const mkSummary = (withIssue = false) => ({
    posture: {
      status: withIssue ? 'warn' : 'ok',
      score: withIssue ? 78 : 100,
      grade: withIssue ? 'B' : 'A',
      attention_count: withIssue ? 1 : 0,
    },
    overview: {
      advisor: {
        score: withIssue ? 78 : 100,
        grade: withIssue ? 'B' : 'A',
        baseline: 'home',
        checks: withIssue
          ? [
              {
                id: 'https_transport',
                name: 'HTTPS',
                passed: false,
                severity: 'warn',
                penalty: 10,
                details: 'HTTP only',
              },
            ]
          : [{ id: 'https_transport', name: 'HTTPS', passed: true, severity: 'ok', penalty: 0 }],
        issues: [],
        evaluated_at: 1734400000,
      },
      alerts: [],
      updates: { on: true, last: 1734400000, kernel_without_zfs: '', failed: false, restart_needed: false },
      mfa_required_roles: ['admin'],
      history: [
        { ts: 1734300000, score: 100 },
        { ts: 1734400000, score: 100 },
      ],
      schedule: { enabled: true, next_run_ts: Math.floor(Date.now() / 1000) + 3600 },
    },
    ransomware: { guard: { enabled: true, canaries: true, frozen: false, canary_count: 4 }, events: [] },
    malware: { scanner: { enabled: true, running: true, ready: true, scanned: 10, found: 0, quarantine: [] } },
    network: {
      firewall: { enabled: true, possible: true, home: ['192.168.1.0/24'], trial: null },
      ip_blocks: [],
      listening_ports: { exposed_count: 0, ports: [] },
    },
    hardware: {
      host: { tpm_present: true, tpm_version: '2.0' },
      secure_boot_status: 'on',
      app_scan: { on: true, apps: [] },
    },
  });

  it('folds secondary audit cards inside .sec-audit-fold when all clear and expands immediately when warnings exist', async () => {
    const secMod = await import('../components/security-app/security-app.js');
    KibotoEventBus.emit('session:user', { username: 'admin', role_id: 'admin', role: 'admin', scopes: ['*'] });
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue(mkSummary(false));

    await secMod.openSecurityApp();
    await flush();

    const win = document.getElementById(secMod.WIN_ID);
    expect(win).not.toBeNull();
    const fold = /** @type {HTMLDetailsElement | null} */ (win?.querySelector('details.sec-audit-fold'));
    expect(fold).not.toBeNull();
    expect(fold?.open).toBe(false);
    expect(fold?.querySelector('summary')?.textContent).toContain('Show full security audit');
    expect(win?.querySelectorAll('.sechub-calm-stack > .sechub-card .sechub-area-tile').length).toBe(4);
    expect(fold?.textContent).toContain('Posture trend');
    expect(fold?.textContent).toContain('At a glance');
    expect(fold?.textContent).toContain('What Security watches');

    if (fold) {
      fold.open = true;
      fold.dispatchEvent(new Event('toggle'));
    }

    getSpy.mockResolvedValue(mkSummary(true));
    win?.querySelector('[data-sh-act="refresh"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win?.querySelector('details.sec-audit-fold')).toBeNull());
    expect(win?.querySelectorAll('.sechub-need').length).toBeGreaterThan(0);

    secMod.closeSecurityApp();
  });
});

describe('2. Drive Health — Pool Fault-Tolerance Pill & Critical-5 Predictor Strip', () => {
  it('computes pool fault tolerance across layouts and renders hero & bay pills', async () => {
    const sum = await import('../components/drive-health-summary.js');
    const home = await import('../components/drive-health-home.js');
    const baysMod = await import('../components/drive-health-bays.js');

    const pools = home.poolIndex({
      pools: [
        {
          name: 'Media',
          pool_type: 'zfs_pool',
          fs_profile: 'raidz1',
          members: [{ device: '/dev/sda' }, { device: '/dev/sdb' }, { device: '/dev/sdc' }],
        },
        {
          name: 'Vault',
          pool_type: 'zfs_pool',
          fs_profile: 'raidz2',
          members: [{ device: '/dev/sdd' }, { device: '/dev/sde' }, { device: '/dev/sdf' }, { device: '/dev/sdg' }],
        },
        { name: 'Scratch', pool_type: 'single', fs_profile: 'single', members: [{ device: '/dev/sdh' }] },
        {
          name: 'BtrfsRaid1',
          pool_type: 'btrfs_raid',
          fs_profile: 'raid1',
          members: [{ device: '/dev/sdi' }, { device: '/dev/sdj' }, { device: '/dev/sdk' }, { device: '/dev/sdn' }],
        },
        {
          name: 'MdMirror3',
          pool_type: 'md_raid1',
          fs_profile: 'raid1',
          members: [{ device: '/dev/sdo' }, { device: '/dev/sdp' }, { device: '/dev/sdq' }],
        },
        {
          name: 'Unraid',
          pool_type: 'unraid_array',
          fs_profile: '',
          members: [
            { device: '/dev/sdl', role: 'parity' },
            { device: '/dev/sdm', role: 'data' },
          ],
        },
      ],
    });

    expect(sum.poolFaultTolerance(pools.get('sda'))).toBe(1);
    expect(sum.poolFaultTolerance(pools.get('sdd'))).toBe(2);
    expect(sum.poolFaultTolerance(pools.get('sdh'))).toBe(0);
    expect(sum.poolFaultTolerance(pools.get('sdi'))).toBe(1); // Btrfs raid1 is always 2 copies (1-drive tolerance)
    expect(sum.poolFaultTolerance(pools.get('sdo'))).toBe(2); // md_raid1 3-way mirror tolerates 2 drives
    expect(
      sum.poolFaultTolerance({
        name: 'StripedMirror',
        pool_type: 'zfs_pool',
        fs_profile: 'mirror+mirror',
        copies: true,
        memberCount: 4,
      })
    ).toBe(1);
    expect(sum.poolFaultTolerance(pools.get('sdl'))).toBe(1);
    expect(sum.poolFaultTolerance({ name: 'BigZ3', fs_profile: 'raidz3' })).toBe(3);
    expect(sum.poolFaultTolerance(null)).toBeNull();

    const safePill = sum.poolTolerancePillHtml(pools.get('sda'));
    expect(safePill).toContain('Media · 1-drive fault tolerance');
    expect(safePill).toContain('is-ok');

    const riskPill = sum.poolTolerancePillHtml(pools.get('sdh'));
    expect(riskPill).toContain('Scratch · No redundancy — back up first');
    expect(riskPill).toContain('is-warn');

    const card = sum.summaryCardHtml({ score: 95, score_reasons: [] }, null, pools.get('sda'));
    expect(card).toContain('dh-pool-pill');
    expect(card).toContain('Media · 1-drive fault tolerance');

    const slots = baysMod.baySlots({
      bays: [{ slot_index: 1, is_populated: true, disk: { dev: 'sda', pool: 'Media' } }],
      nvme_slots: [],
    });
    expect(slots[0].pool).toBe('Media');

    const bayHtml = String(
      home.baysHtml(
        [{ dev: 'sda', model: 'WD Red', size: 4e12, temp: 34, verdict: 'ok' }],
        { bays: [{ slot_index: 1, is_populated: true, disk: { dev: 'sda' } }], nvme_slots: [] },
        home.bayIndex({ bays: [{ slot_index: 1, is_populated: true, disk: { dev: 'sda' } }] }),
        { pools }
      )
    );
    expect(bayHtml).toContain('dh-pool-pill is-ok is-compact');
    expect(bayHtml).toContain('1-drive tolerance');
  });

  it('renders Scrutiny-style Critical-5 predictor strip from cached SMART values without extra wakes', async () => {
    const readings = await import('../components/drive-health-readings.js');

    const sataVals = readings.latestValues(
      { 5: { raw: 4 }, 187: { raw: 1 }, 197: { raw: 0 }, 198: { raw: 2 } },
      {},
      36
    );
    const items = readings.critical5Items(sataVals, false);
    expect(items).toHaveLength(5);
    expect(items.find((i) => i.key === 'realloc')?.level).toBe('watch');
    expect(items.find((i) => i.key === 'pending')?.level).toBe('ok');
    expect(items.find((i) => i.key === 'offline')?.level).toBe('soon');
    expect(items.find((i) => i.key === 'uncorrect')?.level).toBe('soon');
    expect(items.find((i) => i.key === 'nvme')?.level).toBe('na');

    const nvmeVals = readings.latestValues({}, { nvme_media_err: 0, nvme_used: 84 }, 42);
    const nvmeItems = readings.critical5Items(nvmeVals, true);
    expect(nvmeItems.find((i) => i.key === 'nvme')?.level).toBe('watch');
    expect(nvmeItems.find((i) => i.key === 'nvme')?.value).toContain('84% wear');

    const htmlOut = readings.critical5StripHtml(sataVals, false);
    expect(htmlOut).toContain('Key failure predictors');
    expect(htmlOut).toContain('data-crit5="realloc"');
    expect(htmlOut).toContain('data-crit5="pending"');
    expect(htmlOut).toContain('data-crit5="offline"');
    expect(htmlOut).toContain('data-crit5="uncorrect"');
    expect(htmlOut).toContain('data-crit5="nvme"');
  });
});

describe('3. Monitor & Cooling — Right Now narrative, inline fan switcher & curve safety clamps', () => {
  it('synthesizes calm 1-line Right Now narrative and switches fan modes inline', async () => {
    KibotoEventBus.emit('session:user', { username: 'admin', role_id: 'admin', role: 'admin', scopes: ['*'] });
    const mon = await import('../components/monitor-app/monitor-app.js');

    const stats = {
      cpu: { util: 6, temp: 42 },
      mem: { pct: 43 },
      disks: [
        { name: 'sda', standby: true },
        { name: 'sdb', standby: true },
        { name: 'sdc', standby: true },
        { name: 'sdd', standby: true },
        { name: 'sde', standby: false, temp: 35 },
        { name: 'sdf', standby: false, temp: 36 },
      ],
      fans: [900, 920],
      fan_control: { profile: 'balanced', driver_mode: 'pwm' },
    };

    const line = mon.buildRightNowNarrative(stats, null);
    expect(line).toContain('Calm');
    expect(line).toContain('4 of 6 drives asleep');
    expect(line).toContain('CPU 6%');
    expect(line).toContain('Memory 43%');

    const allAsleep = mon.buildRightNowNarrative({
      cpu: { util: 4 },
      mem: { pct: 20 },
      disks: [{ standby: true }, { standby: true }],
    });
    expect(allAsleep).toContain('All 2 drives asleep');

    const coolingHtml = String(mon.renderCoolingHardwareCard(stats));
    expect(coolingHtml).toContain('data-mon-fan-mode="quiet"');
    expect(coolingHtml).toContain('data-mon-fan-mode="balanced"');
    expect(coolingHtml).toContain('data-mon-fan-mode="performance"');
    expect(coolingHtml).toContain('aria-pressed="true"');

    state.latestStats = stats;
    vi.spyOn(api, 'get').mockResolvedValue({ edition: 'os', pressure: {}, capabilities: { can_view_apps: true } });
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ profile: 'quiet' });
    await mon.openMonitorApp();
    await flush();

    const win = document.getElementById(mon.WIN_ID);
    expect(win?.querySelector('[data-mon-live="narrative"]')?.textContent).toContain('4 of 6 drives asleep');

    const nextStats = { ...stats, cpu: { util: 19, temp: 44 }, mem: { pct: 51 } };
    state.latestStats = nextStats;
    KibotoEventBus.emit('stats:updated', nextStats);
    await vi.waitFor(() => expect(win?.querySelector('[data-mon-live="narrative"]')?.textContent).toContain('CPU 19%'));

    win?.querySelector('[data-mon-fan-mode="quiet"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    expect(postSpy).toHaveBeenCalledWith('/api/fans', { profile: 'quiet' });
    expect(showToast).toHaveBeenCalled();

    mon.closeMonitorApp();
  });

  it('plots thermal safety clamp markers (HDD 55°C, NVMe 75°C, CPU 80°C) and live operating dot on fan SVG', async () => {
    const fc = await import('../components/fan-control.js');
    document.body.innerHTML = `<svg class="fan-curve-svg" viewBox="0 0 300 140">
      <path id="curve-area-path" d="" />
      <path id="curve-svg-path" d="" />
    </svg>`;
    const svg = document.querySelector('.fan-curve-svg');

    expect(fc.safetyClampForZone('all').tempC).toBe(55);
    expect(fc.safetyClampForZone('nvme').tempC).toBe(75);
    expect(fc.safetyClampForZone('cpu').tempC).toBe(80);

    fc.renderSafetyClampMarkers(svg, 'all');
    const zoneRect = svg?.querySelector('#curve-clamp-zone');
    const clampLine = svg?.querySelector('#curve-clamp-line');
    const clampLabel = svg?.querySelector('#curve-clamp-label');
    expect(zoneRect?.getAttribute('data-clamp-temp')).toBe('55');
    expect(Number(clampLine?.getAttribute('x1'))).toBeCloseTo(fc.tempToX(55), 1);
    expect(clampLabel?.textContent).toBe('HDD 55°C');

    fc.renderSafetyClampMarkers(svg, 'cpu');
    expect(svg?.querySelector('#curve-clamp-label')?.textContent).toBe('CPU 80°C');

    const pt = fc.updateLiveOperatingDot(
      { zone1_temp: 44, zone1_pwm: 92, zone2_temp: 40, zone2_pwm: 80, cpu_temp: 52, cpu_pwm: 110 },
      svg,
      'zone1'
    );
    const liveDot = svg?.querySelector('#curve-live-dot');
    expect(pt?.temp).toBe(44);
    expect(liveDot?.getAttribute('data-live-temp')).toBe('44');
    expect(Number(liveDot?.getAttribute('cx'))).toBeCloseTo(fc.tempToX(44), 1);
  });
});

describe('4. Terminal — Privilege-tinted pane headers & Safe Diagnostics snippets', () => {
  it('tags split pane headers by target kind and exposes 5 curated read-only Safe Diagnostics snippets', async () => {
    const panes = await import('../components/terminal-app/term-panes.js');
    const term = await import('../components/terminal-app/terminal-app.js');

    expect(String(panes.paneHeadHtml({ id: 'p1', label: 'Host', status: 'open', kind: 'host' }))).toContain(
      'data-tm-kind="host"'
    );
    expect(String(panes.paneHeadHtml({ id: 'p2', label: 'App', status: 'open', kind: 'container' }))).toContain(
      'data-tm-kind="container"'
    );
    expect(String(panes.paneHeadHtml({ id: 'p3', label: 'LXC', status: 'open', kind: 'light' }))).toContain(
      'data-tm-kind="light"'
    );
    expect(String(panes.paneHeadHtml({ id: 'p4', label: '', status: 'closed', picker: true }))).not.toContain(
      'tm-pane-kind'
    );

    expect(term.SAFE_DIAGNOSTIC_SNIPPETS).toHaveLength(5);
    const cmds = term.SAFE_DIAGNOSTIC_SNIPPETS.map((s) => s.cmd);
    expect(cmds).toContain('zpool status -x');
    expect(cmds).toContain('df -h');
    expect(cmds).toContain('ss -tulpn');
    expect(cmds).toContain('uptime');
    expect(cmds.some((c) => c.startsWith('docker ps'))).toBe(true);
  });
});

describe('5. Activity & Jobs — Free-text search, Live-Tail toggle, and Coming-up overlap badge', () => {
  it('filters activity client-side and cleanly toggles and tears down opt-in Live-Tail', async () => {
    KibotoEventBus.emit('session:user', { username: 'admin', role_id: 'admin', role: 'admin', scopes: ['*'] });
    const act = await import('../components/activity-log.js');

    expect(
      act.matchesActivityQuery({ person: 'sam', address: '192.168.1.50', path: '/Photos/trip.jpg' }, '192.168.1.50')
    ).toBe(true);
    expect(act.matchesActivityQuery({ person: 'sam', container: 'jellyfin', summary: 'Restarted' }, 'jellyfin')).toBe(
      true
    );
    expect(act.matchesActivityQuery({ person: 'sam', summary: 'Signed in' }, 'nomatch')).toBe(false);

    vi.useFakeTimers();
    try {
      const getSpy = vi.spyOn(api, 'get').mockImplementation((url) => {
        if (String(url).startsWith('/api/activity/options')) return Promise.resolve({ readers: [] });
        if (String(url).startsWith('/api/activity/groups')) return Promise.resolve({ groups: [] });
        if (String(url).startsWith('/api/activity/summary')) return Promise.resolve({ counts: {} });
        if (String(url).startsWith('/api/storage/shares')) return Promise.resolve({ shares: [] });
        return Promise.resolve({
          items: [
            { key: '1', person: 'sam', kind: 'sign_in', time: 1734400000, address: '192.168.1.20', what: 'Signed in' },
            { key: '2', person: 'alex', kind: 'file', time: 1734399000, path: '/Docs/budget.pdf', what: 'Edited file' },
          ],
          names: { sam: 'Sam', alex: 'Alex' },
          next: null,
        });
      });

      const host = document.createElement('div');
      document.body.appendChild(host);
      const handle = await act.renderActivityLog(host, { liveIntervalMs: 300 });

      const liveBtn = /** @type {HTMLButtonElement} */ (host.querySelector('[data-actlog-live]'));
      expect(liveBtn).not.toBeNull();
      expect(liveBtn.getAttribute('aria-pressed')).toBe('false');

      const callsBefore = getSpy.mock.calls.filter(([u]) => String(u).startsWith('/api/activity?')).length;
      liveBtn.click();
      expect(liveBtn.getAttribute('aria-pressed')).toBe('true');

      await vi.advanceTimersByTimeAsync(350);
      const callsAfter = getSpy.mock.calls.filter(([u]) => String(u).startsWith('/api/activity?')).length;
      expect(callsAfter).toBeGreaterThan(callsBefore);

      handle?.destroy?.();
      const callsStopped = getSpy.mock.calls.filter(([u]) => String(u).startsWith('/api/activity?')).length;
      await vi.advanceTimersByTimeAsync(1000);
      expect(getSpy.mock.calls.filter(([u]) => String(u).startsWith('/api/activity?')).length).toBe(callsStopped);
    } finally {
      vi.useRealTimers();
    }
  });

  it('detects overlapping schedules in the same hour window in Jobs Coming up', async () => {
    const jobs = await import('../components/jobs-app.js');
    const base = Math.floor(new Date(2026, 11, 29, 2, 0, 0).getTime() / 1000);
    const items = [
      { title: 'Backup', at: base, every: 'daily' },
      { title: 'Scrub', at: base + 1200, every: 'weekly' },
      { title: 'Updates', at: base + 3600, every: 'daily' },
      { title: 'Indexer', at: null, every: 'idle' },
    ];
    const overlaps = jobs.findScheduleOverlaps(items);
    expect(overlaps.get(0)?.count).toBe(2);
    expect(overlaps.get(1)?.count).toBe(2);
    expect(overlaps.has(2)).toBe(false);
    expect(overlaps.has(3)).toBe(false);
  });
});

describe('6. Front Screen — Interactive State Preview Simulator', () => {
  it('switches Live, Night, Warning, and Idle preview modes without posting any alert', async () => {
    const fs = await import('../components/front-screen-app.js');
    vi.spyOn(api, 'get').mockImplementation((url) => {
      if (url === '/api/screen')
        return Promise.resolve({
          power: true,
          brightness: 80,
          night_mode: true,
          night_start: '22:00',
          night_end: '07:00',
          night_brightness: 15,
        });
      if (url === '/api/lcd_status') return Promise.resolve({ brightness_possible: true, renderer: 'chromium' });
      return Promise.resolve({ preferences: {} });
    });
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({});

    const win = fs.openFrontScreenApp();
    await flush();

    const frame = win.querySelector('[data-fsapp-frame]');
    const overlay = win.querySelector('[data-fsapp-sim-overlay]');
    expect(win.querySelectorAll('[data-fsapp-sim]').length).toBe(4);
    expect(frame?.getAttribute('data-sim-mode')).toBe('live');

    win.querySelector('[data-fsapp-sim="night"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(frame?.classList.contains('is-sim-night')).toBe(true);
    expect(overlay?.hasAttribute('hidden')).toBe(false);

    win.querySelector('[data-fsapp-sim="warning"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(frame?.classList.contains('is-sim-warning')).toBe(true);
    expect(overlay?.textContent).toContain('Preview only');

    win.querySelector('[data-fsapp-sim="idle"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(frame?.classList.contains('is-sim-idle')).toBe(true);
    expect(frame?.classList.contains('is-asleep')).toBe(true);

    win.querySelector('[data-fsapp-sim="live"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(frame?.getAttribute('data-sim-mode')).toBe('live');
    expect(postSpy).not.toHaveBeenCalled();

    fs._resetFrontScreenAppForTesting();
  });
});

describe('7. Damaged Files & Containers — Filters, Bulk Safe Restore, Log Severity Chips & OOMKill Hint', () => {
  it('filters damaged files and runs non-destructive sequential beside restore with progress', async () => {
    const dmf = await import('../components/damaged-files.js');

    const sample = {
      can_mark: true,
      handled: 1,
      items: [
        { id: 'f1', name: 'photo.jpg', kind: 'file', can_copy: true, handled: false },
        { id: 'f2', name: 'doc.pdf', kind: 'file', can_copy: true, handled: false },
        { id: 'f3', name: 'meta', kind: 'metadata', can_copy: false, handled: false },
        { id: 'f4', name: 'done.txt', kind: 'file', can_copy: true, handled: true },
      ],
    };
    expect(dmf.classifyDamagedItem(sample.items[0])).toBe('recoverable');
    expect(dmf.classifyDamagedItem(sample.items[2])).toBe('needs_backup');
    expect(dmf.classifyDamagedItem(sample.items[3])).toBe('handled');

    vi.spyOn(api, 'get').mockResolvedValue(sample);
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ ok: true });

    const dlg = await dmf.openDamagedFiles();
    expect(dlg.querySelectorAll('[data-dmf-filter]').length).toBe(4);
    expect(dlg.querySelectorAll('.dmf-item').length).toBe(3);

    dlg.querySelector('[data-dmf-filter="needs_backup"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(dlg.querySelectorAll('.dmf-item').length).toBe(1);

    dlg.querySelector('[data-dmf-filter="recoverable"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(dlg.querySelectorAll('.dmf-item').length).toBe(2);

    dlg.querySelector('[data-dmf-bulk-restore]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    await flush();
    expect(postSpy).toHaveBeenCalledTimes(2);
    expect(postSpy).toHaveBeenNthCalledWith(1, '/api/storage/damaged-files/put-back', { id: 'f1', how: 'beside' });
    expect(postSpy).toHaveBeenNthCalledWith(2, '/api/storage/damaged-files/put-back', { id: 'f2', how: 'beside' });
    expect(dlg.querySelector('[data-dmf-bulk-status]')?.textContent).toContain('2 recoverable files');

    dlg.querySelector('[data-dmf-close]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });

  it('filters container logs by severity chips client-side without extra fetches and shows OOMKill hint on Exit 137', async () => {
    const logs = await import('../components/app-page-logs.js');
    const why = await import('../components/app-why-stopped.js');

    const panel = document.createElement('div');
    document.body.appendChild(panel);
    const fetchLines = vi.fn().mockResolvedValue({
      lines: [
        { ts: '2026-12-29T10:00:01Z', msg: 'Server started' },
        { ts: '2026-12-29T10:00:02Z', msg: 'WARN slow response' },
        { ts: '2026-12-29T10:00:03Z', msg: 'ERROR out of memory' },
      ],
    });
    const ctl = logs.mountLogs(panel, [{ id: 'c1', name: 'app' }], {
      fetchLines,
      now: () => Date.parse('2026-12-29T10:05:00Z'),
    });
    await flush();
    await flush();

    expect(fetchLines).toHaveBeenCalledTimes(1);
    expect(panel.querySelectorAll('.apl-entry').length).toBe(3);
    expect(panel.querySelector('[data-apl-sev-n="error"]')?.textContent).toBe('1');
    expect(panel.querySelector('[data-apl-sev-n="warn"]')?.textContent).toBe('1');

    panel.querySelector('[data-apl-sev="error"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(panel.querySelectorAll('.apl-entry').length).toBe(1);
    expect(fetchLines).toHaveBeenCalledTimes(1);

    panel.querySelector('[data-apl-sev="warn"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(panel.querySelectorAll('.apl-entry').length).toBe(1);
    expect(fetchLines).toHaveBeenCalledTimes(1);

    ctl?.stop?.();

    const oomEl = document.createElement('div');
    const showTab = vi.fn();
    why.renderWhyStopped(
      oomEl,
      { id: 'c1', name: 'jellyfin', state: 'exited', condition: { kind: 'crashed', exit_code: 137, oom: true } },
      { showLog: vi.fn(), showTab }
    );
    expect(oomEl.querySelector('[data-why-oom-hint]')?.textContent).toContain('Exit 137 / OOM');
    oomEl.querySelector('[data-why="memory"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(showTab).toHaveBeenCalledWith('edit');
  });
});

describe('PR #572 Adversarial Review Regressions', () => {
  it('Blocker 1: matchesActivityQuery inspects text/device/via/label/area/details/fields and server q results are never discarded', async () => {
    const act = await import('../components/activity-log.js');
    expect(act.matchesActivityQuery({ text: 'Firewall rule updated', device: 'MacBook', via: 'web' }, 'macbook')).toBe(
      true
    );
    expect(act.matchesActivityQuery({ label: 'Share mount', area: 'Storage' }, 'storage')).toBe(true);
    expect(act.matchesActivityQuery({ details: { mount: '/srv/media' }, fields: { port: 445 } }, '/srv/media')).toBe(
      true
    );
    expect(act.matchesActivityQuery({ fields: { nested: ['smb-audit'] } }, 'smb-audit')).toBe(true);

    const host = document.createElement('div');
    document.body.appendChild(host);
    vi.spyOn(api, 'get').mockImplementation((url) => {
      if (String(url).startsWith('/api/activity/options')) return Promise.resolve({ readers: [] });
      if (String(url).startsWith('/api/activity/groups')) return Promise.resolve({ groups: [] });
      if (String(url).startsWith('/api/activity/summary')) return Promise.resolve({ counts: {} });
      if (String(url).startsWith('/api/storage/shares')) return Promise.resolve({ shares: [] });
      // Server matched a server-side search query on a backend-only attribute not in row payload
      return Promise.resolve({
        items: [{ key: 'srv1', person: 'sam', kind: 'sign_in', time: 1734400000, what: 'Signed in' }],
        names: { sam: 'Sam' },
        next: null,
      });
    });

    const handle = await act.renderActivityLog(host);
    handle?.setFilter({ q: 'opaque-backend-token' });
    await flush();
    await flush();
    // Row returned by server for f.q must stay visible (not discarded client-side)
    expect(host.querySelectorAll('.actlog-row').length).toBe(1);
    handle?.destroy?.();
  });

  it('Blocker 2: Activity Live-Tail skips overlapping in-flight ticks, pauses when hidden, and tears down on view switch', async () => {
    const act = await import('../components/activity-log.js');
    const actApp = await import('../components/activity-app.js');
    vi.useFakeTimers();
    try {
      let resolvePending = null;
      let activityCalls = 0;
      vi.spyOn(api, 'get').mockImplementation((url) => {
        if (String(url).startsWith('/api/activity/options')) return Promise.resolve({ readers: [] });
        if (String(url).startsWith('/api/activity/groups')) return Promise.resolve({ groups: [] });
        if (String(url).startsWith('/api/activity/summary')) return Promise.resolve({ counts: {} });
        if (String(url).startsWith('/api/storage/shares')) return Promise.resolve({ shares: [] });
        activityCalls += 1;
        if (activityCalls === 2) {
          return new Promise((resolve) => {
            resolvePending = () => resolve({ items: [], names: {}, next: null });
          });
        }
        return Promise.resolve({ items: [], names: {}, next: null });
      });

      const wrap = document.createElement('div');
      const host = document.createElement('div');
      wrap.appendChild(host);
      document.body.appendChild(wrap);
      const handle = await act.renderActivityLog(host, { liveIntervalMs: 300 });
      handle?.setLive(true);

      // Tick 1 starts call #2 (stays pending)
      await vi.advanceTimersByTimeAsync(310);
      expect(activityCalls).toBe(2);

      // Tick 2 & 3 while call #2 is still in-flight must NOT fire overlapping requests
      await vi.advanceTimersByTimeAsync(700);
      expect(activityCalls).toBe(2);

      // Resolve call #2, then hide ancestor: ticks must stay skipped while [hidden]
      resolvePending?.();
      await Promise.resolve();
      await Promise.resolve();
      wrap.hidden = true;
      await vi.advanceTimersByTimeAsync(700);
      expect(activityCalls).toBe(2);
      handle?.destroy?.();

      // View switch in activity-app destroys live handle cleanly
      /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
      const win = actApp.openActivityApp({ view: 'all' });
      await Promise.resolve();
      await Promise.resolve();
      actApp.showView(win, 'mine');
      expect(win.dataset.view).toBe('mine');
    } finally {
      vi.useRealTimers();
    }
  });

  it('Blocker 4: Monitor fan quick-switcher enforces hardware:fans scope, read-only driver guard, and localized toast', async () => {
    const mon = await import('../components/monitor-app/monitor-app.js');
    const baseStats = {
      fans: [900],
      fan_control: { profile: 'balanced', driver_mode: 'pwm' },
    };

    // User without hardware:fans scope sees read-only pill, not quick-switcher buttons
    KibotoEventBus.emit('session:user', { username: 'viewer', role_id: 'family', scopes: ['system:view'] });
    const noScopeHtml = String(mon.renderCoolingHardwareCard(baseStats));
    expect(noScopeHtml).not.toContain('data-mon-fan-mode');
    expect(noScopeHtml).toContain('mon-pill');

    // Admin with read-only driver_mode ('bios' or 'host') sees read-only pill, not quick-switcher buttons
    KibotoEventBus.emit('session:user', { username: 'admin', role_id: 'admin', scopes: ['*'] });
    expect(
      String(mon.renderCoolingHardwareCard({ fans: [900], fan_control: { profile: 'balanced', driver_mode: 'bios' } }))
    ).not.toContain('data-mon-fan-mode');
    expect(
      String(mon.renderCoolingHardwareCard({ fans: [900], fan_control: { profile: 'balanced', driver_mode: 'host' } }))
    ).not.toContain('data-mon-fan-mode');

    // Admin with writable driver sees switcher and gets localized label ('Quiet', not 'quiet') in toast
    state.latestStats = { cpu: { util: 10 }, mem: { pct: 30 }, disks: [], ...baseStats };
    vi.spyOn(api, 'get').mockResolvedValue({ edition: 'os', pressure: {}, capabilities: { can_view_apps: true } });
    vi.spyOn(api, 'post').mockResolvedValue({ profile: 'quiet' });
    await mon.openMonitorApp();
    await flush();
    const win = document.getElementById(mon.WIN_ID);
    win?.querySelector('[data-mon-fan-mode="quiet"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    expect(showToast).toHaveBeenCalledWith('Fan mode set to Quiet', 'success');
    mon.closeMonitorApp();
  });

  it('Blocker 5: Damaged Files bulk restore cancel keeps button disabled until in-flight exits and close-reopen ignores stale run', async () => {
    const dmf = await import('../components/damaged-files.js');
    const sample = {
      can_mark: true,
      items: [
        { id: 'r1', name: 'a.jpg', kind: 'file', can_copy: true, handled: false },
        { id: 'r2', name: 'b.jpg', kind: 'file', can_copy: true, handled: false },
      ],
    };
    vi.spyOn(api, 'get').mockResolvedValue(sample);

    let finishFirstPost = null;
    const postSpy = vi.spyOn(api, 'post').mockImplementation(
      () =>
        new Promise((resolve) => {
          finishFirstPost = () => resolve({ ok: true });
        })
    );

    const dlg1 = await dmf.openDamagedFiles();
    dlg1.querySelector('[data-dmf-bulk-restore]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    expect(postSpy).toHaveBeenCalledTimes(1);

    // Click cancel while first POST is still in flight: restore button MUST remain disabled until loop exits
    dlg1.querySelector('[data-dmf-bulk-cancel]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const bulkBtn = /** @type {HTMLButtonElement | null} */ (dlg1.querySelector('[data-dmf-bulk-restore]'));
    expect(bulkBtn?.disabled).toBe(true);

    // Close and immediately reopen a fresh dialog while old POST is still in flight
    dlg1.querySelector('[data-dmf-close]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const dlg2 = await dmf.openDamagedFiles();

    // Resolving the stale POST from dlg1 must NOT trigger item r2 or pollute dlg2's bulk status
    finishFirstPost?.();
    await flush();
    await flush();
    expect(postSpy).toHaveBeenCalledTimes(1);
    expect(dlg2.querySelector('[data-dmf-bulk-status]')).toBeNull();
    dlg2.querySelector('[data-dmf-close]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });

  it('Minor 6 & 7: Fan live dot ignores NaN/-- strings and Front Screen Night/Warning previews suppress is-asleep bleed', async () => {
    const fc = await import('../components/fan-control.js');
    document.body.innerHTML = `<svg class="fan-curve-svg" viewBox="0 0 300 140"><path id="curve-svg-path" d="" /></svg>`;
    const svg = document.querySelector('.fan-curve-svg');
    const res = fc.updateLiveOperatingDot(
      { zone1_temp: '--', zone1_pwm: 'NaN', zone2_temp: null, zone2_pwm: undefined },
      svg,
      'all'
    );
    expect(res).not.toBeNull();
    expect(Number.isFinite(res?.x)).toBe(true);
    expect(Number.isFinite(res?.y)).toBe(true);
    expect(svg?.querySelector('#curve-live-dot')?.getAttribute('cx')).not.toBe('NaN');
    expect(svg?.querySelector('#curve-live-dot')?.getAttribute('cy')).not.toBe('NaN');

    const fs = await import('../components/front-screen-app.js');
    state.latestStats = { lcd: { page: 0, asleep: true, pages: [0, 1] } };
    vi.spyOn(api, 'get').mockImplementation((url) => {
      if (url === '/api/screen') return Promise.resolve({ power: true, brightness: 80, night_mode: true });
      if (url === '/api/lcd_status') return Promise.resolve({ brightness_possible: true, renderer: 'chromium' });
      return Promise.resolve({ preferences: {} });
    });
    const win = fs.openFrontScreenApp();
    await flush();
    const frame = win.querySelector('[data-fsapp-frame]');
    expect(frame?.classList.contains('is-asleep')).toBe(true); // live mode reflects real asleep

    win.querySelector('[data-fsapp-sim="night"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(frame?.classList.contains('is-asleep')).toBe(false); // Night preview must NOT bleed asleep overlay

    win.querySelector('[data-fsapp-sim="warning"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(frame?.classList.contains('is-asleep')).toBe(false); // Warning preview must NOT bleed asleep overlay

    win.querySelector('[data-fsapp-sim="idle"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(frame?.classList.contains('is-asleep')).toBe(true); // Idle preview shows asleep

    fs._resetFrontScreenAppForTesting();
  });
});
