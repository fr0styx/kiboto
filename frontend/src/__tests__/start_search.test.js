// Start's search is the one search (stage 5, behind the Start switch): it finds what Spotlight finds,
// in groups under headings — apps (Kiboto's, the household's), Settings pages, actions and typed
// commands, a row that searches the files, then anything else — each only for those Spotlight shows
// it to. Enter opens the top result; Escape clears, then closes. With the switch on, openSpotlight(words)
// opens Start with those words and Spotlight's overlay stays hidden; off, Spotlight is as before.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import axe from 'axe-core';

const searchFiles = vi.hoisted(() => vi.fn());
vi.mock('../components/file-manager.js', () => ({ searchFiles })); // Start's files row loads it when used
vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});

const { api } = await import('../api.js');
const { KibotoEventBus } = await import('../event-bus.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const spotlight = await import('../components/spotlight.js');

const OWNER = { id: 'u1', role_id: 'superadmin', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const KID = { id: 'u3', role_id: 'kid', username: 'kim', scopes: ['shares:read', 'shares:user_write'], ai: {} };

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const input = () => /** @type {HTMLInputElement} */ ($('#kb-start-search'));
const type = (text) => {
  input().value = text;
  input().dispatchEvent(new Event('input', { bubbles: true }));
};
const key = (el, k, extra = {}) => {
  const ev = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra });
  el.dispatchEvent(ev);
  return ev;
};
/** [heading, [row names]] for each group shown. */
const groups = () =>
  $$('#kb-start-results [role="group"]').map((g) => [
    document.getElementById(g.getAttribute('aria-labelledby')).textContent.trim(),
    Array.from(g.querySelectorAll('[role="option"] .kb-start-name'), (n) => n.textContent.trim()),
  ]);
const heads = () => groups().map(([h]) => h);
const rowsOf = (head) => groups().find(([h]) => h === head)?.[1] || [];

/** Opens Start as the given person (the account is known), with Spotlight's pages loaded. */
async function openAs(user) {
  KibotoEventBus.emit('session:user', user);
  await spotlight.loadSpotlightPages();
  await start.toggleStart({ search: true });
  expect(panel.isOpen()).toBe(true);
}

spotlight.initSpotlight();
window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });

beforeEach(() => {
  panel.close();
  spotlight.closeSpotlight();
  localStorage.clear();
  localStorage.setItem(start.START_FLAG, '1');
  const keep = document.getElementById('spotlight-palette-overlay'); // made once, as on the page
  document.body.innerHTML = '<button id="elsewhere">x</button>';
  if (keep) document.body.appendChild(keep);
  document.getElementById('kb-start')?.remove();
  vi.mocked(api.get).mockImplementation(async () => ({}));
  vi.mocked(api.post).mockClear();
});
afterEach(() => {
  panel.close();
  KibotoEventBus.emit('session:user', null);
});

describe('one search, in groups', () => {
  it('apps first, then Settings pages, actions, the files row; Enter opens the top result', async () => {
    await openAs(OWNER);
    const seen = [];
    const off = KibotoEventBus.on('app:open', (d) => seen.push(d.id));
    type('drive');
    expect(heads()).toEqual(['Apps', 'Settings', 'Actions', 'Files']);
    expect(rowsOf('Apps')[0]).toBe('Drive Health');
    expect(rowsOf('Settings')).toContain('Drives'); // Storage's tab, from Spotlight's index
    expect(rowsOf('Actions').some((n) => n.startsWith('Find a drive by its light'))).toBe(true);
    expect(rowsOf('Files')).toEqual(['Search files for “drive”']);
    expect(input().getAttribute('aria-activedescendant')).toBe('kb-start-opt-0');
    key(input(), 'Enter');
    expect(seen).toEqual(['drive-health']);
    expect(panel.isOpen()).toBe(false);
    off?.();
  });

  it('a place that is an app and a Settings page is listed once, as the app', async () => {
    await openAs(OWNER);
    type('backup');
    expect(rowsOf('Apps')).toContain('Backup');
    expect(rowsOf('Settings')).not.toContain('Backup');
    expect(rowsOf('Settings')).toContain('Back up my files'); // the everyday task stays
  });

  it('arrow keys move through every group; a Settings page runs as in Spotlight', async () => {
    await openAs(OWNER);
    window.openManagementSection = vi.fn();
    type('fan curve');
    expect(heads()[0]).toBe('Settings');
    const count = $$('#kb-start-results [role="option"]').length;
    key(input(), 'End'); // a caret key: the result stays
    key(input(), 'PageDown');
    expect(input().getAttribute('aria-activedescendant')).toBe(`kb-start-opt-${count - 1}`);
    key(input(), 'PageUp');
    expect(input().getAttribute('aria-activedescendant')).toBe('kb-start-opt-0');
    key(input(), 'Enter');
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-hardware-fans');
    delete window.openManagementSection;
  });

  it('the files row searches File Explorer for the words', async () => {
    await openAs(OWNER);
    searchFiles.mockClear();
    type('tax letter 2025');
    $$('#kb-start-results [role="option"]')
      .find((o) => o.textContent.includes('Search files for “tax letter 2025”'))
      .click();
    await vi.waitFor(() => expect(searchFiles).toHaveBeenCalledWith('tax letter 2025'));
    expect(panel.isOpen()).toBe(false);
  });

  it('what other code adds to Spotlight (a folder) comes last, under its own heading', async () => {
    const run = vi.fn();
    spotlight.registerSpotlightItem({ id: 'folder-holiday', title: 'Holiday pictures', category: 'folder', run });
    await openAs(OWNER);
    type('holiday');
    expect(heads()).toEqual(['Files', 'Folders and more']);
    $$('#kb-start-results [role="option"]').at(-1).click();
    expect(run).toHaveBeenCalled();
  });

  it('the household’s apps are found by their category and tags, among the apps', async () => {
    vi.mocked(api.get).mockImplementation(async (url) =>
      String(url).startsWith('/api/apps/mine')
        ? {
            apps: [
              { name: 'jellyfin', state: 'running', url: 'http://[HOST]:8096', category: 'Media', tags: ['movies'] },
            ],
          }
        : {}
    );
    await openAs(OWNER);
    await vi.waitFor(() => {
      type('movies');
      expect(rowsOf('Apps')).toEqual(['jellyfin', 'Videos']);
    });
    type('media');
    expect(rowsOf('Apps')[0]).toBe('jellyfin');
  });

  it('Settings rows have no menu: they cannot be pinned', async () => {
    await openAs(OWNER);
    type('fan curve');
    key(input(), 'F10', { shiftKey: true });
    expect($('.cw-menu')).toBeNull();
    $('#kb-start-results [role="option"]').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true }));
    expect($('.cw-menu')).toBeNull();
  });

  it('says how many results there are', async () => {
    await openAs(OWNER);
    type('fan curve');
    const found = $$('#kb-start-results [role="option"]').length - 1; // not the files row
    await vi.waitFor(() =>
      expect($('.kb-start-status').textContent).toBe(found === 1 ? '1 result' : `${found} results`)
    );
  });
});

describe('only what Spotlight shows this person', () => {
  it('an owner finds Storage and the snapshot command; a child finds neither', async () => {
    await openAs(OWNER);
    type('storage');
    expect(rowsOf('Apps')).toContain('Storage');
    type('snapshot');
    expect(rowsOf('Actions').some((n) => n.startsWith('Snapshot a pool'))).toBe(true);
    panel.close();
    await openAs(KID);
    type('storage');
    expect(rowsOf('Apps')).not.toContain('Storage');
    expect(rowsOf('Settings')).not.toContain('Storage');
    type('snapshot');
    expect(rowsOf('Actions')).toEqual([]);
    type('tailscale');
    expect(rowsOf('Settings')).not.toContain('Away from home'); // a page the child cannot open
  });

  it('Advanced off hides the Advanced-only commands, as in Spotlight', async () => {
    localStorage.setItem('kiboto_advanced', '0');
    await openAs(OWNER);
    type('locate');
    expect(rowsOf('Actions').some((n) => n.startsWith('Find a drive'))).toBe(false);
  });

  it('a typed command shows its entry first; Enter runs it; a child gets nothing for it', async () => {
    await openAs(OWNER);
    type('>snap pool tank');
    expect(heads()).toEqual(['Actions']); // no apps, no files row for a command
    expect(rowsOf('Actions')[0]).toBe('Snapshot pool: tank');
    key(input(), 'Enter');
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/storage/pools/tank/snapshots', expect.anything())
    );
    await openAs(KID);
    type('>snap pool tank');
    expect($('#kb-start-results').hidden).toBe(true);
    expect($('.kb-start-empty').hidden).toBe(false);
    expect(input().getAttribute('aria-expanded')).toBe('false');
    expect(input().hasAttribute('aria-activedescendant')).toBe(false);
  });

  it('"? words" asks Kib, as in Spotlight', async () => {
    await openAs(OWNER);
    type('? lasagne recipe');
    expect(rowsOf('Actions')).toEqual(['Ask Kib: “lasagne recipe”']);
  });
});

describe('Escape, composed words and axe', () => {
  it('the first Escape clears the words, the second closes; neither reaches the window behind', async () => {
    await openAs(OWNER);
    type('drive');
    expect(key(input(), 'Escape').defaultPrevented).toBe(true);
    expect(input().value).toBe('');
    expect($('#kb-start-results').hidden).toBe(true);
    expect(panel.isOpen()).toBe(true);
    expect(key(input(), 'Escape').defaultPrevented).toBe(true);
    expect(panel.isOpen()).toBe(false);
  });

  it('waits for a Chinese word, finds it by one character, and its confirming Enter opens nothing', async () => {
    const run = vi.fn();
    spotlight.registerSpotlightItem({ id: 'task-zh', title: '照片备份', category: 'setting', keywords: [], run });
    await openAs(OWNER);
    input().dispatchEvent(new CompositionEvent('compositionstart'));
    input().value = 'zhao';
    input().dispatchEvent(new InputEvent('input', { bubbles: true, isComposing: true }));
    expect($('#kb-start-results').hidden).toBe(true);
    input().value = '照';
    key(input(), 'Enter', { keyCode: 229 });
    expect(run).not.toHaveBeenCalled();
    input().dispatchEvent(new CompositionEvent('compositionend'));
    expect(rowsOf('Settings')).toEqual(['照片备份']);
    key(input(), 'Enter');
    expect(run).toHaveBeenCalled();
  });

  it('axe finds nothing in the grouped results', async () => {
    await openAs(OWNER);
    type('drive');
    const res = await axe.run($('#kb-start'), { rules: { 'color-contrast': { enabled: false } } });
    expect(res.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(' ')}`)).toEqual([]);
  });
});

describe('openSpotlight with the switch on and off', () => {
  it('on: opens Start with the words, never Spotlight’s overlay; while open it searches again', async () => {
    KibotoEventBus.emit('session:user', OWNER);
    spotlight.openSpotlight('>snap pool ');
    await vi.waitFor(() => expect(panel.isOpen()).toBe(true));
    expect(input().value).toBe('>snap pool ');
    expect(document.activeElement).toBe(input());
    expect($('#spotlight-palette-overlay').style.display).not.toBe('flex');
    window.openSpotlight('backup'); // the desktop menu and Settings' "Search settings" call it so
    await vi.waitFor(() => expect(input().value).toBe('backup'));
    expect(panel.isOpen()).toBe(true);
    expect(rowsOf('Apps')).toContain('Backup');
  });

  it('on: an action that asks for its words (Snapshot a pool) opens Start with them', async () => {
    await openAs(OWNER);
    type('snapshot a pool');
    $$('#kb-start-results [role="option"]')
      .find((o) => o.textContent.includes('Snapshot a pool'))
      .click();
    await vi.waitFor(() => expect(input()?.value).toBe('>snap pool '));
    expect(rowsOf('Actions')[0]).toMatch(/^Snapshot pool: /);
  });

  it('off: Spotlight opens as before and Start stays closed', async () => {
    localStorage.removeItem(start.START_FLAG);
    KibotoEventBus.emit('session:user', OWNER);
    spotlight.openSpotlight('backup');
    expect($('#spotlight-palette-overlay').style.display).toBe('flex');
    expect(/** @type {HTMLInputElement} */ ($('#spotlight-input')).value).toBe('backup');
    expect(panel.isOpen()).toBe(false);
    expect(await start.openStart({ query: 'x' })).toBe(false);
    spotlight.closeSpotlight();
  });
});
