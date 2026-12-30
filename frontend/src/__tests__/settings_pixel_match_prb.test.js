/**
 * PR B — Settings Pixel-Match Tests (Screens 01–16: Overview, You, People, Storage, Shared Folders & Backup)
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const ROOT = resolve(process.cwd());
const read = (rel) => readFileSync(resolve(ROOT, rel), 'utf8');

const mgmtHtml = read('frontend/src/windows/management-window.html');
const userDialogsHtml = read('frontend/src/windows/user-dialogs.html');
const cloudRemoteHtml = read('frontend/src/windows/cloud-remote.html');
const mgmtLazyCss = read('frontend/src/styles/management-lazy.css');
const lightLazyCss = read('frontend/src/styles/light-lazy.css');
const sheetLazyCss = read('frontend/src/styles/sheet-lazy.css');
const overviewLazyCss = read('frontend/src/styles/overview-lazy.css');
const myAccountLazyCss = read('frontend/src/styles/my-account-lazy.css');
const usersLazyCss = read('frontend/src/styles/users-lazy.css');
const userDialogsCss = read('frontend/src/styles/72-user-dialogs.css');
const panesCss = read('frontend/src/styles/64-mgmt-panes.css');
const poolsCss = read('frontend/src/styles/29-storage-pools-remote.css');

describe('PR B — Screens 01–06 (Overview, My account, 2FA, Look, Desktop, Language)', () => {
  beforeEach(() => {
    document.body.innerHTML = mgmtHtml + userDialogsHtml;
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('01 Overview tightens desktop hero, attention banner, and tiles for above-the-fold Everything cards', () => {
    expect(mgmtLazyCss).toContain('body:not(.phone-shell) .mgmt-home-account');
    expect(mgmtLazyCss).toContain('min-height: 68px;');
    expect(mgmtLazyCss).toContain('width: 44px;');
    expect(overviewLazyCss).toContain('body:not(.phone-shell) .ov-item .btn-pill-toggle');
  });

  it('02 My account uses calm secondary Edit profile and unified .kb-group-card for Profile rows', () => {
    const edit = document.getElementById('acc-edit-profile');
    expect(edit?.classList.contains('btn-pill-toggle')).toBe(true);
    expect(edit?.classList.contains('is-primary')).toBe(false);

    const group = document.querySelector('#acc-g-profile > .kb-group-card.acc-rows-group');
    expect(group).not.toBeNull();
    expect(group?.querySelectorAll(':scope > .acc-row').length).toBe(4);
    expect(myAccountLazyCss).toContain('.acc-rows-group > .acc-row + .acc-row');
  });

  it('03 2FA modal formats secret key in 4-char monospace groups and includes helpful placeholders', async () => {
    const { formatMfaSecret } = await import('../components/users.js');
    expect(formatMfaSecret('W7CFT5ZXP43U')).toBe('W7CF T5ZX P43U');
    expect(formatMfaSecret('ABCD EFGH IJKL')).toBe('ABCD EFGH IJKL');

    const pwd = document.getElementById('mfa-current-password');
    const code = document.getElementById('mfa-verify-code');
    expect(pwd?.getAttribute('placeholder')).toBe('Enter your current password');
    expect(pwd?.getAttribute('data-i18n-placeholder')).toBe('ui.enter_your_current_password');
    expect(code?.getAttribute('placeholder')).toBe('0 0 0  0 0 0');
    expect(userDialogsCss).toContain('.udg-secret-code');
    expect(userDialogsCss).toContain('border: 1px solid');
  });

  it('04 Look removes stray preview icon, unifies Windows options, and right-aligns shared wallpaper switch', async () => {
    const prevTitle = document.querySelector('#mgmt-sec-wallpaper .look-prev-title');
    expect(prevTitle?.querySelector('svg')).toBeNull();
    expect(mgmtLazyCss).toContain('#mgmt-pane-glass .effects-style-swatch');
    expect(mgmtLazyCss).toContain('display: none;');

    const wp = await import('../components/wallpaper-pane.js');
    wp.showWallpaperList([], '', 1, { can_upload: true, can_manage: true });
    const sharedWrap = document.getElementById('wallpaper-upload-shared-wrap');
    expect(sharedWrap?.classList.contains('kb-switch-inline')).toBe(true);
    expect(sharedWrap?.firstElementChild?.tagName).toBe('SPAN');
    expect(sharedWrap?.lastElementChild?.id).toBe('wallpaper-upload-shared');
  });

  it('05 Desktop and Start uses 115px preview, suppresses redundant Dock heading, and uses .kb-segmented tracks', () => {
    const pos = document.querySelector('#mgmt-pane-dock .dock-position-selector');
    const size = document.querySelector('#mgmt-pane-dock .dock-size-selector');
    expect(pos?.classList.contains('kb-segmented')).toBe(true);
    expect(size?.classList.contains('kb-segmented')).toBe(true);
    expect(mgmtLazyCss).toContain('#management-window[data-settings-at="you/desktop"] .desktop-twin-viewport');
    expect(mgmtLazyCss).toContain('max-height: 115px;');
    expect(mgmtLazyCss).toContain(
      '#mgmt-pane-dock .mgmt-card-intro[data-kb-promoted-intro="1"] .mgmt-card-intro-title'
    );
  });

  it('06 Language and time removes redundant sub-heading, uses compact 220px select, and separates Clock preview card', async () => {
    const pane = document.getElementById('mgmt-pane-language');
    expect(pane?.querySelector('.lng-card-head')).toBeNull();
    expect(pane?.querySelector('.lng-card .lng-preview-card')).toBeNull();
    const previewCard = pane?.querySelector('section.sth-card.lng-preview-card');
    expect(previewCard).not.toBeNull();
    expect(previewCard?.querySelector('#lng-preview-tz-badge')?.classList.contains('kb-pill--accent')).toBe(true);
    expect(previewCard?.querySelector('.lng-preview-sync')?.getAttribute('data-i18n')).toBe('tz.synced_note');
    expect(panesCss).toContain('width: 220px;');

    const widgets = await import('../components/widgets.js');
    widgets.updateTzModalPreview();
    expect(document.getElementById('lng-preview-tz-badge')?.textContent).not.toBe('—');
  });
});

describe('PR B — Screens 07–11 (People, Storage, Cloud Remote, Shared Folders & Create Share)', () => {
  beforeEach(() => {
    document.body.innerHTML = mgmtHtml + cloudRemoteHtml;
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('07 People uses unified .kb-group-card, .kb-pill--accent on You, right chevrons, and ↗ cues on family links', async () => {
    expect(document.getElementById('users-table-body')?.classList.contains('kb-group-card')).toBe(true);
    expect(document.getElementById('people-family-links')?.classList.contains('kb-group-card')).toBe(true);

    const { personRowHtml } = await import('../components/people-rows.js');
    const row = personRowHtml(
      { id: 'u1', username: 'admin', display_name: 'Administrator', status: 'active', signed_in: 2 },
      { me: { id: 'u1' }, roleName: 'Administrator', quotaText: '' }
    );
    expect(row).toContain('person-you kb-pill kb-pill--accent');
    expect(row).toContain('kb-group-row-chev');

    const { familyLinksHtml } = await import('../components/apps-family.js');
    const family = familyLinksHtml({ filter: 'off', calendar: 'off', signin: 'off' });
    expect(family).toContain('pf-ext-cue');
    expect(family).toContain('↗');
    expect(usersLazyCss).toContain('.people-rows.kb-group-card > .person-row + .person-row');
  });

  it('08 Storage home tucks Erase a pool inside More options disclosure and prefixes + Add a pool', async () => {
    const { drawFrame } = await import('../components/management/storage-home.js');
    drawFrame(document);
    const more = document.querySelector('#mgmt-pane-storage-home details.sth-more');
    expect(more).not.toBeNull();
    expect(more?.hasAttribute('open')).toBe(false);
    expect(more?.querySelector('#sth-erase')).not.toBeNull();
    expect(document.getElementById('sth-add-pool')?.textContent?.trim()).toMatch(/^\+\s*Add a pool/);
  });

  it('09 Cloud remote modal uses 2-column grid for Connection settings and "this Kiboto" copy', () => {
    const fields = document.getElementById('new-remote-dynamic-fields');
    expect(fields?.getAttribute('style')).toBeNull();
    expect(cloudRemoteHtml).toContain('2. A name for it on this Kiboto');
    expect(cloudRemoteHtml).not.toContain('on this NAS');
    expect(sheetLazyCss).toContain('#cloud-remote-window.kb-dialog #new-remote-dynamic-fields');
    expect(sheetLazyCss).toContain('grid-template-columns: repeat(2, minmax(0, 1fr));');
    expect(sheetLazyCss).toContain('.ncr-field--full');
  });

  it('10 Shared folders spans full width (1fr) and tightens bottom cards above dock', () => {
    expect(poolsCss).toContain('grid-template-columns: minmax(0, 1fr);');
    expect(mgmtLazyCss).toContain('#mgmt-pane-storage-shares .shares-more-grid');
  });

  it('11 Create shared folder keeps 3 primary switches visible and tucks Read-only + NFS inside collapsed For experts', () => {
    const modal = document.getElementById('modal-create-network-share');
    const primaryGroup = modal?.querySelector('.kb-dialog-body > .kb-switch-group');
    expect(primaryGroup?.querySelectorAll('input[role="switch"]').length).toBe(3);
    expect(primaryGroup?.querySelector('#create-share-export-smb')).not.toBeNull();
    expect(primaryGroup?.querySelector('#create-share-timemachine')).not.toBeNull();
    expect(primaryGroup?.querySelector('#create-share-encrypt')).not.toBeNull();

    const experts = /** @type {HTMLDetailsElement | null} */ (document.getElementById('create-share-experts'));
    expect(experts).not.toBeNull();
    expect(experts?.open).toBe(false);
    expect(experts?.querySelector('#create-share-readonly')).not.toBeNull();
    expect(experts?.querySelector('#create-share-export-nfs')).not.toBeNull();
    expect(experts?.querySelector('#create-share-nfs-off')).not.toBeNull();
    expect(panesCss).not.toContain('margin: -6px 0 0 24px;');
  });
});

describe('PR B — Screens 12–16 (Backup Safe, Protect Modal, Copies Elsewhere, Snapshot & Settings Backup Modals)', () => {
  beforeEach(() => {
    document.body.innerHTML = mgmtHtml;
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('12 Backup safe marks verdict data-level for amber hairline border and shows No off-site copy card when unconfigured', async () => {
    const { api } = await import('../api.js');
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/protection/verdict') return { level: 'none', issues: [] };
      if (url === '/api/protection/jobs') return { jobs: [{ kind: 'scrub', name: 'Main pool', status: 'off' }] };
      return {};
    });

    const { renderVerdict } = await import('../components/backup-verdict.js');
    await renderVerdict(document.getElementById('backup-verdict-mount'));
    expect(document.getElementById('backup-verdict')?.getAttribute('data-level')).toBe('none');
    expect(mgmtLazyCss).toContain('#backup-verdict[data-level="none"]');

    const { renderProtectionJobs } = await import('../components/management/protection.js');
    const mount = document.getElementById('protection-jobs-mount');
    await renderProtectionJobs(mount);
    expect(mount?.querySelector('.prot-empty-card')).not.toBeNull();
    expect(mount?.textContent).toContain('No off-site copy configured');
    expect(mount?.querySelector('[data-settings-open="backup/copies"]')?.textContent).toContain(
      'Open Copies elsewhere'
    );
    expect(mount?.textContent).not.toContain('—');
  });

  it('13 Protect modal puts intro in body (single-line header), adds #i-folder icons, and shows inline More options summary', async () => {
    const { guideHtml } = await import('../components/protect-nas.js');
    const { LATE_ICON_IDS } = await import('../icons/late-icons.js');
    expect(LATE_ICON_IDS).toContain('i-folder');

    const markup = String(guideHtml({}, [{ name: 'Media', path: '/mnt/storage/Media' }], null));
    document.body.innerHTML = markup;
    expect(document.querySelector('.kb-dialog-body > p.protect-intro#protect-nas-sub')).not.toBeNull();
    expect(document.querySelector('.protect-folder-ic use')?.getAttribute('href')).toBe('#i-folder');
    expect(document.querySelector('details.protect-more .protect-more-summary')?.textContent).toContain(
      '7 daily · 4 weekly · 12 monthly'
    );
  });

  it('14 Backup copies makes Destination full-width, renders horizontal folder chips, and aligns submit on the schedule row', async () => {
    const { formHtml } = await import('../components/offsite-backup.js');
    document.body.innerHTML = formHtml([
      { name: 'Media', path: '/mnt/storage/Media' },
      { name: 'Photos', path: '/mnt/storage/Photos' },
    ]);
    const chips = document.querySelectorAll('.offsite-folder-row.offsite-folder-chip');
    expect(chips.length).toBe(2);
    expect(mgmtLazyCss).toContain('#mgmt-pane-backups .offsite-form[data-off-form]');
    expect(mgmtLazyCss).toContain('grid-template-columns: repeat(4, minmax(0, 1fr)) auto;');
    expect(mgmtLazyCss).toContain(
      '#mgmt-pane-backups .offsite-form[data-off-form] label:has(> input[name="location"])'
    );
    expect(mgmtLazyCss).toContain('#mgmt-pane-backups .offsite-form[data-off-form] > button[type="submit"]');
    expect(mgmtLazyCss).toContain(
      '#mgmt-pane-backups .offsite-form[data-off-form]:has([data-off-lock]:not([hidden])) > button[type="submit"]'
    );
  });

  it('15 Take storage snapshot wraps Read-only protection in .kb-switch-group with 2-line title and subtitle', () => {
    const modal = document.getElementById('modal-create-snapshot');
    const group = modal?.querySelector('.kb-switch-group');
    expect(group).not.toBeNull();
    expect(group?.querySelector('.csnap-xs-strong')?.getAttribute('data-i18n')).toBe('mw.read_only_protection');
    expect(group?.querySelector('.csnap-xs-sub')?.getAttribute('data-i18n')).toBe('mw.read_only_protection_desc');
    expect(group?.querySelector('#snapshot-readonly-input')?.getAttribute('role')).toBe('switch');
  });

  it('16 Settings backup job modal puts 2. Where to in 2-column grid and replaces "this server" with "this Kiboto"', () => {
    const modal = document.getElementById('modal-create-backup-job');
    const whereGrid = modal?.querySelector('.bjob-grid.bjob-where-grid');
    expect(whereGrid).not.toBeNull();
    expect(whereGrid?.querySelector('#backup-job-dest-type')).not.toBeNull();
    expect(whereGrid?.querySelector('#backup-local-fields')).not.toBeNull();
    expect(modal?.textContent).not.toContain('this server');
    expect(modal?.textContent).toContain('this Kiboto');
  });
});

describe('PR #588 review regressions — Light Mode 2.0 grouped rows & offsite chip surfaces', () => {
  it('overrides elevated Light Mode card rules on grouped profile and people rows', () => {
    expect(lightLazyCss).toContain('body.theme-light #mgmt-pane-account .acc-rows-group > .acc-row');
    expect(lightLazyCss).toContain('body.theme-light #users-table-body.kb-group-card > .person-row');
    expect(lightLazyCss).toContain('box-shadow: none;');
    expect(lightLazyCss).toContain('border-top: 1px solid var(--kb-stroke-1);');
  });

  it('keeps .offsite-folder-list transparent in Light Mode and styles .offsite-folder-chip cleanly', () => {
    expect(lightLazyCss).not.toContain('.protect-folder-list, .offsite-folder-list');
    expect(lightLazyCss).toContain('body.theme-light #mgmt-pane-backups .offsite-folder-row.offsite-folder-chip');
  });
});
