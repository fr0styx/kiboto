/**
 * kibcv-a, the KibSettings board: For me (each person's own Kib settings, kept in their account)
 * and Household (Quick / Balanced / Thorough, where Kib runs, what it may read, who may use it, how
 * long chats are kept); Find a setting; the helper and Start search follow the person's choice; a
 * search result inside For experts opens the fold.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const sent = vi.hoisted(() => ({ put: [], post: [] }));
const ai = vi.hoisted(() => ({
  clearAllAiConversations: vi.fn(),
  addAiWatchedFolder: vi.fn(),
  removeAiWatchedFolder: vi.fn(),
  bindStartOver: vi.fn(),
  initAiKnowledgeEngine: vi.fn(),
  fetchAndRenderAiStatus: vi.fn(),
}));
vi.mock('../components/management/ai.js', () => ai);
vi.mock('../components/kib-more.js', () => ({ renderKibMore: vi.fn() }));
vi.mock('../components/management/kib-access.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  loadKibExtras: vi.fn(),
}));
const data = vi.hoisted(() => ({ get: /** @type {Record<string, any>} */ ({}) }));
vi.mock('../api.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  api: {
    get: vi.fn(async (url) => (url in data.get ? data.get[url] : null)),
    put: vi.fn(async (url, body) => {
      sent.put.push([url, body]);
      return {};
    }),
    post: vi.fn(async (url, body) => {
      sent.post.push([url, body]);
      return { active_model: 'm' };
    }),
  },
}));

const s = await import('../components/kib-settings.js');
const { api } = await import('../api.js');
const { KibotoEventBus } = await import('../event-bus.js');
const flush = () => new Promise((r) => setTimeout(r, 0));
const NOW = Date.UTC(2026, 11, 10, 14, 20);

const STATUS = {
  enabled: true,
  indexed_count: 12480,
  watched_paths: ['/mnt/user/Recipes', '/mnt/user/Backups'],
  available_folders: [
    { path: '/mnt/user/Recipes' },
    { path: '/mnt/user/Backups', in_standby: true },
    { path: '/mnt/user/Media' },
  ],
  acceleration: {
    fallback_chain: [
      { type: 'NPU', available: true },
      { type: 'GPU', available: true },
      { type: 'CPU', available: true },
    ],
  },
};

function serve(over = {}) {
  data.get = {
    '/api/ai/access/me': { allowed: true, search: true },
    '/api/ai/sees': { own: true, web: true, cap: 365, keep: 90, own_folders: ['Paperwork', 'Music'] },
    '/api/ai/conversations': { conversations: Array.from({ length: 14 }, (_, i) => ({ id: `c${i}` })) },
    '/api/media/status': STATUS,
    '/api/ai/config': {
      model_choice: 'auto',
      active_model: 'small 4 B',
      conversation_retention_days: 0,
      transcribe_endpoint: '',
    },
    '/api/ai/models/benchmark': {
      recommended: { fast: 'tiny', balanced: 'small 4 B' },
      results: [{ name: 'small 4 B', tokens_per_s: 24 }],
      finished_at: NOW / 1000 - 3600, // an hour before the frozen clock: today
    },
    '/api/ai/access': {
      people: [
        { id: 'u1', name: 'Sam', role: 'superadmin', role_name: 'Owner', on: true, fixed: true, web: true },
        { id: 'u2', name: 'Den', role: 'kid', role_name: 'Kid', on: true, web: false },
      ],
    },
    ...over,
  };
}

describe('Kib’s Settings page', () => {
  beforeEach(() => {
    document.body.innerHTML =
      '<div id="kib-window"><div id="kib-settings"></div></div><div id="mgmt-pane-ai-index"></div>';
    /** @type {any} */ (globalThis).kibotoUser = { preferences: { kib: { skip: ['Paperwork'] } } };
    sent.put.length = 0;
    sent.post.length = 0;
    vi.clearAllMocks();
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(NOW);
    serve();
  });
  afterEach(() => {
    vi.useRealTimers();
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('draws For me and Household from what the server says', async () => {
    const box = /** @type {HTMLElement} */ (document.getElementById('kib-settings'));
    await s.drawKibSettings(box, { may: true, view: 'house' });
    const text = box.textContent || '';
    expect(text).toContain('Kib is ready · read 12,480 files');
    expect(text).toContain('All but 1 folder');
    expect(text).toContain('Skipped: My files › Paperwork');
    expect(text).toContain('Pinned chats are kept. 14 chats now.');
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[data-kibs-skip="Paperwork"]')).checked).toBe(false);
    expect(/** @type {HTMLInputElement} */ (box.querySelector('input[value="balanced"]')).checked).toBe(true);
    expect(/** @type {HTMLInputElement} */ (box.querySelector('input[value="thorough"]')).disabled).toBe(true);
    expect(text).toContain('The AI chip');
    expect(text).toContain('Then the graphics chip, the processor if busy. About 18 words a second, measured today.');
    expect(box.querySelector('[data-kibs-folder="/mnt/user/Backups"]')?.parentElement?.textContent).toContain(
      'asleep · later'
    );
    expect(box.querySelector('[data-kibs-folder="/mnt/user/Recipes"]')?.parentElement?.textContent).toContain('read');
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[data-kibs-folder="/mnt/user/Media"]')).checked).toBe(
      false
    );
    expect(/** @type {HTMLInputElement} */ (box.querySelector('#kibs-voice')).disabled).toBe(true);
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[data-kibs-person="u1"]')).disabled).toBe(true);
    expect(box.querySelector('[data-kibs-person="u2"]')?.closest('label')?.textContent).toContain('no web');
    expect(/** @type {HTMLSelectElement} */ (box.querySelector('#kibs-cap')).value).toBe('365');
    expect(box.querySelector('#kib-set-experts .kibs-experts-body #mgmt-pane-ai-index')).not.toBeNull();
    expect(box.querySelector('.kibs-seg-btn[data-kibset="house"]')?.getAttribute('aria-selected')).toBe('true');
  });

  it('saves the person’s own settings in their account, whole', async () => {
    const box = /** @type {HTMLElement} */ (document.getElementById('kib-settings'));
    await s.drawKibSettings(box, { may: false });
    expect(box.querySelector('#kib-set-house')).toBeNull();
    const flip = (sel, v) => {
      const el = /** @type {HTMLInputElement} */ (box.querySelector(sel));
      el.checked = v;
      el.dispatchEvent(new Event('change'));
    };
    flip('#kibs-web', true);
    await flush();
    expect(sent.put.at(-1)).toEqual(['/api/auth/me/preferences', { kib: { web_new_chats: true } }]);
    expect(/** @type {any} */ (globalThis).kibotoUser.preferences.kib).toEqual({
      ...s.KIB_DEFAULTS,
      skip: ['Paperwork'],
      web_new_chats: true,
    });
    flip('[data-kibs-skip="Music"]', false);
    await flush();
    expect(sent.put.at(-1)?.[1].kib.skip).toEqual(['Paperwork', 'Music']);
    flip('#kibs-own', false);
    await flush();
    expect(/** @type {HTMLInputElement} */ (box.querySelector('[data-kibs-skip="Music"]')).disabled).toBe(true);
    flip('#kibs-sources', false);
    await flush();
    expect(document.getElementById('kib-window')?.classList.contains('no-sources')).toBe(true);
    document.body.insertAdjacentHTML('beforeend', '<button id="kib-buddy"></button>');
    flip('#kibs-buddy', false);
    await flush();
    expect(document.getElementById('kib-buddy')?.hidden).toBe(true);
    flip('#kibs-start', false);
    const keep = /** @type {HTMLSelectElement} */ (box.querySelector('#kibs-keep'));
    keep.value = '30';
    keep.dispatchEvent(new Event('change'));
    await flush();
    expect(/** @type {any} */ (globalThis).kibotoUser.preferences.kib).toMatchObject({
      keep_days: 30,
      start_search: false,
    });
    /** @type {HTMLElement} */ (box.querySelector('[data-kibs="delete-all"]')).click();
    await vi.waitFor(() => expect(ai.clearAllAiConversations).toHaveBeenCalled());
    vi.mocked(api.put).mockRejectedValueOnce(new Error('down'));
    flip('#kibs-web', false);
    await flush();
  });

  it('saves the household’s settings where Kib keeps them', async () => {
    const box = /** @type {HTMLElement} */ (document.getElementById('kib-settings'));
    await s.drawKibSettings(box, { may: true });
    const pick = (sel) => {
      const el = /** @type {HTMLInputElement} */ (box.querySelector(sel));
      el.checked = !el.checked;
      el.dispatchEvent(new Event('change'));
    };
    pick('input[value="quick"]');
    await flush();
    expect(sent.post.at(-1)).toEqual(['/api/ai/models/benchmark/apply', { tier: 'fast' }]);
    /** @type {HTMLElement} */ (box.querySelector('[data-kibs="measure"]')).click();
    await flush();
    expect(sent.post.at(-1)?.[0]).toBe('/api/ai/models/benchmark');
    pick('#kibs-vision');
    await flush();
    expect(sent.put.at(-1)).toEqual(['/api/media/config', { vision_captions: 'off' }]);
    const cap = /** @type {HTMLSelectElement} */ (box.querySelector('#kibs-cap'));
    cap.value = '90';
    cap.dispatchEvent(new Event('change'));
    await flush();
    expect(sent.put.at(-1)).toEqual(['/api/media/config', { conversation_retention_days: 90 }]);
    pick('[data-kibs-person="u2"]');
    await flush();
    expect(sent.put.at(-1)).toEqual(['/api/ai/access', { people: { u2: false } }]);
    pick('[data-kibs-folder="/mnt/user/Media"]');
    pick('[data-kibs-folder="/mnt/user/Recipes"]');
    await vi.waitFor(() => expect(ai.addAiWatchedFolder).toHaveBeenCalledWith('/mnt/user/Media'));
    await vi.waitFor(() => expect(ai.removeAiWatchedFolder).toHaveBeenCalledWith('/mnt/user/Recipes'));
    await vi.waitFor(() => expect(ai.bindStartOver).toHaveBeenCalledWith(box));
  });

  it('Find a setting dims what does not match and opens For experts for its words', async () => {
    const box = /** @type {HTMLElement} */ (document.getElementById('kib-settings'));
    await s.drawKibSettings(box, { may: true });
    const find = /** @type {HTMLInputElement} */ (box.querySelector('#kibs-find'));
    find.value = 'voice memos';
    find.dispatchEvent(new Event('input'));
    const dim = [...box.querySelectorAll('.kibs-card')].filter((c) => !c.classList.contains('is-dim'));
    expect(dim.map((c) => c.querySelector('h3')?.textContent)).toEqual(['What Kib may read']);
    // For experts is its own view (kibcv-d): its words open it, and Household or the crumb go back
    expect(s.findSetting(box, 'hugging face')?.id).toBe('kib-experts');
    expect(box.classList.contains('is-experts')).toBe(true);
    expect(/** @type {HTMLElement} */ (box.querySelector('#kib-set-experts')).hidden).toBe(false);
    expect(/** @type {HTMLElement} */ (box.querySelector('#kib-set-me')).hidden).toBe(true);
    expect(s.findSetting(box, 'voice memos')).not.toBeNull();
    expect(box.classList.contains('is-experts')).toBe(false);
    /** @type {HTMLElement} */ (box.querySelector('#kib-experts')).click();
    expect(box.classList.contains('is-experts')).toBe(true);
    /** @type {HTMLElement} */ (box.querySelector('.kexp-crumb [data-kibset="house"]')).click();
    expect(box.classList.contains('is-experts')).toBe(false);
    expect(s.findSetting(box, '')).toBeNull();
    expect(box.querySelectorAll('.is-dim')).toHaveLength(0);
    /** @type {HTMLElement} */ (box.querySelector('.kibs-seg-btn[data-kibset="house"]')).click();
    expect(box.querySelector('.kibs-seg-btn[data-kibset="house"]')?.getAttribute('aria-selected')).toBe('true');
  });

  it('downloads every chat as one file', async () => {
    data.get['/api/ai/conversations'] = { conversations: [{ id: 'a' }, { id: 'b' }] };
    data.get['/api/ai/conversations/a'] = { conversation: { id: 'a', messages: [] } };
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
    expect(await s.downloadChats()).toBe(1);
  });

  it('words: days, the three ways to think, where Kib runs, its speed', () => {
    expect(s.daysWords(90)).toBe('90 days');
    expect(s.daysWords(365)).toBe('1 year');
    expect(['fast', 'best', 'manual', 'auto', 'balanced', undefined].map(s.thinkOf)).toEqual([
      'quick',
      'thorough',
      '',
      'balanced',
      'balanced',
      'balanced',
    ]);
    expect(s.runsOn({})).toEqual({ first: 'The processor', rest: [] });
    expect(s.speedWords({}, 'x')).toBe('Its speed is not measured yet.');
    expect(s.speedWords({ results: [{ name: 'x', tokens_per_s: 1 }], finished_at: 0 }, 'x')).toBe(
      'About 1 words a second, measured —.'
    );
    const box = document.createElement('div');
    box.innerHTML = s.forMeCardsHtml(
      { ...s.KIB_DEFAULTS, own_files: false, web_new_chats: true },
      { web: false, own_folders: [] },
      1
    );
    expect(box.textContent).toContain('None');
    expect(box.textContent).toContain('Kids and guests never use the web.');
    expect(box.textContent).toContain('1 chat now.');
    expect(/** @type {HTMLInputElement} */ (box.querySelector('#kibs-web')).checked).toBe(false);
  });
});

describe('the person’s Kib choices elsewhere', () => {
  it('puts the helper away when the person turned it off', async () => {
    document.body.innerHTML = '<button id="kib-buddy"><span class="kib-buddy-label"></span></button>';
    const { initKibBuddy } = await import('../components/kib-buddy.js');
    const btn = initKibBuddy();
    expect(btn.hidden).toBe(false);
    KibotoEventBus.emit('session:user', { preferences: { kib: { buddy: false } } });
    expect(btn.hidden).toBe(true);
    KibotoEventBus.emit('session:user', { preferences: {} });
    expect(btn.hidden).toBe(false);
  });

  it('asks Kib from search only when the person lets it, and for a question too', async () => {
    const { initSpotlight, spotlightMatches } = await import('../components/spotlight.js');
    initSpotlight();
    const found = (q) => spotlightMatches(q).map((i) => i.title);
    KibotoEventBus.emit('session:user', { username: 'sam', scopes: ['*'], ai: { chat: true }, preferences: {} });
    expect(found('when does the insurance end?')).toContain('Ask Kib: “when does the insurance end?”');
    expect(found('? garlic')).toContain('Ask Kib: “garlic”');
    KibotoEventBus.emit('session:user', {
      username: 'sam',
      scopes: ['*'],
      ai: { chat: true },
      preferences: { kib: { start_search: false } },
    });
    expect(found('? garlic')).not.toContain('Ask Kib: “garlic”');
  });

  it('a search result inside a closed fold opens the fold first', async () => {
    const { highlight } = await import('../components/settings-search/settings-index.js');
    document.body.innerHTML =
      '<details id="o"><summary>For experts</summary><details id="i"><summary>x</summary><label><input id="t"></label></details></details>';
    Element.prototype.scrollIntoView = vi.fn();
    expect(highlight(document.getElementById('t'))).not.toBeNull();
    expect(/** @type {HTMLDetailsElement} */ (document.getElementById('o')).open).toBe(true);
    expect(/** @type {HTMLDetailsElement} */ (document.getElementById('i')).open).toBe(true);
  });
});
