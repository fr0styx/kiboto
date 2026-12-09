/** VM redesign (vmui-a): Virtual machines in Start (the Advanced switch that hid it is gone: setui-a);
 *  and the first-load sheet drops the old card buttons' rules, which no code draws any more. */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

const { APPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { visibleApps } = await import('../components/start/start-model.js');

const OWNER = { id: 'u1', role_id: 'admin', scopes: ['*'], ai: {} };
const KID = { id: 'u3', role_id: 'kid', scopes: ['shares:read'], ai: {} };
const ctx = (user) => ({ user, canOpen, hasScope, hasLcd: () => false });

describe('Virtual machines in Start for whoever may open them (no Advanced switch: setui-a)', () => {
  it('an owner finds Virtual machines listed like any app; a kid does not', () => {
    expect(visibleApps(APPS, ctx(OWNER)).map((a) => a.id)).toContain('vm');
    expect(visibleApps(APPS, ctx(KID)).map((a) => a.id)).not.toContain('vm');
    expect(APPS.some((a) => 'advanced' in a)).toBe(false); // no entry waits for a switch
  });
});

const ROOT = resolve(__dirname, '..');
const DEAD = [
  'pause',
  'acpi',
  'console',
  'edit',
  'delete',
  'more-sheet',
  'clone',
  'gui',
  'resume',
  'restart',
  'snapshot',
];

function files(dir, out = []) {
  for (const n of readdirSync(dir)) {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) {
      if (n !== 'styles' && n !== '__tests__') files(p, out);
    } else if (/\.(js|html)$/.test(n)) out.push(p);
  }
  return out;
}

describe('the old VM card buttons are gone from the first-load sheet', () => {
  it('no code draws them and the sheet has no rule for them; the live ones keep theirs', () => {
    const code = files(ROOT)
      .map((p) => readFileSync(p, 'utf8'))
      .join('\n');
    const sheet = readFileSync(join(ROOT, 'styles/25-mobile-ergonomics.css'), 'utf8');
    for (const d of DEAD) {
      const re = new RegExp(`btn-vm-${d}(?![a-z-])`);
      expect(re.test(code), `btn-vm-${d} in code`).toBe(false);
      expect(re.test(sheet), `btn-vm-${d} in the sheet`).toBe(false);
    }
    // a shutting-down card's "Turn off now" is no longer hidden on phones by the old "more" sheet's rule
    expect(sheet).not.toMatch(/\.vm-card-actions \.btn-vm-force-off/);
    for (const live of ['btn-vm-action', 'btn-vm-start', 'btn-vm-stop', 'btn-vm-snapshots'])
      expect(sheet).toContain(`.${live}`);
  });
});
