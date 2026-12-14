/** SET-20 (Overview 5): the status box and the group lines; Getting started left the Overview (setcv-a). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../api.js', () => ({ api: { get: vi.fn() }, setSessionUserProvider: vi.fn() }));
const { api } = await import('../api.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { state } = await import('../state.js');
const tiles = await import('../components/management/overview-tiles.js');
const overview = await import('../components/management/overview.js');
const gs = await import('../components/getting-started.js');

const html = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');
const HUB = `<div id="management-hub-view"><h2 class="mgmt-hub-heading">Overview</h2>
  <span id="mgmt-hub-storage-line"></span><span id="mgmt-hub-apps-line"></span><span id="mgmt-hub-backup-line"></span></div>`;

describe('the Overview (SET-20, Overview 5)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delete globalThis.kibotoUser;
  });
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('has a heading, the lines of the group list (setui-a) and no old cards', () => {
    const hub = html.slice(html.indexOf('id="management-hub-view"'), html.indexOf('id="management-detail-container"'));
    expect(hub).toContain('class="mgmt-hub-heading sr-only"'); // the board shows no title; a screen reader still hears it
    expect(hub).not.toContain('mgmt-hub-getting-started'); // Getting started: System › Restart or shut down (setcv-a)
    expect(hub).not.toContain('mgmt-hub-tile'); // the four tiles became rows of Everything
    expect(hub).toContain('id="mgmt-home-rows"'); // the group list settings-home.js draws (setui-a)
    for (const gone of [
      'mgmt-sec-vms',
      'mgmt-sec-network',
      'mgmt-sec-wallpaper',
      'mgmt-sec-system-group',
      'mgmt-app-pill',
    ])
      expect(hub).not.toContain(gone);
  });

  it('says what storage, apps and backup hold, in words', () => {
    const two = { storage: { used: '1.2 TB', total: '4 TB' }, disks: [{ health: 'OK' }, { health: 'standby' }] };
    const none = { look: 0, unread: 0 };
    expect(tiles.storageLine(two, none)).toBe('1.2 TB of 4 TB used · 2 drives, all healthy');
    expect(tiles.storageLine(two, null)).toBe('1.2 TB of 4 TB used · 2 drives'); // no verdict yet: no "healthy"
    expect(tiles.storageLine(two, { look: 1, unread: 0 })).toBe('1.2 TB of 4 TB used · 1 drive needs a look'); // the status box's warning wins
    // the server's verdict decides the words (drivewords-1); a live reading that disagrees only drops "healthy"
    expect(tiles.storageLine({ disks: [{ health: 'FAILING' }] }, none)).toBe('1 drive');
    expect(tiles.storageLine({}, null)).toBe('');
    expect(
      tiles.driveIssues({ items: [{ kind: 'drive_warning' }, { kind: 'drive_attention' }, { kind: 'ups' }] })
    ).toEqual({ look: 2, unread: 0 });
    expect(tiles.driveIssues(null)).toBeNull();
    expect(
      tiles.appsLine({
        docker: [
          { name: 'kiboto', state: 'running' },
          { name: 'jellyfin', state: 'running' },
          { name: 'plex', state: 'exited' },
        ],
      })
    ).toBe('2 apps, 1 running · 1 stopped');
    expect(tiles.appsLine({ docker: [{ name: 'immich', state: 'running' }] })).toBe('1 app, 1 running');
    expect(tiles.appsLine({})).toBe('');
    expect(tiles.backupLine({ level: 'none' })).toBe('No copy outside this NAS yet');
    expect(tiles.backupLine({ level: 'good' })).toBe('Copies outside this NAS');
    expect(tiles.backupLine({ level: 'good', last_good: 1700000000 })).toContain('Newest copy outside: ');
    expect(tiles.backupLine(null)).toBe('');
  });

  it('fills the tiles now and with every live reading', async () => {
    document.body.innerHTML = HUB;
    state.latestStats = { docker: [{ name: 'a', state: 'running' }] };
    tiles.installHubTiles();
    expect(document.getElementById('mgmt-hub-apps-line').textContent).toBe('1 app, 1 running');
    KibotoEventBus.emit('stats:updated', {
      docker: [
        { name: 'a', state: 'running' },
        { name: 'b', state: 'running' },
      ],
    });
    await vi.waitFor(() => expect(document.getElementById('mgmt-hub-apps-line').textContent).toBe('2 apps, 2 running')); // the bus batches readings per frame
    tiles.updateHubTiles(null);
    state.latestStats = null;
  });

  it('draws the lines after the status answer; Getting started is no longer read here (setcv-a)', async () => {
    document.body.innerHTML = HUB;
    globalThis.kibotoUser = { scopes: ['*'] };
    state.latestStats = { disks: [{ health: 'OK' }] };
    await tiles.renderHubExtras(document, { level: 'none' }, { items: [{ kind: 'drive_warning' }] });
    expect(document.getElementById('mgmt-hub-storage-line').textContent).toBe('1 drive needs a look');
    expect(document.getElementById('mgmt-hub-backup-line').textContent).toBe('No copy outside this NAS yet');
    expect(api.get).not.toHaveBeenCalledWith('/api/setup/checklist');
    state.latestStats = null;
  });

  it('System › Restart or shut down opens Getting started', async () => {
    const pane = html.slice(html.indexOf('id="mgmt-pane-sys-power"'));
    expect(pane.slice(0, pane.indexOf('id="mgmt-sec-ai"'))).toContain('id="btn-open-getting-started"');
    const { wireSetupAgain } = await import('../components/management/moved-pages.js');
    document.body.innerHTML =
      '<button id="btn-launch-setup-wizard"></button><button id="btn-open-getting-started"></button>';
    window.openGettingStarted = vi.fn();
    expect(wireSetupAgain()).toBe(true);
    document.getElementById('btn-open-getting-started').click();
    expect(window.openGettingStarted).toHaveBeenCalled();
    delete window.openGettingStarted;
  });

  it('the UPS charge and the fans make the Hardware & power line', () => {
    expect(tiles.hardwareLine({ ups: { available: true, battery_charge_pct: 100 } })).toBe('UPS 100%');
    expect(tiles.hardwareLine({ ups: { available: false, battery_charge_pct: 100 } })).toBe('');
    expect(tiles.hardwareLine(null)).toBe('');
  });

  it('the status box goes under the heading', async () => {
    document.body.innerHTML = HUB;
    api.get.mockRejectedValue(new Error('offline'));
    await overview.renderStatusSummary(document);
    await vi.waitFor(() => expect(document.getElementById('mgmt-hub-storage-line')).not.toBeNull());
    const hub = document.getElementById('management-hub-view');
    expect(hub.firstElementChild.className).toBe('mgmt-hub-heading');
    expect(hub.children[1].id).toBe('mgmt-status-summary');
    expect(hub.children[1].hidden).toBe(false); // it shows only when the status can't be read (setcv-a)
  });

  it('getting-started.js gives Settings the way to open it again', () => {
    vi.useFakeTimers();
    gs.initGettingStarted();
    expect(window.gettingStartedHtml).toBeUndefined(); // the Overview no longer draws the list (setcv-a)
    expect(typeof window.openGettingStarted).toBe('function');
    vi.clearAllTimers();
    vi.useRealTimers();
  });
});
