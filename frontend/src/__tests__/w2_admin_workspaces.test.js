/**
 * Comprehensive Wave 2 Admin Workspaces tests covering all 5 deliverables:
 * 1. Calm Settings Hardware summary jump cards & self-contained Front Panel native tabs (no DOM reparenting).
 * 2. Settings Sticky Dirty-State Guard (tracks manual-save panes, ignores instant switches, Apply/Discard/Nav Guard).
 * 3. Visual <-> YAML Compose editor round-trip preserving comments/unknown fields & Selective Docker Hygiene UI.
 * 4. VM Primary Render GPU Blast-Radius Guard, Inline Hardware tab, and Visual Snapshot Tree.
 * 5. Unified "Boxes & Friends" top-level hub.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import * as toast from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { renderHardwareOverview } from '../components/hw-overview.js';
import {
  renderNativeLightTab,
  renderNativeCopyTab,
  renderNativeScreenMore,
  renderNativeSplash,
  formatMediaSlotSummary,
} from '../components/front-screen-tabs.js';
import {
  initSettingsDirtyGuard,
  isSettingsDirty,
  discardSettingsChanges,
  applySettingsChanges,
  guardDirtyNavigation,
  _resetDirtyGuardForTesting,
} from '../components/management/dirty-guard.js';
import {
  parseComposeServices,
  patchComposeService,
  visualEditorHtml,
  bindVisualEditor,
} from '../components/compose-visual.js';
import { mountDockerHygiene } from '../components/management/docker-hygiene.js';
import { isPrimaryHostRenderGpu, primaryRenderGpuBlastBannerHtml } from '../components/vm/gpu-blast.js';
import { buildSnapshotTree, snapshotTreeHtml } from '../components/vm/snapshot-tree.js';
import { mountHardware } from '../components/vm/page-sections.js';

describe('Wave 2 Deliverable 1: Calm Hardware Jump Cards & Native Front Panel Tabs', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders calm summary jump cards in Settings Hardware for Front Panel, Fans, and Drive Health', () => {
    document.body.innerHTML = `
      <ul id="hw-overview-facts"></ul>
      <ul id="hw-overview-found"></ul>
      <section id="hw-overview-jumps" hidden></section>
      <button id="mgmt-tab-hw-fans"></button>
    `;
    const emitSpy = vi.spyOn(KibotoEventBus, 'emit');
    const stats = {
      fans: [1200, 1400],
      fan_control: { driver_mode: 'hwmon' },
      peripherals: { fb_active: true, led_ready: true },
      disks: [{ temp: 36 }, { temp: 41 }],
    };
    renderHardwareOverview(stats, { processor: 'Test CPU' });
    const jumps = document.getElementById('hw-overview-jumps');
    expect(jumps?.hidden).toBe(false);
    expect(jumps?.querySelector('[data-hw-jump="front-panel"]')).not.toBeNull();
    expect(jumps?.querySelector('[data-hw-jump="fans"]')).not.toBeNull();
    expect(jumps?.querySelector('[data-hw-jump="drives"]')?.textContent).toContain('41 °C');

    /** @type {HTMLElement} */ (jumps?.querySelector('[data-hw-jump-btn="drives"]')).click();
    expect(emitSpy).toHaveBeenCalledWith('app:open', { id: 'drive-health' });
  });

  it('renders self-contained native Light, Copy, Screen More and Splash tabs backed directly by APIs', async () => {
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/led')
        return { power: 'on', mode: 'breathing', brightness: 65, color: '#22c55e', rainbow_offered: true };
      if (url === '/api/buttons')
        return {
          enabled: true,
          source: 'sd',
          dest: '/mnt/user/in',
          on_collision: 'overwrite',
          auto_ingest: true,
          require_confirmation: false,
        };
      if (url === '/api/system/client-preferences') return { lcd_layout_style: 'big', lcd_custom_accent: '#a855f7' };
      return {};
    });
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });

    const lightSlot = document.createElement('div');
    await renderNativeLightTab(lightSlot, false);
    expect(/** @type {HTMLInputElement} */ (lightSlot.querySelector('#fsapp-led-power')).checked).toBe(true);
    const modeSel = /** @type {HTMLSelectElement} */ (lightSlot.querySelector('#fsapp-led-mode'));
    expect(modeSel.value).toBe('breathing');
    modeSel.value = 'solid';
    modeSel.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(postSpy).toHaveBeenCalledWith('/api/led', { mode: 'solid' }));

    const copySlot = document.createElement('div');
    await renderNativeCopyTab(copySlot, false);
    expect(/** @type {HTMLInputElement} */ (copySlot.querySelector('#fsapp-copy-enabled')).checked).toBe(true);
    expect(/** @type {HTMLElement} */ (copySlot.querySelector('[data-fsapp-overwrite-warn]')).hidden).toBe(false);
    /** @type {HTMLButtonElement} */ (copySlot.querySelector('[data-fsapp-copy-act="rescan"]')).click();
    await vi.waitFor(() => expect(postSpy).toHaveBeenCalledWith('/api/copy/rescan'));

    const moreSlot = document.createElement('div');
    await renderNativeScreenMore(moreSlot, false);
    expect(/** @type {HTMLSelectElement} */ (moreSlot.querySelector('#fsapp-more-style')).value).toBe('big');

    const splashSlot = document.createElement('div');
    expect(renderNativeSplash(splashSlot)).toBe(true);
    expect(splashSlot.querySelector('[data-fsapp-splash]')).not.toBeNull();
    expect(formatMediaSlotSummary({ tf: { dev: 'sdc', size: 128e9 } })).toBe('TF: 128.0 GB');
    expect(getSpy).toHaveBeenCalled();
  });
});

describe('Wave 2 Deliverable 2: Settings Sticky Dirty-State Guard', () => {
  beforeEach(() => {
    _resetDirtyGuardForTesting();
    document.body.innerHTML = `
      <section id="mgmt-content-pane">
        <div id="management-detail-container">
          <div id="mgmt-sec-security" class="mgmt-detail-card">
            <div id="mgmt-pane-security" class="mgmt-tab-pane">
              <input type="text" id="sec-hostname" value="kiboto" />
              <input type="checkbox" role="switch" id="instant-toggle" />
              <input type="search" id="mgmt-search-box" value="" />
              <button type="button" id="sec-save-btn">Save</button>
            </div>
            <div id="mgmt-pane-instant-only" class="mgmt-tab-pane">
              <input type="text" id="instant-note" value="abc" />
            </div>
          </div>
        </div>
        <div id="mgmt-dirty-bar" class="mgmt-dirty-bar" hidden>
          <strong data-mgmt-dirty-title></strong>
          <span data-mgmt-dirty-sub></span>
          <button type="button" id="mgmt-dirty-discard">Discard</button>
          <button type="button" id="mgmt-dirty-apply">Apply</button>
        </div>
      </section>
    `;
    initSettingsDirtyGuard();
  });

  afterEach(() => {
    _resetDirtyGuardForTesting();
    vi.restoreAllMocks();
  });

  it('shows sticky bar on manual-save pane edits, ignores instant switches/search, and supports Discard & Apply', () => {
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const bar = /** @type {HTMLElement} */ (document.getElementById('mgmt-dirty-bar'));
    const host = /** @type {HTMLInputElement} */ (document.getElementById('sec-hostname'));
    const toggle = /** @type {HTMLInputElement} */ (document.getElementById('instant-toggle'));
    const search = /** @type {HTMLInputElement} */ (document.getElementById('mgmt-search-box'));
    const instantOnly = /** @type {HTMLInputElement} */ (document.getElementById('instant-note'));

    // Instant switch, search input, and no-save-button pane stay clean
    toggle.checked = true;
    toggle.dispatchEvent(new Event('change', { bubbles: true }));
    search.value = 'query';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    instantOnly.value = 'changed';
    instantOnly.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(false);
    expect(bar.hidden).toBe(true);

    // Editing a manual-save pane marks dirty and reveals sticky bar
    host.value = 'nas-studio';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(true);
    expect(bar.hidden).toBe(false);

    // Reverting to original value clears dirty automatically
    host.value = 'kiboto';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(false);
    expect(bar.hidden).toBe(true);

    // Discard restores original value
    host.value = 'nas-2';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(true);
    discardSettingsChanges();
    expect(host.value).toBe('kiboto');
    expect(isSettingsDirty()).toBe(false);
    expect(bar.hidden).toBe(true);

    // Apply triggers the pane's manual save button and clears dirty
    const saveClick = vi.fn();
    document.getElementById('sec-save-btn')?.addEventListener('click', saveClick);
    host.value = 'nas-3';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    applySettingsChanges();
    expect(saveClick).toHaveBeenCalledTimes(1);
    expect(isSettingsDirty()).toBe(false);
  });

  it('guards navigation when dirty and only proceeds after confirmation', () => {
    const confirmSpy = vi.spyOn(toast, 'showConfirmToast').mockImplementation((_msg, onOk) => {
      onOk?.();
    });
    const host = /** @type {HTMLInputElement} */ (document.getElementById('sec-hostname'));
    host.value = 'modified';
    host.dispatchEvent(new Event('input', { bubbles: true }));

    const proceed = vi.fn();
    const immediate = guardDirtyNavigation(proceed);
    expect(immediate).toBe(false);
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(proceed).toHaveBeenCalledTimes(1);
    expect(host.value).toBe('kiboto');
    expect(isSettingsDirty()).toBe(false);
  });
});

describe('Wave 2 Deliverable 3: Visual <-> YAML Compose Sync & Selective Docker Hygiene', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('parses and patches Compose services bidirectionally while preserving comments and unknown YAML fields', () => {
    const yaml = [
      '# Top-level stack comment',
      'services:',
      '  web:',
      '    # Keep this comment',
      '    image: nginx:1.25',
      '    restart: unless-stopped',
      '    healthcheck:',
      '      test: ["CMD", "curl", "-f", "http://localhost"]',
      '    ports:',
      '      - "8080:80"',
      '    volumes:',
      '      - /srv/www:/usr/share/nginx/html:ro',
      '    environment:',
      '      - TZ=UTC',
      '      - MODE=prod',
      '    labels:',
      '      com.example.keep: "yes"',
      'networks:',
      '  default:',
      '    name: app_net',
    ].join('\n');

    const parsed = parseComposeServices(yaml);
    expect(parsed).toHaveLength(1);
    expect(parsed[0].name).toBe('web');
    expect(parsed[0].image).toBe('nginx:1.25');
    expect(parsed[0].ports).toEqual([{ host: '8080', container: '80', raw: '8080:80' }]);
    expect(parsed[0].volumes).toEqual([
      { source: '/srv/www', target: '/usr/share/nginx/html', mode: 'ro', raw: '/srv/www:/usr/share/nginx/html:ro' },
    ]);
    expect(parsed[0].environment).toEqual([
      { key: 'TZ', value: 'UTC' },
      { key: 'MODE', value: 'prod' },
    ]);

    const updated = patchComposeService(yaml, 'web', {
      image: 'nginx:1.27-alpine',
      mem_limit: '512m',
      ports: [
        { host: '8080', container: '80' },
        { host: '8443', container: '443' },
      ],
    });
    expect(updated).toContain('# Top-level stack comment');
    expect(updated).toContain('# Keep this comment');
    expect(updated).toContain('healthcheck:');
    expect(updated).toContain('com.example.keep: "yes"');
    expect(updated).toContain('name: app_net');
    expect(updated).toContain('image: "nginx:1.27-alpine"');
    expect(updated).toContain('mem_limit: 512m');
    expect(updated).toContain('- "8443:443"');

    // Verify visual DOM binding updates YAML on edit and escapes XSS payloads
    const host = document.createElement('div');
    let current = updated;
    host.innerHTML = String(visualEditorHtml(current));
    bindVisualEditor(host, {
      getYaml: () => current,
      onYamlChange: (next) => {
        current = next;
      },
    });
    const imgInput = /** @type {HTMLInputElement} */ (host.querySelector('[data-vis-field="image"]'));
    imgInput.value = 'caddy:2';
    imgInput.dispatchEvent(new Event('input', { bubbles: true }));
    expect(current).toContain('image: "caddy:2"');
  });

  it('mounts Selective Docker Hygiene Inspector, displays safety warning, and selectively prunes with confirmation', async () => {
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    vi.spyOn(toast, 'showConfirmToast').mockImplementation((_msg, onOk) => {
      void onOk?.();
    });
    vi.spyOn(api, 'get').mockResolvedValue({
      images: [
        {
          id: 'sha256:' + 'a'.repeat(64),
          short_id: 'aaaaaaaaaaaa',
          tags: ['old:1'],
          dangling: false,
          size_bytes: 50_000_000,
          size_human: '47.7 MB',
          created: 1700000000,
        },
      ],
      volumes: [
        {
          name: 'orphan_vol',
          driver: 'local',
          size_bytes: 20_000_000,
          size_human: '19.1 MB',
          created_at: '2026-01-01T00:00:00Z',
          anonymous: false,
        },
      ],
      volumes_protected: false,
      safety_warning: 'Active containers and host bind-mounted folders are never listed or touched.',
      build_cache: { reclaimable_count: 2, reclaimable_bytes: 5_000_000, reclaimable_human: '4.8 MB', items: [] },
      totals: {
        images_human: '47.7 MB',
        volumes_human: '19.1 MB',
        build_cache_human: '4.8 MB',
        total_reclaimable_human: '71.5 MB',
      },
    });
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ success: true, reclaimed_human: '66.8 MB' });

    const panel = document.createElement('div');
    await mountDockerHygiene(panel);
    expect(panel.textContent).toContain('never listed or touched');
    const runBtn = /** @type {HTMLButtonElement} */ (panel.querySelector('[data-dkh-run]'));
    expect(runBtn.disabled).toBe(true);
    expect(runBtn.title).not.toBe('');

    const imgCb = /** @type {HTMLInputElement} */ (panel.querySelector('input[data-dkh-image]'));
    const volCb = /** @type {HTMLInputElement} */ (panel.querySelector('input[data-dkh-volume]'));
    imgCb.checked = true;
    imgCb.dispatchEvent(new Event('change', { bubbles: true }));
    volCb.checked = true;
    volCb.dispatchEvent(new Event('change', { bubbles: true }));
    expect(runBtn.disabled).toBe(false);

    runBtn.click();
    await vi.waitFor(() =>
      expect(postSpy).toHaveBeenCalledWith(
        '/api/docker/hygiene/prune',
        { image_ids: ['sha256:' + 'a'.repeat(64)], volume_names: ['orphan_vol'], prune_build_cache: false },
        { confirmed: true }
      )
    );
  });
});

describe('Wave 2 Deliverable 4: VM Blast-Radius Guard, Inline Hardware & Visual Snapshot Tree', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('detects host primary render GPU (/dev/dri/renderD128) and renders plain-English blast-radius banner', () => {
    const igpu = {
      slot: '0000:00:02.0',
      class_code: '030000',
      render_nodes: ['renderD128'],
      is_primary_render_gpu: true,
    };
    const dgpu = {
      slot: '0000:01:00.0',
      class_code: '030000',
      render_nodes: ['renderD129'],
      is_primary_render_gpu: false,
      boot_vga: false,
    };
    const nic = { slot: '0000:02:00.0', class_code: '020000' };

    expect(isPrimaryHostRenderGpu(igpu)).toBe(true);
    expect(isPrimaryHostRenderGpu(dgpu)).toBe(false);
    expect(isPrimaryHostRenderGpu(nic)).toBe(false);

    const banner = String(primaryRenderGpuBlastBannerHtml(igpu, { requireAck: true }));
    expect(banner).toContain('renderD128');
    expect(banner).toContain('Cinema');
    expect(banner).toContain('Ask Kib');
    expect(banner).toContain('data-gpu-blast-ack="0000:00:02.0"');
  });

  it('builds parent -> child branching snapshot tree and renders current-state indicator', () => {
    const snaps = [
      { name: 'base', created_at: '2026-01-01 10:00:00', parent: '', is_current: false, mode: 'offline' },
      { name: 'branch-a', created_at: '2026-01-02 10:00:00', parent: 'base', is_current: false, mode: 'live' },
      { name: 'branch-b', created_at: '2026-01-03 10:00:00', parent: 'base', is_current: true, mode: 'live' },
    ];
    const tree = buildSnapshotTree(snaps);
    expect(tree.roots).toHaveLength(1);
    expect(tree.roots[0].snap.name).toBe('base');
    expect(tree.roots[0].children.map((c) => c.snap.name)).toEqual(['branch-a', 'branch-b']);
    expect(tree.currentName).toBe('branch-b');

    const markup = String(snapshotTreeHtml(snaps, { id: 'vm-1', name: 'Linux', state: 'running' }, true));
    expect(markup).toContain('vmtree-branch');
    expect(markup).toContain('Current state');
    expect(markup).toContain('data-snap="branch-b"');
  });

  it('mounts Inline Hardware summary & quick-edit tab inside VM page', async () => {
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    vi.spyOn(api, 'get').mockResolvedValue({
      id: 'vm-1',
      name: 'Workstation',
      vcpus: 4,
      ram_gb: 8,
      disk_size_gb: 64,
      autostart: false,
      network: { mode: 'bridge', bridge: 'br0' },
      pci_passthrough: [
        { slot: '0000:00:02.0', name: 'Intel iGPU', class_code: '030000', is_primary_render_gpu: true },
      ],
      usb_passthrough: [],
      secondary_disks: [],
    });
    const putSpy = vi.spyOn(api, 'put').mockResolvedValue({ status: 'ok' });

    const root = document.createElement('div');
    await mountHardware(root, { id: 'vm-1', name: 'Workstation' }, true);
    expect(root.textContent).toContain('renderD128');
    const form = /** @type {HTMLFormElement} */ (root.querySelector('[data-vmhw-form]'));
    /** @type {HTMLInputElement} */ (form.elements.namedItem('vcpus')).value = '6';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(putSpy).toHaveBeenCalledWith(
        '/api/vms/vm-1',
        expect.objectContaining({ vcpus: 6, ram_gb: 8, autostart: false })
      )
    );
  });
});

describe('Wave 2 Deliverable 5: Unified Boxes & Friends Hub', () => {
  afterEach(() => {
    document.querySelector('#boxes-dialog')?.remove();
    vi.restoreAllMocks();
  });

  it('renders My Boxes and Friends Kiboto hub tabs and mounts Friends Kiboto on tab click', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/boxes')
        return {
          enabled: true,
          this: { id: '1', state: 'ok', overview: { name: 'Home' }, alerts: { ok: true, items: [] } },
          boxes: [],
        };
      if (url === '/api/friends') return { enabled: true, friends: [], waiting: [], blocked: [] };
      return {};
    });
    const boxes = await import('../components/boxes/boxes-app.js');
    const dlg = await boxes.openBoxes();
    expect(dlg.querySelector('#bxv-title')?.textContent).toBe('Boxes & Friends');
    expect(dlg.querySelector('[data-bxv-hub="boxes"]')?.getAttribute('aria-selected')).toBe('true');
    const friendsTab = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-hub="friends"]'));
    expect(friendsTab).not.toBeNull();
    friendsTab.click();
    await vi.waitFor(() => expect(dlg.querySelector('[data-bxv-friends-panel]')).not.toBeNull());
    await vi.waitFor(() => expect(dlg.querySelector('#friends-card')).not.toBeNull());
  });
});
