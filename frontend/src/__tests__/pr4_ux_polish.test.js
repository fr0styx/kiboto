import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn().mockResolvedValue({ unassigned_disks: [] }),
    post: vi.fn().mockResolvedValue({}),
    put: vi.fn().mockResolvedValue({}),
  },
}));

import { api } from '../api.js';
import { openCreateStoragePoolModal } from '../components/chassis-visualizer.js';
import { wireSetupAgain } from '../components/management/moved-pages.js';
import { renderBootEnvironmentsBox } from '../components/management/boot-copies.js';
import { bodyHtml } from '../components/drive-replace-guide.js';
import { DRAWN, SYNONYMS } from '../components/settings-search/settings-extra.js';
import { detectServerZone, _resetForTests } from '../time-zone-prefs.js';

const MGMT_HTML = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const SETUP_HTML = readFileSync(resolve(__dirname, '../windows/setup-wizard.html'), 'utf8');
const DRAWER_HTML = readFileSync(resolve(__dirname, '../windows/drawer.html'), 'utf8');

describe('PR 4 onboarding, recovery, encryption & badge polish', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    delete document.documentElement.dataset.edition;
    localStorage.clear();
    _resetForTests();
  });

  it('auto-selects ZFS when Encryption is toggled ON and warns when switching back to encrypted Btrfs/ext4', async () => {
    const doc = new DOMParser().parseFromString(MGMT_HTML, 'text/html');
    const modal = doc.getElementById('modal-create-storage-pool');
    document.body.append(modal);
    await openCreateStoragePoolModal();

    const fsSelect = /** @type {HTMLSelectElement} */ (document.getElementById('create-pool-fs'));
    const encCheck = /** @type {HTMLInputElement} */ (document.getElementById('create-pool-encrypt'));
    const luksWarn = /** @type {HTMLElement} */ (document.getElementById('create-pool-enc-luks-warn'));

    expect(fsSelect.value).toBe('btrfs');
    expect(luksWarn.hidden).toBe(true);

    // Toggling encryption ON switches to ZFS and keeps LUKS limitation warning hidden
    encCheck.checked = true;
    encCheck.onchange?.(new Event('change'));
    expect(fsSelect.value).toBe('zfs');
    expect(luksWarn.hidden).toBe(true);

    // Manually selecting Btrfs while encrypted displays the upfront limitation warning
    fsSelect.value = 'btrfs';
    fsSelect.onchange?.(new Event('change'));
    expect(luksWarn.hidden).toBe(false);

    // Manually selecting ext4 while encrypted also keeps the warning visible
    fsSelect.value = 'ext4';
    fsSelect.onchange?.(new Event('change'));
    expect(luksWarn.hidden).toBe(false);

    // Turning encryption OFF hides the warning
    encCheck.checked = false;
    encCheck.onchange?.(new Event('change'));
    expect(luksWarn.hidden).toBe(true);
  });

  it('wires Reset settings button on Restart, shut down, start over to System disk', () => {
    document.body.innerHTML = `
      <button id="btn-launch-setup-wizard"></button>
      <button id="btn-open-getting-started"></button>
      <button id="btn-open-reset-settings"></button>
    `;
    const openSection = vi.fn();
    /** @type {any} */ (window).openManagementSection = openSection;
    wireSetupAgain(document);
    document.getElementById('btn-open-reset-settings')?.click();
    expect(openSection).toHaveBeenCalledWith('settings/system/disk');
    delete (/** @type {any} */ (window).openManagementSection);
  });

  it('indexes Reset settings, Add mirror, and Move Kiboto in Settings Search', () => {
    const keys = DRAWN.filter(([mount]) => mount === 'system-disk-mount').map(([, key]) => key);
    expect(keys).toEqual(
      expect.arrayContaining(['sysdisk.clean_disk', 'sysdisk.manage_new', 'sysdisk.manage_add', 'sysdisk.manage_move'])
    );
    expect(SYNONYMS['sysdisk.manage_new']).toContain('factory reset');
    expect(SYNONYMS['sysdisk.manage_add']).toContain('mirror');
    expect(SYNONYMS['sysdisk.manage_move']).toContain('migrate');
  });

  it('hides #drawer-sub-badge on Stable Companion and reveals Beta on Kiboto OS via detectServerZone', async () => {
    document.body.innerHTML = DRAWER_HTML;
    expect(document.getElementById('drawer-sub-badge')?.hidden).toBe(true);
    expect(document.getElementById('drawer-sub-sep')?.hidden).toBe(true);

    vi.mocked(api.get).mockResolvedValueOnce({ edition: 'os' });
    await detectServerZone({ scopes: [] });
    await new Promise((r) => setTimeout(r, 0));
    expect(document.documentElement.dataset.edition).toBe('os');
    expect(document.getElementById('drawer-sub-badge')?.hidden).toBe(false);
    expect(document.getElementById('drawer-sub-badge')?.textContent).toBe('Beta');
    expect(document.getElementById('drawer-sub-sep')?.hidden).toBe(false);
  });

  it('uses plain-English wording for setup alerts placeholder, drive replacement, and separate boot area', () => {
    const setupDoc = new DOMParser().parseFromString(SETUP_HTML, 'text/html');
    const notifInput = setupDoc.getElementById('setup-notif-url');
    expect(notifInput?.getAttribute('placeholder')).toBe('Pick a service above, or paste a notification address');
    expect(notifInput?.getAttribute('placeholder')).not.toContain('discord://');

    const bootMarkup = String(
      renderBootEnvironmentsBox({ root_fs: 'btrfs', supports_boot_envs: true, menu_entries: false, snapshots: [] })
    );
    expect(bootMarkup).toContain('separate boot area');
    expect(bootMarkup).not.toContain('/boot partition');

    const guide = String(
      bodyHtml({
        drive: 'sda',
        size_bytes: 4e12,
        verdict: 'soon',
        redundancy: { key: 'one_left' },
        spares: [],
        managed: true,
        replaceable: true,
        edition: 'os',
      })
    );
    expect(guide).toContain('so rebuilds stay fast');
  });
});
