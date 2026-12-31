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
import { syncEditionBadge, _resetEditionBadgeForTests } from '../edition-badge.js';
import { applyTranslations } from '../i18n.js';
import { assignKeys } from '../../scripts/locale-parts.mjs';

const INDEX_HTML = readFileSync(resolve(__dirname, '../../index.html'), 'utf8');
const MGMT_HTML = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const SETUP_HTML = readFileSync(resolve(__dirname, '../windows/setup-wizard.html'), 'utf8');
const DRAWER_HTML = readFileSync(resolve(__dirname, '../windows/drawer.html'), 'utf8');
const CHASSIS_SRC = readFileSync(resolve(__dirname, '../components/chassis-visualizer.js'), 'utf8');

describe('PR 4 onboarding, recovery, encryption & badge polish', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    delete document.documentElement.dataset.edition;
    localStorage.clear();
    _resetForTests();
    _resetEditionBadgeForTests();
  });

  it('auto-selects ZFS when Encryption is toggled ON, warns on encrypted Btrfs/ext4, and resets cleanly on reopen', async () => {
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

    // Reopening the modal resets stale encryption, filesystem, and LUKS warning state
    await openCreateStoragePoolModal();
    expect(fsSelect.value).toBe('btrfs');
    expect(encCheck.checked).toBe(false);
    expect(luksWarn.hidden).toBe(true);
  });

  it('forwards p.uuid fallback into data-guid for foreign non-ZFS pool imports', () => {
    expect(CHASSIS_SRC).toContain('data-guid="${escapeHtml(p.numeric_id || p.uuid || \'\')}"');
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

  it('indexes Reset settings, Add mirror, and Move Kiboto in Settings Search and keeps their keys in shared locale', async () => {
    const keys = DRAWN.filter(([mount]) => mount === 'system-disk-mount').map(([, key]) => key);
    expect(keys).toEqual(
      expect.arrayContaining(['sysdisk.clean_disk', 'sysdisk.manage_new', 'sysdisk.manage_add', 'sysdisk.manage_move'])
    );
    expect(SYNONYMS['sysdisk.manage_new']).toContain('factory reset');
    expect(SYNONYMS['sysdisk.manage_add']).toContain('mirror');
    expect(SYNONYMS['sysdisk.manage_move']).toContain('migrate');

    const { assign } = await assignKeys();
    for (const k of [
      'sysdisk.manage_new',
      'sysdisk.manage_resetinfo',
      'sysdisk.manage_add',
      'sysdisk.manage_move',
      'sysdisk.manage_summary',
    ]) {
      expect(assign[k]).toBe('*');
    }
  });

  it('keeps #drawer-sub-badge and #suite-brand-badge dynamic, immune to applyTranslations clobber, and synced from server release_channel', async () => {
    const idxDoc = new DOMParser().parseFromString(INDEX_HTML, 'text/html');
    const navBadge = idxDoc.getElementById('suite-brand-badge');
    expect(navBadge?.hasAttribute('data-i18n')).toBe(false);

    document.body.innerHTML = `<span id="suite-brand-badge" hidden>Beta</span>${DRAWER_HTML}`;
    const drawerBadge = document.getElementById('drawer-sub-badge');
    expect(drawerBadge?.hasAttribute('data-i18n')).toBe(false);
    expect(drawerBadge?.hidden).toBe(true);
    expect(document.getElementById('drawer-sub-sep')?.hidden).toBe(true);

    // Fresh browser on Preview Companion gets Preview directly from /api/system/about release_channel
    vi.mocked(api.get).mockResolvedValueOnce({ edition: 'companion', release_channel: 'preview' });
    await detectServerZone({ scopes: [] });
    await new Promise((r) => setTimeout(r, 0));
    expect(drawerBadge?.hidden).toBe(false);
    expect(drawerBadge?.textContent).toBe('Preview');
    expect(document.getElementById('suite-brand-badge')?.textContent).toBe('Preview');

    // applyTranslations() must NOT clobber Preview back to Beta
    applyTranslations(document);
    expect(drawerBadge?.textContent).toBe('Preview');
    expect(document.getElementById('suite-brand-badge')?.textContent).toBe('Preview');

    // Language change event re-syncs badge cleanly
    localStorage.setItem('kiboto_update_channel', 'edge');
    window.dispatchEvent(new Event('kiboto:lang-changed'));
    expect(drawerBadge?.textContent).toBe('Edge');

    // Kiboto OS shows Beta
    document.documentElement.dataset.edition = 'os';
    syncEditionBadge();
    expect(drawerBadge?.textContent).toBe('Beta');
    expect(drawerBadge?.hidden).toBe(false);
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
