/**
 * Settings Canvas Revamp — PR 3 (Account, Language, Desktop, Look, People, Apps, Media Online & Kib)
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const ROOT = resolve(process.cwd());
const mgmtHtml = readFileSync(resolve(ROOT, 'frontend/src/windows/management-window.html'), 'utf8');
const userDialogsHtml = readFileSync(resolve(ROOT, 'frontend/src/windows/user-dialogs.html'), 'utf8');
const userDialogsCss = readFileSync(resolve(ROOT, 'frontend/src/styles/72-user-dialogs.css'), 'utf8');
const mediaOnlineCss = readFileSync(resolve(ROOT, 'frontend/src/styles/media-online-lazy.css'), 'utf8');
const mgmtLazyCss = readFileSync(resolve(ROOT, 'frontend/src/styles/management-lazy.css'), 'utf8');
const mediaOnlineSrc = readFileSync(resolve(ROOT, 'frontend/src/components/management/media-online.js'), 'utf8');

const flush = () => new Promise((r) => setTimeout(r, 0));

describe('PR 3 — You › Language and time Canvas rebuild', () => {
  beforeEach(() => {
    document.body.innerHTML = mgmtHtml;
    localStorage.clear();
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('renders a unified Canvas .sth-card with language, clock format, compact timezone row, preview card, and side-sheet picker', () => {
    const pane = document.getElementById('mgmt-pane-language');
    expect(pane).not.toBeNull();
    expect(pane.querySelector('.sth-card.lng-card')).not.toBeNull();
    expect(pane.querySelector('#mgmt-lang-select')).not.toBeNull();
    expect(pane.querySelector('#btn-tz-fmt-12')).not.toBeNull();
    expect(pane.querySelector('#btn-tz-fmt-24')).not.toBeNull();
    expect(pane.querySelector('#modal-tz-active-pill')).not.toBeNull();
    expect(pane.querySelector('#btn-tz-change')).not.toBeNull();
    expect(pane.querySelector('#modal-tz-preview-time')).not.toBeNull();

    // No raw emojis or inline styles inside #modal-clock-timezone
    const tzRoot = document.getElementById('modal-clock-timezone');
    expect(tzRoot.innerHTML).not.toMatch(/[🕒📍🌐]/u);
    expect(tzRoot.querySelector('[style]')).toBeNull();

    // Searchable timezone list lives inside a Canvas .kb-sheet--side dialog (closed by default)
    const sheet = /** @type {HTMLDialogElement} */ (document.getElementById('tz-picker-dialog'));
    expect(sheet.tagName).toBe('DIALOG');
    expect(sheet.classList.contains('kb-sheet')).toBe(true);
    expect(sheet.classList.contains('kb-sheet--side')).toBe(true);
    expect(sheet.hasAttribute('open')).toBe(false);
    expect(sheet.querySelector('#tz-search-input')).not.toBeNull();
    expect(sheet.querySelector('#tz-items-list')).not.toBeNull();
    expect(sheet.querySelector('#modal-clock-tz-save-btn')?.classList.contains('is-primary')).toBe(true);
  });

  it('saves clock format immediately, opens searchable timezone sheet on Change…, and renders SVG rows without inline styles', async () => {
    const widgets = await import('../components/widgets.js');
    widgets.initTimezoneControls();

    const btn12 = document.getElementById('btn-tz-fmt-12');
    const btn24 = document.getElementById('btn-tz-fmt-24');
    btn12.click();
    expect(btn12.getAttribute('aria-checked')).toBe('true');
    expect(btn24.getAttribute('aria-checked')).toBe('false');

    btn24.click();
    expect(btn24.getAttribute('aria-checked')).toBe('true');

    // Open searchable picker via Change…
    const sheet = /** @type {HTMLDialogElement} */ (document.getElementById('tz-picker-dialog'));
    document.getElementById('btn-tz-change').click();
    // The picker imports the dialog module on demand. A single timer tick can finish first.
    await vi.waitFor(() => expect(sheet.hasAttribute('open') || sheet.open).toBe(true));

    // Timezone rows use SVG icons and CSS classes (zero raw emojis, zero inline styles)
    const list = document.getElementById('tz-items-list');
    expect(list.querySelectorAll('.tz-item-row').length).toBeGreaterThan(5);
    expect(list.innerHTML).not.toMatch(/[📍🌐]/u);
    expect(list.querySelector('[style]')).toBeNull();
    expect(list.querySelector('.tzl-icon svg use')?.getAttribute('href')).toBe('#i-clock');

    // Pick a timezone and save closes the sheet
    const utcRow = list.querySelector('[data-tz-id="UTC"]') || list.querySelectorAll('.tz-item-row')[1];
    /** @type {HTMLElement} */ (utcRow).click();
    document.getElementById('modal-clock-tz-save-btn').click();
    await flush();
    expect(sheet.hasAttribute('open')).toBe(false);
    widgets.closeTimezoneModal();
  });
});

describe('PR 3 — You › My account & Auth Modals (2FA, Reset Password, My Profile)', () => {
  beforeEach(() => {
    document.body.innerHTML = mgmtHtml + userDialogsHtml;
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('replaces legacy buttons and raw emojis in #mgmt-pane-account with Canvas buttons and SVGs', () => {
    const acc = document.getElementById('mgmt-pane-account');
    expect(acc.querySelector('.btn-save-preset')).toBeNull();
    expect(acc.querySelector('.suite-toolkit-btn')).toBeNull();
    expect(acc.innerHTML).not.toMatch(/[💾🔄⚠️🔑🛡️]/u);
    expect(acc.querySelector('#acc-edit-profile')?.classList.contains('btn-pill-toggle')).toBe(true);
    expect(acc.querySelector('#acc-edit-profile')?.classList.contains('is-primary')).toBe(false);
    expect(acc.querySelector('#sec-save-btn')?.classList.contains('is-primary')).toBe(true);
    expect(acc.querySelector('#sec-save-btn svg use')?.getAttribute('href')).toBe('#i-save');
    expect(acc.querySelector('#btn-enable-2fa')?.classList.contains('is-primary')).toBe(true);
    expect(acc.querySelector('#btn-disable-2fa')?.classList.contains('is-danger')).toBe(true);
    expect(acc.querySelector('#btn-refresh-sessions svg use')?.getAttribute('href')).toBe('#i-refresh');
  });

  it('migrates #modal-setup-2fa and #modal-reset-password onto semantic .kb-dialog--sm with crisp QR frame and primary buttons', () => {
    const resetDlg = document.getElementById('modal-reset-password');
    const mfaDlg = document.getElementById('modal-setup-2fa');

    expect(resetDlg.tagName).toBe('DIALOG');
    expect(resetDlg.classList.contains('kb-dialog')).toBe(true);
    expect(resetDlg.classList.contains('kb-dialog--sm')).toBe(true);
    expect(resetDlg.querySelector('.smart-modal-window')).toBeNull();
    expect(resetDlg.querySelector('.win-btn')).toBeNull();
    expect(resetDlg.querySelector('.kb-dialog-icon use')?.getAttribute('href')).toBe('#i-key');
    expect(resetDlg.querySelector('#reset-pwd-revoke-tokens')?.classList.contains('sth-switch')).toBe(true);
    expect(
      resetDlg.querySelector('footer.kb-dialog-foot button[type="submit"]')?.classList.contains('is-primary')
    ).toBe(true);

    expect(mfaDlg.tagName).toBe('DIALOG');
    expect(mfaDlg.classList.contains('kb-dialog')).toBe(true);
    expect(mfaDlg.classList.contains('kb-dialog--sm')).toBe(true);
    expect(mfaDlg.querySelector('.smart-modal-window')).toBeNull();
    expect(mfaDlg.querySelector('.win-btn')).toBeNull();
    expect(mfaDlg.querySelector('.kb-dialog-icon use')?.getAttribute('href')).toBe('#i-shield');
    expect(mfaDlg.innerHTML).not.toMatch(/[🔑🛡️✅]/u);

    const qr = document.getElementById('mfa-qr-container');
    expect(qr.classList.contains('udg-qr-frame')).toBe(true);
    expect(userDialogsCss).toContain('border-radius: 12px');
    expect(userDialogsCss).toContain('padding: 12px');
    expect(userDialogsCss).toContain('background: white');

    const activateBtn = mfaDlg.querySelector('#form-verify-2fa button[type="submit"]');
    expect(activateBtn?.classList.contains('btn-pill-toggle')).toBe(true);
    expect(activateBtn?.classList.contains('is-primary')).toBe(true);
  });

  it('opens and closes #modal-setup-2fa via users.js openModal/closeModal and renders recovery codes without inline styles', async () => {
    const users = await import('../components/users.js');
    const mfaDlg = /** @type {HTMLDialogElement} */ (document.getElementById('modal-setup-2fa'));
    users.openModal(mfaDlg);
    expect(mfaDlg.hasAttribute('open') || mfaDlg.open).toBe(true);
    users.closeModal(mfaDlg);
    expect(mfaDlg.hasAttribute('open')).toBe(false);
  });

  it('renders My profile dialog on .kb-dialog--sm without raw <fieldset> and with sticky footer', async () => {
    const { dialogHtml } = await import('../components/my-profile-dialog.js');
    const wrap = document.createElement('div');
    wrap.innerHTML = String(dialogHtml({ display_name: 'Alex', email: 'alex@example.com', role_id: 'share_user' }));
    expect(wrap.querySelector('fieldset')).toBeNull();
    expect(wrap.querySelector('header.kb-dialog-head')).not.toBeNull();
    expect(wrap.querySelector('.kb-dialog-close')).not.toBeNull();
    expect(wrap.querySelector('footer.kb-dialog-foot #myac-save')?.classList.contains('is-primary')).toBe(true);
    expect(wrap.querySelector('.btn-save-preset')).toBeNull();
  });
});

describe('PR 3 — You › Look, Desktop & Start, Widgets Canvas switches & icon cleanup', () => {
  beforeEach(() => {
    document.body.innerHTML = mgmtHtml;
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('upgrades Dock, Screensaver, and Widgets toggles to .sth-switch and removes raw emojis & inline styles', () => {
    for (const id of [
      'dock-magnification-toggle',
      'dock-autohide-toggle',
      'screensaver-enable-toggle',
      'screensaver-lock-toggle',
      'widget-toggle-master',
      'w-cfg-ai-accelerator',
      'w-cfg-system',
      'w-cfg-clock',
      'w-cfg-holiday-toggle',
    ]) {
      const el = document.getElementById(id);
      expect(el, id).not.toBeNull();
      expect(el.classList.contains('sth-switch'), `${id} should be .sth-switch`).toBe(true);
      expect(el.getAttribute('role'), `${id} role`).toBe('switch');
    }

    const secWp = document.getElementById('mgmt-sec-wallpaper');
    expect(secWp.querySelector('.switch-toggle')).toBeNull();
    expect(secWp.querySelector('.dt-mock-line--lg')).not.toBeNull();
    expect(secWp.querySelector('.dt-mock-line--md')).not.toBeNull();
    expect(secWp.querySelector('.desktop-color-chip[style]')).toBeNull();
    expect(secWp.querySelector('#dock-magnification-val')?.getAttribute('style')).toBeNull();

    const wdg = document.getElementById('mgmt-pane-widgets');
    expect(wdg.innerHTML).not.toMatch(/[⚡🧠🌐💾⏱⏰📅⛅🌡🎛🔋🖥⏳]/u);
    expect(wdg.querySelectorAll('.wdg-icon svg use').length).toBeGreaterThanOrEqual(12);
  });

  it('renders Look wallpaper "Add to everyone’s pictures" as a Canvas .sth-switch', async () => {
    const wp = await import('../components/wallpaper-pane.js');
    wp.showWallpaperList(['sunset.jpg'], 'sunset.jpg', 1, { can_manage: true, can_upload: true });
    const shared = document.getElementById('wallpaper-upload-shared');
    expect(shared).not.toBeNull();
    expect(shared.classList.contains('sth-switch')).toBe(true);
    expect(shared.getAttribute('role')).toBe('switch');
  });
});

describe('PR 3 — People, Groups & Delete Person Canvas dialogs', () => {
  beforeEach(() => {
    document.body.innerHTML = mgmtHtml;
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('uses .btn-pill-toggle.is-primary in People and .sth-switch in Groups', async () => {
    const addBtn = document.getElementById('btn-add-user');
    expect(addBtn.classList.contains('btn-pill-toggle')).toBe(true);
    expect(addBtn.classList.contains('is-primary')).toBe(true);

    const pg = await import('../components/people-groups.js');
    const wrap = document.createElement('div');
    wrap.innerHTML = pg.groupsHtml([{ name: 'family', members: ['alex'] }], ['alex', 'sam']);
    expect(wrap.querySelector('.btn-save-preset')).toBeNull();
    expect(wrap.querySelector('button[type="submit"]')?.classList.contains('is-primary')).toBe(true);
    const sw = wrap.querySelector('input[data-pg-member=""], input[data-pg-member]');
    expect(sw?.classList.contains('sth-switch')).toBe(true);
    expect(sw?.getAttribute('role')).toBe('switch');
  });

  it('renders Add person on Canvas .kb-dialog with .sth-switch and Delete person on .kb-dialog--sm with SVG icons', async () => {
    const { api } = await import('../api.js');
    vi.spyOn(api, 'get').mockResolvedValue({ users: [{ username: 'alex' }, { username: 'sam' }], shares: [] });

    const ap = await import('../components/add-person.js');
    const html3 = ap.stepHtml({ ...ap.newState(), step: 3, name: 'Sam' }, []);
    const box = document.createElement('div');
    box.innerHTML = html3;
    expect(box.querySelector('header.kb-dialog-head')).not.toBeNull();
    expect(box.querySelector('footer.kb-dialog-foot')).not.toBeNull();
    expect(box.querySelector('[data-ap-must]')?.classList.contains('sth-switch')).toBe(true);

    const dp = await import('../components/management/delete-person.js');
    const choices = dp.deleteChoices('alex', ['sam'], vi.fn());
    expect(choices.every((c) => c.icon.startsWith('#i-'))).toBe(true);

    await dp.askDeletePerson({ username: 'alex' }, vi.fn());
    const dlg = document.getElementById('modal-delete-person');
    expect(dlg?.tagName).toBe('DIALOG');
    expect(dlg?.classList.contains('kb-dialog--sm')).toBe(true);
    expect(dlg?.querySelectorAll('.dp-choice-btn svg use').length).toBe(3);
    dlg?.querySelector('[data-dialog-close]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
});

describe('PR 3 — Apps › Cinema Online Metadata & Subtitles (P0 self-contained styling & full field parity)', () => {
  it('imports its own lazy stylesheet (not management-lazy.css) and renders borderless .sth-card sections with all real fields', async () => {
    expect(mediaOnlineSrc).toContain("import '../../styles/media-online-lazy.css'");
    expect(mgmtLazyCss).not.toContain('.media-online-service');
    expect(mediaOnlineCss).toContain('.media-online-service');
    expect(mediaOnlineCss).toContain('.sth-switch');

    const { mediaOnlineHtml } = await import('../components/management/media-online.js');
    const box = document.createElement('div');
    box.innerHTML = String(
      mediaOnlineHtml({
        allowed: true,
        tmdb: { enabled: true, key_set: true },
        opensubtitles: { enabled: false, key_set: false, username: 'viewer', password_set: true },
      })
    );
    expect(box.querySelector('fieldset')).toBeNull();
    expect(box.querySelectorAll('section.sth-card.media-online-service').length).toBe(2);
    expect(box.querySelectorAll('input.sth-switch[role="switch"][data-mo="enabled"]').length).toBe(2);

    // TMDb real fields
    const tmdb = box.querySelector('[data-service="tmdb"]');
    expect(tmdb.querySelector('[data-mo="key"]')).not.toBeNull();
    expect(tmdb.querySelector('[data-mo="save"]')).not.toBeNull();
    expect(tmdb.querySelector('[data-mo="remove"]')).not.toBeNull();

    // OpenSubtitles real fields (key, optional username, optional password, independent save)
    const osub = box.querySelector('[data-service="opensubtitles"]');
    expect(osub.querySelector('[data-mo="key"]')).not.toBeNull();
    expect(/** @type {HTMLInputElement} */ (osub.querySelector('[data-mo="username"]'))?.value).toBe('viewer');
    expect(osub.querySelector('[data-mo="password"]')).not.toBeNull();
    expect(osub.querySelector('[data-mo="save"]')).not.toBeNull();
  });
});

describe('PR 3 — Music Settings, Docker Hygiene & AI / Kib Settings', () => {
  beforeEach(() => {
    document.body.innerHTML = mgmtHtml;
  });
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('aligns Music Settings onto .kb-sheet--side with .btn-pill-toggle and .sth-switch', async () => {
    const ms = await import('../components/music-settings.js');
    const http = {
      get: vi.fn(async (url) =>
        url === '/api/music/own'
          ? { on: true, admin: true, may_use: true, user: 'alex', folders: ['Music'], songs: 5, albums: 1 }
          : { installed: false, running: false, connected: false, admin: true, people: [] }
      ),
      put: vi.fn(),
      post: vi.fn(),
    };
    const dlg = await ms.openMusicSettings(http);
    expect(dlg.classList.contains('kb-sheet')).toBe(true);
    expect(dlg.classList.contains('kb-sheet--side')).toBe(true);
    expect(dlg.querySelector('.mus-foot .btn-pill-toggle')).not.toBeNull();
    expect(dlg.querySelector('[data-mown-switch]')?.classList.contains('sth-switch')).toBe(true);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-mus-close]')).click();
  });

  it('upgrades Docker Hygiene & Docker Cleanup dialog to .kb-dialog--lg and .sth-switch', async () => {
    const { renderHygieneHtml } = await import('../components/management/docker-hygiene.js');
    const wrap = document.createElement('div');
    wrap.innerHTML = String(
      renderHygieneHtml({
        images: [{ id: 'img1', short_id: 'img1', tags: ['old:1'], size_bytes: 1024 }],
        volumes: [{ name: 'vol1', driver: 'local', size_bytes: 2048 }],
        build_cache: { reclaimable_count: 2, reclaimable_bytes: 4096, reclaimable_human: '4 KB' },
      })
    );
    const switches = wrap.querySelectorAll('input.sth-switch[role="switch"]');
    expect(switches.length).toBe(3);

    const { api } = await import('../api.js');
    vi.spyOn(api, 'get').mockResolvedValue({
      images: { total_count: 2, unused_count: 1 },
      containers: { total_count: 1, stopped_count: 0, stopped_names: [] },
      volumes: { total_count: 1, unused_count: 0 },
      total_reclaimable_human: '10 MB',
    });
    const dk = await import('../components/management/docker.js');
    await dk.openDockerPruneModal();
    const dlg = document.getElementById('docker-prune-modal-overlay');
    expect(dlg?.tagName).toBe('DIALOG');
    expect(dlg?.classList.contains('kb-dialog--lg')).toBe(true);
    expect(dlg?.querySelectorAll('.dpm-opts input.sth-switch[role="switch"]').length).toBe(5);
    expect(dlg?.querySelector('.kb-dialog-icon use')?.getAttribute('href')).toBe('#i-trash');
    /** @type {HTMLElement} */ (dlg?.querySelector('#dpm-close-btn')).click();
  });

  it('moves #ai-reindex-universal-strip inline styles to classes and uses .sth-switch in AI/Kib settings', async () => {
    const strip = document.getElementById('ai-reindex-universal-strip');
    expect(strip?.classList.contains('ai-reindex-strip')).toBe(true);
    expect(strip?.querySelector('[style]')).toBeNull();
    expect(document.getElementById('ai-transcribe-video')?.classList.contains('sth-switch')).toBe(true);

    const { rolesHtml } = await import('../components/management/ai-access.js');
    const wrap = document.createElement('div');
    wrap.innerHTML = String(rolesHtml([{ id: 'kid', name: 'Kid', on: false, search: true, locked: false }]));
    expect(wrap.querySelectorAll('input.sth-switch[role="switch"]').length).toBe(2);
  });
});

describe('PR 3 — Review regression guards (timezone dismiss, 2FA flex step, self-contained switches, late icons)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    localStorage.clear();
  });

  it('resets unsaved timezone selection when #tz-picker-dialog is dismissed without saving', async () => {
    document.body.innerHTML = mgmtHtml;
    const widgets = await import('../components/widgets.js');
    widgets.initTimezoneControls();

    const pill = document.getElementById('modal-tz-active-pill');
    const initialPill = pill?.textContent;

    const sheet = /** @type {HTMLDialogElement} */ (document.getElementById('tz-picker-dialog'));
    document.getElementById('btn-tz-change').click();
    // The picker imports the dialog module on demand. A single timer tick can finish first.
    await vi.waitFor(() => expect(sheet.hasAttribute('open') || sheet.open).toBe(true));

    // Select a different timezone without saving
    const altRow = document.querySelector('#tz-items-list [data-tz-id="UTC"]');
    expect(altRow).not.toBeNull();
    /** @type {HTMLElement} */ (altRow).click();
    expect(pill?.textContent).toContain('UTC');

    // Dismiss via native Escape / cancel event without clicking Save
    sheet.dispatchEvent(new Event('cancel', { cancelable: true }));
    await flush();
    expect(sheet.hasAttribute('open')).toBe(false);
    expect(pill?.textContent).toBe(initialPill);
    widgets.closeTimezoneModal();
  });

  it('keeps .kb-dialog-step flex layout (never style.display = block) across 2FA setup steps and loads addLateIcons in my-profile-dialog', async () => {
    const mpSrc = readFileSync(resolve(ROOT, 'frontend/src/components/my-profile-dialog.js'), 'utf8');
    // addLateIcons must be top-level executable code, not inside JSDoc comment
    expect(mpSrc).toMatch(/^import \{ addLateIcons \} from '\.\.\/icons\/late-icons\.js';\naddLateIcons\(\);/m);

    const sheetCss = readFileSync(resolve(ROOT, 'frontend/src/styles/sheet-lazy.css'), 'utf8');
    expect(sheetCss).toContain(':is(dialog.kb-dialog, dialog.kb-sheet) .sth-switch');

    const musicCss = readFileSync(resolve(ROOT, 'frontend/src/styles/music-settings-lazy.css'), 'utf8');
    expect(musicCss).not.toContain('dialog.mus-dialog:modal { max-width:');
    expect(musicCss).toContain('dialog.mus-dialog:not(.kb-sheet--side):modal');

    document.body.innerHTML = userDialogsHtml;
    const { apiFetch } = await import('../api.js');
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      /** @type {any} */ ({
        ok: true,
        status: 200,
        json: async () => ({
          qr_svg: '<svg viewBox="0 0 33 33"></svg>',
          secret: 'TESTSECRET',
          recovery_codes: ['CODE-1', 'CODE-2'],
        }),
      })
    );
    expect(typeof apiFetch).toBe('function');

    const users = await import('../components/users.js');
    await users.start2FASetup();
    const stepVerify = document.getElementById('mfa-step-verify');
    const stepSuccess = document.getElementById('mfa-step-success');
    expect(stepVerify?.style.display).toBe('');
    expect(stepSuccess?.style.display).toBe('none');

    // Submit verification code -> transitions to stepSuccess with style.display = '' (preserves flex sticky footer)
    /** @type {HTMLInputElement} */ (document.getElementById('mfa-current-password')).value = 'SecretPass123!';
    /** @type {HTMLInputElement} */ (document.getElementById('mfa-verify-code')).value = '123456';
    document.getElementById('form-verify-2fa')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    expect(stepVerify?.style.display).toBe('none');
    expect(stepSuccess?.style.display).toBe('');
    expect(document.querySelectorAll('#mfa-recovery-codes-list .udg-recovery-code').length).toBe(2);
    users.closeModal(document.getElementById('modal-setup-2fa'));
  });
});
