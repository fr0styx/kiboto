/**
 * Comprehensive Wave 2 Admin Workspaces tests covering all 5 deliverables AND
 * all PR #576 adversarial review regression checks:
 * 1. Calm Settings Hardware summary jump cards & self-contained Front Panel native tabs (real LED & client-preferences schemas).
 * 2. Settings Sticky Dirty-State Guard (direct child of #mgmt-content-pane, async validation/failure retention, logout teardown, pointerdown snapshot).
 * 3. Visual <-> YAML Compose editor (YAML injection guard, single-field surgical patch, unsupported syntax preservation) & Selective Docker Hygiene (listener abort/seq guard).
 * 4. VM Primary Render GPU Blast-Radius Guard, Inline Hardware (fractional RAM GB), and Visual Snapshot Tree (dedup + cycle breaking).
 * 5. Unified "Boxes & Friends" hub (#/boxes/friends route, no duplicate #friends-restore ID, non-admin guard).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';
import * as toast from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { routeFromHash } from '../router.js';
import { renderHardwareOverview } from '../components/hw-overview.js';
import {
  renderNativeLightTab,
  renderNativeCopyTab,
  renderNativeScreenMore,
  renderNativeSplash,
  formatMediaSlotSummary,
  normalizeHexColor,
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
  yamlScalar,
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

  it('matches real backend /api/led modes, hash-less hex colors, and wrapped /api/system/client-preferences', async () => {
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/led') {
        return { power: 'on', mode: 'breathe', brightness: 65, color: '22c55e', rainbow_offered: true };
      }
      if (url === '/api/buttons') {
        return {
          enabled: true,
          source: 'sd',
          dest: '/mnt/user/in',
          on_collision: 'overwrite',
          auto_ingest: true,
          require_confirmation: false,
        };
      }
      if (url === '/api/system/client-preferences') {
        return { status: 'ok', preferences: { lcd_screen_look: 'big', lcd_custom_accent: 'a855f7' } };
      }
      return {};
    });
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });

    const lightSlot = document.createElement('div');
    await renderNativeLightTab(lightSlot, false);
    expect(/** @type {HTMLInputElement} */ (lightSlot.querySelector('#fsapp-led-power')).checked).toBe(true);
    const modeSel = /** @type {HTMLSelectElement} */ (lightSlot.querySelector('#fsapp-led-mode'));
    expect(modeSel.value).toBe('breathe');
    expect(/** @type {HTMLInputElement} */ (lightSlot.querySelector('#fsapp-led-color')).value).toBe('#22c55e');
    expect(normalizeHexColor('25c2a0')).toBe('#25c2a0');
    expect(normalizeHexColor('#25C2A0')).toBe('#25c2a0');
    modeSel.value = 'chase';
    modeSel.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(postSpy).toHaveBeenCalledWith('/api/led', { mode: 'chase' }));

    const copySlot = document.createElement('div');
    await renderNativeCopyTab(copySlot, false);
    expect(/** @type {HTMLInputElement} */ (copySlot.querySelector('#fsapp-copy-enabled')).checked).toBe(true);
    expect(/** @type {HTMLElement} */ (copySlot.querySelector('[data-fsapp-overwrite-warn]')).hidden).toBe(false);
    /** @type {HTMLButtonElement} */ (copySlot.querySelector('[data-fsapp-copy-act="rescan"]')).click();
    await vi.waitFor(() => expect(postSpy).toHaveBeenCalledWith('/api/copy/rescan'));

    const moreSlot = document.createElement('div');
    await renderNativeScreenMore(moreSlot, false);
    const styleSel = /** @type {HTMLSelectElement} */ (moreSlot.querySelector('#fsapp-more-style'));
    expect(styleSel.value).toBe('big');
    expect(/** @type {HTMLInputElement} */ (moreSlot.querySelector('#fsapp-more-accent')).value).toBe('#a855f7');
    styleSel.value = 'cards';
    styleSel.dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(postSpy).toHaveBeenCalledWith('/api/system/client-preferences', { lcd_screen_look: 'cards' })
    );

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
              <form id="sec-form">
                <input type="text" id="sec-hostname" value="kiboto" required />
                <label for="sec-opt"><input type="checkbox" id="sec-opt" /> Extra option</label>
                <input type="checkbox" role="switch" id="instant-toggle" />
                <input type="search" id="mgmt-search-box" value="" />
                <button type="button" id="sec-save-btn">Save</button>
              </form>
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

  it('places #mgmt-dirty-bar as a direct child of #mgmt-content-pane in management-window.html (Blocker #8)', () => {
    const raw = readFileSync(resolve(process.cwd(), 'frontend/src/windows/management-window.html'), 'utf8');
    const doc = new DOMParser().parseFromString(raw, 'text/html');
    const bar = doc.getElementById('mgmt-dirty-bar');
    expect(bar).not.toBeNull();
    expect(bar?.parentElement?.id).toBe('mgmt-content-pane');
    expect(bar?.closest('#mgmt-home-account')).toBeNull();
  });

  it('shows sticky bar on manual-save pane edits, ignores instant switches/search, and supports Discard & Apply', () => {
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const bar = /** @type {HTMLElement} */ (document.getElementById('mgmt-dirty-bar'));
    const host = /** @type {HTMLInputElement} */ (document.getElementById('sec-hostname'));
    const toggle = /** @type {HTMLInputElement} */ (document.getElementById('instant-toggle'));
    const search = /** @type {HTMLInputElement} */ (document.getElementById('mgmt-search-box'));
    const instantOnly = /** @type {HTMLInputElement} */ (document.getElementById('instant-note'));

    toggle.checked = true;
    toggle.dispatchEvent(new Event('change', { bubbles: true }));
    search.value = 'query';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    instantOnly.value = 'changed';
    instantOnly.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(false);
    expect(bar.hidden).toBe(true);

    host.value = 'nas-studio';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(true);
    expect(bar.hidden).toBe(false);

    host.value = 'kiboto';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(false);
    expect(bar.hidden).toBe(true);

    host.value = 'nas-2';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    discardSettingsChanges();
    expect(host.value).toBe('kiboto');
    expect(isSettingsDirty()).toBe(false);

    const saveClick = vi.fn();
    document.getElementById('sec-save-btn')?.addEventListener('click', saveClick);
    host.value = 'nas-3';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    applySettingsChanges();
    expect(saveClick).toHaveBeenCalledTimes(1);
    expect(isSettingsDirty()).toBe(false);
  });

  it('keeps dirty on invalid form or async in-flight save, snapshots async checkbox on pointerdown, and clears on logout (Blocker #9)', () => {
    const bar = /** @type {HTMLElement} */ (document.getElementById('mgmt-dirty-bar'));
    const host = /** @type {HTMLInputElement} */ (document.getElementById('sec-hostname'));
    const saveBtn = /** @type {HTMLButtonElement} */ (document.getElementById('sec-save-btn'));
    const optCb = /** @type {HTMLInputElement} */ (document.getElementById('sec-opt'));

    // Async hydration sets checkbox to checked after HTML load; pointerdown captures live hydrated state
    optCb.checked = true;
    optCb.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    optCb.checked = false;
    optCb.dispatchEvent(new Event('change', { bubbles: true }));
    expect(isSettingsDirty()).toBe(true);
    discardSettingsChanges({ silent: true });
    expect(optCb.checked).toBe(true);

    // Invalid form (empty required field) must NOT clear dirty on Apply
    host.value = '';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(true);
    expect(applySettingsChanges()).toBe(false);
    expect(isSettingsDirty()).toBe(true);

    // Async in-flight save (button disabled during POST) stays dirty until settings:saved
    host.value = 'valid-name';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    saveBtn.addEventListener('click', () => {
      saveBtn.disabled = true;
    });
    applySettingsChanges();
    expect(isSettingsDirty()).toBe(true);
    KibotoEventBus.emit('settings:saved');
    expect(isSettingsDirty()).toBe(false);

    // Auth logout clears dirty state and hides bar
    host.value = 'before-logout';
    host.dispatchEvent(new Event('input', { bubbles: true }));
    expect(isSettingsDirty()).toBe(true);
    KibotoEventBus.emit('auth:logout');
    expect(isSettingsDirty()).toBe(false);
    expect(bar.hidden).toBe(true);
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

  it('prevents YAML injection via newlines/map keys and preserves unsupported syntax & indentation on single-field edit (Blockers #6 & #7)', () => {
    // Blocker #6: yamlScalar escapes newlines & leading special chars; map keys cannot inject sibling keys
    expect(yamlScalar('foo\nprivileged: true')).toBe('"foo\\nprivileged: true"');
    expect(yamlScalar('-leading-dash')).toBe('"-leading-dash"');

    const mapYaml = ['services:', '  app:', '    image: alpine:3', '    environment:', '      FOO: bar'].join('\n');
    const injected = patchComposeService(mapYaml, 'app', {
      environment: [{ key: 'BAD\n    privileged: true', value: 'x\ny' }],
    });
    expect(injected).not.toContain('\n    privileged: true');
    expect(injected).toContain('"BAD privileged: true": "x\\ny"');

    // Blocker #7: 4-space indentation, long-syntax ports, custom restart, deploy memory, host-passthrough env preserved untouched
    const complexYaml = [
      'services:',
      '    api:',
      '        image: node:22',
      '        restart: on-failure:5',
      '        deploy:',
      '            resources:',
      '                limits:',
      '                    memory: 512M',
      '        ports:',
      '            - target: 8080',
      '              published: 8080',
      '        environment:',
      '            - DEBUG',
    ].join('\n');

    const parsed = parseComposeServices(complexYaml);
    expect(parsed[0].unsupported.restart).toBe(true);
    expect(parsed[0].unsupported.mem_limit).toBe(true);
    expect(parsed[0].unsupported.ports).toBe(true);
    expect(parsed[0].unsupported.environment).toBe(true);

    const host = document.createElement('div');
    let current = complexYaml;
    host.innerHTML = String(visualEditorHtml(current));
    expect(host.querySelector('[data-vis-unsupported="ports"]')).not.toBeNull();
    expect(host.querySelector('[data-vis-unsupported="environment"]')).not.toBeNull();

    bindVisualEditor(host, {
      getYaml: () => current,
      onYamlChange: (next) => {
        current = next;
      },
    });
    const imgInput = /** @type {HTMLInputElement} */ (host.querySelector('[data-vis-field="image"]'));
    imgInput.value = 'node:24-alpine';
    imgInput.dispatchEvent(new Event('input', { bubbles: true }));

    // Only image changed; deploy memory was NOT duplicated, long ports & passthrough env & custom restart stayed intact!
    expect(current).toContain('        image: "node:24-alpine"');
    expect(current).toContain('        restart: on-failure:5');
    expect(current).toContain('            - target: 8080');
    expect(current).toContain('            - DEBUG');
    expect(current).not.toContain('mem_limit:');
  });

  it('mounts Selective Docker Hygiene Inspector without stacking duplicate listeners across remounts (Blocker #5-FE)', async () => {
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const confirmSpy = vi.spyOn(toast, 'showConfirmToast').mockImplementation((_msg, onOk) => {
      void onOk?.();
    });
    const sampleReport = {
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
    };
    vi.spyOn(api, 'get').mockResolvedValue(sampleReport);
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ success: true, reclaimed_human: '66.8 MB' });

    const panel = document.createElement('div');
    await mountDockerHygiene(panel);
    await mountDockerHygiene(panel); // remount must abort prior listeners cleanly

    const imgCb = /** @type {HTMLInputElement} */ (panel.querySelector('input[data-dkh-image]'));
    const volCb = /** @type {HTMLInputElement} */ (panel.querySelector('input[data-dkh-volume]'));
    imgCb.checked = true;
    imgCb.dispatchEvent(new Event('change', { bubbles: true }));
    volCb.checked = true;
    volCb.dispatchEvent(new Event('change', { bubbles: true }));
    /** @type {HTMLButtonElement} */ (panel.querySelector('[data-dkh-run]')).click();

    await vi.waitFor(() =>
      expect(postSpy).toHaveBeenCalledWith(
        '/api/docker/hygiene/prune',
        { image_ids: ['sha256:' + 'a'.repeat(64)], volume_names: ['orphan_vol'], prune_build_cache: false },
        { confirmed: true }
      )
    );
    expect(confirmSpy).toHaveBeenCalledTimes(1);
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

    expect(isPrimaryHostRenderGpu(igpu)).toBe(true);
    expect(isPrimaryHostRenderGpu(dgpu)).toBe(false);

    const banner = String(primaryRenderGpuBlastBannerHtml(igpu, { requireAck: true }));
    expect(banner).toContain('renderD128');
    expect(banner).toContain('data-gpu-blast-ack="0000:00:02.0"');
  });

  it('deduplicates duplicate names and breaks parent cycles without stack overflow or dropping snapshots (Blocker #11)', () => {
    const cyclicAndDup = [
      { name: 'a', created_at: '2026-01-01 10:00:00', parent: 'b', mode: 'live' },
      { name: 'b', created_at: '2026-01-02 10:00:00', parent: 'a', is_current: true, mode: 'live' },
      { name: 'b', created_at: '2026-01-02 10:00:00', parent: 'a', is_current: true, mode: 'live' }, // duplicate
    ];
    const tree = buildSnapshotTree(cyclicAndDup);
    expect(tree.roots).toHaveLength(1);
    expect(tree.roots[0].snap.name).toBe('a');
    expect(tree.roots[0].children.map((c) => c.snap.name)).toEqual(['b']);
    expect(tree.currentName).toBe('b');

    const markup = String(snapshotTreeHtml(cyclicAndDup, { id: 'vm-1', name: 'Linux', state: 'running' }, true));
    expect(markup).toContain('data-snap="a"');
    expect(markup).toContain('data-snap="b"');
    expect(markup).toContain('Current state');
  });

  it('preserves fractional RAM GB (0.5 / 1.5 GB) in Inline Hardware quick-edit tab (Minor #2)', async () => {
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    vi.spyOn(api, 'get').mockResolvedValue({
      id: 'vm-1',
      name: 'MicroVM',
      vcpus: 2,
      ram_gb: 1.5,
      disk_size_gb: 16,
      autostart: false,
      network: { mode: 'nat' },
      pci_passthrough: [],
      usb_passthrough: [],
      secondary_disks: [],
    });
    const putSpy = vi.spyOn(api, 'put').mockResolvedValue({ status: 'ok' });

    const root = document.createElement('div');
    await mountHardware(root, { id: 'vm-1', name: 'MicroVM' }, true);
    const form = /** @type {HTMLFormElement} */ (root.querySelector('[data-vmhw-form]'));
    const ramInput = /** @type {HTMLInputElement} */ (form.elements.namedItem('ram_gb'));
    expect(ramInput.step).toBe('0.5');
    expect(ramInput.value).toBe('1.5');
    ramInput.value = '2.5';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(putSpy).toHaveBeenCalledWith(
        '/api/vms/vm-1',
        expect.objectContaining({ vcpus: 2, ram_gb: 2.5, autostart: false })
      )
    );
  });
});

describe('Wave 2 Deliverable 5: Unified Boxes & Friends Hub (Blocker #12)', () => {
  afterEach(() => {
    document.querySelector('#boxes-dialog')?.remove();
    delete globalThis.kibotoUser;
    vi.restoreAllMocks();
  });

  it('routes #/boxes/friends cleanly, avoids duplicate #friends-restore ID, and hides Friends tab for non-admins', async () => {
    expect(routeFromHash('#/boxes/friends')).toBe('boxes/friends');

    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/boxes') {
        return {
          enabled: true,
          this: { id: '1', state: 'ok', overview: { name: 'Home' }, alerts: { ok: true, items: [] } },
          boxes: [],
        };
      }
      if (url === '/api/friends') return { enabled: true, friends: [], waiting: [], blocked: [] };
      return {};
    });

    // Admin sees both My Boxes and Friends' Kiboto tabs with data-friends-restore (no duplicate #friends-restore ID)
    globalThis.kibotoUser = { scopes: ['*'] };
    const boxes = await import('../components/boxes/boxes-app.js');
    const dlg = await boxes.openBoxes();
    expect(dlg.querySelector('#bxv-title')?.textContent).toBe('Boxes & Friends');
    const friendsTab = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-hub="friends"]'));
    expect(friendsTab).not.toBeNull();
    friendsTab.click();
    await vi.waitFor(() => expect(dlg.querySelector('#friends-card')).not.toBeNull());
    expect(dlg.querySelector('#friends-restore')).toBeNull();
    expect(dlg.querySelector('[data-friends-restore]')).not.toBeNull();

    // Non-admin does NOT see the Friends tab and gets a clear admin-only message if opened directly
    globalThis.kibotoUser = { scopes: ['system:view'] };
    const viewerDlg = await boxes.openBoxes();
    expect(viewerDlg.querySelector('[data-bxv-hub="friends"]')).toBeNull();
    const deniedDlg = await boxes.openBoxes({ hub: 'friends' });
    expect(deniedDlg.textContent).toContain("Only administrators can manage Friends' Kiboto");
  });
});
