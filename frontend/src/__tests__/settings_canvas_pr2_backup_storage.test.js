import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

import { api } from '../api.js';
import { openProtectGuide, closeGuide, guideHtml } from '../components/protect-nas.js';
import { foldersHtml, renderFolders } from '../components/backup-folders.js';
import { verdictHtml, verdictWord } from '../components/backup-verdict.js';
import { reposHtml, formHtml, renderOffsite } from '../components/offsite-backup.js';
import { openPoolAuxVdevsDialog } from '../components/pool-aux-vdevs.js';
import { openPoolGrow } from '../components/pool-grow.js';
import { openDriveReplace } from '../components/drive-replace.js';
import { openBtrfsMaintenanceDialog } from '../components/pool-btrfs-maintenance.js';
import { openZfsArcDialog } from '../components/pool-zfs-arc.js';
import { openShareAccessModal } from '../components/share-access.js';
import { openShareActivity } from '../components/share-activity.js';
import { openShareCompression } from '../components/share-compression.js';
import { renderEncryptedFolders } from '../components/encrypted-folders.js';
import { openPeopleEditor } from '../components/encshare-extras.js';

const ROOT = resolve(import.meta.dirname, '..');
const mwHtml = readFileSync(resolve(ROOT, 'windows/management-window.html'), 'utf8');
const cloudRemoteHtml = readFileSync(resolve(ROOT, 'windows/cloud-remote.html'), 'utf8');
const enLocale = readFileSync(resolve(ROOT, 'locales/en.js'), 'utf8');
const css12 = readFileSync(resolve(ROOT, 'styles/12-cloud-remote.css'), 'utf8');
const sheetCss = readFileSync(resolve(ROOT, 'styles/sheet-lazy.css'), 'utf8');
const mgmtCss = readFileSync(resolve(ROOT, 'styles/management-lazy.css'), 'utf8');

function mountHtml(markup) {
  document.body.innerHTML = markup;
  return document.body;
}

describe('PR 2 — Protect this Kiboto Canvas dialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    delete window.openManagementSection;
  });

  it('uses native <dialog class="kb-dialog kb-dialog--lg"> with zero traffic lights, zero fieldsets, and sticky footer', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/offsite/destinations') return { usb: ['/mnt/disks/usb1'], nas: [], cloud: ['b2-offsite'] };
      if (url === '/api/storage/shares')
        return {
          shares: [
            { name: 'Photos', mountpoint: '/mnt/user/photos' },
            { name: 'isos', mountpoint: '/mnt/user/isos' },
          ],
        };
      if (url === '/api/fleet') return { peers: [] };
      if (url === '/api/offsite') return { apps: { count: 2, names: ['immich', 'nextcloud'] }, repos: [] };
      return {};
    });

    const dlg = await openProtectGuide('usb|/mnt/disks/usb1');
    expect(dlg.tagName).toBe('DIALOG');
    expect(dlg.classList.contains('kb-dialog')).toBe(true);
    expect(dlg.classList.contains('kb-dialog--lg')).toBe(true);
    expect(dlg.querySelector('.win-btn')).toBeNull();
    expect(dlg.querySelector('fieldset')).toBeNull();
    expect(dlg.querySelector('legend')).toBeNull();
    expect(dlg.querySelector('.kb-dialog-close')).not.toBeNull();
    expect(dlg.querySelector('.kb-dialog-foot button[type="submit"]')?.textContent).toContain('Protect this Kiboto');

    // Ready destinations render first as radio cards with Ready badges
    const readyCards = [...dlg.querySelectorAll('.protect-dest-card')];
    expect(readyCards).toHaveLength(2);
    expect(readyCards[0].querySelector('input[type="radio"][name="target"]').checked).toBe(true);
    expect(readyCards[0].querySelector('.protect-ready-badge')?.textContent).toBe('Ready');

    // Unconfigured destination types render below in a compact visible grouped list (never inside collapsed <details>)
    const setupRows = [...dlg.querySelectorAll('.protect-setup-row')];
    expect(setupRows).toHaveLength(2);
    expect(setupRows[0].closest('details')).toBeNull();

    // Folders render as vertical .sth-switch rows; isos stays unticked
    const switches = [...dlg.querySelectorAll('.protect-folder-row input[name="paths"]')];
    expect(switches).toHaveLength(2);
    expect(switches.every((s) => s.classList.contains('sth-switch') && s.getAttribute('role') === 'switch')).toBe(true);
    expect(switches[0].checked).toBe(true);
    expect(switches[1].checked).toBe(false);

    // More options disclosure preserves custom path and retention fields
    const more = dlg.querySelector('details.protect-more');
    expect(more).not.toBeNull();
    expect(more.querySelector('input[name="daily"]').value).toBe('7');
    expect(more.querySelector('input[name="weekly"]').value).toBe('4');
    expect(more.querySelector('input[name="monthly"]').value).toBe('12');
    expect(more.querySelector('input[name="custom"]')).not.toBeNull();

    // Clicking Set up jumps cleanly and closes the dialog
    const jump = vi.fn();
    window.openManagementSection = jump;
    dlg.querySelector('[data-protect-setup="kiboto"]').click();
    expect(jump).toHaveBeenCalledWith('mgmt-sec-away', 'mgmt-pane-network-wireguard');
    expect(dlg.open).toBe(false);
    closeGuide(dlg);
  });

  it('keeps all 4 setup rows visible when 0 targets are configured and has zero stale Backup buddy copy', () => {
    const htmlStr = String(guideHtml({ usb: [], nas: [], kiboto: [], cloud: [] }, []));
    mountHtml(htmlStr);
    expect(document.querySelectorAll('.protect-dest-card')).toHaveLength(0);
    expect(document.querySelectorAll('.protect-setup-row')).toHaveLength(4);
    expect(document.querySelector('.protect-setup-list')?.closest('details')).toBeNull();
    expect(htmlStr).not.toContain('Backup buddy');
    expect(enLocale).not.toContain('Backup buddy');
  });
});

describe('PR 2 — Are your files safe? (backup-folders & backup-verdict)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('renders Skip safety check as an .sth-switch preserving left_out semantics', async () => {
    const markup = foldersHtml(
      [
        { name: 'Photos', copies: [{ name: 'Cloud' }], partly: [], left_out: false },
        { name: 'Scratch', full: [], partly: [], left_out: false },
        { name: 'Temp', full: [], partly: [], left_out: true },
      ],
      true
    );
    mountHtml(markup);
    const toggles = [...document.querySelectorAll('[data-bkf-left]')];
    expect(toggles).toHaveLength(2);
    for (const sw of toggles) {
      expect(sw.classList.contains('sth-switch')).toBe(true);
      expect(sw.getAttribute('role')).toBe('switch');
      expect(sw.closest('.bkf-left')?.textContent).toContain('Skip safety check');
      expect(sw.closest('.bkf-left')?.textContent).not.toContain('Back up folder');
    }
    expect(toggles[0].checked).toBe(false);
    expect(toggles[1].checked).toBe(true);

    // Interactive toggle sends PUT left_out
    api.get.mockResolvedValue({ folders: [{ name: 'Scratch', full: [], partly: [], left_out: false }] });
    api.put.mockResolvedValue({});
    mountHtml('<section><div id="v"></div></section>');
    await renderFolders(document.getElementById('v'), true);
    const sw = document.querySelector('[data-bkf-left="Scratch"]');
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/system/protection/folders/left-out', {
        name: 'Scratch',
        left_out: true,
      })
    );
  });

  it('replaces raw verdict glyphs with crisp #i-* SVG icons', () => {
    for (const level of ['fine', 'failed', 'look', 'none']) {
      const [iconId] = verdictWord(level);
      expect(iconId).toMatch(/^#i-/);
      mountHtml(verdictHtml({ level, issues: [] }));
      const use = document.querySelector('.bk-verdict-icon svg use');
      expect(use?.getAttribute('href')).toBe(iconId);
    }
  });
});

describe('PR 2 — Copies elsewhere (offsite-backup)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('removes fieldset groove on Folders to back up and uses switch rows', () => {
    mountHtml(formHtml([{ name: 'Docs', path: '/mnt/user/docs' }], { count: 1 }));
    expect(document.querySelector('fieldset')).toBeNull();
    expect(document.querySelector('.offsite-folders-sec')).not.toBeNull();
    const sw = document.querySelector('input[name="paths"]');
    expect(sw.classList.contains('sth-switch')).toBe(true);
    expect(sw.getAttribute('role')).toBe('switch');
  });

  it('keeps Back up now & Restore / Versions inline, shows amber Download recovery kit when unsaved, and tucks secondary actions in overflow menu', async () => {
    const repoUnsaved = {
      id: 'b2',
      name: 'Backblaze',
      location: 'rclone:b2:kiboto',
      paths: ['/mnt/user/docs'],
      keep: { daily: 7, weekly: 4, monthly: 12 },
      initialized: true,
      kit_saved_at: null,
      lock_days: 30,
    };
    const repoSaved = {
      ...repoUnsaved,
      id: 'usb',
      name: 'USB Disk',
      kit_saved_at: 1700000000,
      lock_days: 0,
    };
    mountHtml(reposHtml({ available: true, repos: [repoUnsaved, repoSaved] }));
    const rows = [...document.querySelectorAll('.offsite-repo')];
    expect(rows).toHaveLength(2);

    // No repeated is-primary on Back up now buttons
    expect(document.querySelectorAll('[data-off="backup"].is-primary')).toHaveLength(0);
    // Inline actions on unsaved repo include amber Download recovery kit CTA
    expect(rows[0].querySelector('.offsite-actions > .offsite-kit-cta[data-off="kit"]')).not.toBeNull();
    expect(rows[0].querySelector('.offsite-actions > [data-off="backup"]')).not.toBeNull();
    expect(rows[0].querySelector('.offsite-actions > [data-off="versions"]')?.textContent).toContain(
      'Restore / Versions'
    );
    // Secondary actions live inside overflow menu
    expect(rows[0].querySelector('.offsite-more-menu [data-off="check"]')).not.toBeNull();
    expect(rows[0].querySelector('.offsite-more-menu [data-off="lockcheck"]')).not.toBeNull();
    expect(rows[0].querySelector('.offsite-more-menu [data-off="forget"]')).not.toBeNull();
    expect(rows[0].querySelector('.offsite-more-menu [data-off="kit"]')).toBeNull();

    // Saved repo has no inline amber CTA and keeps Recovery kit in overflow menu
    expect(rows[1].querySelector('.offsite-kit-cta')).toBeNull();
    expect(rows[1].querySelector('.offsite-more-menu [data-off="kit"]')).not.toBeNull();

    // Clicking an overflow action closes the menu
    api.get.mockImplementation(async (url) => {
      if (url === '/api/offsite') return { available: true, repos: [repoSaved] };
      if (url === '/api/storage/shares') return { shares: [] };
      return null;
    });
    api.post.mockResolvedValue({});
    const mount = document.createElement('div');
    document.body.appendChild(mount);
    await renderOffsite(mount);
    const more = mount.querySelector('details.offsite-more');
    more.setAttribute('open', '');
    mount.querySelector('[data-off="check"]').click();
    expect(more.hasAttribute('open')).toBe(false);
  });
});

describe('PR 2 — Backup, Storage & Shared Folders static modals + Cloud Remote', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('migrates all 8 static Backup, Storage & Shared Folder modals onto .kb-dialog with zero traffic lights and sticky footers', () => {
    mountHtml(mwHtml);
    const modalIds = [
      'modal-create-snapshot',
      'modal-create-backup-job',
      'modal-create-replication-pipeline',
      'modal-create-storage-pool',
      'modal-rename-storage-pool',
      'modal-create-network-share',
      'modal-webdav-config',
      'modal-sftp-users',
    ];
    for (const id of modalIds) {
      const host = document.getElementById(id);
      expect(host, id).not.toBeNull();
      const win = host.querySelector('.smart-modal-window');
      expect(win?.classList.contains('kb-dialog'), `${id} .kb-dialog`).toBe(true);
      expect(host.querySelector('.win-btn'), `${id} no traffic lights`).toBeNull();
      expect(host.querySelector('.kb-dialog-close'), `${id} subtle close`).not.toBeNull();
      expect(host.querySelector('.kb-dialog-body'), `${id} scrollable body`).not.toBeNull();
      expect(host.querySelector('.kb-dialog-foot'), `${id} sticky footer`).not.toBeNull();
    }

    // Raw checkboxes converted to .sth-switch toggles
    for (const cbId of [
      'snapshot-readonly-input',
      'backup-job-enabled',
      'create-pool-encrypt',
      'create-pool-auto-unlock',
      'create-share-export-smb',
      'create-share-export-nfs',
      'create-share-timemachine',
      'create-share-readonly',
      'create-share-encrypt',
      'webdav-cfg-readonly-toggle',
      'sftp-new-readonly',
    ]) {
      const el = document.getElementById(cbId);
      expect(el?.classList.contains('sth-switch'), cbId).toBe(true);
      expect(el?.getAttribute('role'), cbId).toBe('switch');
    }

    // Advanced NFS options collapsed under "For experts" disclosure
    const nfsDetails = document.querySelector('#create-share-nfs-opts details.nshare-experts');
    expect(nfsDetails).not.toBeNull();
    expect(nfsDetails.hasAttribute('open')).toBe(false);
    expect(nfsDetails.querySelector('#create-share-nfs-squash')).not.toBeNull();
  });

  it('migrates Connect new cloud / remote storage onto .kb-dialog with zero traffic lights and sentence-case field labels', async () => {
    mountHtml(cloudRemoteHtml);
    const win = document.getElementById('cloud-remote-window');
    expect(win.classList.contains('kb-dialog')).toBe(true);
    expect(win.classList.contains('os-window')).toBe(false);
    expect(document.getElementById('modal-remote-min-btn')).toBeNull();
    expect(document.getElementById('modal-remote-max-btn')).toBeNull();
    expect(document.querySelector('#modal-new-cloud-remote .win-btn')).toBeNull();
    expect(document.getElementById('new-remote-auto-mount')?.classList.contains('sth-switch')).toBe(true);
    expect(document.querySelector('#cloud-remote-window .kb-dialog-foot')).not.toBeNull();
    expect(css12).not.toContain('height: 720px !important');

    // Dynamic provider field labels stay sentence-case (no .toUpperCase())
    api.get.mockResolvedValue([
      {
        type: 's3',
        name: 'Amazon S3',
        category: 'Cloud',
        description: 'S3 storage',
        fields: [
          { name: 'access_key_id', label: 'Access key ID', type: 'text', required: true },
          { name: 'region', label: 'Bucket region', type: 'select', options: ['us-east-1'], default: 'us-east-1' },
        ],
      },
    ]);
    const cv = await import('../components/chassis-visualizer.js');
    cv.resetRemoteProvidersForTesting();
    await cv.openNewCloudRemoteModal();
    const labels = [...document.querySelectorAll('#new-remote-dynamic-fields label')].map((l) => l.textContent.trim());
    expect(labels[0]).toContain('Access key ID');
    expect(labels[0]).not.toContain('ACCESS KEY ID');
    expect(labels[1]).toBe('Bucket region');
  });
});

describe('PR 2 — Dynamic Storage, Share & Encrypted Folder dialogs (zero fieldset grooves)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('pool-aux-vdevs, pool-grow, drive-replace, pool-btrfs-maintenance, and pool-zfs-arc strip fieldset grooves and use .kb-dialog', async () => {
    api.get.mockImplementation(async (url) => {
      if (url.includes('/aux-vdevs'))
        return {
          read_only: false,
          can_add_spare: true,
          aux_vdevs: [],
          free_drives: [{ path: '/dev/nvme0n1', name: 'NVMe', size_bytes: 500e9 }],
        };
      if (url.includes('/grow'))
        return {
          ways: [{ way: 'mirror', count: 1, min: 1e12, label: 'Add drive' }],
          drives: [{ path: '/dev/sdc', name: 'WD', size_bytes: 4e12 }],
        };
      if (url.includes('/replace'))
        return {
          can: true,
          members: [{ path: '/dev/sda', name: 'Old', size_bytes: 4e12 }],
          drives: [{ path: '/dev/sdd', name: 'New', size_bytes: 4e12 }],
          used: [{ path: '/dev/sde', name: 'Used', size_bytes: 4e12, confirm: 'SER123' }],
        };
      if (url.includes('/btrfs-maintenance'))
        return {
          editable: true,
          chunks: [],
          devices: [],
          balance: { running: false },
        };
      if (url.includes('/zfs/arc'))
        return {
          available: true,
          editable: true,
          size_bytes: 4e9,
          max_bytes: 16e9,
          configured_max_bytes: 0,
          hit_ratio_pct: 95,
          min_limit_bytes: 1e9,
          max_limit_bytes: 32e9,
        };
      return {};
    });

    const dlgs = [
      await openPoolAuxVdevsDialog('zfs-1', 'Vault'),
      await openPoolGrow('zfs-1', 'Vault'),
      await openDriveReplace('zfs-1', 'Vault'),
      await openBtrfsMaintenanceDialog('btrfs-1', 'Archive'),
      await openZfsArcDialog(),
    ];
    for (const dlg of dlgs) {
      expect(dlg.classList.contains('kb-dialog'), dlg.id).toBe(true);
      expect(dlg.querySelector('fieldset'), `${dlg.id} no fieldset`).toBeNull();
      expect(dlg.querySelector('.kb-dialog-close'), `${dlg.id} close button`).not.toBeNull();
      expect(dlg.querySelector('.kb-dialog-foot'), `${dlg.id} sticky footer`).not.toBeNull();
    }
  });

  it('Share Access, Share Activity, Share Compression, Encrypted Folders, and EncShare People use .kb-dialog with zero fieldset grooves', async () => {
    api.get.mockImplementation(async (url) => {
      if (url.includes('/access')) return { share: 'Docs', security: 'private', users: [], groups: [] };
      if (url === '/api/users') return [{ username: 'alice', display_name: 'Alice', role: 'user' }];
      if (url === '/api/groups') return { groups: [] };
      if (url.includes('/activity')) return { available: true, on: false, reads: false, ignore: [], people: [] };
      if (url.includes('/compression')) return { supported: true, value: 'zstd', options: ['off', 'zstd'] };
      if (url === '/api/encrypted-folders') return { available: true, can_manage: true, folders: [], shares: ['Docs'] };
      if (url === '/api/storage/encrypted-shares')
        return { folders: [{ name: 'Vault', people: ['alice'], people_with_passwords: [] }] };
      return {};
    });

    await openShareAccessModal('Docs');
    const saWin = document.querySelector('#share-access-modal .smart-modal-window');
    expect(saWin?.classList.contains('kb-dialog')).toBe(true);
    expect(document.querySelector('#share-access-modal .win-btn')).toBeNull();

    const sact = await openShareActivity('Docs');
    expect(sact.querySelector('.smart-modal-window')?.classList.contains('kb-dialog')).toBe(true);
    expect(sact.querySelector('.win-btn')).toBeNull();

    const scmp = await openShareCompression('Docs');
    expect(scmp.querySelector('.smart-modal-window')?.classList.contains('kb-dialog')).toBe(true);
    expect(scmp.querySelector('.win-btn')).toBeNull();

    const efMount = document.createElement('div');
    document.body.appendChild(efMount);
    await renderEncryptedFolders(efMount);
    expect(efMount.querySelector('.ef-create')?.tagName).toBe('SECTION');
    expect(efMount.querySelector('fieldset')).toBeNull();

    const encx = await openPeopleEditor('Vault');
    expect(encx.classList.contains('kb-dialog')).toBe(true);
    expect(encx.querySelector('fieldset')).toBeNull();
    expect(encx.querySelector('.kb-dialog-close')).not.toBeNull();
  });

  it('pre-selects the first ready destination when no preselect is passed, and leaves unchecked on non-matching preselect', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/offsite/destinations') return { usb: ['/mnt/disks/usb1'], nas: [], cloud: ['b2-offsite'] };
      if (url === '/api/storage/shares') return { shares: [{ name: 'Photos', mountpoint: '/mnt/user/photos' }] };
      if (url === '/api/fleet') return { peers: [] };
      if (url === '/api/offsite') return { apps: null, repos: [] };
      return {};
    });
    const dlg1 = await openProtectGuide();
    const radios1 = [...dlg1.querySelectorAll('input[name="target"]')];
    expect(radios1[0].checked).toBe(true);
    expect(radios1[1].checked).toBe(false);
    closeGuide(dlg1);

    const dlg2 = await openProtectGuide('usb|/mnt/disks/missing');
    const radios2 = [...dlg2.querySelectorAll('input[name="target"]')];
    expect(radios2.every((r) => !r.checked)).toBe(true);
    closeGuide(dlg2);
  });

  it('closes Connect new cloud / remote storage immediately on Escape and backdrop click', async () => {
    mountHtml(cloudRemoteHtml);
    api.get.mockResolvedValue([{ type: 's3', name: 'Amazon S3', category: 'Cloud', fields: [] }]);
    const cv = await import('../components/chassis-visualizer.js');
    cv.resetRemoteProvidersForTesting();
    await cv.openNewCloudRemoteModal();
    const modal = document.getElementById('modal-new-cloud-remote');
    expect(modal.classList.contains('open')).toBe(true);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(modal.classList.contains('open')).toBe(false);

    await cv.openNewCloudRemoteModal();
    expect(modal.classList.contains('open')).toBe(true);
    modal.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(modal.classList.contains('open')).toBe(false);
  });

  it('keeps Canvas PR 2 CSS rules in lazy stylesheets, uses dynamic viewport units, and preserves console/collision rules', () => {
    expect(sheetCss).toContain('.kb-dialog:not(dialog)');
    expect(sheetCss).toContain('var(--kb-vvh, 100dvh)');
    expect(sheetCss).not.toContain('calc(100vh - 110px)');
    expect(sheetCss).toContain('resize: none');
    expect(mgmtCss).toContain('.protect-dest-card');
    expect(mgmtCss).toContain('.offsite-more-menu');
    expect(css12).toContain('#console-modal-overlay #console-window');
    expect(css12).toContain('.fm-collision-dialog');
  });
});
