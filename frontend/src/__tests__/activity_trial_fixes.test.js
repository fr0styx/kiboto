/** A browser trial of the Activity app: the device in the reader's language, the desktop menu's
 *  Performance entry, the shortcuts a role is offered, My activity's words and spacing, one
 *  spelling of the Sign-ins tag. */
import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { setLanguage } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { deviceLabel } from '../device-name.js';
import { whoLine, entryRow } from '../components/activity-rows.js';
import { signinSentence } from '../components/history-signins.js';
import {
  SYSTEM_SHORTCUTS,
  allShortcuts,
  offeredShortcuts,
  createShortcutElement,
  openAddDesktopShortcutModal,
  closeAddDesktopShortcutModal,
  _resetShortcutsForTesting,
} from '../components/desktop-shortcuts.js';
import {
  initDesktopContextMenu,
  showDesktopContextMenu,
  hideDesktopContextMenu,
  _resetDesktopContextMenuForTesting,
} from '../components/desktop-context-menu.js';
import { canOpen } from '../route-access.js';
import en from '../locales/en.js';
import de from '../locales/de.js';
import es from '../locales/es.js';
import fr from '../locales/fr.js';
import zh from '../locales/zh.js';

const SRC = path.resolve(__dirname, '..');
const LOCALES = { en, de, es, fr, zh };

// the roles as the server gives them (backend/roles: scopes of each built-in role)
const ROLES = {
  admin: { username: 'alex', role_id: 'superadmin', scopes: ['*'] },
  viewer: {
    username: 'robin',
    role_id: 'auditor',
    scopes: ['system:view', 'hardware:read', 'logs:read', 'audit:read', 'storage:read'],
  },
  family: {
    username: 'sam',
    role_id: 'share_user',
    scopes: ['shares:read', 'shares:user_write', 'system:view', 'ai:knowledge:read'],
  },
  child: { username: 'kim', role_id: 'kid', scopes: ['shares:read', 'shares:user_write'] },
};

afterEach(async () => {
  KibotoEventBus.emit('session:user', null);
  await setLanguage('en');
});

describe('a device in the reader’s language', () => {
  it('reads the stored English pattern and writes it with the translated template', async () => {
    expect(deviceLabel('Chrome on Linux')).toBe('Chrome on Linux');
    await setLanguage('de');
    expect(deviceLabel('Chrome on Linux')).toBe('Chrome unter Linux');
    expect(deviceLabel('Samsung Internet on Android')).toBe('Samsung Internet unter Android');
    await setLanguage('zh');
    expect(deviceLabel('Safari on iPhone')).toBe('iPhone 上的 Safari');
  });

  it('leaves anything else as it was stored: a program, a system alone, an unknown system, nothing', async () => {
    await setLanguage('de');
    expect(deviceLabel('curl')).toBe('curl');
    expect(deviceLabel('Linux')).toBe('Linux');
    expect(deviceLabel('Den PC on Moonbase')).toBe('Den PC on Moonbase');
    expect(deviceLabel(' on Linux')).toBe(' on Linux');
    expect(deviceLabel('')).toBe('');
    expect(deviceLabel(undefined)).toBe('');
  });

  it('the Activity rows, their details and the new-device sentence show it translated', async () => {
    await setLanguage('de');
    const row = {
      key: 'c:1',
      source: 'change',
      person: 'alex',
      trigger: 'person',
      device: 'Firefox on Windows',
      address: '192.0.2.4',
      category: 'settings',
      result: 'ok',
      ts: 1764800000,
      text: 'Changed system settings',
    };
    expect(whoLine(row)).toBe('alex · Firefox unter Windows · 192.0.2.4');
    const li = entryRow(row, { actions: false, admin: true });
    expect(li.querySelector('.actlog-facts').textContent).toContain('Firefox unter Windows');
    expect(li.querySelector('.actlog-json').textContent).toContain('"device": "Firefox on Windows"'); // as stored
    expect(whoLine({ ...row, device: '' })).toBe('alex · 192.0.2.4');
    expect(
      entryRow({ ...row, device: '', address: '' }, { actions: false }).querySelector('.actlog-facts').textContent
    ).toContain('—');
    // the facts say where in words; the address itself is only under an administrator's Technical details
    expect(li.querySelector('.actlog-facts').textContent).not.toContain('192.0.2.4');
    expect(li.querySelector('.actlog-json').textContent).toContain('192.0.2.4');
    expect(
      signinSentence({
        event_type: 'auth.login.new_device',
        actor_username: 'alex',
        details: { device: 'Chrome on Mac' },
      })
    ).toContain('Chrome unter Mac');
    expect(signinSentence({ event_type: 'auth.login.new_device', actor_username: 'alex', details: {} })).toContain('?');
  });

  it('the server’s list of systems is the one the page reads (known_devices.py _SYSTEMS)', () => {
    const py = fs.readFileSync(path.resolve(SRC, '../../backend/services/known_devices.py'), 'utf8');
    const block = py.slice(py.indexOf('_SYSTEMS = ('), py.indexOf(')\n\n', py.indexOf('_SYSTEMS = (')));
    const names = [...block.matchAll(/\("[^"]+", "([^"]+)"\)/g)].map((m) => m[1]);
    expect(names.length).toBeGreaterThan(5);
    expect(py).toContain('return f"{browser} on {system}"');
    for (const name of names) expect(deviceLabel(`Edge on ${name}`)).toBe(`Edge on ${name}`);
  });
});

describe('the desktop menu’s Performance entry', () => {
  const html = fs.readFileSync(path.resolve(SRC, 'windows/desktop-menus.html'), 'utf8');

  it('is called Performance, like the page it opens, in every language', () => {
    const item = html.match(/<div class="context-menu-item"[^>]*data-action="activity"[^>]*>[\s\S]*?<\/div>/)[0];
    expect(item).toContain('data-route="performance"');
    expect(item).toContain('data-i18n="ctx.activity">Performance<');
    for (const [lang, dict] of Object.entries(LOCALES)) {
      expect(dict['ctx.activity'], lang).toBe(dict['mgmt.sidebar_activity']);
    }
    expect(de['ctx.activity']).toBe('Leistung');
    // the menu offers no other app, so it does not offer the Activity app either
    expect(html.match(/data-action="app-/g)).toBeNull();
  });

  describe('for an account that cannot open it', () => {
    beforeEach(() => {
      _resetDesktopContextMenuForTesting();
      document.body.innerHTML = `
        <div id="desktop-context-menu" style="display:none; position:fixed;">
          <div class="context-menu-item" tabindex="0" data-action="fullscreen">Toggle fullscreen</div>
          <div class="context-menu-item" tabindex="0" data-action="activity" data-route="performance">Performance</div>
          <div class="context-menu-item" tabindex="0" data-action="lock">Lock workspace</div>
        </div>`;
      initDesktopContextMenu();
    });
    afterEach(() => hideDesktopContextMenu());

    it('is hidden, and the arrow keys step over it', () => {
      KibotoEventBus.emit('session:user', ROLES.child);
      const [full, perf, lock] = document.querySelectorAll('.context-menu-item');
      expect(perf.hidden).toBe(true);
      showDesktopContextMenu(10, 10);
      expect(document.activeElement).toBe(full);
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
      expect(document.activeElement).toBe(lock);
    });

    it('stays for an administrator and a Viewer', () => {
      for (const role of [ROLES.admin, ROLES.viewer]) {
        KibotoEventBus.emit('session:user', role);
        expect(document.querySelector('[data-action="activity"]').hidden).toBe(false);
      }
    });
  });
});

describe('the shortcuts each role is offered', () => {
  beforeEach(() => {
    localStorage.clear();
    document.body.innerHTML = '<div id="desktop-icons-container"></div>';
    _resetShortcutsForTesting();
  });

  const EXPECTED_SYSTEM = {
    admin: SYSTEM_SHORTCUTS.map((s) => s.id),
    viewer: [
      'storage-desktop-icon',
      'activity-desktop-icon',
      'activity-app-desktop-icon',
      'hardware-desktop-icon',
      'ups-desktop-icon',
    ],
    family: ['activity-app-desktop-icon'],
    child: ['activity-app-desktop-icon'],
  };
  const systemIds = new Set(SYSTEM_SHORTCUTS.map((s) => s.id));

  for (const [role, ids] of Object.entries(EXPECTED_SYSTEM)) {
    it(`${role}: only the places the pages let them open`, () => {
      const user = ROLES[role];
      const offered = offeredShortcuts(user);
      expect(offered.filter((s) => systemIds.has(s.id)).map((s) => s.id)).toEqual(ids);
      for (const s of offered) expect(!s.route || canOpen(s.route, user)).toBe(true);
    });
  }

  it('every shortcut to a Settings page names its gate; only the Activity app has none', () => {
    expect(SYSTEM_SHORTCUTS.filter((s) => !s.route).map((s) => s.id)).toEqual(['activity-app-desktop-icon']);
    expect(offeredShortcuts(null)).toHaveLength(allShortcuts().length); // not known yet: all shown
  });

  it('the dialog lists only what the signed-in child may open', () => {
    KibotoEventBus.emit('session:user', ROLES.child);
    openAddDesktopShortcutModal();
    const cards = document.querySelectorAll('#pane-system-shortcuts .shortcut-toggle-btn');
    const shownIds = [...cards].map((b) => b.dataset.shortcutId);
    expect(shownIds).toEqual(offeredShortcuts(ROLES.child).map((s) => s.id));
    expect(shownIds).toContain('activity-app-desktop-icon');
    expect(shownIds).not.toContain('containers-desktop-icon');
    expect(shownIds).not.toContain('settings-desktop-icon');
    closeAddDesktopShortcutModal();
  });

  it('a shortcut added before hides for an account that cannot open its page', () => {
    KibotoEventBus.emit('session:user', ROLES.child);
    const perf = createShortcutElement({ id: 'activity-desktop-icon', targetSection: 'mgmt-sec-activity' });
    expect(perf.dataset.route).toBe('performance');
    expect(perf.hidden).toBe(true);
    const app = createShortcutElement({ id: 'activity-app-desktop-icon', app: 'activity' });
    expect(app.hidden).toBe(false);
    KibotoEventBus.emit('session:user', ROLES.admin);
    expect(createShortcutElement({ id: 'activity-desktop-icon' }).hidden).toBe(false);
  });
});

describe('My activity', () => {
  it('says who else sees it from the roles the server lists, in every language', () => {
    for (const d of [en, de, es, fr, zh]) expect(d['actlog.mine_who']).toContain('{roles}');
    const js = fs.readFileSync(path.resolve(SRC, 'components/my-activity.js'), 'utf8');
    expect(js).toContain(en['actv.mine_what']); // the fallback is the English text
  });

  it('its line keeps a space from the tools after it; tags keep their spelling', () => {
    const css = fs.readFileSync(path.resolve(SRC, 'styles/activity-lazy.css'), 'utf8');
    expect(css).toMatch(/\.actapp-line \{ margin-right: auto;/);
    expect(css).toMatch(/\.actlog \.kb-tag--plain \{ text-transform: none; \}/);
    expect(en['actlog.cat.signins']).toBe('Sign-ins');
  });
});

describe('the automatic time zone change has words of its own', () => {
  it('in every language', () => {
    for (const [lang, dict] of Object.entries(LOCALES)) expect(dict['actlog.l.tz_detected'], lang).toBeTruthy();
  });
});
