// Settings: every menu entry opens on its own content (Night and schedules, CPU power mode, Graphics,
// Firewall and Remote shell opened the top of a longer page), and a card that moved to another page has
// its styles there (Date and time, Remote shell and the system services were plain text run together).
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { showPart } from '../components/management/settings-nav.js';
import { entryFor } from '../components/management/sidebar-current.js';
import { landOn, leaveCard } from '../components/management/land-on.js';

const read = (p) => readFileSync(resolve(__dirname, p), 'utf8');
const MW = read('../windows/management-window.html');
const page = (doc, name) => /** @type {HTMLElement} */ (doc.querySelector(`[data-settings-page="${name}"]`));

describe('every entry opens its own page', () => {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  const shown = (entry) => {
    showPart(entry, doc);
    return [...doc.querySelectorAll('.set-part')];
  };

  it.each([
    ['hardware/power', '#ups-power-flow-container', ['#power-schedule-card', '#machine-power-mount', '#hw-gpu-mount']],
    ['hardware/nights', '#power-schedule-card', ['#ups-power-flow-container', '#machine-power-mount', '#hw-gpu-mount']],
    ['hardware/nights', '#heat-shutdown-card', []],
    ['hardware/cpu', '#machine-power-mount', ['#ups-power-flow-container', '#power-schedule-card', '#hw-gpu-mount']],
    [
      'hardware/graphics',
      '#hw-gpu-mount',
      ['#ups-power-flow-container', '#power-schedule-card', '#machine-power-mount'],
    ],
    ['security/firewall', '#firewall-card', ['#machine-ssh-mount', '#sec-check']],
    ['security/ssh', '#machine-ssh-mount', ['#firewall-card', '#sec-check']],
    ['security/security', '#sec-check', ['#firewall-card', '#machine-ssh-mount']],
  ])('%s shows %s and nothing of its neighbours', (name, own, others) => {
    shown(page(doc, name));
    expect(doc.querySelector(own)?.closest('.set-part[hidden]'), own).toBeNull();
    for (const other of others) expect(doc.querySelector(other)?.closest('.set-part[hidden]'), other).not.toBeNull();
  });

  it('no two entries name the same page, and every page they name is there', () => {
    const seen = new Map();
    for (const item of doc.querySelectorAll('.mgmt-sidebar-item[data-settings-page]')) {
      const el = /** @type {HTMLElement} */ (item);
      const { mgmtTarget, mgmtPane, settingsPage } = el.dataset;
      const id = mgmtPane || mgmtTarget || '';
      if (!id || !mgmtTarget?.startsWith('mgmt-sec')) continue;
      if (mgmtPane) expect(doc.getElementById(mgmtPane), `${settingsPage} names ${mgmtPane}`).not.toBeNull();
      expect(seen.get(id), `${settingsPage} opens what ${seen.get(id)} opens`).toBeUndefined();
      seen.set(id, settingsPage);
    }
    expect(seen.size).toBeGreaterThan(30);
  });

  it('a page of Power or Security has a head of its own', () => {
    for (const id of ['pw-p-nights', 'pw-p-cpu', 'pw-p-gpu', 'sec-firewall', 'sec-ssh'])
      expect(
        doc.querySelector(`#${id} > .mgmt-card-intro .mgmt-card-intro-title`)?.textContent?.trim(),
        id
      ).toBeTruthy();
  });

  it('the head of Security check names only what is on it', () => {
    const page = /** @type {HTMLElement} */ (doc.getElementById('sec-check'));
    expect(page.querySelector('.mgmt-card-intro-desc')?.textContent).not.toMatch(/firewall|two-step/i);
    expect(page.querySelector('#firewall-card')).toBeNull();
  });

  it('Night and schedules has one card under the other, as drawn', () => {
    const cards = ['power-schedule-card', 'heat-shutdown-card'].map((id) => doc.getElementById(id));
    for (const card of cards) expect(card?.parentElement?.classList.contains('pw-auto')).toBe(true);
    expect(read('../styles/management-lazy.css')).toMatch(/\.pw-auto \{ display: flex; flex-direction: column;/);
  });

  it('a card of a page finds that page in the menu', () => {
    document.body.innerHTML = MW;
    expect(entryFor('mgmt-sec-ups', 'power-schedule-card')?.dataset.settingsPage).toBe('hardware/nights');
    expect(entryFor('mgmt-sec-ups', 'hw-gpu-mount')?.dataset.settingsPage).toBe('hardware/graphics');
    expect(entryFor('mgmt-sec-ups', null)?.dataset.settingsPage).toBe('hardware/power');
    expect(entryFor('mgmt-sec-system-group', 'firewall-card')?.dataset.settingsPage).toBe('security/firewall');
    document.body.innerHTML = '';
  });
});

describe('links from other apps open the page that holds the thing now', () => {
  /** Whether what a link opens is on the page the menu shows for it. */
  const lands = (address, id) => {
    const doc = new DOMParser().parseFromString(MW, 'text/html');
    showPart(page(doc, address), doc);
    const el = doc.getElementById(id);
    return Boolean(el && !el.closest('.set-part[hidden]'));
  };

  it("Dynamic DNS's Firewall settings opens the firewall's page", async () => {
    const { openFirewall } = await import('../components/ddns-card.js');
    const open = vi.fn();
    vi.stubGlobal('openManagementWindow', open);
    openFirewall();
    vi.unstubAllGlobals();
    expect(open).toHaveBeenCalledWith('settings/security/firewall');
    expect(lands('security/firewall', 'firewall-card')).toBe(true);
    expect(lands('security/security', 'firewall-card')).toBe(false);
  });
});

describe('a card inside a longer page stays in view while the page is drawn', () => {
  let grown = () => {};
  const off = vi.fn();
  beforeEach(() => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(cb) {
          grown = cb;
        }
        observe() {}
        disconnect() {
          off();
        }
      }
    );
    off.mockReset();
    document.body.innerHTML =
      '<div id="pane"><div class="mgmt-detail-card"><p>above</p><section id="card"></section></div></div>';
  });
  afterEach(() => {
    leaveCard();
    vi.unstubAllGlobals();
  });

  it('until the person uses the page, or another opens', () => {
    const pane = /** @type {HTMLElement} */ (document.getElementById('pane'));
    const card = /** @type {HTMLElement} */ (document.getElementById('card'));
    card.scrollIntoView = vi.fn();
    landOn(card, pane);
    grown();
    grown();
    expect(card.scrollIntoView).toHaveBeenCalledTimes(2);
    pane.dispatchEvent(new Event('wheel'));
    expect(off).toHaveBeenCalledTimes(1);
    landOn(card, pane);
    leaveCard();
    expect(off).toHaveBeenCalledTimes(2);
    landOn(card, pane);
    card.remove();
    grown(); // its page was drawn again
    expect(off).toHaveBeenCalledTimes(3);
  });
});

describe('a card has its styles on the page it is on', () => {
  it('every page that holds an nsv card is in the list its styles are for', () => {
    const css = read('../styles/64-mgmt-panes.css');
    const list = /:is\(([^)]*)\) \.nsv-col-box \{/.exec(css)?.[1].split(', ') || [];
    const doc = new DOMParser().parseFromString(MW, 'text/html');
    const homes = [
      ...doc.querySelectorAll('[class*="nsv-"], #machine-ssh-mount, #hw-gpu-mount, #machine-services-mount'),
    ];
    expect(homes.length).toBeGreaterThan(20);
    for (const el of homes) expect(el.closest(list.join(',')), el.id || el.className).not.toBeNull();
  });
});
