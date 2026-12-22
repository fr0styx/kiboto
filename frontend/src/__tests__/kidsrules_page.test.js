/**
 * kidsrules-1: Settings › People › Kids' rules drawn as the SettingsKidsRules boards draw it. The page has
 * its own head (Settings › People, the name, one line); a card holds a row per kid or guest with their
 * initial, "May sign in" and "Their devices", the Hide explicit songs switch and the two buttons at the end;
 * a line under it says the switch starts off; Kib's card has a row per role with Ask Kib and AI search,
 * which save as Kib's settings do. What each rule does is unchanged.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { kidsRulesHtml, renderKidsRules, saveAi } from '../components/kids-rules.js';

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const USERS = [
  { id: 1, username: 'sam', role_id: 'superadmin' },
  {
    id: 2,
    username: 'den',
    display_name: 'Den',
    role_id: 'kid',
    signin_hours: { days: [0, 1, 2, 3, 4], start: '07:00', end: '20:00' },
  },
  { id: 3, username: 'jo', display_name: 'Jo', role_id: 'guest' },
];
const ACCESS = {
  roles: [
    { id: 'superadmin', on: true, locked: true },
    { id: 'guest', on: true, search: false },
    { id: 'kid', on: false, search: true },
  ],
};
const FILTER = { people: { den: { devices: ['192.0.2.20'] } } };
const MUSIC = { hide_explicit: ['2'] };

function draw(...args) {
  const box = document.createElement('div');
  box.innerHTML = String(kidsRulesHtml(...args));
  return box;
}

/** The Kids' rules part of the real window markup, with its sidebar entry. */
function page() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  const part = /** @type {HTMLElement} */ (doc.getElementById('ppl-kids'));
  const entry = /** @type {HTMLElement} */ (doc.querySelector('[data-settings-page="people/kids"]'));
  document.body.append(entry, part);
  return part;
}

beforeEach(() => {
  api.get.mockReset();
  api.put.mockReset();
  showToast.mockReset();
});
afterEach(() => {
  document.body.innerHTML = '';
  delete (/** @type {any} */ (window).openManagementSection);
});

describe("the page's head", () => {
  it('draws its own head: Settings › People, the name and one line, and changes save at once', () => {
    const part = page();
    expect(document.querySelector('[data-settings-page="people/kids"]').hasAttribute('data-own-head')).toBe(true);
    const head = part.querySelector('header.sth-head');
    expect([...head.querySelectorAll('.sth-crumb')].map((b) => b.getAttribute('data-kids-open'))).toEqual([
      'settings/overview',
      'settings/people/people',
    ]);
    expect(head.querySelector('.sth-title').textContent).toBe("Kids' rules");
    expect(head.querySelector('.sth-line').getAttribute('data-i18n')).toBe('kids.desc');
    expect(head.querySelector('.sth-saves')).not.toBeNull();
    expect(part.querySelector('#kids-rules-mount')).not.toBeNull();
  });

  it('opens the Overview and People from the crumbs once the cards are drawn', async () => {
    const part = page();
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    api.get.mockResolvedValue(null);
    await renderKidsRules(part.querySelector('#kids-rules-mount'), USERS, {});
    const [settings, people] = part.querySelectorAll('[data-kids-open]');
    /** @type {HTMLElement} */ (settings).click();
    /** @type {HTMLElement} */ (people).click();
    expect(open.mock.calls).toEqual([['settings/overview'], ['settings/people/people']]);
  });
});

describe('Kids and guests', () => {
  it('is one card of rows: the initial, name and role, the two values, the switch, the buttons at the end', () => {
    const box = draw(USERS, ACCESS, FILTER, MUSIC);
    expect(box.querySelector('#kr-people-h').textContent).toBe('Kids and guests');
    const card = box.querySelector('[role="list"][aria-labelledby="kr-people-h"]');
    const rows = [...card.querySelectorAll(':scope > [role="listitem"]')];
    expect(rows.map((r) => r.dataset.kid)).toEqual(['2', '3']);
    const den = rows[0];
    expect(den.querySelector('.kr-av').textContent).toBe('D');
    expect(den.querySelector('.kr-who').textContent).toContain('Den');
    expect(den.querySelector('.kr-who').textContent).toContain('Kid');
    const pairs = [...den.querySelectorAll('.kr-pair')].map((p) => [...p.children].map((c) => c.textContent));
    expect(pairs).toEqual([
      ['May sign in', expect.stringContaining('07:00–20:00')],
      ['Their devices', '1 device filtered'],
    ]);
    const sw = den.querySelector('[data-kids-explicit="2"]');
    expect(sw.classList.contains('sth-switch')).toBe(true);
    expect(sw.checked).toBe(true);
    expect(den.querySelector('.kr-music').textContent).toContain('Library, search and phone players');
    const acts = den.lastElementChild;
    expect(acts.classList.contains('kr-acts')).toBe(true);
    expect([...acts.querySelectorAll('button')].map((b) => b.textContent)).toEqual(['Change hours', 'Filter devices']);
    // a guest: no switch, an empty place so the buttons stay at the end
    expect(rows[1].querySelector('[data-kids-explicit]')).toBeNull();
    expect(rows[1].querySelector('.kr-music').children.length).toBe(0);
  });

  it('says under the card that the switch starts off, only where there is a switch', () => {
    expect(draw(USERS, ACCESS, FILTER, MUSIC).querySelector('.kr-note').textContent).toBe(
      'Hide explicit songs is off for each kid until an adult turns it on.'
    );
    expect(draw(USERS, ACCESS, FILTER, null).querySelector('.kr-note')).toBeNull(); // not theirs to change
    expect(draw([USERS[0], USERS[2]], ACCESS, FILTER, MUSIC).querySelector('.kr-note')).toBeNull(); // no kid
  });

  it('keeps the empty card when there are no kids or guests', () => {
    const box = draw([USERS[0]], ACCESS, FILTER, MUSIC);
    expect(box.querySelector('.kr-card .sth-empty').textContent).toContain('Kid role');
    expect(box.querySelector('#kr-kib-h')).not.toBeNull();
  });
});

describe('Kib, the AI helper', () => {
  it('is a card with a row per kid role, Kid first, and its two switches at the end', () => {
    const box = draw(USERS, ACCESS, FILTER, MUSIC);
    expect(box.querySelector('#kr-kib-h').textContent).toBe('Kib, the AI helper');
    const rows = [...box.querySelectorAll('[aria-labelledby="kr-kib-h"] > .kr-kib')];
    expect(rows.map((r) => r.getAttribute('aria-label'))).toEqual(['Kid', 'Guest']);
    expect(
      rows.map((r) =>
        [...r.querySelectorAll('label.kr-sw')].map((l) => `${l.textContent}:${l.querySelector('input').checked}`)
      )
    ).toEqual([
      ['Ask Kib:false', 'AI search:true'],
      ['Ask Kib:true', 'AI search:false'],
    ]);
    expect(draw(USERS, null, FILTER, MUSIC).querySelector('#kr-kib-h')).toBeNull(); // not theirs to change
  });

  it('saves a switch as Kib’s settings do, and puts it back when it could not be saved', async () => {
    api.get.mockImplementation((url) => Promise.resolve(url === '/api/ai/access' ? ACCESS : null));
    const mount = document.createElement('div');
    await renderKidsRules(mount, USERS, {});
    const ask = /** @type {HTMLInputElement} */ (mount.querySelector('[data-kids-ai="roles"][data-role="kid"]'));
    api.put.mockResolvedValueOnce(ACCESS);
    ask.checked = true;
    ask.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/ai/access', { roles: { kid: true } }));
    await vi.waitFor(() => expect(ask.disabled).toBe(false));
    expect(ask.checked).toBe(true);
    const search = /** @type {HTMLInputElement} */ (
      mount.querySelector('[data-kids-ai="search_roles"][data-role="guest"]')
    );
    api.put.mockRejectedValueOnce(new Error('No right'));
    search.checked = true;
    await saveAi(search);
    expect(api.put).toHaveBeenLastCalledWith('/api/ai/access', { search_roles: { guest: true } });
    expect(search.checked).toBe(false);
    expect(search.disabled).toBe(false);
    expect(showToast).toHaveBeenCalledWith('Could not do that: No right', 'error');
  });
});

describe('the sheet', () => {
  const CSS = readFileSync(resolve(__dirname, '../styles/kids-rules-lazy.css'), 'utf8');
  it('stacks a kid’s row on a phone with 44 px controls, and hides the crumbs there', () => {
    const phone = CSS.slice(CSS.indexOf('@media (max-width: 768px)'));
    expect(phone).toMatch(/\.kr-acts > button \{[^}]*min-height: 44px/);
    expect(phone).toMatch(/\.kr-music \{[^}]*min-height: 44px/);
    expect(phone).toMatch(/\.kr-sw \{[^}]*min-height: 44px/);
    expect(CSS).toContain('body.phone-shell :is(.kids-crumbs, #ppl-kids .sth-saves) { display: none; }');
    expect(CSS).not.toMatch(/#[0-9a-f]{3,6}\b|rgba?\(/i); // tokens only
  });
});
