/** SET-20: the index behind "Search settings": every page, tab and setting read from the window's
 *  markup, the matching, what each person may find, and opening a result in a lazy page. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { extractSettingsIndex, readManagementHtml } from '../../scripts/settings-index-build.mjs';
import { places, entries, mounts } from 'virtual:settings-index';
import wallpaperSection from 'virtual:mgmt-section/mgmt-sec-wallpaper';
import en from '../locales/en.js';
import { setLanguage, loadLanguage } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { DRAWN, AROUND, SYNONYMS } from '../components/settings-search/settings-extra.js';
import {
  settingsEntries,
  searchSettings,
  mayFind,
  openSettingsResult,
  anchorOf,
  rowOf,
  waitForAnchor,
  isDrawn,
} from '../components/settings-search/settings-index.js';

const html = readManagementHtml();
const built = extractSettingsIndex(html);
const ADMIN = { username: 'ana', scopes: ['*'] };
const KID = { username: 'kim', scopes: ['files:read'] };
const find = (q, user = ADMIN) =>
  searchSettings(
    q,
    settingsEntries().filter((i) => mayFind(i, user))
  );
const names = (q, user) => find(q, user).map((i) => i.name);

beforeEach(() => {
  KibotoEventBus.emit('session:user', ADMIN);
});

describe('the index (built from the markup)', () => {
  it('is what the build plugin serves', () => {
    expect(entries).toEqual(built.entries);
    expect(places).toEqual(built.places);
    expect(Object.keys(mounts).sort()).toEqual(built.mounts.map((m) => m[0]).sort());
  });

  it('has every sidebar page and every tab', () => {
    const nav = html.slice(html.indexOf('<nav class="mgmt-sidebar-nav"'), html.indexOf('</nav>'));
    // a group whose first page has its name (People, setcv-f) is found once
    const pageKeys = [...nav.matchAll(/class="mgmt-sidebar-text" data-i18n="([a-z_.]+)"/g)]
      .map((m) => m[1])
      .filter((k, i, all) => k !== all[i - 1]);
    const pages = entries.filter((e) => e[0] === 'p').map((e) => e[1]);
    // and the pages that left the sidebar for an app, still found under Apps (setui-b)
    expect(pages).toEqual([
      ...pageKeys.filter(
        (k) =>
          ![
            'mgmt.sidebar_overview',
            'mgmt.sidebar_search',
            'mgmt.sidebar_notifications',
            'setcv.page_my_alerts',
          ].includes(k)
      ), // Notifications and My notifications: links to the Notification Center's settings (setcv-a, setcv-b)
      'mgmt.sidebar_kib',
      'mgmt.sidebar_activity',
      'mgmt.sidebar_notifications', // the Notification Center's Settings (notifcv-a)
    ]);
    expect(entries.filter((e) => e[0] === 't').length).toBeGreaterThanOrEqual(12); // the System card's 9 tabs (setui-a) and Storage's (setui-b) are sidebar pages now
    expect(entries.filter((e) => e[0] === 's').length).toBeGreaterThan(150);
  });

  it('leaves no control of a pane without a name it can be found by', () => {
    expect(built.unlabelled).toEqual([]);
  });

  it('names every empty mount code draws into, and nothing that is gone', () => {
    const ids = built.mounts.map((m) => m[0]);
    const listed = [...DRAWN.map((d) => d[0]), ...AROUND];
    expect(ids.filter((id) => !listed.includes(id))).toEqual([]);
    expect(listed.filter((id) => !ids.includes(id))).toEqual([]);
  });

  it('uses only keys that exist, in English as in the markup', () => {
    const keys = [
      ...entries.flatMap((e) => [e[1], e[3]]),
      ...places.flatMap((p) => [p[2], p[4]]),
      ...DRAWN.flatMap((d) => [d[1], d[3]]),
    ].filter(Boolean);
    expect(keys.filter((k) => !(k in en))).toEqual([]);
    for (const d of DRAWN) expect(en[d[1]]).toBe(d[2]);
    const indexed = new Set([...entries.map((e) => e[1]), ...DRAWN.map((d) => d[1])]);
    expect(Object.keys(SYNONYMS).filter((k) => !indexed.has(k))).toEqual([]);
  });

  it('picks up a new setting row, and refuses one without a name', () => {
    const pane = '<div id="mgmt-pane-glass" class="mgmt-tab-pane look-card" style="display: block;">';
    const row = `${pane}<label><input type="checkbox" id="x-new"> <span data-i18n="look.true_black">x</span></label>
      <input type="checkbox" id="x-nameless"><div id="x-new-mount"></div>`;
    const out = extractSettingsIndex(html.replace(pane, row));
    expect(out.entries.some((e) => e[6] === '#x-new' && e[1] === 'look.true_black')).toBe(true);
    expect(out.unlabelled).toEqual(['x-nameless']);
    expect(out.mounts.map((m) => m[0])).toContain('x-new-mount');
    expect(extractSettingsIndex('<p>no window</p>').entries).toEqual([]);
  });

  it('knows where each setting lives: page, tab, the anchor and admin marks', () => {
    const all = settingsEntries();
    const autohide = all.find((i) => i.anchor === '#dock-autohide-toggle');
    expect(autohide).toMatchObject({
      name: 'Hide the dock',
      path: 'You › Desktop and Start › Desktop', // the way from the sidebar's group (setui-a; its own page, setcv-b)
      section: 'mgmt-sec-wallpaper',
    });
    expect(autohide.sub).toMatch(/slides away/);
    const pool = all.find((i) => i.anchor === '#btn-create-storage-pool');
    expect(pool.flags & 2).toBe(0); // no Advanced mark any more (setui-a)
    expect(all.find((i) => i.anchor === '#firewall-card')).toMatchObject({
      name: 'Firewall',
      pane: 'sec-firewall', // its own page (osfix-3), not the end of the Security check
      path: 'Security › Firewall',
    });
    expect(all.find((i) => i.anchor === '#sec-new-pwd').path).toBe('You › My account');
  });
});

describe('matching', () => {
  it('finds by synonyms: 2FA, SMB, fan, update, IP and DHCP', () => {
    expect(names('2fa').slice(0, 3)).toEqual(expect.arrayContaining(['Two-step sign-in and passkeys']));
    expect(names('smb')[0]).toBe('Shared folders');
    expect(names('fan')).toContain('Cooling');
    expect(find('update').map((i) => `${i.name} ${i.path}`)).toContain('Updates System'); // its own page (lookfix-3)
    for (const q of ['ip', 'dhcp']) expect(names(q)[0]).toBe('Network');
  });

  it('lists a page once, not again as its tab or heading, with the same capitals', () => {
    const count = (q, name) => names(q).filter((n) => n.toLowerCase() === name).length;
    expect(count('network', 'network')).toBe(1);
    expect(count('shared folders', 'shared folders')).toBe(1);
    // the machines' page left for the app's own settings (setui-b): found as those
    expect(find('virtual machines').filter((i) => i.name.toLowerCase() === 'virtual machines')).toEqual([]);
    expect(count('performance', 'performance')).toBe(1);
    expect(settingsEntries().filter((i) => /Virtual Machines/.test(`${i.name} ${i.path}`))).toEqual([]);
    expect(names('history')).toContain('History'); // a tab named unlike its page stays
  });

  it('ignores case and accents, and puts pages before their settings', () => {
    expect(names('NETWORK')[0]).toBe('Network');
    expect(names('nétwork')[0]).toBe('Network');
    expect(find('dock').map((i) => i.kind)[0]).toBe('g');
    expect(names('')).toEqual([]);
  });

  it('finds in the person language, and in English beside it', async () => {
    await loadLanguage('de');
    await setLanguage('de', { remember: false });
    try {
      const de = settingsEntries();
      const hide = de.find((i) => i.anchor === '#dock-autohide-toggle');
      expect(hide.name).not.toBe('Hide the dock');
      expect(hide.alt).toBe('Hide the dock');
      expect(find(hide.name.toUpperCase()).map((i) => i.id)).toContain(hide.id);
      expect(find('hide the dock').map((i) => i.id)).toContain(hide.id);
      expect(find('Lufter').length).toBeGreaterThan(0); // "Lüfter" typed without the umlaut
    } finally {
      await setLanguage('en', { remember: false });
    }
  });
});

describe('what each person may find', () => {
  it('keeps pages and administrators’ cards from a person whose rights hide them', () => {
    expect(names('firewall')).toContain('Firewall');
    expect(names('firewall', KID)).not.toContain('Firewall');
    expect(names('network', KID)).not.toContain('Network');
    expect(names('wallpaper', KID)).toContain('Wallpaper'); // everyone's own look
  });

  it('drops a tab this machine does not show', () => {
    document.body.innerHTML = `<button class="mgmt-inner-tab" data-tab-target="mgmt-pane-hardware-led" hidden></button>`;
    expect(names('lights')).not.toContain('Lights');
    document.body.innerHTML = `<button class="mgmt-inner-tab" data-tab-target="mgmt-pane-hardware-led"></button>`;
    expect(names('lights')).toContain('Lights');
  });

  it('finds Quieter at night only where the machine has fans to quiet', () => {
    const fans = (hidden) =>
      `<button class="mgmt-inner-tab" data-tab-target="mgmt-pane-unraid" data-tab-panes="mgmt-pane-unraid mgmt-pane-hardware-fans"${hidden ? ' hidden' : ''}></button>`;
    document.body.innerHTML = fans(false);
    expect(names('quiet')).toContain('Quieter at night');
    document.body.innerHTML = fans(true);
    expect(names('quiet')).not.toContain('Quieter at night');
  });

  it('finds the address without a number on Kiboto OS only', () => {
    const root = document.documentElement;
    const found = () => names('8082').includes('Open it without a number');
    expect(found()).toBe(false); // not known yet
    root.dataset.edition = 'companion';
    expect(found()).toBe(false);
    root.dataset.edition = 'os';
    expect(found()).toBe(true);
    delete root.dataset.edition;
  });

  it('opens Create pool like any other setting: no switch stands in the way (setui-a)', async () => {
    const open = vi.fn();
    window.openManagementWindow = open;
    const pool = find('create pool')[0];
    document.body.innerHTML = `<div id="${pool.pane}"><button id="btn-create-storage-pool">Create pool</button></div>`;
    expect(pool.anchor).toBe('#btn-create-storage-pool');
    const row = await openSettingsResult(pool);
    expect(open).toHaveBeenCalledWith(pool.section, pool.pane === pool.section ? null : pool.pane);
    expect(row).not.toBeNull();
  });
});

describe('opening a result in a lazy page', () => {
  it('waits for the page, scrolls to the setting, highlights its row and focuses the control', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    document.body.innerHTML = `<div id="mgmt-sec-wallpaper" class="mgmt-detail-card" data-lazy-section="mgmt-sec-wallpaper"></div>`;
    window.openManagementWindow = vi.fn(() =>
      queueMicrotask(() => {
        document.getElementById('mgmt-sec-wallpaper').outerHTML = wallpaperSection;
        // what showSection does: the page and its pane are shown
        for (const id of ['mgmt-sec-wallpaper', 'mgmt-pane-dock']) document.getElementById(id).style.display = 'block';
      })
    );
    window.matchMedia = vi.fn(() => ({ matches: true })); // less motion
    const item = settingsEntries().find((i) => i.anchor === '#dock-autohide-toggle');
    expect(anchorOf(item)).toBeNull();
    const row = await openSettingsResult(item);
    expect(row.classList.contains('sset-hit')).toBe(true);
    expect(row.classList.contains('is-still')).toBe(true);
    expect(document.activeElement.id).toBe('dock-autohide-toggle');
    vi.advanceTimersByTime(3000);
    expect(row.classList.contains('sset-hit')).toBe(false);
    vi.useRealTimers();
  });

  it('gives up quietly on a setting that never appears, and opens a page without waiting', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    document.body.innerHTML = '';
    window.openManagementWindow = vi.fn();
    const all = settingsEntries();
    const pending = openSettingsResult(all.find((i) => i.anchor === '#firewall-card'));
    vi.advanceTimersByTime(7000);
    expect(await pending).toBeNull();
    vi.useRealTimers();
    const page = all.find((i) => i.kind === 'p' && i.name === 'Drives and pools');
    expect(await openSettingsResult(page)).toBeNull();
    expect(window.openManagementWindow).toHaveBeenLastCalledWith('mgmt-sec-storage', 'mgmt-pane-chassis-twin');
  });

  it('waits for a card code draws later (hidden and empty at first), then scrolls to it', async () => {
    document.body.innerHTML = `<div id="mgmt-pane-security" class="mgmt-tab-pane"><div class="set-part" id="sec-firewall"><section id="firewall-card" hidden></section></div></div>`;
    window.openManagementWindow = vi.fn();
    window.matchMedia = vi.fn(() => ({ matches: true }));
    const card = document.getElementById('firewall-card');
    card.scrollIntoView = vi.fn();
    let done = false;
    const pending = openSettingsResult(settingsEntries().find((i) => i.anchor === '#firewall-card')).then((row) => {
      done = true;
      return row;
    });
    card.hidden = false; // shown, but still empty: not yet
    await vi.waitFor(() => expect(card.hidden).toBe(false));
    await Promise.resolve();
    expect(done).toBe(false);
    card.innerHTML = '<h3>Firewall</h3>';
    const row = await pending;
    expect(row).toBe(card);
    expect(card.classList.contains('sset-hit')).toBe(true);
    expect(card.scrollIntoView).toHaveBeenCalled();
  });

  it('gives a card that is there but never drawn after the wait, without highlighting it', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    document.body.innerHTML = `<div id="mgmt-pane-security" class="mgmt-tab-pane"><div class="set-part" id="sec-firewall"><section id="firewall-card" hidden></section></div></div>`;
    const item = settingsEntries().find((i) => i.anchor === '#firewall-card');
    const pending = waitForAnchor(item);
    vi.advanceTimersByTime(7000);
    expect(await pending).toBe(document.getElementById('firewall-card'));
    vi.useRealTimers();
    expect(isDrawn(document.getElementById('firewall-card'))).toBe(false);
    document.body.innerHTML = `<div><input id="x"><img id="y"><p id="z"> </p></div>`;
    expect(['x', 'y', 'z'].map((id) => isDrawn(document.getElementById(id)))).toEqual([true, true, false]);
    expect(isDrawn(null)).toBe(false);
  });

  it('highlights the row a control sits in, or the card itself', () => {
    document.body.innerHTML = `<div class="mgmt-tab-pane"><div class="x-row"><input id="a"></div><section id="b-card"></section><p><b id="c">c</b></p></div>`;
    expect(rowOf(document.getElementById('a')).className).toBe('x-row');
    expect(rowOf(document.getElementById('b-card')).id).toBe('b-card');
    expect(rowOf(document.getElementById('c')).id).toBe('c');
  });
});
