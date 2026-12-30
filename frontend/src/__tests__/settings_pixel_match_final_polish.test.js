// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const ROOT = resolve(__dirname, '../..');
const read = (rel) => readFileSync(resolve(ROOT, rel), 'utf8');

const mgmtHtml = read('src/windows/management-window.html');
const cloudRemoteHtml = read('src/windows/cloud-remote.html');
const sheetCss = read('src/styles/sheet-lazy.css');
const mgmtCss = read('src/styles/management-lazy.css');
const panesCss = read('src/styles/64-mgmt-panes.css');
const indexMarkupCss = read('src/styles/65-index-markup.css');
const securityCss = read('src/styles/security-lazy.css');
const myAccountCss = read('src/styles/my-account-lazy.css');
const lightCss = read('src/styles/light-lazy.css');

describe('Settings final pixel-match polish (4 micro-defects + 3 cosmetics)', () => {
  it('1. eliminates all U+25B8 and U+21BA missing-glyph tofu boxes across Settings CSS, HTML, and locales', () => {
    // CSS disclosure chevrons use crisp border chevrons, never U+25B8
    expect(sheetCss).not.toContain('content: "▸"');
    expect(mgmtCss).not.toContain('content: "▸"');
    expect(securityCss).not.toContain('content: "▸"');
    expect(sheetCss).toMatch(/\.nshare-experts-title::before\s*\{[^}]*border-right:\s*1\.5px solid currentColor;/);
    expect(mgmtCss).toMatch(/\.protect-more-title::before\s*\{[^}]*border-right:\s*1\.5px solid currentColor;/);

    // Reset buttons in Look, Desktop, and Widgets use #i-refresh SVG icons, never U+21BA
    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    for (const id of [
      'glass-reset-btn',
      'wallpaper-readability-reset-btn',
      'desktop-reset-btn',
      'dock-reset-btn',
      'widget-reset-defaults-btn',
    ]) {
      const btn = doc.getElementById(id);
      expect(btn, id).not.toBeNull();
      expect(btn?.textContent || '').not.toContain('↺');
      expect(btn?.querySelector('svg use[href="#i-refresh"]'), `${id} #i-refresh`).not.toBeNull();
    }

    // All 5 locales drop the leading U+21BA prefix from those reset labels
    for (const loc of ['en', 'de', 'fr', 'es', 'zh']) {
      const localeSrc = read(`src/locales/${loc}.js`);
      for (const key of ['effects.reset', 'mgmt.reset_defaults', 'settings.desktop_reset_btn', 'mgmt.reset_dock']) {
        expect(localeSrc, `${loc}:${key}`).not.toContain(`"${key}": "↺`);
      }
    }
  });

  it('2. preserves custom <select> chevrons inside .kb-dialog modals (09, 11, 16) in dark and light themes', () => {
    // Modal form input rules use background-color (never background shorthand wiping chevron background-image)
    expect(sheetCss).not.toMatch(
      /#cloud-remote-window\.kb-dialog textarea\s*\{[^}]*background:\s*var\(--kb-shade-30\)/
    );
    expect(panesCss).not.toMatch(
      /#modal-create-network-share \.nshare-xs-strong-box\s*\{[^}]*background:\s*var\(--kb-shade-30\)/
    );
    expect(panesCss).not.toMatch(
      /#modal-create-backup-job \.bjob-xs-strong-box\s*\{[^}]*background:\s*var\(--kb-shade-30\)/
    );

    // High-specificity chevron selectors beat modal input box rules in both dark and light themes
    for (const sel of [
      '#cloud-remote-window.kb-dialog select:not([multiple]):not([size])',
      '#modal-create-network-share .kb-dialog select:not([multiple]):not([size])',
      '#modal-create-backup-job .kb-dialog select:not([multiple]):not([size])',
    ]) {
      expect(sheetCss).toContain(sel);
      expect(lightCss).toContain(`body.theme-light ${sel}`);
    }
  });

  it('3. renders #new-remote-auto-mount as a full 40x22px .sth-switch in div.kb-dialog (09)', () => {
    expect(indexMarkupCss).not.toContain('#new-remote-auto-mount');
    expect(sheetCss).toContain('.kb-dialog:not(dialog) .sth-switch');
    const doc = new DOMParser().parseFromString(cloudRemoteHtml, 'text/html');
    const sw = doc.getElementById('new-remote-auto-mount');
    expect(sw?.classList.contains('sth-switch')).toBe(true);
    expect(sw?.getAttribute('role')).toBe('switch');
  });

  it('4. forces a balanced 2x2 metric tile grid in Diagnostics preview side sheet (25)', () => {
    expect(panesCss).toContain(
      '#diagnostics-preview-modal-overlay .dgp-x-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }'
    );
    expect(sheetCss).toContain('#diagnostics-preview-modal-overlay.kb-sheet .dgp-x-3');
  });

  it('5. applies the 3 minor cosmetics (02 active pill, 19 no duplicate DDNS title, 20 crisp danger outline)', async () => {
    // 02: default active pill on first .acc-index-link
    expect(myAccountCss).toContain('.acc-index-link.is-active');
    expect(lightCss).toContain('body.theme-light .acc-index-link.is-active');

    document.body.innerHTML = `
      <section id="acc-profile-card"><div id="acc-card-avatar"></div></section>
      <nav id="acc-index"></nav>
      <section class="acc-group" id="acc-g-profile"><h3 class="acc-group-h">Profile</h3></section>
      <section class="acc-group" id="acc-g-signin"><h3 class="acc-group-h">Sign-in and security</h3></section>
    `;
    const { setCurrentUser } = await import('../components/session.js');
    setCurrentUser({ username: 'admin', display_name: 'Administrator', role_id: 'superadmin' });
    const { renderProfileCard } = await import('../components/my-profile.js');
    renderProfileCard(document);
    const links = document.querySelectorAll('#acc-index .acc-index-link');
    expect(links.length).toBe(2);
    expect(links[0].getAttribute('aria-current')).toBe('true');
    expect(links[1].getAttribute('aria-current')).toBeNull();

    // 19: hides duplicate inner DDNS title under #ddns-fold summary
    expect(mgmtCss).toMatch(/#ddns-fold\s+#ddns-card\s+#ddns-title\s*\{[^}]*display:\s*none;/);

    // 20: crisp danger outline & currentColor key icon on #btn-disable-default-admin
    expect(mgmtCss).toContain('#management-window #btn-disable-default-admin.is-danger-soft');
    expect(mgmtCss).toMatch(
      /#management-window\s+\.btn-pill-toggle\.is-danger-soft\s+\.ic\s*\{[^}]*color:\s*currentColor;/
    );
    expect(lightCss).toContain('body.theme-light #management-window #btn-disable-default-admin.is-danger-soft');
  });
});
