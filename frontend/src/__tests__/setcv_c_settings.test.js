/**
 * setcv-c: Settings part 3 as the boards draw it. Rename… on About and name (administrators only,
 * through the NAS-name path: an invalid name or the same name is never sent), the About page's
 * identity line, update line, tiles and other column, the Look page's summary and its glance at
 * Language and time, the wallpaper groups' new names on their old ids, and Away from home's
 * connected line and Dynamic DNS row.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';
import { setLanguage } from '../i18n.js';
import { signIn, OWNER } from './helpers/signed-in.js';

const rename = await import('../components/management/rename-nas.js');
const pages = await import('../components/management/settings-pages.js');
const { fetchAndRenderSystemAbout } = await import('../components/management/system.js');
const { drawPageOf } = await import('../components/management/settings-nav.js');
const { connectedLine } = await import('../components/remote-access.js');
const { renewsText } = await import('../components/management/network.js');
const { foldLine } = await import('../components/ddns-card.js');

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const FAMILY = { username: 'den', role_id: 'share_user', scopes: ['shares:read', 'system:view'] };
const flush = () => new Promise((r) => setTimeout(r, 0));
const NAS = { enabled: true, name: 'kiboto-home', address: 'kiboto-home.local' };
const ABOUT = { version: '2.1.4', tag: 'v2.1.4', edition: 'os' };

function about() {
  document.body.innerHTML = `<div id="management-window"><div id="mgmt-pane-about"><div class="mgmt-detail-body">
    <div id="machine-card" hidden></div>
    <div class="drawer-card ab-box"><div class="ab-row"><div id="about-server-name">Kiboto at home</div></div>
      <details class="ab-tech" open><summary>Technical details</summary><div>
        <div><div>Drive bays</div><div id="about-chassis-model">6 bays</div></div>
        <div><div>Running for</div><div id="about-system-uptime">12 days</div></div>
        <div><div>Processor</div><div id="mgmt-generic-cpu">4 cores</div></div>
        <div><div>BIOS</div><div id="mgmt-bios-ver">1.0</div></div>
        <div><div>Graphics</div><div id="mgmt-gpu-line">—</div></div>
        <div id="about-secure-boot-box" hidden><div>Secure Boot</div><div id="about-secure-boot"></div></div>
      </div></details></div>
    <div id="updates-card"></div><div id="health-signal-card"></div>
  </div></div></div>`;
}

function answers(map) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url in map) return map[url];
    throw new Error('not here');
  });
}

beforeEach(() => signIn(OWNER));
afterEach(async () => {
  vi.restoreAllMocks();
  document.getElementById('nas-rename-dialog')?.remove();
  await setLanguage('en');
});

describe('Rename… checks the name before anything is sent', () => {
  it('cleans the name as the server keeps it', () => {
    expect(rename.cleanName('  Home-NAS.local ')).toBe('home-nas');
  });

  it('refuses an invalid name and the same name; a new valid name passes', () => {
    for (const bad of ['-home', 'home-', 'a b', 'home_nas', 'x'.repeat(64), '', 'héim'])
      expect(rename.renameProblem(bad, 'kiboto')).toMatch(/letters, digits and dashes/);
    expect(rename.renameProblem('Kiboto.local', 'kiboto')).toBe('That is already its name.');
    expect(rename.renameProblem('family-nas', 'kiboto')).toBe('');
  });

  it('an invalid or unchanged name is not sent; a valid one is, and the sheet says what changes', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({ name: 'family-nas', address: 'family-nas.local' });
    const done = vi.fn();
    const dlg = rename.openRenameNas('kiboto', { done });
    const field = /** @type {HTMLInputElement} */ (dlg.querySelector('#nas-rename-name'));
    const form = /** @type {HTMLFormElement} */ (dlg.querySelector('#nas-rename-form'));
    const said = () => dlg.querySelector('#nas-rename-msg')?.textContent;
    expect(dlg.querySelector('#nas-rename-what')?.textContent).toContain('kiboto.local');
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(said()).toBe('That is already its name.');
    field.value = 'bad name';
    field.dispatchEvent(new Event('input'));
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(said()).toMatch(/letters, digits and dashes/);
    expect(put).not.toHaveBeenCalled();
    field.value = 'Family-NAS';
    field.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#nas-rename-what')?.textContent).toContain('kiboto.local becomes family-nas.local');
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(put).toHaveBeenCalledWith('/api/network/nas-name', { name: 'family-nas' });
    expect(done).toHaveBeenCalledWith({ name: 'family-nas', address: 'family-nas.local' });
    expect(document.getElementById('nas-rename-dialog')).toBeNull();
  });

  it("the server's refusal is shown in the sheet and the sheet stays", async () => {
    vi.spyOn(api, 'put').mockRejectedValue(new Error('Use letters, digits and dashes'));
    const dlg = rename.openRenameNas('kiboto');
    /** @type {HTMLInputElement} */ (dlg.querySelector('#nas-rename-name')).value = 'other';
    dlg.querySelector('#nas-rename-form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    await flush();
    expect(dlg.querySelector('#nas-rename-msg')?.textContent).toBe('Use letters, digits and dashes');
    expect(/** @type {HTMLButtonElement} */ (dlg.querySelector('#nas-rename-go')).disabled).toBe(false);
    dlg.querySelector('#nas-rename-cancel')?.dispatchEvent(new Event('click'));
    expect(document.getElementById('nas-rename-dialog')).toBeNull();
  });
});

describe('About and name (SettingsSystem)', () => {
  it('draws the identity line, the update line, the tiles and the other column once', async () => {
    about();
    answers({
      '/api/network/nas-name': NAS,
      '/api/system/about': ABOUT,
      '/api/system/update-watch': { channel: 'stable', available: false, last_check: 0 },
      '/api/system/updates?channel=stable': { update_available: true, latest_version: '2.1.5' },
    });
    await fetchAndRenderSystemAbout();
    await pages.drawPage('system/about');
    await pages.drawPage('system/about'); // a second visit draws nothing twice
    expect(document.querySelectorAll('.about-head')).toHaveLength(1);
    expect(document.getElementById('about-id-line')?.textContent).toBe('kiboto-home.local · Kiboto OS v2.1.4');
    expect(document.getElementById('about-upd')?.hidden).toBe(false);
    expect(document.getElementById('about-upd-text')?.textContent).toBe('Version 2.1.5 is ready');
    const tiles = document.getElementById('about-tiles');
    expect(tiles?.querySelector('#mgmt-generic-cpu')).not.toBeNull();
    expect(tiles?.querySelector('#about-mem')).not.toBeNull();
    expect(tiles?.querySelector('#mgmt-bios-ver')).toBeNull(); // stays in Technical details
    expect(document.querySelector('details.ab-tech')?.hasAttribute('open')).toBe(false);
    const side = document.getElementById('about-side');
    expect(side?.querySelector('#health-signal-card')).not.toBeNull();
    expect(side?.querySelector('[data-open-page="settings/system/restart"]')).not.toBeNull();
    expect(document.getElementById('about-rename')?.hidden).toBe(false);
  });

  it('Rename… opens the sheet with the name the NAS has', async () => {
    about();
    answers({ '/api/network/nas-name': NAS, '/api/system/about': ABOUT });
    await pages.drawPage('system/about');
    document.getElementById('about-rename')?.click();
    await vi.waitFor(() => expect(document.getElementById('nas-rename-dialog')).not.toBeNull());
    expect(/** @type {HTMLInputElement} */ (document.getElementById('nas-rename-name')).value).toBe('kiboto-home');
  });

  it('someone who is not an administrator gets no Rename… and no update line', async () => {
    signIn(FAMILY);
    about();
    answers({
      '/api/network/nas-name': NAS,
      '/api/system/about': ABOUT,
      '/api/system/update-watch': { available: false },
    });
    await pages.drawPage('system/about');
    expect(document.getElementById('about-rename')?.hidden).toBe(true);
    expect(document.getElementById('about-upd')?.hidden).toBe(true);
  });

  it('follows the actual Updates check, even when the daily record disagrees', async () => {
    about();
    const response = {
      '/api/system/update-watch': { channel: 'stable', available: true, latest: 'old' },
      '/api/system/about': ABOUT,
    };
    answers(response);
    await pages.drawPage('system/about');
    const line = document.getElementById('about-upd');
    const dot = line.querySelector('.about-upd-dot');
    const text = () => document.getElementById('about-upd-text').textContent;
    expect(text()).toBe('Not checked yet');
    expect(dot.hidden).toBe(true);
    await fetchAndRenderSystemAbout();
    expect(text()).toBe('Unable to check for updates');
    expect(dot.hidden).toBe(true);
    for (const [data, words, ready, hidden] of [
      [{ update_available: false, error: 'release_unavailable' }, 'Could not check for updates', false, true],
      [{ update_available: true, digest_checked: true }, 'Could not check for updates', false, true],
      [{ update_available: false, update_basis: 'staged', rollout_at: 100 }, 'Stable release pending', false, true],
      [{ update_available: true, latest_version: '3.0.0' }, 'Version 3.0.0 is ready', true, false],
      [{ update_available: false, channel: 'stable' }, 'Kiboto is up to date', false, false],
    ]) {
      response['/api/system/updates?channel=stable'] = data;
      await fetchAndRenderSystemAbout();
      expect(text()).toBe(words);
      expect(line.classList.contains('is-ready')).toBe(ready);
      expect(dot.hidden).toBe(hidden);
    }
  });

  it('memory and update words', () => {
    expect(pages.memoryWords({ total_gb: 15.6, used_gb: 6.4, pct: 41 })).toBe('16 GB · 41% in use');
    expect(pages.memoryWords(null)).toBe('—');
    expect(pages.updateWords({ available: false, last_check: 0 })).toBe('Not checked yet');
    expect(pages.updateWords({ update_available: false, channel: 'edge' })).toBe('Kiboto is up to date with main');
    expect(pages.updateWords({ update_available: false, channel: 'preview' })).toBe(
      'Kiboto is up to date with Preview'
    );
    expect(pages.idLine(null, { version: '2.1.4', edition: 'companion' })).toBe('Kiboto v2.1.4');
  });
});

describe('Look (SettingsLook)', () => {
  it('sums the look up and shows Language and time at a glance', () => {
    document.body.innerHTML = `<div id="management-window"><div id="mgmt-sec-wallpaper">
      <span id="desktop-theme-active-badge">Dark · Lagoon</span>
      <button class="effects-style active"><span class="effects-style-name">Glass</span></button>
      <button class="window-radius-btn active">Rounded</button>
      <span id="look-sum"></span><dd id="look-next-lang"></dd><dd id="look-next-clock"></dd><dd id="look-next-zone"></dd>
      <select id="mgmt-lang-select"><option value="en">English</option></select></div></div>`;
    pages.drawPage('you/look');
    expect(document.getElementById('look-sum')?.textContent).toBe('Dark · Lagoon · Glass · Rounded');
    expect(document.getElementById('look-next-lang')?.textContent).toBe('English');
    expect(document.getElementById('look-next-zone')?.textContent).not.toBe('');
    expect(pages.clockWords({ hour12: false })).toBe('24-hour');
    expect(pages.clockWords({ hour12: true })).toBe('12-hour');
    expect(pages.clockWords({}, 'en-US')).toBe('12-hour');
  });

  it('the page is named on the window, and only drawn pages load the drawing', () => {
    document.body.innerHTML = '<div id="management-window"></div>';
    expect(drawPageOf('system/time')).toBe(false);
    expect(document.getElementById('management-window')?.dataset.settingsAt).toBe('system/time');
    expect(drawPageOf('away/away')).toBe(true);
  });

  it('the wallpaper groups are called Neon and Black; their stored ids stay', async () => {
    expect(MW).toMatch(/data-cat="cyber" data-i18n="mw.cyberpunk">Neon</);
    expect(MW).toMatch(/data-cat="oled" data-i18n="setcv.wp_black">Black</);
    const en = (await import('../locales/en.js')).default;
    expect(en['mw.cyberpunk']).toBe('Neon');
    await setLanguage('de');
    const de = (await import('../locales/de.js')).default;
    expect(de['setcv.wp_black']).toBe('Schwarz');
  });

  it('every id the Look controls bind to is still there, once', () => {
    for (const id of [
      'theme-reset-all-btn',
      'look-true-black',
      'look-wallpaper-accent',
      'desktop-theme-reset-accent-btn',
      'desktop-custom-color-picker',
      'theme-export-btn',
      'theme-import-btn',
      'theme-import-file',
      'extract-palette-btn',
      'wallpaper-upload',
      'wallpaper-dim-slider',
      'wallpaper-blur-slider',
      'glass-blur-slider',
      'window-glow-toggle',
      'glass-reset-btn',
      'look-tint',
      'wallpaper-gallery-grid',
    ])
      expect(MW.split(`id="${id}"`).length - 1, id).toBe(1);
  });
});

describe('Away from home (SettingsAway)', () => {
  it('the connected line, its renewal date and the Dynamic DNS row', () => {
    expect(connectedLine({ name: 'kiboto-home.tail0c3a.ts.net' }, 'sign-in renews 3 Mar 2027')).toBe(
      'As kiboto-home · nothing opened on your router · sign-in renews 3 Mar 2027'
    );
    expect(renewsText({ key_expiry: '2027-03-03T10:00:00Z', key_expiry_days: 79 })).toMatch(/^sign-in renews /);
    expect(renewsText({ key_expiry_days: null })).toBe('');
    document.body.innerHTML = '<span id="ddns-fold-line"></span>';
    foldLine({ enabled: false });
    expect(document.getElementById('ddns-fold-line')?.textContent).toBe('Dynamic DNS · Off');
  });

  it('Dynamic DNS sits under Away from home, folded; the devices show', () => {
    const away = MW.slice(MW.indexOf('id="mgmt-sec-away"'), MW.indexOf('id="mgmt-sec-hardware"'));
    expect(away).toContain('<details class="away-fold" id="ddns-fold">');
    expect(away).toContain('id="ddns-card"');
    expect(away).toContain('<div class="network-card wgd-x" id="tailscale-peers-card">');
  });
});
