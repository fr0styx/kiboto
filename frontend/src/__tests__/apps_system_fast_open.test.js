import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

const deferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

const tick = async (n = 4) => {
  for (let i = 0; i < n; i++) await Promise.resolve();
};

async function setupAuthAndSwr(
  api,
  auth,
  swr,
  user = { id: 'u1', username: 'alice', role_id: 'admin', scopes: ['*'] }
) {
  const { KibotoEventBus } = await import('../event-bus.js');
  KibotoEventBus.emit('session:user', user);
  globalThis.kibotoUser = user;
  document.documentElement.className = 'has-auth-session';
  localStorage.setItem('kiboto_desktop_owner', String(user.id));
  auth.setToken('tok-m5', { memory: true });
  swr._resetSwrForTesting();
  return vi.spyOn(api, 'get');
}

describe('Milestone 5: System, Infra & Utility Apps fast open, SWR & parallelism', () => {
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
    sessionStorage.clear();
    document.body.className = '';
    document.body.innerHTML = '';
    document.documentElement.className = 'has-auth-session';
    window.DockManager = {
      windows: {},
      register: vi.fn((id, el) => {
        window.DockManager.windows[id] = { el };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn(),
      closeWindow: vi.fn(),
      render: vi.fn(),
    };
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    delete globalThis.kibotoUser;
    delete window.DockManager;
  });

  it('vm-manager: paints cached VMs synchronously, skips redundant rebuild, and updates on change', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const { initVmManager, loadVmDashboard } = await import('../components/vm-manager.js');
    const { vmState } = await import('../components/vm/state.js');

    vmState.loaded = false;
    vmState.list = [];
    document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
    swr.writeSwr('vm:dashboard', {
      telemetry: { kvm: { state: 'active' }, memory_budget: { safe_headroom_gb: 8 }, cpu_capacity: {} },
      vms: [{ id: 'vm-cached', name: 'Cached Box', state: 'running', os_family: 'linux', vcpus: 2, ram_gb: 4 }],
    });

    const dTel = deferred();
    const dVms = deferred();
    getSpy.mockImplementation((url) => {
      if (url === '/api/vms/telemetry') return dTel.promise;
      if (url === '/api/vms') return dVms.promise;
      return Promise.resolve([]);
    });

    initVmManager();
    const pending = loadVmDashboard();

    // Instant paint before network resolves
    expect(document.querySelector('#vm-grid [data-vm-id="vm-cached"]')).not.toBeNull();
    expect(document.querySelector('#vm-load-state .vmx-skel')).toBeNull();

    dTel.resolve({ kvm: { state: 'active' }, memory_budget: { safe_headroom_gb: 8 }, cpu_capacity: {} });
    dVms.resolve([{ id: 'vm-fresh', name: 'Fresh Box', state: 'stopped', os_family: 'linux', vcpus: 2, ram_gb: 4 }]);
    await pending;

    expect(document.querySelector('#vm-grid [data-vm-id="vm-fresh"]')).not.toBeNull();
    expect(document.querySelector('#vm-grid [data-vm-id="vm-cached"]')).toBeNull();
  });

  it('monitor-app: paints SWR summary/history immediately and fires summary + active tab in parallel', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const mon = await import('../components/monitor-app/monitor-app.js');

    swr.writeSwr('monitor:summary', {
      edition: 'os',
      capabilities: { is_admin: true, can_view_apps: true, can_view_connections: true },
      stats: { name: 'cached-host', uptime: '1d', cpu: { util: 12 }, mem: { pct: 40 }, net: {}, storage: {} },
    });
    swr.writeSwr('monitor:tab:history:24h', [{ ts: 1700000000, cpu: 12, mem: 40 }]);

    const dSum = deferred();
    const dHist = deferred();
    getSpy.mockImplementation((url) => {
      if (url.startsWith('/api/monitor/summary')) return dSum.promise;
      if (url.startsWith('/api/history')) return dHist.promise;
      return Promise.resolve({});
    });

    const openP = mon.openMonitorApp({ tab: 'history' });
    await tick();

    // Both summary AND history started concurrently before summary resolved
    const urls = getSpy.mock.calls.map(([u]) => u);
    expect(urls.some((u) => u.startsWith('/api/monitor/summary'))).toBe(true);
    expect(urls.some((u) => u.startsWith('/api/history?range=24h'))).toBe(true);
    expect(document.getElementById(mon.WIN_ID)?.textContent).not.toContain('Loading…');

    dSum.resolve({
      edition: 'os',
      capabilities: { is_admin: true },
      stats: { name: 'fresh-host', uptime: '2d', cpu: { util: 22 }, mem: { pct: 50 }, net: {}, storage: {} },
    });
    dHist.resolve([{ ts: 1700000100, cpu: 22, mem: 50 }]);
    await openP;
    mon.closeMonitorApp();
  });

  it('security-app: paints cached posture immediately and keeps UI on transient error', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const sec = await import('../components/security-app/security-app.js');

    swr.writeSwr('security:summary', {
      posture: { score: 88, grade: 'A', checks: [] },
      overview: { status: 'good', summary: 'Cached Posture' },
      network: { ip_blocks: [], allowlist: [], ports: [], sessions: [] },
      ransomware: {},
      malware: {},
      hardware: {},
    });

    const dSum = deferred();
    getSpy.mockImplementation(() => dSum.promise);

    const openP = sec.openSecurityApp();
    const win = document.getElementById(sec.WIN_ID);
    expect(win?.textContent).toContain('88 A');
    expect(win?.textContent).not.toContain('Loading security status');

    dSum.reject(new Error('network blip'));
    await openP;
    expect(win?.textContent).toContain('88 A');
    sec.closeSecurityApp();
  });

  it('sync-app: paints cached overview/history and fires overview + history in parallel on cloud tab', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const sync = await import('../components/sync-app/sync-app.js');

    swr.writeSwr('sync:overview', {
      cloud_pairs: [{ id: 'p1', name: 'Photos Cloud', status: 'idle', direction: 'two-way', local: '/Photos' }],
      remotes: [],
      devices: [],
      conflicts: [],
    });
    swr.writeSwr('sync:history', [{ id: 'r1', pair_name: 'Photos Cloud', status: 'ok', finished_at: 1700000000 }]);

    const dOv = deferred();
    const dHist = deferred();
    getSpy.mockImplementation((url) => {
      if (url === '/api/sync-hub/overview') return dOv.promise;
      if (url.startsWith('/api/sync-hub/history')) return dHist.promise;
      return Promise.resolve({});
    });

    const openP = sync.openSyncApp({ tab: 'cloud' });
    await tick();

    const win = document.getElementById(sync.WIN_ID);
    expect(win?.textContent).toContain('Photos Cloud');
    expect(getSpy).toHaveBeenCalledWith('/api/sync-hub/overview');
    expect(getSpy).toHaveBeenCalledWith('/api/sync-hub/history?limit=30');

    dOv.resolve({
      cloud_pairs: [{ id: 'p2', name: 'Fresh Pair', status: 'idle', direction: 'push', local: '/Docs' }],
      remotes: [],
      devices: [],
      conflicts: [],
    });
    dHist.resolve([]);
    await openP;
    expect(win?.textContent).toContain('Fresh Pair');
    sync.closeSyncApp();
  });

  it('terminal-app: paints cached targets/sessions and fires fetchTargets + refreshSessions in parallel', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const term = await import('../components/terminal-app/terminal-app.js');

    swr.writeSwr('terminal:targets', {
      host_shell_enabled: true,
      keep_sessions: true,
      containers: [{ id: 'c1', name: 'jellyfin', running: true }],
    });
    swr.writeSwr('terminal:sessions', {
      sessions: [{ id: 'sid1234567890', name: 'Saved Host', kind: 'host', running: true }],
      ended: [],
      others: [],
    });

    const dTargets = deferred();
    const dSessions = deferred();
    getSpy.mockImplementation((url) => {
      if (url === '/api/terminal/targets') return dTargets.promise;
      if (url === '/api/terminal/sessions') return dSessions.promise;
      return Promise.resolve({});
    });

    const openP = term.openTerminalApp();
    await tick();

    const win = document.getElementById(term.WIN_ID);
    expect(win?.textContent).toContain('jellyfin');
    expect(win?.querySelector('[data-tm-act="toggle-sessions"] .tm-count-badge')?.textContent).toBe('1');
    expect(getSpy).toHaveBeenCalledWith('/api/terminal/targets');
    expect(getSpy).toHaveBeenCalledWith('/api/terminal/sessions');

    dTargets.resolve({ host_shell_enabled: true, keep_sessions: true, containers: [] });
    dSessions.resolve({ sessions: [], ended: [], others: [] });
    await openP;
    term.closeTerminalApp();
  });

  it('drive-health: paints SWR drives immediately without ?refresh=1 and runs drives + detail in parallel', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const dh = await import('../components/drive-health.js');
    dh._test.reset();

    swr.writeSwr('drives:health', {
      health: {
        drives: [{ dev: 'sda', model: 'Sleepy Seagate', verdict: 'ok', asleep: true, serial: 'S1', role: 'data' }],
        stale: false,
      },
      notes: { notes: {} },
      retired: { drives: [] },
    });

    const dHealth = deferred();
    const dDetail = deferred();
    getSpy.mockImplementation((url) => {
      if (url === '/api/drives/health') return dHealth.promise;
      if (url.startsWith('/api/disk_detail')) return dDetail.promise;
      if (url.startsWith('/api/disk/smart_tests')) return Promise.resolve({ active_test: null, history: [] });
      return Promise.resolve({});
    });

    const openP = dh.openDriveHealth('sda');
    await tick();

    // Instant list paint + parallel disk_detail fetch + NEVER auto ?refresh=1
    expect(document.getElementById('dh-list')?.textContent).toContain('Sleepy Seagate');
    const calledUrls = getSpy.mock.calls.map(([u]) => u);
    expect(calledUrls).toContain('/api/drives/health');
    expect(calledUrls).toContain('/api/disk_detail?dev=sda');
    expect(calledUrls.some((u) => u.includes('refresh=1'))).toBe(false);

    dHealth.resolve({
      drives: [{ dev: 'sda', model: 'Sleepy Seagate', verdict: 'ok', asleep: true, serial: 'S1', role: 'data' }],
      stale: false,
    });
    dDetail.resolve({ model: 'Sleepy Seagate', is_standby: true, metrics: {}, serial: 'S1' });
    await openP;
    dh._test.reset();
  });

  it('cameras, myapps, activity, jobs, containers, front-screen, boxes, netboot, netmap, damaged-files, fm-home paint SWR immediately', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);

    // 1. Cameras
    swr.writeSwr('cameras:state', { installed: true, running: true, cameras: ['porch'], problem: '', admin: false });
    const dCam = deferred();
    getSpy.mockImplementation((u) => (u === '/api/cameras' ? dCam.promise : Promise.resolve({})));
    const cams = await import('../components/cameras-app.js');
    const pCam = cams.openCamerasApp();
    expect(document.querySelector('#cameras-window [data-cams-cam="porch"]')).not.toBeNull();
    dCam.resolve({ installed: true, running: true, cameras: ['porch', 'yard'], problem: '', admin: false });
    await pCam;
    expect(document.querySelector('#cameras-window [data-cams-cam="yard"]')).not.toBeNull();

    // 2. My Apps
    swr.writeSwr('myapps:mine', {
      apps: [{ name: 'immich', label: 'Immich', state: 'running', url: 'http://[HOST]:2283', can: ['open'] }],
    });
    const dApps = deferred();
    getSpy.mockImplementation((u) => (u === '/api/apps/mine' ? dApps.promise : Promise.resolve({})));
    const myApps = await import('../components/my-apps.js');
    const pApps = myApps.openMyApps();
    expect(document.querySelector('#my-apps-window')?.textContent).toContain('Immich');
    expect(document.querySelector('#my-apps-window')?.textContent).not.toContain('Reading…');
    dApps.resolve({
      apps: [{ name: 'jellyfin', label: 'Jellyfin', state: 'running', url: 'http://[HOST]:8096', can: ['open'] }],
    });
    await pApps;
    expect(document.querySelector('#my-apps-window')?.textContent).toContain('Jellyfin');

    // 3. Jobs (parallel + SWR)
    swr.writeSwr('jobs:list', {
      active: [{ id: 'j1', kind: 'backup', status: 'running', title: 'Nightly Backup', started_at: 1700000000 }],
      history: [],
    });
    swr.writeSwr('jobs:coming-up', { items: [{ id: 'cu1', kind: 'backup', next_at: 1700086400 }], can_change: true });
    const dJobs = deferred();
    const dComing = deferred();
    getSpy.mockImplementation((u) => {
      if (u === '/api/jobs') return dJobs.promise;
      if (u === '/api/jobs/coming-up') return dComing.promise;
      return Promise.resolve({});
    });
    const jobs = await import('../components/jobs-app.js');
    jobs._resetJobsAppForTesting();
    jobs.openJobsApp();
    await tick();
    expect(document.getElementById(jobs.WIN_ID)?.textContent).toContain('Nightly Backup');
    expect(getSpy).toHaveBeenCalledWith('/api/jobs');
    expect(getSpy).toHaveBeenCalledWith('/api/jobs/coming-up');
    dJobs.resolve({ active: [], history: [] });
    dComing.resolve({ items: [], can_change: false });
    await tick(6);
    jobs._resetJobsAppForTesting();

    // 4. Activity (mine + all)
    swr.writeSwr('activity:mine', {
      items: [{ key: 'm1', ts: 1700000000, kind: 'auth.login', title: 'Signed in from Safari' }],
      readers: [],
      retention: { days: 90 },
    });
    const dActMine = deferred();
    getSpy.mockImplementation((u) => {
      if (u.startsWith('/api/activity/mine')) return dActMine.promise;
      return Promise.resolve({});
    });
    const { renderMyActivity } = await import('../components/my-activity.js');
    const actHost = document.createElement('div');
    document.body.appendChild(actHost);
    const pAct = renderMyActivity(actHost);
    expect(actHost.textContent).not.toContain('Loading the activity');
    expect(actHost.querySelectorAll('.actlog-row').length).toBeGreaterThan(0);
    dActMine.resolve({ items: [], readers: [], retention: { days: 90 } });
    await pAct;

    // 4b. Containers Manager (SWR list + catalog)
    swr.writeSwr('containers:list', {
      containers: [{ id: 'cid1', name: 'cached-plex', image: 'plex:latest', state: 'running', status: 'Up 1h' }],
      status: { ok: true },
    });
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="containers-manager-window" style="display:none"><div id="aps-overview"></div><div id="aps-installed"><table><tbody id="cw-docker-containers-tbody"></tbody></table></div><div id="aps-discover"><div id="aps-results"></div></div><div id="apps-family"></div></div>'
    );
    const dCtr = deferred();
    getSpy.mockImplementation((u) => (u === '/api/docker/containers' ? dCtr.promise : Promise.resolve({})));
    const cm = await import('../components/containers-manager.js');
    cm.initContainersManager();
    cm.openContainersManager();
    expect(document.getElementById('cw-docker-containers-tbody')?.textContent).toContain('Cached Plex');
    dCtr.resolve([{ id: 'cid2', name: 'fresh-jellyfin', image: 'jellyfin:latest', state: 'running', status: 'Up 1m' }]);
    await tick(6);
    expect(document.getElementById('cw-docker-containers-tbody')?.textContent).toContain('Fresh Jellyfin');
    cm.stopCwAutoRefresh();

    // 5. Front screen (parallel + SWR)
    swr.writeSwr('front:screen', {
      cfg: { power: true, brightness: 75, night_mode: false, cycle_seconds: 10 },
      lcd_status: { brightness_possible: true, renderer: 'pil' },
      prefs: { lcd_screen_look: 'cards' },
    });
    const dScr = deferred();
    const dLcd = deferred();
    const dPrefs = deferred();
    getSpy.mockImplementation((u) => {
      if (u === '/api/screen') return dScr.promise;
      if (u === '/api/lcd_status') return dLcd.promise;
      if (u === '/api/system/client-preferences') return dPrefs.promise;
      return Promise.resolve({});
    });
    const fsApp = await import('../components/front-screen-app.js');
    fsApp._resetFrontScreenAppForTesting();
    fsApp.openFrontScreenApp();
    await tick();
    expect(document.querySelector('[data-fsapp-bri-val]')?.textContent).toBe('75 %');
    expect(getSpy).toHaveBeenCalledWith('/api/screen');
    expect(getSpy).toHaveBeenCalledWith('/api/lcd_status');
    expect(getSpy).toHaveBeenCalledWith('/api/system/client-preferences');
    dScr.resolve({ power: true, brightness: 80 });
    dLcd.resolve({ brightness_possible: true, renderer: 'pil' });
    dPrefs.resolve({ preferences: {} });
    await tick(6);
    fsApp._resetFrontScreenAppForTesting();

    // 6. Boxes, Netboot, Netmap, Damaged files, FM Home
    swr.writeSwr('boxes:list', {
      enabled: true,
      this: { id: 'this', name: 'Main' },
      boxes: [{ id: 'b2', name: 'Attic', state: 'ok', at: 1700000000 }],
    });
    const dBox = deferred();
    getSpy.mockImplementation(() => dBox.promise);
    const boxes = await import('../components/boxes/boxes-app.js');
    const pBox = boxes.openBoxes();
    expect(document.getElementById('boxes-dialog')?.textContent).toContain('Attic');
    dBox.resolve({ enabled: true, this: { id: 'this', name: 'Main' }, boxes: [] });
    await pBox;

    // One-shot boxes link does NOT show cached boxes list
    const pLink = boxes.openBoxes({ link: 'req-123' });
    expect(document.getElementById('boxes-dialog')?.textContent).not.toContain('Attic');
    dBox.resolve({});
    await pLink;

    swr.writeSwr('netboot:status', {
      edition_ok: true,
      enabled: true,
      prepare: { state: 'ready' },
      machines: [{ id: 'pc1', name: 'Workstation', mac: 'aa:bb:cc:dd:ee:ff', firmware: 'uefi' }],
      jobs: [],
    });
    const dNbt = deferred();
    getSpy.mockImplementation(() => dNbt.promise);
    const netboot = await import('../components/netboot/netboot-app.js');
    const pNbt = netboot.openNetboot();
    expect(document.getElementById('netboot-dialog')?.textContent).toContain('Workstation');
    dNbt.resolve({ edition_ok: true, enabled: false, ports: [], machines: [], jobs: [] });
    await pNbt;

    swr.writeSwr('apps:netmap', {
      networks: [{ name: 'media_net', container_count: 1 }],
      containers: [{ name: 'plex', state: 'running', networks: [{ network: 'media_net', ip: '172.18.0.2' }] }],
    });
    const dMap = deferred();
    getSpy.mockImplementation(() => dMap.promise);
    const netmap = await import('../components/container-network-map.js');
    const pMap = netmap.openNetworkMap();
    expect(document.querySelector('#netmap-overlay .nm-ctr')).not.toBeNull();
    dMap.reject(new Error('offline'));
    await pMap;
    expect(document.querySelector('#netmap-overlay .nm-ctr')).not.toBeNull();
    expect(document.querySelector('#netmap-overlay .netmap-error')).not.toBeNull();

    swr.writeSwr('drives:damaged', {
      items: [{ id: 'df1', name: 'tax.pdf', path: '/mnt/tank/Docs/tax.pdf', pool: 'tank', kind: 'file' }],
      checks: [{ state: 'done' }],
      checked_at: 1700000000,
    });
    const dDmg = deferred();
    getSpy.mockImplementation(() => dDmg.promise);
    const dmg = await import('../components/damaged-files.js');
    const pDmg = dmg.openDamagedFiles();
    expect(document.getElementById('damaged-files-dialog')?.textContent).toContain('tax.pdf');
    dDmg.resolve({ items: [], checks: [], checked_at: 1700000000 });
    await pDmg;

    // FM Home recent SWR (never /api/browse)
    swr.writeSwr('fm:recent', [
      { path: '/mnt/tank/Docs/notes.txt', name: 'notes.txt', is_dir: false, size: 120, action: 'opened' },
    ]);
    const dRoots = deferred();
    getSpy.mockImplementation((u) => {
      if (u === '/api/fs/roots') return dRoots.promise;
      if (u.startsWith('/api/fs/recent')) return Promise.resolve({ items: [] });
      if (u.startsWith('/api/fs/favorites')) return Promise.resolve({ items: [] });
      return Promise.resolve({});
    });
    const { showHome } = await import('../components/fm-home.js');
    const vp = document.createElement('div');
    const main = document.createElement('div');
    main.className = 'fm-main-pane';
    main.appendChild(vp);
    document.body.appendChild(main);
    const fm = {
      viewport: vp,
      selectedPaths: new Set(),
      pane: { visit: vi.fn(), resetSelection: vi.fn(), filters: {} },
      updateSelectionToolbar: vi.fn(),
      updateNavButtons: vi.fn(),
      renderBreadcrumbs: vi.fn(),
    };
    const pFm = showHome(fm);
    expect(main.textContent).toContain('notes.txt');
    expect(getSpy.mock.calls.some(([u]) => String(u).startsWith('/api/browse'))).toBe(false);
    dRoots.resolve({});
    await pFm;
  });

  it('kib-window: runs DOM, paperwork, ai module & access check in parallel and keeps kib:conversations out of localStorage', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);

    document.body.innerHTML = `
      <div id="management-modal-overlay" style="display:none">
        <div id="mgmt-sec-ai">
          <div id="ai-chat-sidebar"><div id="ai-chat-threads-list"></div></div>
          <div id="mgmt-pane-ai-chat"><textarea id="ai-chat-input"></textarea><button id="btn-ai-chat-send"></button></div>
          <div id="mgmt-pane-ai-rag"><input id="ai-rag-query-input" /><button id="btn-ai-rag-ask"></button></div>
        </div>
      </div>`;

    swr.writeSwr('kib:conversations', [{ id: 'c1', title: 'Memory Chat' }], { memoryOnly: true });
    getSpy.mockImplementation((url) => {
      if (url === '/api/ai/access/me') return Promise.resolve({ allowed: true, search: true });
      if (url === '/api/ai/conversations')
        return Promise.resolve({ conversations: [{ id: 'c1', title: 'Memory Chat' }] });
      if (url === '/api/media/status') return Promise.resolve({ enabled: true });
      return Promise.resolve({});
    });

    const kib = await import('../components/kib-window.js');
    await kib.openKibWindow();

    expect(document.getElementById('kib-window')?.classList.contains('open')).toBe(true);
    expect(getSpy).toHaveBeenCalledWith('/api/ai/access/me');
    const lsKeys = Object.keys(localStorage).filter((k) => k.includes('kib:conversations'));
    expect(lsKeys).toEqual([]);
  });

  it('management: pre-warms active lazy section chunks on sidebar, hub card, and tab hover/focus', async () => {
    const { initManagement } = await import('../components/management.js');
    const mgmtDom = await import('../management-dom.js');
    const prefSpy = vi.spyOn(mgmtDom, 'prefetchManagementSection').mockResolvedValue();

    document.body.innerHTML = `
      <div id="management-modal-overlay" style="display:none">
        <div id="management-window">
          <div id="management-window-header"></div>
          <div id="management-header-nav"><button class="mgmt-category-tab" data-mgmt-target="mgmt-sec-network"></button></div>
          <aside id="mgmt-sidebar"><button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-wallpaper"></button></aside>
          <div id="management-hub-view"><div class="mgmt-app-card" data-mgmt-target="mgmt-sec-away"></div></div>
          <div id="management-detail-container">
            <div id="mgmt-sec-wallpaper" data-lazy-section="1"></div>
            <div id="mgmt-sec-network" data-lazy-section="1"></div>
            <div id="mgmt-sec-away" data-lazy-section="1"></div>
          </div>
        </div>
      </div>`;

    initManagement();
    document.querySelector('.mgmt-sidebar-item')?.dispatchEvent(new Event('focusin', { bubbles: true }));
    document.querySelector('.mgmt-app-card')?.dispatchEvent(new Event('pointerenter', { bubbles: true }));
    document.querySelector('.mgmt-category-tab')?.dispatchEvent(new Event('pointerdown', { bubbles: true }));

    expect(prefSpy).toHaveBeenCalledWith('mgmt-sec-wallpaper');
    expect(prefSpy).toHaveBeenCalledWith('mgmt-sec-away');
    expect(prefSpy).toHaveBeenCalledWith('mgmt-sec-network');
  });
});

describe('Milestone 5: Gate 2 regressions (401/403 clear, my-apps .ma-ask dedupe, kib revalidation)', () => {
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
    sessionStorage.clear();
    document.body.className = '';
    document.body.innerHTML = '';
    document.documentElement.className = 'has-auth-session';
    window.DockManager = {
      windows: {},
      register: vi.fn((id, el) => {
        window.DockManager.windows[id] = { el };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn(),
      closeWindow: vi.fn(),
      render: vi.fn(),
    };
  });

  afterEach(() => {
    vi.restoreAllMocks();
    delete globalThis.kibotoUser;
    delete window.DockManager;
  });

  it('clears stale SWR data on 401/403 across security, sync, monitor, boxes, jobs, terminal, drive-health, containers, front-screen, damaged-files, and netboot', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const forbidden = Object.assign(new Error('Forbidden'), { status: 403 });
    const unauthorized = Object.assign(new Error('Unauthorized'), { status: 401 });

    // 1. security-app
    swr.writeSwr('security:summary', {
      posture: { score: 91, grade: 'A', checks: [] },
      overview: { status: 'good' },
      network: {},
    });
    getSpy.mockRejectedValue(forbidden);
    const sec = await import('../components/security-app/security-app.js');
    await sec.openSecurityApp();
    expect(document.getElementById(sec.WIN_ID)?.textContent).not.toContain('91 A');
    expect(document.getElementById(sec.WIN_ID)?.textContent).toContain('Forbidden');
    sec.closeSecurityApp();

    // 2. sync-app
    swr.writeSwr('sync:overview', {
      cloud_pairs: [{ id: 'p1', name: 'SecretPair', status: 'idle', direction: 'two-way', local: '/S' }],
      remotes: [],
      devices: [],
      conflicts: [],
    });
    getSpy.mockRejectedValue(unauthorized);
    const sync = await import('../components/sync-app/sync-app.js');
    await sync.openSyncApp({ tab: 'cloud' });
    expect(document.getElementById(sync.WIN_ID)?.textContent).not.toContain('SecretPair');
    sync.closeSyncApp();

    // 3. monitor-app
    swr.writeSwr('monitor:summary', {
      edition: 'os',
      capabilities: { is_admin: true },
      stats: { name: 'secret-box', uptime: '1d', cpu: { util: 50 }, mem: { pct: 50 }, net: {}, storage: {} },
    });
    getSpy.mockRejectedValue(forbidden);
    const mon = await import('../components/monitor-app/monitor-app.js');
    await mon.openMonitorApp({ tab: 'overview' });
    expect(document.getElementById(mon.WIN_ID)?.textContent).toContain('Forbidden');
    mon.closeMonitorApp();

    // 4. boxes-app
    swr.writeSwr('boxes:list', {
      enabled: true,
      this: { id: 'this', name: 'Main' },
      boxes: [{ id: 'b1', name: 'SecretBox', state: 'ok', at: 1700000000 }],
    });
    getSpy.mockRejectedValue(forbidden);
    const boxes = await import('../components/boxes/boxes-app.js');
    const bDlg = await boxes.openBoxes();
    expect(bDlg.textContent).not.toContain('SecretBox');
    expect(bDlg.querySelector('.bxv-bad')?.textContent).toContain('Forbidden');

    // 5. jobs-app
    swr.writeSwr('jobs:list', {
      active: [{ id: 'j1', kind: 'backup', status: 'running', title: 'SecretJob', started_at: 1700000000 }],
      history: [],
    });
    getSpy.mockRejectedValue(unauthorized);
    const jobs = await import('../components/jobs-app.js');
    jobs._resetJobsAppForTesting();
    jobs.openJobsApp();
    await tick(8);
    expect(document.getElementById(jobs.WIN_ID)?.textContent).not.toContain('SecretJob');
    jobs._resetJobsAppForTesting();

    // 6. terminal-app
    swr.writeSwr('terminal:targets', {
      host_shell_enabled: true,
      keep_sessions: true,
      containers: [{ id: 'c1', name: 'secret-ct', running: true }],
    });
    swr.writeSwr('terminal:sessions', {
      sessions: [{ id: 'sid1', name: 'SecretSession', kind: 'host', running: true }],
      ended: [],
      others: [],
    });
    getSpy.mockRejectedValue(forbidden);
    const term = await import('../components/terminal-app/terminal-app.js');
    await term.openTerminalApp();
    expect(document.getElementById(term.WIN_ID)?.textContent).not.toContain('secret-ct');
    expect(document.getElementById(term.WIN_ID)?.querySelector('[data-tm-act="toggle-sessions"]')).toBeNull();
    term.closeTerminalApp();

    // 7. drive-health
    swr.writeSwr('drives:health', {
      health: {
        drives: [{ dev: 'sda', model: 'SecretDrive', verdict: 'ok', asleep: false, serial: 'S1', role: 'data' }],
      },
      notes: { notes: {} },
      retired: { drives: [] },
    });
    getSpy.mockRejectedValue(forbidden);
    const dh = await import('../components/drive-health.js');
    dh._test.reset();
    await dh.openDriveHealth();
    expect(document.getElementById('dh-list')?.textContent).not.toContain('SecretDrive');
    dh._test.reset();

    // 8. containers-manager
    swr.writeSwr('containers:list', {
      containers: [{ id: 'cid1', name: 'secret-app', image: 'img:1', state: 'running', status: 'Up' }],
      status: { ok: true },
    });
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="containers-manager-window" style="display:none"><div id="aps-overview"></div><div id="aps-installed"><table><tbody id="cw-docker-containers-tbody"></tbody></table></div><div id="aps-discover"><div id="aps-results"></div></div><div id="apps-family"></div></div>'
    );
    getSpy.mockRejectedValue(forbidden);
    const cm = await import('../components/containers-manager.js');
    cm.initContainersManager();
    cm.openContainersManager();
    await tick(8);
    expect(document.getElementById('cw-docker-containers-tbody')?.textContent).not.toContain('Secret App');
    cm.stopCwAutoRefresh();

    // 9. front-screen-app (also never writes SWR when /api/screen failed)
    swr.writeSwr('front:screen', {
      cfg: { power: true, brightness: 55 },
      lcd_status: { brightness_possible: true, renderer: 'pil' },
      prefs: {},
    });
    getSpy.mockRejectedValue(unauthorized);
    const fsApp = await import('../components/front-screen-app.js');
    fsApp._resetFrontScreenAppForTesting();
    fsApp.openFrontScreenApp();
    await tick(8);
    expect(document.querySelector('[data-fsapp-bri-val]')?.textContent).toBe('100 %');
    fsApp._resetFrontScreenAppForTesting();

    // 10. damaged-files
    swr.writeSwr('drives:damaged', {
      items: [{ id: 'd1', name: 'secret.doc', path: '/mnt/tank/secret.doc', pool: 'tank', kind: 'file' }],
      checks: [],
      checked_at: 1700000000,
    });
    getSpy.mockRejectedValue(forbidden);
    const dmg = await import('../components/damaged-files.js');
    const dmgDlg = await dmg.openDamagedFiles();
    expect(dmgDlg.textContent).not.toContain('secret.doc');
    expect(dmgDlg.querySelector('.dmf-error')?.textContent).toContain('Forbidden');

    // 11. netboot
    swr.writeSwr('netboot:status', {
      edition_ok: true,
      enabled: true,
      prepare: { state: 'ready' },
      machines: [{ id: 'm1', name: 'SecretPC', mac: 'aa:bb:cc:dd:ee:ff', firmware: 'uefi' }],
      jobs: [],
    });
    getSpy.mockRejectedValue(unauthorized);
    const nbt = await import('../components/netboot/netboot-app.js');
    const nbtDlg = await nbt.openNetboot();
    expect(nbtDlg.textContent).not.toContain('SecretPC');
    expect(nbtDlg.querySelector('.nbt-bad')?.textContent).toContain('Unauthorized');
  });

  it('my-apps does not duplicate .ma-ask when SWR matches fresh list, and kib-window revalidates kib:status + kib:conversations even on SWR hit', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);

    // my-apps .ma-ask dedupe
    const apps = [{ name: 'plex', label: 'Plex', state: 'running', url: 'http://[HOST]:32400', can: ['open'] }];
    swr.writeSwr('myapps:mine', { apps });
    getSpy.mockImplementation(async (url) => {
      if (url === '/api/apps/mine') return { apps };
      if (url === '/api/apps/requests/mine') return { can_ask: true, can_install: false, requests: [] };
      return {};
    });
    const myApps = await import('../components/my-apps.js');
    const win = await myApps.openMyApps();
    await myApps.refresh();
    expect(win.querySelectorAll('.ma-ask')).toHaveLength(1);

    // kib-window background revalidation even on SWR hit
    document.body.insertAdjacentHTML(
      'beforeend',
      `<div id="management-modal-overlay" style="display:none">
        <div id="mgmt-sec-ai">
          <div id="ai-chat-sidebar"><div id="ai-chat-threads-list"></div></div>
          <div id="mgmt-pane-ai-chat"><textarea id="ai-chat-input"></textarea><button id="btn-ai-chat-send"></button></div>
          <div id="mgmt-pane-ai-rag"><input id="ai-rag-query-input" /><button id="btn-ai-rag-ask"></button></div>
        </div>
      </div>`
    );
    swr.writeSwr('kib:conversations', [{ id: 'c-old', title: 'Old Chat' }], { memoryOnly: true });
    swr.writeSwr('kib:status', { enabled: false });
    getSpy.mockImplementation(async (url) => {
      if (url === '/api/ai/conversations') return { conversations: [{ id: 'c-new', title: 'Fresh Chat' }] };
      if (url === '/api/media/status') return { enabled: true };
      if (url === '/api/ai/access/me') return { allowed: true, search: true };
      return {};
    });

    const kib = await import('../components/kib-window.js');
    await kib.openKibWindow();
    await tick(8);

    expect(getSpy).toHaveBeenCalledWith('/api/ai/conversations');
    expect(getSpy).toHaveBeenCalledWith('/api/media/status');
    expect(swr.readSwr('kib:status')?.data).toEqual({ enabled: true });
    expect(swr.readSwr('kib:conversations', undefined, { memoryOnly: true })?.data).toEqual([
      { id: 'c-new', title: 'Fresh Chat' },
    ]);
    expect(Object.keys(localStorage).filter((k) => k.includes('kib:conversations'))).toEqual([]);
  });

  it('monitor-app: cold open directly to connections tab awaits summary then fetches SMB and NFS sessions', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const mon = await import('../components/monitor-app/monitor-app.js');

    const requested = [];
    getSpy.mockImplementation(async (url) => {
      requested.push(url);
      if (url.startsWith('/api/monitor/summary')) {
        return {
          edition: 'os',
          capabilities: { is_admin: true, can_view_apps: true, can_view_connections: true, can_disconnect_smb: true },
          stats: { name: 'cold-box', uptime: '1d', cpu: { util: 10 }, mem: { pct: 30 }, net: {}, storage: {} },
        };
      }
      if (url === '/api/monitor/network') return { interfaces: [] };
      if (url === '/api/samba/sessions') return { sessions: [{ pid: 1, user: 'alice', share: 'Media' }] };
      if (url === '/api/storage/nfs/sessions') return { clients: [{ host: '192.168.1.5', export: '/export/media' }] };
      return {};
    });

    // Ensure cold open (no cached summary)
    expect(swr.readSwr('monitor:summary')).toBeNull();
    await mon.openMonitorApp({ tab: 'connections' });

    expect(requested.some((u) => u.startsWith('/api/monitor/summary'))).toBe(true);
    expect(requested).toContain('/api/monitor/network');
    expect(requested).toContain('/api/samba/sessions');
    expect(requested).toContain('/api/storage/nfs/sessions');
    mon.closeMonitorApp();
  });

  it('activity-log: does not mutate cached SWR items in-place and deletes activity:all on 403 activity_password', async () => {
    const { api, auth, ApiError } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const { renderActivityLog } = await import('../components/activity-log.js');

    const cachedRes = {
      items: [{ key: 'ev-1', ts: 1700000000, person: 'sam', category: 'auth', action: 'login', summary: 'Signed in' }],
      names: { sam: 'Sam' },
      next: null,
    };
    swr.writeSwr('activity:all', cachedRes);

    const freshRes = {
      items: [{ key: 'ev-1', ts: 1700000000, person: 'sam', category: 'auth', action: 'login', summary: 'Signed in' }],
      names: { sam: 'Sam' },
      next: null,
    };
    getSpy.mockImplementation(async (url) => {
      if (url.startsWith('/api/activity?')) return freshRes;
      if (url.startsWith('/api/activity/groups')) return { groups: [], names: {} };
      if (url === '/api/activity/summary') return { counts: {} };
      if (url === '/api/storage/shares') return { shares: [] };
      return {};
    });

    const host = document.createElement('div');
    document.body.appendChild(host);
    await renderActivityLog(host);
    await tick(4);

    // Cached SWR item must NOT have been mutated in-place with `.name`
    const stored = swr.readSwr('activity:all')?.data;
    expect('name' in stored.items[0]).toBe(false);
    expect(swr.isSwrSame(stored, freshRes)).toBe(true);

    // 403 activity_password scrubs activity:all from _mem and localStorage
    getSpy.mockImplementation(async (url) => {
      if (url.startsWith('/api/activity?')) {
        throw new ApiError('Password required', { status: 403, error: 'activity_password' });
      }
      return {};
    });
    const host2 = document.createElement('div');
    document.body.appendChild(host2);
    await renderActivityLog(host2);
    await tick(4);

    expect(swr.readSwr('activity:all')).toBeNull();
    expect(localStorage.getItem(`${swr.SWR_STORAGE_PREFIX}u-sys:activity:all`)).toBeNull();
  });

  it('terminal-app: skips /api/terminal/sessions when keep_sessions is disabled', async () => {
    const { api, auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const getSpy = await setupAuthAndSwr(api, auth, swr);
    const term = await import('../components/terminal-app/terminal-app.js');

    const urls = [];
    getSpy.mockImplementation(async (url) => {
      urls.push(url);
      if (url === '/api/terminal/targets') {
        return { host_shell_enabled: false, keep_sessions: false, containers: [] };
      }
      if (url === '/api/terminal/sessions') {
        return { sessions: [], ended: [], others: [] };
      }
      return {};
    });

    // Cold open with keep_sessions: false -> must NOT fetch /api/terminal/sessions
    await term.openTerminalApp();
    expect(urls).toContain('/api/terminal/targets');
    expect(urls).not.toContain('/api/terminal/sessions');

    // Warm open with cached keep_sessions: false -> still must NOT fetch /api/terminal/sessions
    urls.length = 0;
    await term.openTerminalApp();
    expect(urls).toContain('/api/terminal/targets');
    expect(urls).not.toContain('/api/terminal/sessions');
    term.closeTerminalApp();
  });
});
