// Spotlight's index finds with the matcher Start's search uses: ranked by tier, accents and ß folded
// (a composed word waiting is Start's search box: start_search.test.js). A typed command is offered
// only to those who may run the entry it stands for.
import { describe, it, expect, beforeAll, afterEach, vi } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api };
});

const { KibotoEventBus } = await import('../event-bus.js');
const spotlight = await import('../components/spotlight.js');
const matcher = await import('../components/search-match.js');

const KID = { id: 'u3', role_id: 'kid', scopes: ['shares:read'] };
const titles = (q) => spotlight.spotlightMatches(q).map((i) => i.title);

beforeAll(async () => {
  document.body.innerHTML = '';
  spotlight.initSpotlight();
  await spotlight.loadSpotlightPages();
});
afterEach(() => {
  KibotoEventBus.emit('session:user', null);
});

describe('Spotlight ranks with the shared matcher', () => {
  it('the name before a word inside it, before a search word; ties A–Z', () => {
    const list = titles('drive');
    expect(list[0]).toBe('Drive Health');
    expect(list.indexOf('Drives')).toBeGreaterThan(0);
    expect(list.findIndex((t) => t.startsWith('Find a drive'))).toBeGreaterThan(list.indexOf('Drives'));
  });

  it('folds accents and ß, and forgives one typo in a longer word', () => {
    spotlight.registerSpotlightItem({ id: 'x-strasse', title: 'Straßenkarte', category: 'setting', keywords: [] });
    expect(titles('strassen')).toContain('Straßenkarte');
    expect(titles('snapshto').some((t) => t.startsWith('Snapshot a pool'))).toBe(true);
  });
});

describe('typed commands', () => {
  it('knows a command from a name', () => {
    expect(spotlight.isCommand('>snap')).toBe(true);
    expect(spotlight.isCommand('@nginx')).toBe(true);
    expect(spotlight.isCommand(':fans')).toBe(true);
    expect(spotlight.isCommand('ask: a recipe')).toBe(true);
    expect(spotlight.isCommand('photo: beach')).toBe(true);
    expect(spotlight.isCommand('snap')).toBe(false);
    expect(spotlight.isCommand('')).toBe(false);
  });

  it('a child is not offered a snapshot or emptying the bins by typing it', () => {
    KibotoEventBus.emit('session:user', KID);
    const ids = (q) => spotlight.spotlightMatches(q).map((i) => i.id);
    expect(ids('>snap pool tank')).toEqual([]);
    expect(ids('>trash empty')).toEqual([]);
    expect(ids('? recipe')).toEqual([]); // no Kib for this child (OS9-UI-23i)
    KibotoEventBus.emit('session:user', { ...KID, ai: { chat: true } });
    expect(ids('? recipe')).toEqual(['dyn-kib-ask']);
    KibotoEventBus.emit('session:user', { id: 'u1', scopes: ['*'] });
    expect(ids('>snap pool tank')[0]).toBe('dyn-snap-tank');
    expect(ids('>trash empty')[0]).toBe('dyn-trash-empty');
  });

  it('"Refresh system readings" is offered only to people who may read the hardware', () => {
    const ids = (q) => spotlight.spotlightMatches(q).map((i) => i.id);
    KibotoEventBus.emit('session:user', KID);
    expect(ids('refresh')).not.toContain('act-refresh');
    KibotoEventBus.emit('session:user', { id: 'u1', scopes: ['*'] });
    expect(ids('refresh')).toContain('act-refresh');
  });

  it('a prefix narrows to its kind; without the matcher only the typed command is found', () => {
    const kinds = (q, o) => [...new Set(spotlight.spotlightMatches(q, o).map((i) => i.category))];
    expect(kinds(':')).toEqual(['setting']);
    expect(kinds(':fans', { match: matcher })).toEqual(['setting']);
    expect(kinds('>')).toEqual(['action']);
    expect(spotlight.spotlightMatches('fans', { match: null })).toEqual([]);
    expect(spotlight.spotlightMatches(':fans', { match: null })).toEqual([]);
    expect(spotlight.spotlightMatches('>locate sdb', { match: null }).map((i) => i.id)).toEqual(['dyn-locate-sdb']);
    // Start lists the registry's apps itself
    const apps = spotlight.spotlightIndex.matches('', matcher).filter((i) => i.registry);
    expect(apps).toEqual([]);
    expect(spotlight.spotlightIndex.isCommand('>x')).toBe(true);
  });
});
