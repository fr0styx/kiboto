import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { syncPageHead, NO_PAGE_LINE } from '../components/management/settings-nav.js';
import { updatesTile } from '../components/management/settings-home.js';
import { wireSettingsSearch } from '../components/management.js';

const readStyle = (name) => readFileSync(resolve(__dirname, '../styles', name), 'utf8');
const MW_HTML = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');

function mountWindow() {
  const doc = new DOMParser().parseFromString(MW_HTML, 'text/html');
  document.body.innerHTML = '';
  document.body.append(.../** @type {any} */ (doc.body.childNodes));
}

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('PR A: .kb-dialog & .kb-sheet chrome polish and Mobile 2.0 bottom sheet', () => {
  const sheetCss = readStyle('sheet-lazy.css');
  const lightCss = readStyle('light-lazy.css');
  const mgmtCss = readStyle('management-lazy.css');

  it('uses minimal inline header icon, vertically centered head, bordered close button & subtle secondary footer buttons', () => {
    expect(sheetCss).toMatch(/\.kb-dialog-head[^{]*\{[^}]*align-items:\s*center;[^}]*padding:\s*16px 20px 14px;/s);
    expect(sheetCss).toMatch(
      /\.kb-dialog-icon\s*\{[^}]*width:\s*20px;[^}]*height:\s*20px;[^}]*background:\s*transparent;/s
    );
    expect(sheetCss).toMatch(
      /\.kb-dialog-close\s*\{[^}]*width:\s*28px;[^}]*height:\s*28px;[^}]*border:\s*1px solid var\(--kb-line-12\);/s
    );
    expect(sheetCss).toContain('.btn-pill-toggle:not(.is-primary):not(.is-danger)');
    expect(lightCss).toMatch(/body\.theme-light \.kb-dialog-icon\s*\{[^}]*background:\s*transparent;/s);
    expect(lightCss).toMatch(/body\.theme-light \.kb-dialog-close\s*\{[^}]*border-color:\s*var\(--kb-stroke-2\);/s);
  });

  it('renders custom dropdown chevrons on <select> controls across dialogs, sheets, Settings & Light Mode 2.0', () => {
    for (const [label, css] of [
      ['sheet-lazy.css', sheetCss],
      ['management-lazy.css', mgmtCss],
      ['light-lazy.css', lightCss],
    ]) {
      expect(css, label).toContain('select:not([multiple]):not([size])');
      expect(css, label).toContain('data:image/svg+xml');
    }
    expect(sheetCss).toContain('padding-inline-end: 32px;');
    expect(mgmtCss).toContain('padding-inline-end: 32px;');
  });

  it('docks dialog.kb-dialog as a full-width Mobile 2.0 bottom sheet with grabber pill and stretched primary CTA', () => {
    expect(sheetCss).toContain('body.phone-shell dialog.kb-dialog');
    expect(sheetCss).toContain('body.phone-shell dialog.kb-dialog::before');
    expect(sheetCss).toContain('margin: auto 0 0 0;');
    expect(sheetCss).toContain('border-radius: 18px 18px 0 0;');
    expect(sheetCss).toContain('max-height: min(92dvh, calc(var(--kb-vvh, 100dvh) - 24px));');
    expect(sheetCss).toContain('padding-bottom: max(14px, env(safe-area-inset-bottom));');
    expect(sheetCss).toContain('.btn-pill-toggle.is-primary');
    expect(sheetCss).not.toMatch(/100vh\b/);
  });
});

describe('PR A: Clean unified page headers & Look breadcrumb', () => {
  it('suppresses Overview group lines on non-backup pages and promotes active pane intro description', () => {
    mountWindow();
    const overviewRow = document.createElement('div');
    overviewRow.className = 'mgmt-home-row';
    overviewRow.setAttribute('data-home-group', 'you');
    overviewRow.innerHTML = '<span class="mgmt-home-row-line">Lagoon theme · English · lock after 4h</span>';
    document.body.appendChild(overviewRow);

    const youGroup = document.querySelector('[data-settings-group="you"]');
    const langEntry = document.querySelector('[data-settings-page="you/language"]');
    const head = syncPageHead(/** @type {Element} */ (langEntry), youGroup, false);

    const line = head?.querySelector('.mgmt-page-line');
    expect(line?.textContent).not.toContain('Lagoon theme');
    expect(line?.textContent).toContain('Language, clock format, and time zone');
    expect(line?.getAttribute('data-i18n')).toBe('settings.language_desc');

    const langIntro = document.querySelector('#mgmt-pane-language > .mgmt-card-intro');
    expect(langIntro?.getAttribute('data-kb-promoted-intro')).toBe('1');
    expect(langIntro?.getAttribute('data-kb-promoted-empty')).toBe('1');
    expect(langIntro?.querySelector('.mgmt-card-intro-desc')?.getAttribute('data-kb-promoted-desc')).toBe('1');

    const saves = /** @type {HTMLElement | null} */ (head?.querySelector('.mgmt-page-saves'));
    expect(saves?.hidden).toBe(false);

    // Switching to another page clears previous promoted marks and promotes the new pane's description
    const sysGroup = document.querySelector('[data-settings-group="system"]');
    const restartEntry = document.querySelector('[data-settings-page="system/restart"]');
    syncPageHead(/** @type {Element} */ (restartEntry), sysGroup, false);
    expect(langIntro?.hasAttribute('data-kb-promoted-intro')).toBe(false);
    expect(head?.querySelector('.mgmt-page-line')?.textContent).toContain('Restart or switch off this Kiboto');

    for (const grp of ['you', 'people', 'folders', 'network', 'security', 'system']) {
      expect(NO_PAGE_LINE.has(grp)).toBe(true);
    }
    expect(NO_PAGE_LINE.has('backup')).toBe(false);
  });

  it('includes Changes save at once. on My account header and keeps Settings breadcrumb on Look', () => {
    mountWindow();
    const accSaves = document.querySelector('#mgmt-pane-account .acc-head .sth-saves');
    expect(accSaves?.getAttribute('data-i18n')).toBe('setc.saves_now');
    const lookCrumb = document.querySelector('#mgmt-sec-wallpaper > .look-head .sth-crumb');
    expect(lookCrumb?.textContent?.trim()).toBe('Settings');
  });
});

describe('PR A: Shared Canvas primitives & Mobile 2.0 Settings Home', () => {
  const mgmtCss = readStyle('management-lazy.css');
  const winCss = readStyle('60-mgmt-window.css');
  const ovCss = readStyle('overview-lazy.css');
  const myaCss = readStyle('my-account-lazy.css');

  it('defines calm semantic borders, pill badges, segmented controls, inset grouped cards, and right-aligned switches', () => {
    for (const cls of [
      '.kb-pill--danger',
      '.kb-pill--warn',
      '.kb-pill--muted',
      '.kb-pill--accent',
      '.kb-segmented',
      '.mya-tabs',
      '.look-seg',
      '.dock-seg',
      '.kb-group-card',
      '.kb-group-row',
      '.kb-switch-inline',
    ]) {
      expect(mgmtCss, cls).toContain(cls);
    }
    expect(myaCss).toContain('.acc-index');
    expect(ovCss).toContain('.ov-problem strong::before');
    expect(ovCss).not.toContain('border-left: 3px solid var(--warn)');
    expect(winCss).toContain('color-mix(in srgb, var(--kb-text-warn) 28%, transparent)');
  });

  it('shows concise version on Updates tile when up to date without a last_check timestamp', () => {
    const res = updatesTile({ daily: true, available: false, last_check: null }, { version: '2.1.6' });
    expect(res.shown).toBe(true);
    expect(res.big).toBe('Up to date');
    expect(res.note).toBe('v2.1.6');

    const withV = updatesTile({ daily: false, available: false, last_check: null }, { version: 'v2.1.6' });
    expect(withV.note).toBe('v2.1.6');
  });

  it('wires Mobile Settings Home search bar click-to-focus on .mgmt-phone-search', () => {
    mountWindow();
    const win = /** @type {HTMLElement} */ (document.getElementById('management-window'));
    wireSettingsSearch(win);
    const wrap = /** @type {HTMLElement} */ (win.querySelector('.mgmt-phone-search'));
    const input = /** @type {HTMLInputElement} */ (win.querySelector('#mgmt-phone-search'));
    const focusSpy = vi.spyOn(input, 'focus');
    wrap.click();
    expect(focusSpy).toHaveBeenCalledTimes(1);
  });
});

describe('PR #586 review regressions: Light Mode contrast, pill/set-part guards, _about cache & mobile tap targets', () => {
  const sheetCss = readStyle('sheet-lazy.css');
  const lightCss = readStyle('light-lazy.css');
  const mgmtCss = readStyle('management-lazy.css');
  const mgmtSrc = readFileSync(resolve(__dirname, '../components/management.js'), 'utf8');
  const dtSrc = readFileSync(resolve(__dirname, '../components/desktop-theme.js'), 'utf8');

  it('keeps #dt-theme-badge accessible in Light Mode with or without light-lazy.css loaded', () => {
    expect(dtSrc).toContain('var(--role-primary-text, var(--c-primary-text))');
    expect(dtSrc).toContain('var(--role-primary-soft, ${fallbackTint})');
  });

  it('preserves pills/badges (#unraid-profile-current-pill) and multi-desc intros, and promotes .set-part intros', () => {
    mountWindow();
    const hwGroup = document.querySelector('[data-settings-group="hardware"]');
    const coolEntry = document.querySelector('[data-settings-page="hardware/cooling"]');
    syncPageHead(/** @type {Element} */ (coolEntry), hwGroup, false);
    const coolIntro = document.querySelector('#mgmt-pane-unraid > .mgmt-card-intro');
    expect(coolIntro?.getAttribute('data-kb-promoted-intro')).toBe('1');
    // Cooling intro contains #unraid-profile-current-pill / buttons so it must never be collapsed
    expect(coolIntro?.hasAttribute('data-kb-promoted-empty')).toBe(false);

    // Multi-desc guard: an intro with 2 .mgmt-card-intro-desc nodes must not set data-kb-promoted-empty
    const multiPane = document.createElement('div');
    multiPane.id = 'test-multi-pane';
    multiPane.innerHTML =
      '<div class="mgmt-card-intro"><div class="mgmt-card-intro-title">T</div><div class="mgmt-card-intro-desc">One</div><div class="mgmt-card-intro-desc">Two</div></div>';
    document.body.appendChild(multiPane);
    const multiEntry = document.createElement('button');
    multiEntry.setAttribute('data-mgmt-pane', 'test-multi-pane');
    multiEntry.innerHTML = '<span class="mgmt-sidebar-text">Multi</span>';
    syncPageHead(multiEntry, null, false);
    expect(multiPane.querySelector('.mgmt-card-intro')?.hasAttribute('data-kb-promoted-empty')).toBe(false);

    // .set-part intro promotion (e.g. people/people, network/home, security/security)
    const setPartPane = document.createElement('div');
    setPartPane.id = 'test-setpart-pane';
    setPartPane.innerHTML =
      '<div class="set-part"><div class="mgmt-card-intro"><div class="mgmt-card-intro-title">Sec</div><div class="mgmt-card-intro-desc">How safe this Kiboto is.</div></div></div>';
    document.body.appendChild(setPartPane);
    const spEntry = document.createElement('button');
    spEntry.setAttribute('data-mgmt-pane', 'test-setpart-pane');
    spEntry.innerHTML = '<span class="mgmt-sidebar-text">Security</span>';
    const head = syncPageHead(spEntry, null, false);
    expect(head?.querySelector('.mgmt-page-line')?.textContent).toBe('How safe this Kiboto is.');
    expect(setPartPane.querySelector('.mgmt-card-intro')?.getAttribute('data-kb-promoted-empty')).toBe('1');
  });

  it('re-syncs page header after showPanes and preserves explicit scrollAt on you/look', () => {
    expect(mgmtSrc).toContain('syncPageHead(currentEntry, groupOf(currentEntry), false);');
    expect(mgmtSrc).toMatch(/const card =\s*scrollAt \|\| \(!isLookBoard && panes\[0\] !== desiredSubPane/);
  });

  it('caches _about across 60s renderHome polls and clears it in forgetLines()', async () => {
    const { renderHome, forgetLines } = await import('../components/management/settings-home.js');
    const { api } = await import('../api.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    mountWindow();
    forgetLines();
    KibotoEventBus.emit('session:user', { id: 1, username: 'admin', role_id: 'admin', scopes: ['system:view'] });
    vi.spyOn(api, 'get').mockImplementation((url) => {
      if (url === '/api/system/about') return Promise.resolve({ version: '2.1.6', edition: 'companion' });
      return Promise.resolve({});
    });
    const watch = { daily: true, available: false, last_check: null };
    await renderHome(document, { watch });
    expect(document.getElementById('mgmt-home-updates-note')?.textContent).toBe('v2.1.6');

    // Second renderHome poll within the 5-minute cache window must retain v2.1.6 without wiping
    await renderHome(document, { watch });
    expect(document.getElementById('mgmt-home-updates-note')?.textContent).toBe('v2.1.6');

    forgetLines();
    KibotoEventBus.emit('auth:logout', null);
  });

  it('keeps 44x44 mobile .kb-dialog-close tap target, full-width flex .look-mode, and Light Mode .kb-pill--ok', () => {
    expect(sheetCss).toMatch(
      /body\.phone-shell dialog\.kb-dialog \.kb-dialog-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/s
    );
    expect(sheetCss).toMatch(
      /@media \(max-width:\s*640px\)\s*\{[\s\S]*\.kb-dialog-close\s*\{\s*width:\s*44px;\s*height:\s*44px;\s*\}/
    );
    expect(mgmtCss).toMatch(/\.look-mode,\s*#mgmt-pane-dock \.dock-position-selector[\s\S]*display:\s*flex;/);
    expect(lightCss).toContain('body.theme-light .kb-pill--ok');
  });
});
