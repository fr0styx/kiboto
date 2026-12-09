// The household's settings for Start (stage 6b): an administrator's default pins per role (the
// editor in Settings → Appearance → Desktop, and the model taking them up while a person's own pins
// still win), and moving a household app to another group of Start (administrators only).
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import axe from 'axe-core';

const replies = {};
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (url) => {
      const r = replies[url];
      if (r instanceof Error) throw r;
      return typeof r === 'function' ? r() : r;
    }),
    post: vi.fn(async () => ({ ok: true })),
    put: vi.fn(async (url, body) => body),
    delete: vi.fn(async () => ({})),
  };
  return { api, default: api, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() };
});

const { APPS, APP_GROUPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { api } = await import('../api.js');
const panel = await import('../components/start/start-panel.js');
const src = await import('../components/start/start-sources.js');
const model = await import('../components/start/start-model.js');
const editor = await import('../components/start/start-defaults.js');
await import('../components/start/start-button.js');

// an adult with every right: every administrator role, guests and children get the compact view
const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const MEMBER = {
  id: 'u3',
  role_id: 'share_user',
  display_name: 'Sam',
  scopes: ['shares:read', 'shares:user_write', 'system:view'],
  ai: { chat: false },
};
const ROLES = [
  { id: 'superadmin', name: 'SuperAdmin', scopes: ['*'], kib: true, pins: null },
  { id: 'share_user', name: 'ShareUser', scopes: MEMBER.scopes, kib: true, pins: null },
  { id: 'kid', name: 'Kid', scopes: ['shares:read', 'shares:user_write'], kib: false, pins: ['photos', 'storage'] },
  { id: 'helpers', name: 'Helpers', scopes: ['shares:read'], kib: false, pins: null }, // a custom role
];
const app = (name, over = {}) => ({
  name,
  stack: '',
  logo: '',
  category: 'Media',
  tags: [],
  state: 'running',
  url: 'http://[HOST]:8096',
  public_url: '',
  level: 'admin',
  can: ['open', 'restart'],
  in_start: true,
  group: 'installed',
  ask: [],
  ...over,
});
const setCurrentUser = (u) => KibotoEventBus.emit('session:user', u);
const title = (id) => APPS.find((a) => a.id === id).title();

let user = OWNER;
let toasts = [];
let button;
const ctx = () => ({
  button,
  apps: APPS,
  groups: APP_GROUPS,
  user: () => user,
  canOpen,
  hasScope,
  advancedOn: () => true,
  hasLcd: () => false,
  open: vi.fn(),
  pinDock: vi.fn(),
  isDockPinned: () => false,
  canPinDock: () => false,
  addToDesktop: vi.fn(),
  toast: (msg, kind) => toasts.push([msg, kind]),
});
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const settle = () => new Promise((r) => setTimeout(r, 0));
const tile = (k, nav = 'all') => $(`[data-nav="${nav}"] .kb-start-tile[data-key="${k}"]`);
const pinnedKeys = () => $$('[data-nav="pinned"] .kb-start-tile').map((b) => b.dataset.key);
const menu = (el) => {
  el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
  return $$('[role="menuitem"]');
};
const pick = (items, label) => items.find((b) => b.textContent.trim() === label);
async function openStart() {
  panel.toggleStart(ctx(), { opener: button });
  await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/start/defaults'));
  await settle();
  await settle();
}

window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });

beforeEach(() => {
  panel.close();
  src.resetSources();
  editor.resetStartDefaultsForTests();
  localStorage.clear();
  for (const k of Object.keys(replies)) delete replies[k];
  replies['/api/apps/mine'] = { apps: [] };
  replies['/api/vms?launcher=1'] = [];
  replies['/api/start/defaults'] = { role: 'superadmin', pins: null, max: 24, roles: ROLES.map((r) => ({ ...r })) };
  for (const f of [api.get, api.put, api.delete]) f.mockClear();
  document.body.innerHTML =
    '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><button id="kb-start-btn">Start</button></div>';
  button = $('#kb-start-btn');
  user = OWNER;
  toasts = [];
});
afterEach(() => {
  panel.close();
  vi.restoreAllMocks();
});

/* ---------- the model ---------- */

describe('the role’s pins', () => {
  it('the household’s pins stand in for Kiboto’s; shared apps still fill the row before Settings', () => {
    expect(model.defaultPins('kid')).toEqual(model.DEFAULT_PINS.kid);
    model.setRoleDefaults(['videos', 'fm', 'management']);
    model.setAutoFill(['docker:films']);
    expect(model.defaultPins('kid')).toEqual(['videos', 'fm', 'docker:films', 'management']);
    expect(model.kibotoPins('kid')).toEqual(model.DEFAULT_PINS.kid); // Kiboto's own stay readable
    expect(model.kibotoPins('helpers')).toEqual(model.DEFAULT_PINS.share_user); // a custom role
    model.setRoleDefaults(null);
    model.setAutoFill([]);
    expect(model.defaultPins('kid')).toEqual(model.DEFAULT_PINS.kid);
  });

  it('Start shows the household’s pins for the role; the person’s own pins win once changed', async () => {
    replies['/api/start/defaults'] = { role: 'superadmin', pins: ['videos', 'fm', 'nope'], max: 24 };
    await openStart();
    await vi.waitFor(() => expect(pinnedKeys()).toEqual(['videos', 'fm']));
    pick(menu(tile('photos')), 'Pin to Start').click();
    expect(model.storedPins()).toEqual(['videos', 'fm', 'nope', 'photos']); // the household's list became theirs
    panel.close();
    src.resetSources();
    replies['/api/start/defaults'] = { role: 'superadmin', pins: ['calendar'], max: 24 };
    await openStart();
    expect(pinnedKeys()).toEqual(['videos', 'fm', 'photos']);
  });

  it('a failed read keeps Kiboto’s pins, and a change of person forgets the household’s', async () => {
    replies['/api/start/defaults'] = new Error('offline');
    await openStart();
    expect(pinnedKeys()[0]).toBe('fm');
    panel.close();
    model.setRoleDefaults(['videos']);
    src.resetSources();
    expect(model.defaultPins('share_user')).toEqual(model.DEFAULT_PINS.share_user);
  });
});

/* ---------- moving a household app to another group ---------- */

describe('Move to group', () => {
  it('an administrator moves an app; the groups view lists it there and A–Z is as before', async () => {
    model.writeView('groups');
    replies['/api/apps/mine'] = { apps: [app('jellyfin'), app('paperless', { group: 'tools' })] };
    await openStart();
    const under = (key) => tile(key).closest('ul').getAttribute('aria-labelledby');
    expect(under('docker:paperless')).toBe('kb-start-grp-tools'); // the server's choice
    expect(under('docker:jellyfin')).toBe('kb-start-grp-installed');
    pick(menu(tile('docker:jellyfin')), 'Move to group…').click();
    const groups = $$('[role="menuitem"]').map((b) => b.textContent.trim());
    expect(groups).toEqual([
      'Files & media',
      'Installed apps (current)',
      'Virtual machines',
      'Tools',
      'Storage & backup',
      'System',
    ]);
    expect($('.cw-menu').getAttribute('aria-label')).toBe('Move jellyfin to');
    pick($$('[role="menuitem"]'), 'Files & media').click();
    await vi.waitFor(() => expect(under('docker:jellyfin')).toBe('kb-start-grp-files'));
    expect(api.put).toHaveBeenCalledWith('/api/docker/apps/jellyfin/start/group', { group: 'files' });
    expect(document.activeElement?.dataset?.key).toBe('docker:jellyfin');
    pick(menu(tile('docker:jellyfin')), 'Move to group…').click();
    pick($$('[role="menuitem"]'), 'Files & media (current)').click(); // the group it is in: nothing to save
    expect(api.put).toHaveBeenCalledTimes(1);
    model.writeView('az');
    panel.close();
    await openStart();
    expect(tile('docker:jellyfin').closest('ul').getAttribute('aria-labelledby')).toBe('kb-start-all-h');
  });

  it('a move that does not save says so and keeps the group', async () => {
    model.writeView('groups');
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    api.put.mockRejectedValueOnce(new Error('403'));
    await openStart();
    pick(menu(tile('docker:jellyfin')), 'Move to group…').click();
    pick($$('[role="menuitem"]'), 'Tools').click();
    await vi.waitFor(() => expect(toasts.pop()).toEqual(['That did not save. Try again.', 'error']));
    expect(tile('docker:jellyfin').closest('ul').getAttribute('aria-labelledby')).toBe('kb-start-grp-installed');
  });

  it('only administrators get the item, on the desktop and in the phone’s ⋯ menu (the same menu)', async () => {
    user = MEMBER;
    replies['/api/apps/mine'] = { apps: [app('jellyfin', { level: 'open', can: ['open'], group: 'tools' })] };
    await openStart();
    expect(pick(menu(tile('docker:jellyfin')), 'Move to group…')).toBeUndefined();
    const ui = { rerender() {}, announce() {}, activate() {}, pinItem: () => ({ label: 'Pin to Start' }) };
    const member = { ...ctx(), hasScope: () => false };
    const [item] = src.householdSource.items({ user: MEMBER, ctx: member });
    expect(item.group).toBe('tools');
    expect(item.menu(ui).map((i) => i.label)).not.toContain('Move to group…');
    user = OWNER;
    const [mine] = src.householdSource.items({ user: OWNER, ctx: ctx() });
    expect(mine.menu(ui).map((i) => i.label)).toContain('Move to group…');
    const odd = src.householdSource.items({ user: OWNER, ctx: { ...ctx(), groups: ['files'] } })[0];
    expect(odd.group).toBe('installed'); // a group this page does not know: Installed apps
  });
});

/* ---------- the editor in Settings ---------- */

function pane() {
  document.body.insertAdjacentHTML(
    'beforeend',
    '<div id="mgmt-pane-dock"><div class="mgmt-detail-body"><div class="dck-col"></div></div></div>'
  );
  return $('#mgmt-pane-dock');
}
async function mount() {
  const card = await editor.mountStartDefaults(pane(), ctx());
  await settle();
  return card;
}
const rows = () => $$('.stdef-row .stdef-name').map((n) => n.textContent);
const btn = (act, id) => $(`#stdef-card [data-act="${act}"]${id ? `[data-id="${id}"]` : ''}`);
const setRole = (id) => {
  const sel = $('#stdef-role');
  sel.value = id;
  sel.dispatchEvent(new Event('change', { bubbles: true }));
};

describe('the editor', () => {
  it('opens on the family member’s role with Kiboto’s pins, and each button saves the whole list', async () => {
    await mount();
    expect($('#stdef-card').parentElement.className).toBe('dck-col');
    expect($('#stdef-role').value).toBe('share_user');
    expect(rows()).toEqual(model.DEFAULT_PINS.share_user.map((id) => title(id)));
    expect($('.stdef-state').textContent).toBe('Kiboto’s defaults');
    expect(btn('reset').disabled).toBe(true);
    expect(btn('reset').title).toBe('This role has Kiboto’s pins already.');
    expect(btn('up', 'fm').disabled).toBe(true);
    expect(btn('up', 'fm').title).toBe('Already first');
    expect(btn('down', 'management').title).toBe('Already last');

    btn('down', 'fm').click();
    const list = [...model.DEFAULT_PINS.share_user];
    [list[0], list[1]] = [list[1], list[0]];
    await vi.waitFor(() => expect(api.put).toHaveBeenLastCalledWith('/api/start/defaults/share_user', { pins: list }));
    await vi.waitFor(() => expect(rows()[1]).toBe(title('fm')));
    expect(document.activeElement).toBe(btn('down', 'fm'));
    expect($('#stdef-status').textContent).toBe(`${title('fm')}: now 2 of ${list.length}`);
    expect($('.stdef-state').textContent).toBe('Chosen for this household');

    btn('up', 'fm').click();
    await vi.waitFor(() => expect(rows()[0]).toBe(title('fm')));
    btn('remove', 'photos').click();
    await vi.waitFor(() => expect(rows()).not.toContain(title('photos')));
    expect($('#stdef-status').textContent).toBe(`${title('photos')}: removed`);
    expect(document.activeElement?.dataset.act).toBe('remove'); // on the next row's Remove

    $('#stdef-add').value = 'photos';
    btn('add').click();
    await vi.waitFor(() => expect(rows().at(-1)).toBe(title('photos')));
    expect(api.put.mock.calls.at(-1)[1].pins.at(-1)).toBe('photos');

    btn('reset').click();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/start/defaults/share_user'));
    await vi.waitFor(() => expect($('.stdef-state').textContent).toBe('Kiboto’s defaults'));
    expect(rows()).toEqual(model.DEFAULT_PINS.share_user.map((id) => title(id)));
  });

  it('shows each role’s own list, and a preview without what the role cannot open', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await mount();
    setRole('kid');
    expect(rows()).toEqual([title('photos'), title('storage')]);
    const preview = $$('.stdef-preview .stdef-name').map((n) => n.textContent);
    expect(preview).toEqual([title('photos')]);
    expect($('#stdef-card').textContent).toContain(
      `Not shown, because this role cannot open them: ${title('storage')}`
    );
    expect(document.activeElement).toBe($('#stdef-role'));
    const options = $$('#stdef-add option').map((o) => o.value);
    expect(options).toContain('docker:jellyfin');
    expect(options).not.toContain('photos'); // pinned already
    $('#stdef-add').value = 'docker:jellyfin';
    btn('add').click();
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenLastCalledWith('/api/start/defaults/kid', {
        pins: ['photos', 'storage', 'docker:jellyfin'],
      })
    );
    await vi.waitFor(() => expect($('.stdef-preview').textContent).toContain('If shared with them'));
    setRole('helpers');
    expect($('#stdef-role option[value="helpers"]').textContent).toBe('Helpers'); // a custom role keeps its name
    expect($('#stdef-role option[value="kid"]').textContent).toBe('Kid');
  });

  it('a full list and an empty one say why; a change that does not save says so', async () => {
    replies['/api/start/defaults'] = {
      role: 'superadmin',
      pins: null,
      max: 2,
      roles: [{ id: 'guest', name: 'Guest', scopes: ['shares:read'], kib: false, pins: ['fm', 'photos'] }],
    };
    await mount();
    expect(btn('add').disabled).toBe(true);
    expect(btn('add').title).toBe('A role can have at most 2 pins.');
    api.put.mockRejectedValueOnce(new Error('500'));
    btn('remove', 'fm').click();
    await vi.waitFor(() => expect(toasts.pop()).toEqual(['That did not save. Try again.', 'error']));
    expect(rows()).toEqual([title('fm'), title('photos')]);
    btn('remove', 'fm').click();
    await vi.waitFor(() => expect(rows()).toEqual([title('photos')]));
    btn('remove', 'photos').click();
    await vi.waitFor(() => expect($('#stdef-card').textContent).toContain('Nothing pinned: people with this role'));
    expect($('#stdef-card').textContent).toContain('Nothing pinned that this role can open.');
    api.delete.mockRejectedValueOnce(new Error('500'));
    btn('reset').click();
    await vi.waitFor(() => expect(toasts.pop()).toEqual(['That did not save. Try again.', 'error']));
  });

  it('says so when the roles cannot be read', async () => {
    replies['/api/start/defaults'] = new Error('offline');
    replies['/api/apps/mine'] = new Error('offline');
    await mount();
    expect($('#stdef-card').textContent).toContain('The roles could not be read.');
  });

  it('axe finds nothing', async () => {
    replies['/api/apps/mine'] = { apps: [app('jellyfin')] };
    await mount();
    setRole('kid');
    const res = await axe.run($('#stdef-card'), { rules: { 'color-contrast': { enabled: false } } });
    expect(res.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.html).join(' | ')}`)).toEqual([]);
  });
});

describe('Settings › People asks for the editor (setui-b: no longer Appearance)', () => {
  const ask = async () => {
    KibotoEventBus.emit('settings:household-start', pane());
    await settle();
    await settle();
  };
  it('for an administrator, once per pane', async () => {
    setCurrentUser(OWNER);
    await ask();
    await vi.waitFor(() => expect($('#stdef-card')).not.toBeNull());
    await ask();
    expect($$('#stdef-card').length).toBe(1);
  });
  it('never for a member', async () => {
    setCurrentUser(MEMBER);
    await ask();
    await settle();
    expect($('#stdef-card')).toBeNull();
    expect(api.get).not.toHaveBeenCalledWith('/api/start/defaults');
  });
  it('Appearance’s Dock pane no longer draws it, even for an administrator', async () => {
    setCurrentUser(OWNER);
    KibotoEventBus.emit('settings:start-defaults', pane());
    await settle();
    await settle();
    expect($('#stdef-card')).toBeNull();
  });
});

describe('the phone’s sheet', () => {
  it('a sheet opened from the last sheet’s item stays open (Move to group… on a phone)', async () => {
    vi.useFakeTimers();
    try {
      const { showBottomSheet } = await import('../toast.js');
      const second = vi.fn();
      showBottomSheet({
        title: 'jellyfin',
        items: [
          {
            label: 'Move to group…',
            onClick: () => showBottomSheet({ title: 'Move jellyfin to', items: [{ label: 'Tools', onClick: second }] }),
          },
        ],
      });
      vi.runAllTimers();
      $('#mobile-bottom-sheet .sheet-action-item').click();
      vi.advanceTimersByTime(300); // the first sheet's closing would have hidden the second one
      expect($('#mobile-bottom-sheet').style.display).toBe('flex');
      expect($('#mobile-sheet-title').textContent).toBe('Move jellyfin to');
      $('#mobile-bottom-sheet .sheet-action-item').click();
      vi.advanceTimersByTime(300);
      expect(second).toHaveBeenCalled();
      expect($('#mobile-bottom-sheet').style.display).toBe('none');
    } finally {
      vi.useRealTimers();
    }
  });
});
