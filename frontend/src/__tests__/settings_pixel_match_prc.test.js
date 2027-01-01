// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import { setLanguage } from '../i18n.js';
import { signIn, OWNER } from './helpers/signed-in.js';

const ROOT = resolve(import.meta.dirname, '..');
const readRel = (rel) => readFileSync(resolve(ROOT, rel), 'utf8');

const mgmtHtml = readRel('windows/management-window.html');
const diagHtml = readRel('windows/diagnostics-preview.html');
const fanHtml = readRel('windows/fan-presets.html');
const mgmtCss = readRel('styles/management-lazy.css');
const sheetCss = readRel('styles/sheet-lazy.css');
const videosCss = readRel('styles/videos-lazy.css');
const mediaOnlineCss = readRel('styles/media-online-lazy.css');
const lightCss = readRel('styles/light-lazy.css');

describe('PR C Pixel-Match — Screens 17..26 + 17b (Cinema, Network, Away, Security, Notifications, Hardware & System)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    vi.restoreAllMocks();
    signIn(OWNER);
  });

  afterEach(async () => {
    document.body.innerHTML = '';
    document.body.className = '';
    vi.restoreAllMocks();
    await setLanguage('en');
  });

  it('17b/17: makes Cinema Settings sticky header opaque in Dark & Light Mode and uses 8px buttons + 2-col OpenSubtitles grid', async () => {
    // Opaque surface + z-index + scroll-margin-top prevents sticky header text bleed
    expect(videosCss).toMatch(/\.vset-head\s*\{[^}]*z-index:\s*15;[^}]*background:\s*var\(--card\);/);
    expect(videosCss).toContain('scroll-margin-top: 84px');
    expect(lightCss).toMatch(/body\.theme-light\s+\.vset-head\s*\{[^}]*background:\s*var\(--role-n0\);/);

    // Crisp 8px buttons + 2-col OpenSubtitles credentials grid in media-online
    expect(mediaOnlineCss).toMatch(/\.media-online-actions\s+\.btn-pill-toggle\s*\{[^}]*border-radius:\s*8px;/);
    expect(mediaOnlineCss).toMatch(
      /\.media-online-creds\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);/
    );

    const { mediaOnlineHtml } = await import('../components/management/media-online.js');
    const host = document.createElement('div');
    host.innerHTML = String(
      mediaOnlineHtml({
        allowed: true,
        tmdb: { enabled: true, key_set: true },
        opensubtitles: { enabled: true, key_set: true, username: 'alex', password_set: true },
      })
    );
    const creds = host.querySelector('[data-service="opensubtitles"] .media-online-creds');
    expect(creds).not.toBeNull();
    expect(creds?.querySelector('[data-mo="username"]')).not.toBeNull();
    expect(creds?.querySelector('[data-mo="password"]')).not.toBeNull();
    expect(host.querySelector('[data-service="tmdb"] [data-mo="remove"]')?.classList.contains('is-danger-soft')).toBe(
      true
    );
  });

  it('18: spans #dlna-card full-width in Network Home, adds warning icon inside .dlna-warn, and uses 16px inline SVG headers', async () => {
    expect(mgmtCss).toMatch(/#network-services-grid\s+#dlna-card\s*\{\s*grid-column:\s*1\s*\/\s*-1;\s*\}/);
    expect(mgmtCss).toMatch(
      /#network-services-grid\s+\.nsv-row-3\s+\.nsv-ic\s*\{[^}]*width:\s*16px;[^}]*background:\s*none;/
    );

    const { draw } = await import('../components/management/dlna-card.js');
    const card = document.createElement('div');
    draw(card, { enabled: false, folders: [], suggested: [] });
    const warn = card.querySelector('.kb-note--warn.dlna-warn');
    expect(warn).not.toBeNull();
    expect(warn?.querySelector('svg.dlna-warn-ic')).not.toBeNull();

    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    expect(doc.getElementById('btn-refresh-network-topology')?.textContent).not.toContain('🔄');
    expect(doc.querySelector('#btn-refresh-network-topology use[href="#i-refresh"]')).not.toBeNull();
  });

  it('19: splits remote-access radio labels onto 2 lines, styles Family access as teal pill, and opens #ddns-fold on desktop', async () => {
    const { splitChoiceLabel, renderRemoteAccess } = await import('../components/remote-access.js');
    expect(splitChoiceLabel('Tailscale (free account with Google, Apple, Microsoft or GitHub)')).toEqual({
      title: 'Tailscale',
      sub: 'Free account with Google, Apple, Microsoft or GitHub',
    });
    expect(splitChoiceLabel('NetBird（免费账号，或自建服务器）')).toEqual({
      title: 'NetBird',
      sub: '免费账号，或自建服务器',
    });

    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/network/remote-access') return { state: 'Stopped', backend: 'tailscale' };
      if (url === '/api/network/remote-access/netbird') return null;
      if (url === '/api/network/ddns') return { enabled: false, provider: 'duckdns', hostname: '', token_set: false };
      return {};
    });

    const card = document.createElement('div');
    document.body.append(card);
    await renderRemoteAccess(card);
    const titles = Array.from(card.querySelectorAll('.remote-choice-title')).map((n) => n.textContent);
    const subs = Array.from(card.querySelectorAll('.remote-choice-sub')).map((n) => n.textContent);
    expect(titles).toEqual(['Tailscale', 'My own Headscale server', 'NetBird']);
    expect(subs.length).toBe(3);
    const zvpn = card.querySelector('#btn-zero-vpn-wizard');
    expect(zvpn?.classList.contains('kb-pill--accent')).toBe(true);

    // Desktop auto-opens #ddns-fold while keeping <details id="ddns-fold"> intact
    const ddnsWrap = document.createElement('div');
    ddnsWrap.innerHTML =
      '<details class="away-fold" id="ddns-fold"><summary><span id="ddns-fold-line"></span></summary><div id="ddns-card"></div></details>';
    document.body.append(ddnsWrap);
    const { renderDdnsCard } = await import('../components/ddns-card.js');
    await renderDdnsCard(ddnsWrap.querySelector('#ddns-card'));
    expect(/** @type {HTMLDetailsElement} */ (ddnsWrap.querySelector('#ddns-fold')).open).toBe(true);
    expect(ddnsWrap.textContent).not.toContain('🏷️');
    expect(ddnsWrap.querySelector('#ddns-card use[href="#i-globe"]')).not.toBeNull();

    // #pl-card uses crisp inline globe SVG instead of raw emoji
    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    expect(doc.getElementById('pl-card')?.textContent).not.toContain('🌍');
    expect(doc.querySelector('#pl-card use[href="#i-globe"]')).not.toBeNull();
  });

  it('20: styles Security check pills, teal primary Set up CTA, soft danger admin button, and right-aligned outside-check switches', async () => {
    expect(mgmtCss).toMatch(
      /#sec-check\s+#sec-advisor-card\s*>\s*\.sec-row\s*>\s*\.sec-row-sm-bold-strong\s*\{\s*display:\s*none;\s*\}/
    );

    document.body.innerHTML = `<div id="sec-advisor-card">
      <div class="sec-row"><span id="sec-advisor-score-badge"></span></div>
      <div id="sec-advisor-items"></div>
    </div>`;
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/security-posture') {
        return {
          checks: [
            {
              id: 'admin_mfa',
              name: 'Two-step sign-in',
              passed: false,
              penalty: 20,
              severity: 'critical',
              details: 'No admin uses 2FA',
            },
            { id: 'https_transport', name: 'HTTPS', passed: false, penalty: 0, severity: 'low', details: 'Plain HTTP' },
            { id: 'ok_check', name: 'Firewall', passed: true, penalty: 0, details: 'On' },
          ],
        };
      }
      if (url === '/api/security/outside-checks') {
        return {
          checks: [
            { name: 'leaked_passwords', enabled: false },
            { name: 'internet_speed', enabled: true },
          ],
        };
      }
      return {};
    });

    const { fetchAndRenderSecurityPosture } = await import('../components/management/security.js');
    await fetchAndRenderSecurityPosture();

    const lookRow = document.querySelector('.sec-advisor-item[data-state="look"]');
    const tipRow = document.querySelector('.sec-advisor-item[data-state="tip"]');
    expect(lookRow?.querySelector('.sec-advisor-status-badge')?.classList.contains('kb-pill--danger')).toBe(true);
    expect(lookRow?.querySelector('.sec-advisor-action-pill')?.classList.contains('is-primary')).toBe(true);
    expect(tipRow?.querySelector('.sec-advisor-status-badge')?.classList.contains('kb-pill--muted')).toBe(true);
    expect(tipRow?.querySelector('.sec-advisor-action-pill')?.classList.contains('is-primary')).toBe(false);

    const { renderOutsideChecks } = await import('../components/management/outside-checks.js');
    await renderOutsideChecks();
    const ocList = document.querySelector('#sec-outside-checks .kb-group-card');
    expect(ocList).not.toBeNull();
    const ocRows = ocList?.querySelectorAll('.sec-oc-row.kb-switch-inline');
    expect(ocRows?.length).toBe(2);
    expect(ocRows?.[0].lastElementChild?.classList.contains('sth-switch')).toBe(true);

    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    expect(doc.getElementById('btn-disable-default-admin')?.classList.contains('is-danger-soft')).toBe(true);
  });

  it('21: adds muted subtitle under Enable this channel and uses › chevron instead of -> in Discord hint across all 5 locales', async () => {
    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    const modal = doc.getElementById('modal-notification-channel');
    expect(modal?.querySelector('.ntf-enable-row.kb-switch-inline')).not.toBeNull();
    expect(modal?.querySelector('.ntf-enable-sub[data-i18n="ntf.enable_channel_sub"]')).not.toBeNull();

    for (const lang of ['en', 'de', 'fr', 'es', 'zh']) {
      const mod = await import(`../locales/${lang}.js`);
      expect(mod.default['ntf.enable_channel_sub']).toBeTruthy();
      expect(mod.default['ntf.discord_hint']).not.toContain('->');
    }
  });

  it('22: removes UPS double outer box, moves Needs-a-look chevrons to right, and cleans permission copy across all 5 locales', async () => {
    expect(mgmtCss).toMatch(
      /#mgmt-sec-ups\s+\.ups-power-flow-container\s*\{[^}]*background:\s*transparent;[^}]*border:\s*0;/
    );
    expect(mgmtCss).toMatch(/#mgmt-sec-ups\s+#ups-status-line\s*\{[^}]*border-left-width:\s*1px;/);
    expect(mgmtCss).toMatch(
      /\.pw-when\s+summary::after,\s*\n#mgmt-sec-ups\s+#ups-status-line\s+\.pw-back\s+summary::after\s*\{[^}]*margin-inline-start:\s*auto;/
    );

    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    const permText = doc.getElementById('ups-permission-msg')?.textContent || '';
    expect(permText).not.toContain('device_cgroup_rules');
    expect(permText).not.toContain('privileged: true');

    for (const lang of ['en', 'de', 'fr', 'es', 'zh']) {
      const mod = await import(`../locales/${lang}.js`);
      const locText = mod.default['mgmt.ups_perm_desc'] || '';
      expect(locText).toBeTruthy();
      expect(locText).not.toContain('device_cgroup_rules');
      expect(locText).not.toContain('privileged: true');
    }
  });

  it('23: right-aligns Help improve Kiboto switches via .kb-switch-inline, fixes About icon, and adds green dot + teal Updates ›', async () => {
    const { renderHealthSignal } = await import('../components/management/health-signal.js');
    const card = document.createElement('div');
    renderHealthSignal(card, {
      available: true,
      enabled: true,
      details: false,
      preview: { ok: 1 },
      preview_details: {},
    });
    const rows = card.querySelectorAll('label.kb-switch-inline.hs-switch-row');
    expect(rows.length).toBe(2);
    expect(rows[0].lastElementChild?.id).toBe('health-signal-switch');
    expect(rows[1].lastElementChild?.id).toBe('health-signal-details');

    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    const logo = doc.querySelector('#mgmt-pane-about .ab-logo');
    expect(logo?.textContent?.trim()).not.toBe('⚡');
    expect(logo?.querySelector('use[href="#i-chip"]')).not.toBeNull();

    expect(mgmtCss).toMatch(/#mgmt-pane-about\s+\.about-upd-dot\s*\{[^}]*background:\s*var\(--kb-text-ok\);/);
    expect(mgmtCss).toMatch(/#mgmt-pane-about\s+\.about-upd-go\s*\{\s*color:\s*var\(--kb-text-accent\);\s*\}/);
    expect(mgmtCss).not.toMatch(/#health-signal-card\s+\.hs-switch-desc\s*\{[^}]*-webkit-line-clamp/);
    expect(lightCss).toMatch(
      /body\.theme-light\s+#mgmt-pane-security\s+\.sec-advisor-action-pill\.is-primary\s*\{[^}]*color:\s*var\(--role-on-primary\);/
    );
  });

  it('24: places Restart & Shut down side-by-side, structures Setup & guides as 2 .kb-group-row items, and keeps sidebar items unclipped', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      reboot: { ok: true },
      shutdown: { ok: true },
      kiboto: { ok: false },
      machines: 0,
    });
    const mount = document.createElement('section');
    mount.id = 'power-switch';
    document.body.append(mount);
    const { renderPowerSwitch } = await import('../components/management/power-switch.js');
    await renderPowerSwitch(mount);
    const acts = mount.querySelector('.pws-actions');
    expect(acts).not.toBeNull();
    expect(acts?.querySelector('[data-power-action="reboot"]')).not.toBeNull();
    expect(acts?.querySelector('[data-power-action="shutdown"]')?.classList.contains('is-danger-soft')).toBe(true);
    expect(mgmtCss).toMatch(/#mgmt-pane-sys-power\s+#power-switch\s+\.pws-actions\s*\{[^}]*display:\s*flex;/);

    const doc = new DOMParser().parseFromString(mgmtHtml, 'text/html');
    const setupRows = doc.querySelectorAll('#mgmt-pane-sys-power .sys-setup-card .kb-group-card > .kb-group-row');
    expect(setupRows.length).toBe(3);
    expect(setupRows[0].querySelector('#btn-launch-setup-wizard')).not.toBeNull();
    expect(setupRows[1].querySelector('#btn-open-getting-started')).not.toBeNull();
    expect(setupRows[2].hasAttribute('data-machine-only')).toBe(true);
    expect(setupRows[2].querySelector('#btn-open-reset-settings')).not.toBeNull();

    expect(mgmtCss).not.toMatch(/\.mgmt-sidebar-page\s+\.mgmt-sidebar-text\s*\{[^}]*text-overflow:\s*ellipsis;/);
  });

  it('24: sizes restart and shutdown explanations to their text in stacked action groups', () => {
    expect(mgmtCss).toMatch(/#mgmt-pane-sys-power\s+#power-switch\s+\.pwc-item\s+\.pwc-line\s*\{[^}]*flex:\s*none;/);
  });

  it('25: puts Diagnostics subtitle in body, uses 2-col 2x2 grid, green dot banner, and 2-button sticky footer', async () => {
    const doc = new DOMParser().parseFromString(diagHtml, 'text/html');
    expect(doc.querySelector('#diagnostics-preview-header .kb-dialog-sub')).toBeNull();
    expect(doc.querySelector('.kb-sheet-body > p.dgp-intro[data-i18n="diagnostics.modal_desc"]')).not.toBeNull();
    const footBtns = doc.querySelectorAll('.kb-sheet-foot > button');
    expect(Array.from(footBtns).map((b) => b.id)).toEqual(['btn-diag-preview-copy', 'btn-diag-preview-download']);
    expect(sheetCss).toMatch(
      /#diagnostics-preview-modal-overlay\s+\.dgp-x-3\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);/
    );

    document.body.innerHTML = diagHtml;
    const { openDiagnosticsPreviewModal } = await import('../components/management/system.js');
    openDiagnosticsPreviewModal({
      executive_status: 'HEALTHY',
      platform: 'Linux 6.12 LTS',
      support_markdown: '# OK',
      memory: { pct: 24, used_gb: 4, total_gb: 16 },
      storage: { pools_count: 1, disks_count: 5, standby_count: 2 },
      docker: { running: 3, total: 3, restarting: 0, dead: 0 },
      vms: { active_vm_count: 1, total_vm_count: 1 },
    });
    expect(document.querySelector('#diagnostics-preview-banner .dgp-status-dot')).not.toBeNull();
    expect(document.querySelectorAll('#diagnostics-preview-grid > .syj-box').length).toBe(4);
  });

  it('26: removes stray floppy SVG inside Save preset button in fan-presets.html', () => {
    const doc = new DOMParser().parseFromString(fanHtml, 'text/html');
    const saveBtn = doc.getElementById('fan-preset-submit-btn');
    expect(saveBtn?.querySelector('svg')).toBeNull();
    expect(saveBtn?.textContent?.trim()).toBe('Save preset');
    expect(doc.querySelector('#fan-preset-modal-header use[href="#i-sliders"]')).not.toBeNull();
  });
});
