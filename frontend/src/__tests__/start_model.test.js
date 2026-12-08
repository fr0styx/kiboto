// The Start menu's rules without a page (stage 2): folding and the fixed ranking tiers, the role's
// pins and who sees what, the pins and view kept per person, and the arrow keys in a grid.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import {
  HIDDEN_STORE,
  PIN_ROW,
  SEEN_STORE,
  hiddenKeys,
  compactFor,
  markOpened,
  noteSeen,
  pinIfRoom,
  setRoleDefaults,
  readSeen,
  setAutoFill,
  setHidden,
  DEFAULT_PINS,
  PINS_STORE,
  VIEW_STORE,
  byName,
  defaultPins,
  fold,
  isPinned,
  mayList,
  nextIndex,
  oneEditApart,
  pinsFor,
  readView,
  search,
  setPinned,
  storedPins,
  tier,
  visibleApps,
  words,
  writeView,
} from '../components/start/start-model.js';
import { APPS } from '../app-registry.js';
import { canOpen, hasScope } from '../route-access.js';
import { KibotoEventBus } from '../event-bus.js';

const ROLES = {
  superadmin: ['*'],
  storage_admin: ['storage:*', 'shares:*', 'hardware:read', 'backup:read', 'system:view', 'logs:read'],
  app_operator: ['containers:*', 'system:view', 'logs:read', 'ai:knowledge:read'],
  backup_operator: ['backup:*', 'storage:read', 'shares:read', 'system:view', 'logs:read', 'ai:knowledge:read'],
  share_user: ['shares:read', 'shares:user_write', 'system:view', 'ai:knowledge:read'],
  guest: ['shares:read'],
  kid: ['shares:read', 'shares:user_write'],
  auditor: ['system:view', 'hardware:read', 'logs:read', 'audit:read', 'storage:read'],
};
const person = (role, ai = { chat: false }) => ({ id: `u-${role}`, role_id: role, scopes: ROLES[role], ai });
const gates = (user, { advanced = false, lcd = false } = {}) => ({
  user,
  canOpen,
  hasScope,
  advancedOn: () => advanced,
  hasLcd: () => lcd,
});
const ids = (user, o) => visibleApps(APPS, gates(user, o)).map((a) => a.id);

describe('folding', () => {
  it('folds accents, width, case and the letters with no decomposition', () => {
    expect(fold('Café')).toBe('cafe');
    expect(fold('Ｄｏｃｋｅｒ')).toBe('docker');
    expect(fold('Straße')).toBe('strasse');
    expect(fold('İstanbul Øre Łódź')).toBe('istanbul ore lodz');
    expect(fold('Æsir Œuvre')).toBe('aesir oeuvre');
    expect(fold(null)).toBe('');
  });
  it('splits names into words on spaces, punctuation, camelCase and Han runs', () => {
    expect(words('Drive-Health monitor')).toEqual(['drive', 'health', 'monitor']);
    expect(words('myApps')).toEqual(['my', 'apps']);
    expect(words('Kiboto文件')).toEqual(['kiboto', '文件']);
  });
  it('one edit apart: changed, added, dropped or swapped letters', () => {
    expect(oneEditApart('files', 'files')).toBe(true);
    expect(oneEditApart('fiels', 'files')).toBe(true); // swapped
    expect(oneEditApart('filss', 'files')).toBe(true); // changed
    expect(oneEditApart('file', 'files')).toBe(true); // dropped
    expect(oneEditApart('filees', 'files')).toBe(true); // added
    expect(oneEditApart('flies', 'filex')).toBe(false);
    expect(oneEditApart('fi', 'files')).toBe(false);
  });
});

describe('ranking tiers', () => {
  const item = (name, keys = []) => ({ name, keys });
  it('gives each kind of match its fixed tier', () => {
    expect(tier('photos', item('Photos'))).toBe(1);
    expect(tier('pho', item('Photos'))).toBe(2);
    expect(tier('expl', item('File Explorer'))).toBe(3);
    expect(tier('fe', item('File Explorer'))).toBe(4);
    expect(tier('album', item('Photos', ['albums', 'camera']))).toBe(5);
    expect(tier('rer', item('File Explorer'))).toBe(6);
    expect(tier('r', item('File Explorer'))).toBe(0); // one Latin letter matches only at word starts
    expect(tier('件', item('文件'))).toBe(6); // one Han character is enough
    expect(tier('exlporer', item('File Explorer'))).toBe(7); // a typo, 4+ letters
    expect(tier('xyzzy', item('File Explorer'))).toBe(0);
    expect(tier('', item('Photos'))).toBe(0);
  });
  it('sorts by tier, then by name, and finds accented names typed plainly', () => {
    const items = [item('Videos'), item('Drive Health', ['disk']), item('Disk usage'), item('Dateien'), item('Café')];
    expect(search('d', items, 'en').map((i) => i.name)).toEqual(['Dateien', 'Disk usage', 'Drive Health']);
    expect(search('disk', items, 'en').map((i) => i.name)).toEqual(['Disk usage', 'Drive Health']);
    expect(search('cafe', items, 'en').map((i) => i.name)).toEqual(['Café']);
    expect(search('  ', items)).toEqual([]);
  });
  it('keeps results in the same order while the same word is typed', () => {
    const items = [item('Files'), item('File Explorer'), item('Profiles')];
    const order = (q) => search(q, items, 'en').map((i) => i.name);
    expect(order('fil')).toEqual(['File Explorer', 'Files', 'Profiles']);
    expect(order('file')).toEqual(['File Explorer', 'Files', 'Profiles']);
  });
  it('sorts A–Z in the reader’s language', () => {
    expect(byName([{ name: 'Zeta' }, { name: 'Äpfel' }, { name: 'beta' }], 'de').map((i) => i.name)).toEqual([
      'Äpfel',
      'beta',
      'Zeta',
    ]);
  });
});

describe('who sees what', () => {
  it('lists nothing until the account is known', () => {
    expect(ids(null)).toEqual([]);
    expect(mayList(null, gates(person('guest')))).toBe(false);
  });
  it('a guest sees Files, Photos, Videos and the places open to everyone', () => {
    const seen = ids(person('guest'));
    expect(seen).toEqual(expect.arrayContaining(['fm', 'photos', 'videos', 'management']));
    expect(seen).not.toContain('containers');
    expect(seen).not.toContain('users');
    expect(seen).not.toContain('kib'); // no AI switch for guests
  });
  it('the compact view starts by role, not by how many entries a person has', () => {
    for (const role of ['guest', 'kid']) expect(compactFor(role), role).toBe(true);
    const regular = [
      'superadmin',
      'admin',
      'storage_admin',
      'app_operator',
      'backup_operator',
      'share_user',
      'auditor',
    ];
    for (const role of [...regular, 'custom', '']) expect(compactFor(role), role).toBe(false);
    expect(compactFor(undefined)).toBe(false);
  });
  it('Kib only when the household lets this role ask it', () => {
    expect(ids(person('kid'))).not.toContain('kib');
    expect(ids(person('kid', { chat: true }))).toContain('kib');
  });
  it('Advanced places and the front screen only when they apply', () => {
    const owner = person('superadmin', { chat: true });
    expect(ids(owner)).not.toContain('containers');
    expect(ids(owner, { advanced: true })).toContain('containers');
    expect(ids(owner, { advanced: true })).not.toContain('console');
    expect(ids(owner, { advanced: true, lcd: true })).toContain('console');
    expect(ids(owner)).not.toContain('myapps'); // listed one by one instead
    expect(ids(owner)).not.toContain('notif');
  });
  it('an entry gated by scopes alone', () => {
    const entry = { id: 'x', scopes: ['backup:read'] };
    expect(mayList(entry, gates(person('backup_operator')))).toBe(true);
    expect(mayList(entry, gates(person('kid')))).toBe(false);
  });
  it('each role’s pins are apps it may open (shown pins are filtered again)', () => {
    for (const [role, pins] of Object.entries(DEFAULT_PINS)) {
      const user = person(role, { chat: true });
      const visible = new Set(ids(user, { advanced: true }));
      const shown = pinsFor(role, visible);
      expect(shown.length, role).toBeGreaterThan(0);
      expect(
        pins.every((id) => APPS.some((a) => a.id === id)),
        role
      ).toBe(true);
    }
    expect(defaultPins('kid')).not.toContain('management'); // Settings stays in All apps for children
    expect(defaultPins('someone-new')).toEqual(DEFAULT_PINS.share_user);
  });
});

describe('the pins and the view follow the person', () => {
  beforeEach(() => localStorage.clear());

  it('starts from the role’s pins and keeps the person’s own list from the first change', () => {
    const changed = vi.fn();
    KibotoEventBus.on('desktop-prefs:changed', changed);
    expect(storedPins()).toBeNull();
    expect(isPinned('photos', 'kid')).toBe(true);
    setPinned('photos', false, 'kid');
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).toEqual(['videos', 'fm']);
    setPinned('calendar', true, 'kid');
    expect(storedPins()).toEqual(['videos', 'fm', 'calendar']);
    expect(changed).toHaveBeenCalledTimes(2);
    KibotoEventBus.off?.('desktop-prefs:changed', changed);
  });
  it('shows stored pins in order, once, and only those the person may open now', () => {
    localStorage.setItem(PINS_STORE, JSON.stringify(['videos', 'gone', 'videos', 'fm', 42]));
    expect(pinsFor('kid', new Set(['fm', 'videos']))).toEqual(['videos', 'fm']);
    expect(storedPins()).toEqual(['videos', 'gone', 'videos', 'fm']); // unknown ids stay stored
  });
  it('reads a damaged list as none', () => {
    localStorage.setItem(PINS_STORE, '{oops');
    expect(storedPins()).toBeNull();
    localStorage.setItem(PINS_STORE, '{"a":1}');
    expect(storedPins()).toBeNull();
  });
  it('A–Z is the default view; Groups is kept', () => {
    expect(readView()).toBe('az');
    writeView('groups');
    expect(localStorage.getItem(VIEW_STORE)).toBe('groups');
    expect(readView()).toBe('groups');
    writeView('anything');
    expect(readView()).toBe('az');
  });
});

describe('the household’s apps (stage 3)', () => {
  beforeEach(() => {
    localStorage.clear();
    setAutoFill([]);
  });

  it('apps shared with the person fill the role’s first row, before Settings, counting only what they see', () => {
    setAutoFill(['docker:a', 'docker:b', 'fm']);
    expect(defaultPins('app_operator')).toEqual(['fm', 'containers', 'docker:a', 'docker:b', 'management']);
    expect(defaultPins('kid')).toEqual(['photos', 'videos', 'fm', 'docker:a', 'docker:b']);
    const seen = new Set(['fm', 'management', 'docker:a', 'docker:b']);
    expect(pinsFor('app_operator', seen)).toEqual(['fm', 'docker:a', 'docker:b', 'management']);
    setAutoFill(Array.from({ length: 12 }, (_, i) => `docker:${i}`));
    expect(defaultPins('share_user')).toHaveLength(PIN_ROW);
  });
  it('a newly shared app goes into Pinned only while the row has room', () => {
    localStorage.setItem(PINS_STORE, JSON.stringify(['fm', 'management']));
    const seen = new Set(['fm', 'management', 'docker:a']);
    expect(pinIfRoom('docker:a', 'share_user', seen)).toBe(true);
    expect(storedPins()).toEqual(['fm', 'docker:a', 'management']);
    expect(pinIfRoom('docker:a', 'share_user', seen)).toBe(false); // there already
    localStorage.setItem(PINS_STORE, JSON.stringify(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']));
    expect(pinIfRoom('docker:z', 'share_user', new Set(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']))).toBe(false);
    localStorage.setItem(PINS_STORE, JSON.stringify(['fm']));
    expect(pinIfRoom('docker:z', 'share_user', new Set(['fm']))).toBe(true);
    expect(storedPins()).toEqual(['fm', 'docker:z']); // no Settings: at the end
  });
  it('a newly shared app does not freeze the role’s pins into the person’s own (OS9-UI-17)', () => {
    setAutoFill(['docker:a']);
    const seen = new Set(['fm', 'photos', 'management', 'docker:a', 'backup']);
    expect(pinIfRoom('docker:a', 'share_user', seen)).toBe(false);
    expect(storedPins()).toBeNull();
    expect(pinsFor('share_user', seen)).toEqual(['fm', 'photos', 'docker:a', 'management']);
    setRoleDefaults(['backup', 'management']); // the household's pins for the role, set later
    expect(pinsFor('share_user', seen)).toEqual(['backup', 'docker:a', 'management']);
    setRoleDefaults(null);
  });
  it('keeps the apps the person hid', () => {
    setHidden('docker:a', true);
    setHidden('docker:b', true);
    setHidden('docker:a', false);
    expect([...hiddenKeys()]).toEqual(['docker:b']);
    localStorage.setItem(HIDDEN_STORE, '{bad');
    expect(hiddenKeys().size).toBe(0);
  });
  it('the first list is all seen; later new apps are New until opened', () => {
    expect(readSeen()).toBeNull();
    expect(noteSeen(['docker:a']).added).toEqual([]);
    const next = noteSeen(['docker:a', 'docker:b']);
    expect(next.added).toEqual(['docker:b']);
    expect([...next.fresh]).toEqual(['docker:b']);
    expect([...noteSeen(['docker:a', 'docker:b']).fresh]).toEqual(['docker:b']); // still New
    markOpened('docker:b');
    markOpened('docker:x'); // not New: nothing changes
    expect(readSeen()).toEqual({ known: ['docker:a', 'docker:b'], fresh: [] });
    localStorage.setItem(SEEN_STORE, JSON.stringify({ known: 'x' }));
    expect(readSeen()).toBeNull();
    localStorage.setItem(SEEN_STORE, '{bad');
    expect(readSeen()).toBeNull();
  });
});

describe('arrow keys in a grid', () => {
  const o = { cols: 4, count: 10 };
  it('moves by one sideways and by a row up and down', () => {
    expect(nextIndex(0, 'ArrowRight', o)).toBe(1);
    expect(nextIndex(1, 'ArrowLeft', o)).toBe(0);
    expect(nextIndex(1, 'ArrowDown', o)).toBe(5);
    expect(nextIndex(5, 'ArrowUp', o)).toBe(1);
  });
  it('steps into a short last row, and says when a key leaves the grid', () => {
    expect(nextIndex(7, 'ArrowDown', o)).toBe(9); // row below is short: its last item
    expect(nextIndex(9, 'ArrowDown', o)).toBe(-1);
    expect(nextIndex(9, 'ArrowRight', o)).toBe(-1);
    expect(nextIndex(0, 'ArrowLeft', o)).toBe(-1);
    expect(nextIndex(2, 'ArrowUp', o)).toBe(-1);
  });
  it('Home and End go to the row’s ends, with Ctrl to the grid’s', () => {
    expect(nextIndex(6, 'Home', o)).toBe(4);
    expect(nextIndex(6, 'End', o)).toBe(7);
    expect(nextIndex(9, 'End', o)).toBe(9);
    expect(nextIndex(6, 'Home', { ...o, ctrl: true })).toBe(0);
    expect(nextIndex(6, 'End', { ...o, ctrl: true })).toBe(9);
  });
  it('swaps Left and Right in a right-to-left page, and ignores other keys', () => {
    expect(nextIndex(1, 'ArrowLeft', { ...o, rtl: true })).toBe(2);
    expect(nextIndex(1, 'ArrowRight', { ...o, rtl: true })).toBe(0);
    expect(nextIndex(3, 'x', o)).toBe(3);
    expect(nextIndex(2, 'ArrowDown', { cols: 0, count: 4 })).toBe(3); // no columns read: one column
  });
});
