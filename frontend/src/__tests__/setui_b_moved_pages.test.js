/**
 * setui-b: pages moved into their group. Storage › Drive care holds drive sleep, the monthly check,
 * old files to slower drives and the recovery key; System has its own pages for This machine's
 * parts, your own scripts and Restart; each card is drawn when its page opens, and lives in one place.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const drawn = vi.hoisted(() => []);
vi.mock('../components/drive-sleep-card.js', () => ({ renderDriveSleepCard: () => drawn.push('sleep') }));
vi.mock('../components/tiering-card.js', () => ({ renderTieringCard: () => drawn.push('tiering') }));
vi.mock('../components/recovery-key-card.js', () => ({ renderRecoveryKeyCard: () => drawn.push('rkey') }));
vi.mock('../components/management/protection.js', () => ({ renderScrubCard: () => drawn.push('scrub') }));
vi.mock('../components/management/storage-home.js', () => ({ renderStorageHome: () => drawn.push('storage') }));
vi.mock('../components/management/machine-card.js', () => ({ renderMachineCard: () => drawn.push('machine') }));
vi.mock('../components/management/scripts-card.js', () => ({ renderScriptsCard: () => drawn.push('scripts') }));
vi.mock('../components/management/power-switch.js', () => ({
  renderPowerSwitch: (el) => drawn.push(`power:${el?.id}`),
}));
const wizard = vi.hoisted(() => vi.fn());
vi.mock('../components/setup-wizard-gate.js', () => ({ openSetupWizard: wizard }));

const { loadMovedPage, wireSetupAgain } = await import('../components/management/moved-pages.js');
const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('pages moved into their group (setui-b)', () => {
  beforeEach(() => {
    drawn.length = 0;
    document.body.innerHTML = '<div id="power-switch"></div><button id="btn-launch-setup-wizard"></button>';
  });

  it('Drive care draws slower drives and the recovery key; Storage’s own page drive sleep and the monthly check (setcv-a)', async () => {
    expect(loadMovedPage('mgmt-pane-storage-care')).toBe(true);
    await flush();
    expect(drawn.sort()).toEqual(['rkey', 'tiering']);
    drawn.length = 0;
    expect(loadMovedPage('mgmt-pane-storage-home')).toBe(true);
    await flush();
    expect(drawn.sort()).toEqual(['scrub', 'sleep', 'storage']);
  });

  it('System’s pages draw This machine’s parts, the scripts and the restart switch', async () => {
    for (const p of ['mgmt-pane-sys-time', 'mgmt-pane-sys-boot', 'mgmt-pane-sys-diag'])
      expect(loadMovedPage(p)).toBe(true);
    await flush();
    expect(drawn).toEqual(['machine', 'machine', 'machine']);
    drawn.length = 0;
    loadMovedPage('mgmt-pane-sys-services');
    loadMovedPage('mgmt-pane-sys-power');
    await flush();
    expect(drawn.sort()).toEqual(['machine', 'power:power-switch', 'scripts']);
    expect(loadMovedPage('mgmt-pane-network')).toBe(false); // other pages load as before
  });

  it('"Run the first setup again" opens the wizard, wired once', async () => {
    expect(wireSetupAgain()).toBe(true);
    expect(wireSetupAgain()).toBe(false);
    document.getElementById('btn-launch-setup-wizard')?.click();
    await flush();
    expect(wizard).toHaveBeenCalledWith(null, true);
    document.body.innerHTML = '';
    expect(wireSetupAgain()).toBe(false);
  });

  it('each moved card is in one place, inside the page that draws it', () => {
    const d = new DOMParser().parseFromString(MW, 'text/html');
    const home = {
      'drive-sleep-card': 'mgmt-pane-storage-home',
      'storage-scrub-card': 'mgmt-pane-storage-home',
      'tiering-card': 'mgmt-pane-storage-care',
      'recovery-key-card': 'mgmt-pane-storage-care',
      'sec-scripts': 'mgmt-pane-sys-services',
      'power-switch': 'mgmt-pane-sys-power',
      'btn-launch-setup-wizard': 'mgmt-pane-sys-power',
      'iscsi-card': 'mgmt-pane-storage-shares',
      'kept-copies-mount': 'mgmt-pane-backups',
    };
    for (const [id, pane] of Object.entries(home)) {
      expect(MW.split(`id="${id}"`).length, id).toBe(2);
      expect(d.getElementById(id)?.closest('.mgmt-tab-pane')?.id, id).toBe(pane);
    }
    // the new pages are in the sidebar, under their group
    for (const [page, group] of [
      ['storage/care', 'storage'],
      ['system/time', 'system'],
      ['system/boot', 'system'],
      ['system/services', 'system'],
      ['system/diagnostics', 'system'],
      ['system/restart', 'system'],
    ])
      expect(d.querySelector(`#mgmt-pages-${group} [data-settings-page="${page}"]`), page).not.toBeNull();
  });
});
