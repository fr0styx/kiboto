/**
 * polish-b: the rest of the SettingsPhone board (the account as one row, Needs a look as a sideways
 * row of cards, the groups as cards of rows in the sidebar's clusters) and the SettingsMap board's
 * page names.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';
import { signIn, OWNER } from './helpers/signed-in.js';
import { SIDE_SCROLLERS } from '../side-scroll.js';
import { drawRows, drawTiles, forgetLines, paintAccount, renderHome } from '../components/management/settings-home.js';
import en from '../locales/en.js';

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const CSS = readFileSync(resolve(__dirname, '../styles/60-mgmt-window.css'), 'utf8');
const SAM = { ...OWNER, display_name: 'Sam', role_id: 'superadmin', mfa_enabled: true, scopes: ['*'] };

function realHub() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(
    /** @type {Element} */ (doc.querySelector('.mgmt-sidebar-nav')),
    /** @type {Element} */ (doc.getElementById('management-hub-view'))
  );
}
const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));

beforeEach(() => {
  realHub();
  signIn(SAM);
});
afterEach(() => {
  forgetLines();
  vi.restoreAllMocks();
  delete window.openManagementSection;
});

describe('the phone’s Overview (SettingsPhone)', () => {
  it('the account is one row with the picture, the name and what it opens; it opens My account', async () => {
    const me = byId('mgmt-home-me');
    expect(me.hidden).toBe(true); // until someone is signed in
    expect(me.textContent).toContain('Your account, look, language');
    expect(paintAccount(document, SAM)).toBe(true);
    expect(me.hidden).toBe(false);
    expect(me.querySelector('.mgmt-home-row-name')?.textContent).toBe('Sam');
    expect(me.querySelector('.mgmt-home-avatar')?.textContent).toBe('S');
    expect(me.closest('#mgmt-home-account')).toBeNull(); // the desktop's card keeps its own buttons
    paintAccount(document, null);
    expect(me.hidden).toBe(true);
    vi.spyOn(api, 'get').mockResolvedValue({});
    const open = vi.fn();
    window.openManagementSection = open;
    await renderHome(document, {});
    byId('mgmt-home-me').click();
    expect(open).toHaveBeenLastCalledWith('settings/you/account');
  });

  it('draws the groups in the sidebar’s clusters, one set each, every row once', () => {
    drawRows();
    const sets = [...document.querySelectorAll('#mgmt-home-rows > .mgmt-home-set')].map((s) => [
      /** @type {HTMLElement} */ (s).dataset.homeSet,
      [...s.querySelectorAll('.mgmt-home-row')].map((r) => /** @type {HTMLElement} */ (r).dataset.homeGroup),
    ]);
    expect(sets).toEqual([
      ['you', ['you']],
      ['people', ['people', 'storage', 'folders', 'backup', 'apps']],
      ['network', ['network', 'away', 'security', 'notifications']],
      ['hardware', ['hardware', 'system']],
    ]);
    expect(document.querySelectorAll('#mgmt-home-rows > .mgmt-home-row')).toHaveLength(0);
  });

  it('a tile’s button keeps its words in a part of its own, also when they change', async () => {
    drawTiles();
    const words = () => byId('mgmt-home-drives-act').querySelector('.mgmt-home-act-tx')?.textContent;
    expect(words()).toBe('Open Drive health');
    vi.spyOn(api, 'get').mockResolvedValue({});
    await renderHome(document, { summary: { items: [{ kind: 'drive_failing' }] } });
    expect(words()).toBe('Open Drive health');
    expect(byId('mgmt-home-drives-act').children).toHaveLength(1);
  });

  it('Needs a look scrolls sideways on a phone and says there is more; each card is its button', () => {
    expect(byId('mgmt-home-tiles').matches(SIDE_SCROLLERS)).toBe(true);
    expect(CSS).toMatch(/body\.phone-shell \.mgmt-home-tiles \{ display: flex;[^}]*overflow-x: auto/);
    expect(CSS).toMatch(/body\.phone-shell \.mgmt-home-act \{ position: absolute; inset: 0;/);
    expect(CSS).toMatch(/body\.phone-shell \.mgmt-home-set \{ display: flex;/);
    expect(CSS).toMatch(/\.mgmt-home-set \{ display: contents; \}/); // the desktop's grid of cards stays
  });
});

describe('the pages the SettingsMap board renames', () => {
  const page = (addr) =>
    document.querySelector(`[data-settings-page="${addr}"] .mgmt-sidebar-text`)?.textContent?.trim();

  it('names them as the board does, in the sidebar and in the locale', () => {
    expect(page('security/keys')).toBe('Keys for apps and scripts');
    expect(page('hardware/power')).toBe('UPS and power use');
    expect(page('system/about')).toBe('About and name');
    expect(page('system/boot')).toBe('Start from before an update');
    expect(page('system/restart')).toBe('Restart, shut down, start over');
    for (const [k, v] of [
      ['setb.page_keys', 'Keys for apps and scripts'],
      ['setb.page_power', 'UPS and power use'],
      ['mgmt.subtab_about', 'About and name'],
      ['setb.page_boot', 'Start from before an update'],
      ['setb.page_restart', 'Restart, shut down, start over'],
    ])
      expect(en[k], k).toBe(v);
    expect(en['mgmt.sidebar_ups']).toBe('Power'); // the Power app keeps its name elsewhere
  });
});
