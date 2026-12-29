// The pages only a machine set up for Kiboto has (CPU power mode, Start from before an update...) are in the
// Settings menu as soon as Settings opens. They came only after another page had asked about the machine.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const asked = vi.hoisted(() => /** @type {string[]} */ ([]));
const said = vi.hoisted(() => ({ managed: true }));
vi.mock('../api.js', () => ({
  api: {
    get: async (/** @type {string} */ url) => {
      asked.push(url);
      return { managed: said.managed };
    },
  },
}));
const who = vi.hoisted(() => ({ may: true }));
vi.mock('../route-access.js', async (real) => ({
  .../** @type {object} */ (await real()),
  canOpen: () => who.may,
}));

const { showMachinePages } = await import('../components/management/machine-card.js');
const { settingsTarget, syncSettingsNav, wireSettingsNav } = await import('../components/management/settings-nav.js');

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const entry = (name) => /** @type {HTMLElement} */ (document.querySelector(`[data-settings-page="${name}"]`));
const ONLY = ['security/ssh', 'hardware/cpu', 'system/boot', 'system/disk', 'system/services', 'system/diagnostics'];

beforeEach(() => {
  asked.length = 0;
  said.managed = true;
  who.may = true;
  document.body.className = 'phone-shell';
  document.body.innerHTML = MW;
});

describe('the pages only a Kiboto OS machine has', () => {
  it('are in the menu once Settings is open, with no other page opened first', async () => {
    for (const name of ONLY) expect(entry(name).hidden, name).toBe(true);
    await showMachinePages();
    for (const name of ONLY) expect(entry(name).hidden, name).toBe(false);
  });

  it('stay away in a container, and are not asked for by a person who may not open them', async () => {
    who.may = false;
    await showMachinePages();
    expect(asked).toEqual([]);
    who.may = true;
    said.managed = false;
    await showMachinePages();
    for (const name of ONLY) expect(entry(name).hidden, name).toBe(true);
  });

  it('go back to the Overview only from one of them: the front panel stays open', async () => {
    const back = vi.fn();
    document.querySelector('[data-mgmt-target="management-hub-view"]')?.addEventListener('click', back);
    said.managed = false;
    const open = (name) => {
      document.querySelectorAll('.mgmt-sidebar-item.active').forEach((e) => e.classList.remove('active'));
      const item = entry(name);
      item.classList.add('active');
      item.setAttribute('data-not-here', ''); // both have the mark now
    };
    open('hardware/front');
    await showMachinePages();
    expect(back).not.toHaveBeenCalled();
    open('system/boot');
    await showMachinePages();
    expect(back).toHaveBeenCalled();
  });

  it('Services and logs is its own page here, and still Scheduled tasks on every other machine', async () => {
    const at = () => settingsTarget('settings/system/services')?.pane;
    expect(at()).toBe('mgmt-pane-sys-svclog'); // the machine has not said yet: it may be the right one
    await showMachinePages();
    expect(at()).toBe('mgmt-pane-sys-svclog');
    said.managed = false;
    await showMachinePages();
    expect(at()).toBe('mgmt-pane-sys-services');
    expect(settingsTarget('settings/system/boot')?.pane).toBe('mgmt-pane-sys-boot');
  });

  it('an old address opened before the machine has said goes on to Scheduled tasks, not to the Overview', async () => {
    const back = vi.fn();
    const go = vi.fn();
    /** @type {any} */ (window).openManagementSection = go;
    document.querySelector('[data-mgmt-target="management-hub-view"]')?.addEventListener('click', back);
    document.querySelectorAll('.mgmt-sidebar-item.active').forEach((e) => e.classList.remove('active'));
    entry('system/services').classList.add('active');
    await showMachinePages();
    expect(go).not.toHaveBeenCalled(); // Kiboto OS: it is the page asked for
    said.managed = false;
    await showMachinePages();
    expect(go).toHaveBeenCalledWith('settings/system/tasks');
    expect(back).not.toHaveBeenCalled();
    delete (/** @type {any} */ (window).openManagementSection);
  });

  it("join the phone's row of pages of the page that is open", async () => {
    wireSettingsNav();
    const time = entry('system/time');
    document.querySelectorAll('[aria-current]').forEach((e) => e.removeAttribute('aria-current'));
    time.setAttribute('aria-current', 'page');
    syncSettingsNav(time);
    const pills = () =>
      [...document.querySelectorAll('[data-phone-subpill]')].map((b) => b.getAttribute('data-phone-subpill'));
    expect(pills()).toContain('system/time');
    expect(pills()).not.toContain('system/boot');
    await showMachinePages();
    await vi.waitFor(() => expect(pills()).toContain('system/boot'));
  });

  it('are asked for when the Settings window is wired', () => {
    expect(readFileSync(resolve(__dirname, '../components/management.js'), 'utf8')).toContain('m.showMachinePages()');
  });
});
