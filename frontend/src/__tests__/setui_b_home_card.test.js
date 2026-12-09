/**
 * setui-b: the Overview's account card is a row with the person's picture or initial, their name and
 * role, and two real buttons. A trial saw it as a tall empty box with grey browser buttons: .kb-card
 * stacks its children, and the buttons' class (btn-secondary) had no style anywhere.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { signIn, OWNER } from './helpers/signed-in.js';
import { drawTiles, paintAccount } from '../components/management/settings-home.js';

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const STYLES = resolve(__dirname, '../styles');
const SHEETS = readdirSync(STYLES)
  .filter((f) => f.endsWith('.css'))
  .map((f) => readFileSync(resolve(STYLES, f), 'utf8'))
  .join('\n');
const SAM = { ...OWNER, display_name: 'Sam', role_id: 'superadmin', mfa_enabled: false, scopes: ['*'] };

/** The rule of the window sheet for one selector, as written there. */
function ruleOf(sheet, selector) {
  const m = new RegExp(`(?:^|\\n)${selector.replace(/[.]/g, '\\.')} \\{([^}]*)\\}`).exec(sheet);
  return m ? m[1] : '';
}

/** True when some sheet styles this class as a selector of its own. */
const styled = (cls) => new RegExp(`\\.${cls}(?![\\w-])[^{]*\\{`).test(SHEETS);

describe('the Overview account card', () => {
  beforeEach(() => {
    const doc = new DOMParser().parseFromString(MW, 'text/html');
    document.body.innerHTML = '';
    document.body.append(/** @type {Element} */ (doc.getElementById('management-hub-view')));
    signIn(SAM);
  });

  it('draws the name, the role and the picture when the person has one', () => {
    expect(paintAccount(document, { ...SAM, avatar_url: '/api/auth/avatar/sam.webp' })).toBe(true);
    expect(document.getElementById('mgmt-home-name')?.textContent).toBe('Sam');
    expect(document.getElementById('mgmt-home-account-line')?.textContent).toContain('two-step sign-in off');
    const img = /** @type {HTMLImageElement} */ (document.querySelector('#mgmt-home-avatar img.kb-avatar-img'));
    expect(img.getAttribute('src')).toContain('/api/auth/avatar/sam.webp');
    paintAccount(document, SAM);
    expect(document.getElementById('mgmt-home-avatar')?.textContent).toBe('S'); // no picture: the initial
  });

  it('its buttons and the tiles’ buttons carry the app’s button style, which a sheet defines', () => {
    drawTiles(document);
    const buttons = [...document.querySelectorAll('#mgmt-home-account button, .mgmt-home-tile button')];
    expect(buttons.length).toBeGreaterThanOrEqual(2);
    for (const b of buttons) {
      expect(b.classList.contains('btn-pill-toggle'), b.outerHTML).toBe(true);
      for (const cls of b.classList) if (cls.startsWith('btn-')) expect(styled(cls), cls).toBe(true);
    }
    expect(MW).not.toContain('btn-secondary');
  });

  it('is a row, though .kb-card stacks its children, and its picture has a circle of its own', () => {
    const sheet = readFileSync(resolve(STYLES, '60-mgmt-window.css'), 'utf8');
    expect(document.getElementById('mgmt-home-account')?.classList.contains('kb-card')).toBe(true);
    expect(ruleOf(sheet, '.mgmt-home-account')).toMatch(/flex-direction:\s*row/);
    expect(ruleOf(sheet, '.mgmt-home-avatar')).toMatch(/background:\s*var\(--kb-/);
  });
});
