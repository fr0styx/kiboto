/** setui-a: "Show advanced tools" is gone. Nothing hides behind a global switch: every page, icon,
 *  command and Start entry shows for whoever may open it, and only their rights decide. */
import { describe, it, expect } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { APPS } from '../app-registry.js';
import { canOpen, hasScope } from '../route-access.js';
import { visibleApps } from '../components/start/start-model.js';
import { DESKTOP_KEYS } from '../account-desktop-prefs.js';

const read = (p) => readFileSync(resolve(__dirname, '..', p), 'utf8');

describe('no Advanced switch anywhere', () => {
  it('the switch, its module and its marks are gone from the markup', () => {
    expect(existsSync(resolve(__dirname, '../advanced.js'))).toBe(false);
    for (const file of ['windows/management-window.html', '../index.html']) {
      const html = read(file);
      expect(html, file).not.toMatch(/data-advanced-(only|section|tab)/);
      expect(html, file).not.toContain('mgmt-advanced-switch');
    }
    expect(read('styles/management-lazy.css')).not.toContain('kb-advanced-off');
  });

  it('the account no longer stores a folded Advanced group', () => {
    expect(DESKTOP_KEYS).not.toContain('kiboto_sidebar_advanced_open');
  });

  it('Start lists the places that waited for the switch, for the owner; a kid still sees none', () => {
    const owner = { id: 'u1', role_id: 'superadmin', scopes: ['*'], ai: {} };
    const kid = { id: 'u3', role_id: 'kid', scopes: ['shares:read'], ai: {} };
    const ids = (user) => visibleApps(APPS, { user, canOpen, hasScope, hasLcd: () => false }).map((a) => a.id);
    for (const id of ['containers', 'vm', 'drive-health']) {
      expect(ids(owner), id).toContain(id);
      expect(ids(kid), id).not.toContain(id);
    }
  });
});
