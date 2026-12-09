/** VM redesign (vmui-a): an owner with Advanced off still finds Virtual machines through Start's
 *  search, which says how to turn Advanced on (who has it is unchanged); and the first-load sheet
 *  drops the old card buttons' rules, which no code draws any more. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

const { APPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { advancedOffItems, pointToAdvancedSwitch } = await import('../components/start/start-model.js');

const OWNER = { id: 'u1', role_id: 'admin', scopes: ['*'], ai: {} };
const KID = { id: 'u3', role_id: 'kid', scopes: ['shares:read'], ai: {} };
const ctx = (user, on) => ({ user, canOpen, hasScope, advancedOn: () => on, hasLcd: () => false });

describe('Advanced off: Start still points to the hidden places', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    delete (/** @type {any} */ (window).openManagementWindow);
  });

  it('finds Virtual machines by search only, says how to turn Advanced on, and opens that switch', () => {
    const point = vi.fn();
    const found = advancedOffItems(APPS, ctx(OWNER, false), point);
    const vm = found.find((i) => i.key === 'adv-vm');
    expect(vm).toBeTruthy();
    expect(vm.listed).toBe(false); // never in Pinned or All apps
    expect(vm.keys).toContain('virtual machine');
    expect(vm.label()).toContain('Turn on “Show advanced tools” in Settings to use it');
    expect(String(vm.extraHtml())).toContain('Show advanced tools');
    vm.open();
    expect(point).toHaveBeenCalledTimes(1);
    const menu = vm.menu({ activate: point });
    expect(menu).toHaveLength(1); // Open only: nothing to pin while it is hidden
  });

  it('adds nothing with Advanced on, nor for a person the place is closed to', () => {
    expect(advancedOffItems(APPS, ctx(OWNER, true))).toEqual([]);
    expect(advancedOffItems(APPS, ctx(KID, false)).map((i) => i.key)).not.toContain('adv-vm');
  });

  it('opens Settings at the switch, and the focus stays there after the window takes its own (VM trial)', async () => {
    document.body.innerHTML =
      '<div id="mgmt"><button id="min">_</button><div class="mgmt-advanced-row"><input type="checkbox" id="adv"></div></div>';
    // the window loads first, then focuses its own first control in the next frame (window-focus.js)
    const open = vi.fn(async () => {
      await Promise.resolve();
      requestAnimationFrame(() => document.getElementById('min')?.focus());
    });
    /** @type {any} */ (window).openManagementWindow = open;
    const hit = await pointToAdvancedSwitch();
    await new Promise((r) => setTimeout(r, 60)); // every frame the window asked for has run
    expect(open).toHaveBeenCalled();
    expect(document.activeElement?.id).toBe('adv');
    expect(hit?.classList.contains('sset-hit')).toBe(true); // highlighted like Settings' own search does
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
