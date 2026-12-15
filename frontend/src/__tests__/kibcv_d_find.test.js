/** kibcv-d: Kib's Find shows results only, grouped as the board has them, with the kinds as chips,
 *  three sorts, the match modes, recent searches per person, and a question handed to Ask. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { windowPane } from './helpers/window-pane.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showActionToast: vi.fn(),
}));
const kw = { showKibPane: vi.fn() };
vi.mock('../components/kib-window.js', () => kw);
const photosApp = { openPhotos: vi.fn() };
vi.mock('../components/photos-app/photos-app.js', () => photosApp);
const { api } = await import('../api.js');
const { KibotoEventBus } = await import('../event-bus.js');
const f = await import('../components/management/kib-find.js');
const ai = await import('../components/management/ai.js');

const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));
const input = () => /** @type {HTMLInputElement} */ (byId('ai-rag-query-input'));
const flush = () => new Promise((r) => setTimeout(r, 0));
const photo = (n, dir = '/mnt/user/Photos/Beach') => ({
  file_id: n,
  file_path: `${dir}/p${n}.jpg`,
  file_name: `p${n}.jpg`,
  file_category: 'photos',
  score: 0.7,
});
const RES = {
  results: [
    photo(1),
    photo(2),
    { file_id: 3, file_path: '/mnt/user/Docs/Car/lease.pdf', file_name: 'lease.pdf', excerpt: 'rent  due', score: 0.5 },
    {
      file_id: 4,
      file_path: '/mnt/user/Media/talk.mp3',
      file_name: 'talk.mp3',
      file_category: 'audio',
      excerpt: 'hello',
    },
    { file_id: 5, file_path: '/mnt/user/Media/clip.mp4', file_name: 'clip.mp4', file_category: 'videos' },
    { file_id: 6, file_path: '/mnt/user/Docs/Car', file_name: 'Car', file_category: 'folders' },
  ],
  category_groups: { images: { count: 40 }, documents: 1, videos: 1, audio: 1, folders: 1 },
  parsed_intent: { tokens: ['beach', 'blue'], auto_colors: ['blue'] },
  immich_results: [{ name: 'i1.jpg', immich_url: 'https://immich.example/i1', thumbnail_url: '/api/x' }],
  degraded: true,
};

describe('Kib Find (kibcv-d)', () => {
  let post;
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    f._resetFind();
    document.body.innerHTML = windowPane('mgmt-pane-ai-rag');
    f.bindFind(document);
    post = vi.spyOn(api, 'post').mockResolvedValue(RES);
    vi.spyOn(api, 'get').mockResolvedValue({
      index_stats: { deferred_queue_count: 12 },
      watched_paths: ['/mnt/user/Archive'],
      available_folders: [{ path: '/mnt/user/Archive', in_standby: true }],
    });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    KibotoEventBus.emit('session:user', null);
  });

  it('tells questions from things to find', () => {
    for (const q of ['when is the boiler serviced', 'rent?', 'Wann ist die Miete fällig', '为什么下雨'])
      expect(f.looksLikeQuestion(q)).toBe(true);
    for (const q of ['', 'beach', 'how', 'blue car beach']) expect(f.looksLikeQuestion(q)).toBe(false);
  });

  it('knows each kind and groups the results as the board does', () => {
    expect(f.kindOf({ category_type: 'images' })).toBe('photos');
    expect(f.kindOf({ media_type: 'photo' })).toBe('photos');
    expect(f.kindOf({ media_type: 'photo', file_category: 'documents' })).toBe('documents');
    expect(f.kindOf({ file_category: 'audio' })).toBe('audio');
    expect(f.kindOf({})).toBe('documents');
    const g = f.groupResults(RES.results);
    expect([g.photos.length, g.documents.length, g.media.length, g.folders.length]).toEqual([2, 1, 2, 1]);
    expect(f.kindCounts(RES.category_groups)).toEqual({
      all: 44,
      photos: 40,
      documents: 1,
      videos: 1,
      audio: 1,
      folders: 1,
    });
    expect(f.kindCounts(null).all).toBe(0);
    expect(f.kindChipHtml('Photos', null)).toBe('<span>Photos</span>');
  });

  it('says where things are and which folder they share', () => {
    expect(f.placeWords('/mnt/user/Docs/Car/lease.pdf')).toBe('Docs › Car');
    expect(f.photosFolder([photo(1), photo(2), photo(3, '/mnt/user/Photos/Pool')])).toBe('/mnt/user/Photos/Beach');
    expect(f.commonFolder([photo(1), photo(2)])).toBe('/mnt/user/Photos/Beach');
    expect(f.commonFolder([photo(1), photo(2, '/mnt/user/Docs')])).toBe(''); // only /mnt/user in common
    expect(f.commonFolder([])).toBe('');
  });

  it('searches, groups, counts the chips, shows what it looked for, Immich and the sleeping drives', async () => {
    input().value = 'blue beach';
    byId('btn-ai-rag-ask').click();
    await vi.waitFor(() => expect(byId('ai-visual-results-grid').querySelectorAll('.kibf-group')).toHaveLength(4));
    expect(post).toHaveBeenCalledWith(
      '/api/media/search',
      expect.objectContaining({ query: 'blue beach', modality: 'photo', file_type: 'all', sort_by: 'relevance' })
    );
    const heads = [...document.querySelectorAll('.kibf-group h3')].map((h) => h.textContent);
    expect(heads).toEqual(['Photos', 'Documents', 'Videos and audio', 'Folders']);
    expect(document.querySelector('.kibf-group.is-photos .kibf-group-n')?.textContent).toBe('40 · best match first');
    expect(document.querySelector('[data-kibf="photos-open"]')?.textContent).toBe('Open all 40 in Photos');
    expect(document.querySelector('.kibf-card[data-category="audio"]')?.textContent).toContain('said “hello”');
    expect(document.querySelector('.kibf-card-ico.is-pdf')).not.toBeNull();
    const chip = document.querySelector('[data-filetype="photos"] .kibf-n');
    expect(chip?.textContent).toBe('40');
    expect([...byId('ai-visual-intent-banner').querySelectorAll('.kibf-word')].map((w) => w.textContent)).toEqual([
      'beach',
      'blue',
    ]);
    expect(byId('ai-immich-strip').textContent).toContain('From your Immich');
    expect(byId('ai-search-degraded').hidden).toBe(false);
    await vi.waitFor(() =>
      expect(byId('kibf-foot-words').textContent).toBe(
        'Searches only what Kib has read, so sleeping drives stay asleep. Archive is asleep: 12 of its files wait to be read.'
      )
    );
    expect(f.footWords({}, null)).toBe('Searches only what Kib has read, so sleeping drives stay asleep.');
    expect(f.footWords({ standby_guard: { deferred_queue_count: 3 } }, null)).toContain(
      '3 files on sleeping drives wait to be read.'
    );
    expect(f.findState().results).toHaveLength(6);
  });

  it('a kind chip, a match mode, the sort and the place each search again', async () => {
    input().value = 'beach';
    /** @type {HTMLElement} */ (document.querySelector('[data-filetype="photos"]')).click();
    await flush();
    expect(post.mock.calls.at(-1)[1]).toMatchObject({ file_type: 'photos', modality: 'photos' });
    expect(document.querySelector('[data-filetype="photos"]')?.getAttribute('aria-pressed')).toBe('true');
    /** @type {HTMLElement} */ (document.querySelector('[data-match-tab="keyword"]')).click();
    await flush();
    expect(post.mock.calls.at(-1)[1]).toMatchObject({ match_tab: 'keyword' });
    expect(document.querySelector('[data-match-tab="keyword"]')?.getAttribute('aria-checked')).toBe('true');
    const sort = /** @type {HTMLSelectElement} */ (byId('ai-search-sort-select'));
    sort.value = 'oldest';
    sort.dispatchEvent(new Event('change'));
    await flush();
    expect(post.mock.calls.at(-1)[1]).toMatchObject({ sort_by: 'oldest' });
    sort.value = 'newest';
    sort.dispatchEvent(new Event('change'));
    await flush();
    expect(post.mock.calls.at(-1)[1]).toMatchObject({ sort_by: 'mtime' });
    await vi.waitFor(() => expect(document.querySelector('.kibf-group-n')?.textContent).toBe('40 · newest first'));
    // the place applies while every kind is shown
    /** @type {HTMLElement} */ (document.querySelector('[data-filetype="all"]')).click();
    const scope = /** @type {HTMLSelectElement} */ (byId('ai-rag-scope-select'));
    scope.value = 'documents';
    scope.dispatchEvent(new Event('change'));
    await flush();
    expect(post.mock.calls.at(-1)[1]).toMatchObject({ file_type: 'documents' });
    // Enter in the field searches too
    input().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await flush();
    expect(post.mock.calls.at(-1)[1]).toMatchObject({ query: 'beach' });
  });

  it('a question is handed to Ask with its words; "Ask Kib about these" asks about their folder', async () => {
    const focus = vi.spyOn(ai, 'setAiChatFocus').mockImplementation(() => {});
    document.body.insertAdjacentHTML('beforeend', '<textarea id="ai-chat-input"></textarea>');
    input().value = 'when is the rent due';
    await f.runFind();
    expect(byId('kibf-question').hidden).toBe(false);
    /** @type {HTMLElement} */ (document.querySelector('[data-kibf="question"]')).click();
    await vi.waitFor(() => expect(kw.showKibPane).toHaveBeenCalledWith('mgmt-pane-ai-chat'));
    await vi.waitFor(() =>
      expect(/** @type {HTMLTextAreaElement} */ (byId('ai-chat-input')).value).toBe('when is the rent due')
    );
    post.mockResolvedValueOnce({ results: [photo(1), photo(2)] });
    input().value = 'beach';
    await f.runFind();
    expect(byId('kibf-question').hidden).toBe(true);
    /** @type {HTMLElement} */ (document.querySelector('[data-kibf="ask-these"]')).click();
    await vi.waitFor(() => expect(focus).toHaveBeenCalledWith('/mnt/user/Photos/Beach', 'Beach'));
    /** @type {HTMLElement} */ (document.querySelector('[data-kibf="photos-open"]')).click();
    await vi.waitFor(() => expect(photosApp.openPhotos).toHaveBeenCalledWith({ folder: '/mnt/user/Photos/Beach' }));
  });

  it('a result opens in the side preview; a new search keeps it while it is still found', async () => {
    window.openFilePreviewModal = vi.fn();
    input().value = 'beach';
    await f.runFind();
    /** @type {HTMLElement} */ (document.querySelector('.kibf-ph[data-path$="p2.jpg"]')).click();
    expect(byId('ai-preview-inspector-pane').hidden).toBe(false);
    expect(document.querySelector('.kibf-ph[data-path$="p2.jpg"]')?.getAttribute('aria-pressed')).toBe('true');
    document
      .querySelector('.kibf-ph[data-path$="p2.jpg"]')
      ?.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(window.openFilePreviewModal).toHaveBeenCalled();
    await f.runFind();
    expect(f.findState().chosen?.file_name).toBe('p2.jpg');
    post.mockResolvedValueOnce({ results: [photo(9)] });
    await f.runFind();
    expect(byId('ai-preview-inspector-pane').hidden).toBe(true);
    post.mockResolvedValueOnce({ results: [] });
    await f.runFind();
    expect(byId('ai-visual-results-grid').textContent).toContain('Nothing Kib has read matches “beach”');
    delete window.openFilePreviewModal;
  });

  it('keeps recent searches per person; a chip searches again; Clear forgets them; the x clears all', async () => {
    KibotoEventBus.emit('session:user', { username: 'sam', scopes: ['*'] });
    await f.runFind('tax letter');
    await f.runFind('beach');
    expect([...document.querySelectorAll('#ai-history-chips button')].map((b) => b.textContent)).toEqual([
      'beach',
      'tax letter',
    ]);
    expect(JSON.parse(localStorage.getItem('kiboto_ai_search_history:sam') || '[]')).toEqual(['beach', 'tax letter']);
    /** @type {HTMLElement} */ (document.querySelector('#ai-history-chips [data-query="tax letter"]')).click();
    await flush();
    expect(input().value).toBe('tax letter');
    expect(post.mock.calls.at(-1)[1]).toMatchObject({ query: 'tax letter' });
    expect(byId('btn-ai-clear-history').hidden).toBe(false);
    byId('btn-ai-clear-history').click();
    expect(document.querySelectorAll('#ai-history-chips button')).toHaveLength(0);
    expect(byId('btn-ai-clear-history').hidden).toBe(true);
    /** @type {HTMLElement} */ (document.querySelector('[data-filetype="photos"]')).click();
    byId('btn-ai-visual-clear').click();
    expect(input().value).toBe('');
    expect(f.findState().type).toBe('all');
    expect(byId('ai-visual-results-grid').querySelector('.kibf-empty')).not.toBeNull();
    const n = post.mock.calls.length;
    await f.runFind('');
    expect(post.mock.calls.length).toBe(n); // nothing to search for: no call
  });
});
