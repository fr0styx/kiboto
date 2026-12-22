/**
 * setcv-f: Settings part 2 as the SettingsMap and SettingsApps boards draw it. People, Shared folders
 * and Network as pages (parts of their one pane, as Backup in setcv-e): every older address and card
 * still lands on the page that holds it now. "Find a setting" finds each app's own settings one by
 * one, with the way there and the value, only for who may open that part of the app's Settings; App
 * Center's own Find matches words without their spaces ("backup" finds "Back up").
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import en from '../locales/en.js';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';

vi.mock('../components/calendar-app/calendar-app.js', () => ({ openCalendarApp: vi.fn() }));
vi.mock('../components/notif-center/settings.js', () => ({ openNotifSettings: vi.fn() }));
vi.mock('../components/photos-app/photos-app.js', () => ({ openPhotos: vi.fn() }));
vi.mock('../components/add-person.js', () => ({ openAddPerson: vi.fn() }));

const nav = await import('../components/management/settings-nav.js');
const { entryFor } = await import('../components/management/sidebar-current.js');
const { isLazyManagementSection } = await import('../management-dom.js');
const { SUBPANE_MAP, wireSharesButtons } = await import('../components/management.js');
const { renderTimeMachine } = await import('../components/share-time-machine.js');
const { groupsMount } = await import('../components/people-groups.js');
const { renderAddPersonCard } = await import('../components/users.js');
const { findSetting, cardWords } = await import('../components/apps-settings.js');
const list = await import('../components/settings-search/app-settings-list.js');
const idx = await import('../components/settings-search/settings-index.js');
const { valueOf, iconOf } = await import('../components/settings-search/settings-search.js');
const { openAddPerson } = await import('../components/add-person.js');
const { openCalendarApp } = await import('../components/calendar-app/calendar-app.js');
const { openNotifSettings } = await import('../components/notif-center/settings.js');
const { openPhotos } = await import('../components/photos-app/photos-app.js');

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));
const page = (p) => /** @type {HTMLElement} */ (document.querySelector(`[data-settings-page="${p}"]`));
const shown = (pane) =>
  [...byId(pane).querySelectorAll(':scope > .set-part')]
    .filter((p) => !(/** @type {HTMLElement} */ (p).hidden))
    .map((p) => p.id);
const flush = () => new Promise((r) => setTimeout(r, 0));

/** The real window markup (sidebar and pages). */
function realWindow() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(.../** @type {any} */ (doc.body.childNodes));
}

const ADMIN = { id: 1, username: 'ana', role_id: 'admin', scopes: ['*'] };
const ADULT = { id: 2, username: 'sam', role_id: 'adult', scopes: ['shares:read', 'files:read'] };
const KID = { id: 3, username: 'den', role_id: 'kid', scopes: ['shares:read', 'files:read'] };
const GUEST = { id: 4, username: 'alex', role_id: 'guest', scopes: ['shares:read'] };

afterEach(() => {
  vi.restoreAllMocks();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('People, Shared folders and Network as pages (SettingsMap)', () => {
  beforeEach(realWindow);

  it('each group lists its pages in the board’s order, each opening its part of the pane', () => {
    const pagesOf = (g) =>
      nav.pagesOf(/** @type {HTMLElement} */ (document.querySelector(`[data-settings-group="${g}"]`)));
    const words = (g) => pagesOf(g).map((p) => [p.dataset.settingsPage, p.textContent?.trim()]);
    expect(words('people')).toEqual([
      ['people/people', 'People'],
      ['people/invites', 'Invites'],
      ['people/groups', 'Groups'],
      ['people/kids', "Kids' rules"],
      ['people/rules', 'Household rules'],
    ]);
    expect(words('folders')).toEqual([
      ['folders/folders', 'Folders and access'],
      ['folders/connect', 'Ways to connect'],
      ['folders/mac', 'Backups from a Mac'],
      ['folders/encrypted', 'Encrypted folders'],
      ['folders/links', 'Links from this Kiboto'],
    ]);
    expect(words('network')).toEqual([
      ['network/home', 'Home network'],
      ['network/wiring', 'Ports and wiring'],
      ['network/speed', 'Speed'],
      ['network/services', 'Services at home'],
      ['network/watched', 'Watched by other tools'],
    ]);
    const parts = (g) => pagesOf(g).map((p) => nav.showPart(p)?.id);
    expect(parts('people')).toEqual(['ppl-people', 'ppl-invites', 'ppl-groups', 'ppl-kids', 'ppl-rules']);
    expect(parts('folders')).toEqual(['shr-folders', 'shr-connect', 'shr-mac', 'shr-enc', 'shr-links']);
    expect(parts('network')).toEqual(['net-p-home', 'net-p-wiring', 'net-p-speed', 'net-p-services', 'net-p-watch']);
    // the same rights as before: each page keeps its group's place
    for (const [g, route] of [
      ['people', 'people'],
      ['folders', 'shares'],
      ['network', 'network'],
    ])
      for (const p of pagesOf(g)) expect(p.dataset.route).toBe(route);
  });

  it('one page shows at a time; the pane itself opens the first', () => {
    nav.showPart(page('people/kids'));
    expect(shown('mgmt-pane-users')).toEqual(['ppl-kids']);
    nav.showPart(page('people/people'));
    expect(shown('mgmt-pane-users')).toEqual(['ppl-people']);
    nav.showPart(page('network/speed'));
    expect(shown('mgmt-pane-network')).toEqual(['net-p-speed']);
    nav.showPart(page('folders/connect'));
    expect(shown('mgmt-pane-storage-shares')).toEqual(['shr-connect']);
  });

  it('every card lands on the page that holds it now, and old addresses on their pages', () => {
    const at = (section, id) => entryFor(section, id)?.getAttribute('data-settings-page');
    for (const [id, p] of [
      ['users-pane-list', 'people/people'],
      ['btn-add-user', 'people/people'],
      ['invites-mount', 'people/invites'],
      ['add-person-card', 'people/invites'],
      ['kids-rules-mount', 'people/kids'],
      ['household-mount', 'people/rules'],
    ])
      expect(at('mgmt-sec-system-group', id), id).toBe(p);
    for (const [id, p] of [
      ['mgmt-storage-shares-mount', 'folders/folders'],
      ['btn-move-in', 'folders/folders'],
      ['shares-sftp-mount', 'folders/connect'],
      ['iscsi-card', 'folders/connect'],
      ['encrypted-folders-mount', 'folders/encrypted'],
      ['btn-show-shared-links', 'folders/links'],
    ])
      expect(at('mgmt-sec-shares', id), id).toBe(p);
    for (const [id, p] of [
      ['mgmt-pane-network-services', 'network/home'],
      ['nas-name-card', 'network/home'],
      ['net-ts-moved', 'network/home'],
      ['wake-on-lan-card', 'network/wiring'],
      ['net-sec-wiring', 'network/wiring'],
      ['net-internet-speed', 'network/speed'],
      ['mgmt-pane-network-ports', 'network/services'],
      ['conn-snmp-card', 'network/watched'],
      ['conn-redfish-card', 'network/watched'],
    ])
      expect(at('mgmt-sec-network', id), id).toBe(p);
    expect(nav.pageEntry('settings/network/network')?.dataset.settingsPage).toBe('network/home');
    expect(nav.settingsTarget('settings/network')).toEqual({
      hub: false,
      section: 'mgmt-sec-network',
      pane: 'mgmt-pane-network',
    });
    expect(SUBPANE_MAP['mgmt-pane-network-ports'].pane).toBe('net-p-services');
    expect(SUBPANE_MAP['mgmt-pane-network-physical'].pane).toBe('net-p-wiring');
  });

  it('Invites holds both ways in, side by side: the invite link and a person added here', () => {
    const ways = /** @type {HTMLElement} */ (document.querySelector('#ppl-invites .ppl-ways'));
    expect([...ways.children].map((c) => c.id || c.getAttribute('aria-labelledby'))).toEqual([
      'invite-title',
      'add-person-card',
    ]);
    expect(byId('btn-add-user')).not.toBeNull(); // the list keeps its own button
  });
});

describe('the pages’ cards in their places', () => {
  it('Shared folders loads when first opened; its two buttons are wired once', () => {
    expect(isLazyManagementSection('mgmt-sec-shares')).toBe(true);
    document.body.innerHTML = '<button id="btn-move-in"></button><button id="btn-show-shared-links"></button>';
    wireSharesButtons();
    wireSharesButtons();
    expect(byId('btn-move-in').dataset.wired).toBe('1');
    expect(byId('btn-show-shared-links').dataset.wired).toBe('1');
    wireSharesButtons(document.implementation.createHTMLDocument('')); // nothing there: nothing to do
  });

  it('Backups from a Mac is drawn on its own page; someone who may not manage shares is told so', async () => {
    document.body.innerHTML = '<div id="shares"></div><div class="set-part" id="shr-mac"></div>';
    const get = vi.spyOn(api, 'get').mockResolvedValue({ managed: true, folders: [] });
    await renderTimeMachine(byId('shares'));
    expect(byId('shr-mac').querySelector('#tm-section')?.textContent).toContain('Backups from a Mac');
    expect(byId('shares').children.length).toBe(0);
    get.mockRejectedValue(new Error('403'));
    await renderTimeMachine(byId('shares'));
    expect(byId('tm-section').textContent).toBe('Nothing to set here');
  });

  it('Groups are drawn on their own page, or after the household rules where there is none', () => {
    document.body.innerHTML = '<div class="set-part" id="ppl-groups"></div>';
    expect(groupsMount()?.closest('#ppl-groups')).not.toBeNull();
    document.body.innerHTML = '<section><div id="household-mount"></div></section>';
    expect(groupsMount()?.closest('section')?.previousElementSibling?.querySelector('#household-mount')).not.toBeNull();
    document.body.innerHTML = '';
    expect(groupsMount()).toBeNull();
  });

  it('"Add a person yourself" opens the same three steps as "Add a person"', async () => {
    document.body.innerHTML = '<section id="add-person-card" hidden></section>';
    renderAddPersonCard();
    renderAddPersonCard(); // drawn once
    const card = byId('add-person-card');
    expect(card.hidden).toBe(false);
    expect(card.querySelector('h3')?.textContent).toBe('Add a person yourself');
    expect(card.querySelectorAll('button')).toHaveLength(1);
    /** @type {HTMLElement} */ (card.querySelector('[data-add-person]')).click();
    await flush();
    await flush();
    expect(openAddPerson).toHaveBeenCalled();
    document.body.innerHTML = '';
    renderAddPersonCard(); // no card: nothing to draw
  });
});

describe('Find a setting, each app setting (SettingsApps)', () => {
  const entries = () => idx.settingsEntries();
  const found = (q, user) =>
    idx.searchSettings(
      q,
      entries().filter((i) => idx.mayFind(i, user))
    );
  const sets = (q, user) => found(q, user).filter((i) => i.set);

  it('every setting is named as its app names it, in every language file', () => {
    for (const [, , key, english] of list.APP_SETS) expect(en[key], key).toBe(english);
    for (const a of Object.values(list.APPS)) expect(en[a.name[0]], a.name[0]).toBe(a.name[1]);
  });

  it('"subtitles" finds Videos’ own settings one by one, with the way there and the value', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { preferences: { player: { subSize: 'l' } } };
    vi.spyOn(api, 'get').mockResolvedValue({ tmdb: { key_set: true, fetch: true }, opensubtitles: { key_set: true } });
    const hits = sets('subtitles', ADMIN);
    const size = hits.find((i) => i.key === 'vsg.size');
    expect(size).toMatchObject({
      path: 'Apps › Cinema › Settings › For me',
      sub: 'Subtitles',
      app: 'Cinema',
      kind: 'a',
    });
    expect(valueOf(size)).toBe('Large');
    expect(iconOf(size)).toBe('#i-video');
    const key = hits.find((i) => i.key === 'vonl.subs_field');
    expect(key?.path).toBe('Apps › Cinema › Settings › Household');
    expect(valueOf(key)).toBe(''); // its app's answer is not here yet
    expect(await list.loadSetValues(hits, ADMIN)).toBe(true);
    expect(valueOf(key)).toBe('Saved');
    expect(await list.loadSetValues(hits, ADMIN)).toBe(false); // asked once a minute
    expect(api.get).toHaveBeenCalledTimes(1);
    expect(api.get).toHaveBeenCalledWith('/api/videos/online');
    // also found by the word people type
    expect(sets('captions', ADMIN).some((i) => i.key === 'vsg.size')).toBe(true);
  });

  it('a result and its value are only for who may open that part of the app', async () => {
    expect(sets('subtitles', ADULT).map((i) => i.key)).not.toContain('vonl.subs_field');
    expect(sets('subtitles', ADULT).map((i) => i.key)).toContain('vsg.size');
    expect(sets('hidden files', KID).map((i) => i.key)).toContain('fmcfg.hidden');
    expect(sets('keep deleted', KID)).toEqual([]); // Files' Household: who manages the folders
    expect(sets('week starts', GUEST)).toEqual([]); // guests have no calendar
    expect(sets('week starts', KID).map((i) => i.key)).toEqual(['calx.week_starts']);
    expect(sets('system events', KID)).toEqual([]); // Activity's Household is not for kids
    expect(sets('times as', KID).length).toBe(1);
    expect(sets('temperatures', ADULT)).toEqual([]); // Drive Health's Settings: who manages drives or alerts
    expect(sets('subtitles', null)).toEqual([]); // nobody known yet: nothing
    // someone it is not for asks nothing for it
    const get = vi.spyOn(api, 'get').mockResolvedValue({});
    await list.loadSetValues(sets('photos opens', KID), KID);
    expect(get.mock.calls.map((c) => c[0])).toEqual(['/api/photos/settings']);
  });

  it('the answer of one person is never shown to the next', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ bin: { keep_days: 14 } });
    const keep = sets('keep deleted', ADMIN);
    await list.loadSetValues(keep, ADMIN);
    expect(valueOf(keep[0])).toBe('14 days');
    await list.loadSetValues([], ADULT);
    expect(valueOf(keep[0])).toBe('');
  });

  it('values say what the app says', () => {
    expect(list.shown('b1', undefined)).toBe('On');
    expect(list.shown('b0', undefined)).toBe('Off');
    expect(list.shown('b1', false)).toBe('Off');
    expect(list.shown(['acv.always', 'Always'], null)).toBe('Always');
    expect(list.shown('k', false)).toBe('Not saved');
    expect(list.shown('k', null)).toBe('');
    expect(list.shown('d', 1)).toBe('1 day');
    expect(list.shown('%', 20)).toBe('20 %');
    expect(list.shown('n', '08:00')).toBe('08:00');
    const hour = { '': ['apset.hour_any', 'Every 24 hours'], _: 'h' };
    expect(list.shown(hour, null)).toBe('Every 24 hours');
    expect(list.shown(hour, 4)).toBe('04:00');
    expect(list.shown({ off: ['nas_name.btn_off', 'Off'], _: ['nas_name.btn_on', 'On'] }, 'auto')).toBe('On');
    expect(list.shown({ c: '°C' }, 'c')).toBe('°C');
    expect(list.shown({ c: '°C' }, 'k')).toBe('k');
    /** @type {any} */ (globalThis).kibotoUser = { preferences: {} };
    const det = entries().find((i) => i.key === 'apps.show_details');
    expect(valueOf(det)).toBe('Off');
    expect(valueOf(entries().find((i) => i.key === 'acv.backup_first'))).toBe('Always');
    expect(valueOf(entries().find((i) => i.key === 'fmcfg.clash'))).toBe('Ask me');
    expect(list.setValue({})).toBe('');
  });

  it('a result opens its app at Settings, then lights the setting up', async () => {
    document.body.innerHTML = '';
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    const item = entries().find((i) => i.key === 'fmcfg.hidden');
    const opened = idx.openSettingsResult(item);
    await flush();
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'fm', view: 'settings' });
    document.body.innerHTML = '<label class="fm-cfg-row"><input data-cfg="hidden" type="checkbox"></label>';
    const row = await opened;
    expect(row?.classList.contains('sset-hit')).toBe(true);
    // the apps that open otherwise, at the part that holds the setting
    const open = (key) => idx.openSettingsResult(entries().find((i) => i.key === key));
    document.body.innerHTML =
      '<button data-calx-pref="week_start" aria-pressed="true"></button><input data-house="raw"><button data-ncs="quiet-on"></button>';
    await open('calx.week_starts');
    await open('phs.raw');
    await open('notifc.quiet_title');
    expect(openCalendarApp).toHaveBeenCalledWith({ view: 'settings' });
    expect(openPhotos).toHaveBeenCalledWith({ settings: 'household' });
    expect(openNotifSettings).toHaveBeenCalledWith('me');
  });

  it('a setting that never appears gives up quietly', async () => {
    document.body.innerHTML = '';
    expect(await list.waitFor('#nothing', document, 10)).toBeNull();
  });
});

describe('App Center’s own Find a setting', () => {
  it('matches words without their spaces and hyphens, and what controls say', () => {
    document.body.innerHTML = `<div id="w"><div id="aps-settings"><div class="aps-set-grid">
      <section class="aps-set-card" id="a"><span class="aps-set-kv">Back up its data first</span></section>
      <section class="aps-set-card" id="b"><input type="checkbox" aria-label="Kiboto sign-in in front"></section>
      <section class="aps-set-card" id="c"><input type="text" value="172.30.0.0/16"></section>
    </div></div><p id="aps-set-none" hidden></p></div>`;
    const win = byId('w');
    const left = () => [...win.querySelectorAll('.aps-set-card:not(.aps-set-miss)')].map((c) => c.id);
    expect(findSetting(win, 'backup')).toBe(1);
    expect(left()).toEqual(['a']);
    findSetting(win, 'sign in');
    expect(left()).toEqual(['b']);
    findSetting(win, '172.30');
    expect(left()).toEqual(['c']);
    expect(findSetting(win, 'nothing like it')).toBe(0);
    expect(byId('aps-set-none').hidden).toBe(false);
    expect(cardWords(byId('a'))).toBe('backupitsdatafirst');
  });
});

describe('the index names the page a card is on', () => {
  it('a card of one of the new pages is found under that page', () => {
    const at = (anchor) => idx.settingsEntries().find((i) => i.anchor === anchor);
    expect(at('#kids-rules-mount')?.path).toBe("People › Kids' rules");
    expect(at('#iscsi-card')?.path).toBe('Shared folders › Ways to connect');
    expect(at('#conn-snmp-card')?.path).toBe('Network › Watched by other tools');
    expect(at('#add-person-card')?.path).toBe('People › Invites');
  });
});
