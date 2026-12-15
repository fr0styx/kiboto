/** NUX-20: the AI settings panel's model list, Hugging Face search, folders and sync status go through t(). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  renderAiLlmRecommendations,
  searchHuggingFaceModels,
  pullHuggingFaceModel,
  renderAiLearningResultsData,
  updateAiSyncProgressUi,
  renderAiWatchedFoldersAndShares,
  flushAiIndex,
  syncAiWatchedFolders,
  runAiPathIndex,
  updateAiReindexProgress,
  renderAiPreviewInspector,
  runAiVisualSearch,
} from '../components/management/ai.js';
import { api } from '../api.js';
import { showConfirmToast } from '../toast.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const byId = (id) => document.getElementById(id);
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('AI settings words (NUX-20)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = `
      <span id="ai-active-llm-pill"></span><span id="ai-active-llm-label"></span>
      <button class="ai-hf-filter-btn" data-hf-filter="all"></button>
      <button class="ai-hf-filter-btn" data-hf-filter="compatible"></button>
      <div id="ai-llm-recommendations-grid"></div><div id="ai-hf-search-status"></div>
      <div id="ai-learn-failed-list"></div>
      <span id="ai-standby-guard-text"></span><span id="ai-standby-guard-badge"></span>
      <span id="ai-watched-dropdown-summary"></span><span id="ai-watched-dropdown-count-badge"></span>
      <div id="ai-discovered-shares-list"></div><div id="ai-index-run-feedback"></div>`;
    vi.spyOn(api, 'get').mockResolvedValue({});
  });
  afterEach(() => vi.restoreAllMocks());

  it('describes the models and the one in use', () => {
    renderAiLlmRecommendations(
      {
        models: [
          { id: 'm1', name: 'Small', vram_or_ram_gb: 4, min_ram_gb: 8, active: true },
          { id: 'm2', name: 'Tiny', est_ram_gb: 1 },
        ],
      },
      'm1'
    );
    expect(byId('ai-active-llm-label').textContent).toBe('m1');
    expect(document.querySelector('[data-hf-filter="all"]').textContent).toBe('2026 on · 2');
    expect(document.querySelector('[data-hf-filter="compatible"]').textContent).toBe('Fits here · 2');
    const grid = byId('ai-llm-recommendations-grid').textContent;
    expect(grid).toContain('About 4 GB, needs 8 GB of memory');
    expect(grid).toContain('About 1 GB');
  });

  it('reports a Hugging Face search and a pull, good or bad', async () => {
    api.get.mockResolvedValueOnce({
      models: [
        { id: 'a', name: 'A' },
        { id: 'b', name: 'B', hardware_warning: true },
      ],
    });
    await searchHuggingFaceModels('qwen');
    expect(byId('ai-hf-search-status').textContent).toBe(
      '🤗 Showing 2 Hugging Face release models (1 fit your hardware, 1 flagged with hardware warning).'
    );
    api.get.mockRejectedValueOnce(new Error('offline'));
    await searchHuggingFaceModels('qwen');
    expect(byId('ai-hf-search-status').textContent).toBe('⚠️ Hugging Face Hub search error: offline');

    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValueOnce({ hardware_warning: true, warning_message: 'too big', model: { hf_repo: 'org/big' } });
    await pullHuggingFaceModel('org/big');
    expect(byId('ai-hf-search-status').textContent).toBe('⚠️ org/big is on the list: too big');
    // AI finding 18: adding to the list does not make it Kib's model
    expect(post).toHaveBeenLastCalledWith('/api/media/models/huggingface/pull', {
      repo_id: 'org/big',
      activate: false,
    });
    post.mockResolvedValueOnce({ model: {} });
    await pullHuggingFaceModel('org/small');
    expect(byId('ai-hf-search-status').textContent).toBe('✅ org/small is on the list. It fits this NAS.');
    post.mockRejectedValueOnce(new Error('denied'));
    await pullHuggingFaceModel('org/small');
    expect(byId('ai-hf-search-status').textContent).toBe('⚠️ Failed to pull from Hugging Face: denied');
  });

  it('shows learning results, the standby guard and empty folder lists', () => {
    renderAiLearningResultsData({});
    expect(byId('ai-learn-failed-list').textContent).toBe('✓ All learned files succeeded with 0 errors.');
    updateAiSyncProgressUi({}, { sleeping_disks_count: 3, running_disks_count: 1 });
    // the real counts, and no "0 wakeups": nothing counts them (SET-15, AI 2)
    expect(byId('ai-standby-guard-text').textContent).toBe('Drives: 1 awake, 3 asleep');
    expect(byId('ai-standby-guard-badge').title).not.toMatch(/wakeups/i);
    renderAiWatchedFoldersAndShares([], []);
    expect(byId('ai-watched-dropdown-summary').textContent).toBe(
      'No folders checked — click to select folders for RAG'
    );
    expect(byId('ai-watched-dropdown-count-badge').textContent).toBe('0 Checked');
    expect(byId('ai-discovered-shares-list').textContent).toBe(
      'No NAS folders discovered yet. Use Browse or Add Folder below.'
    );
  });

  it('says when emptying the index or a sync fails', async () => {
    flushAiIndex();
    const onConfirm = showConfirmToast.mock.calls.at(-1)[2];
    vi.spyOn(api, 'post').mockRejectedValue(new Error('locked'));
    await onConfirm();
    expect(byId('ai-index-run-feedback').textContent).toBe('✕ Flush failed: locked');

    renderAiWatchedFoldersAndShares(['/mnt/user/docs', '/mnt/user/photos'], []);
    const run = syncAiWatchedFolders(true, true);
    expect(byId('ai-index-run-feedback').textContent).toBe('⏳ Starting spindown-safe sync across 2 watched folders…');
    await run;
    await flush();
    expect(byId('ai-index-run-feedback').textContent).toBe('⚠️ Sync failed: locked');
  });

  it('still works when the panel is not on screen', async () => {
    document.body.innerHTML = '';
    flushAiIndex();
    vi.spyOn(api, 'post').mockRejectedValue(new Error('locked'));
    await expect(showConfirmToast.mock.calls.at(-1)[2]()).resolves.toBeNull();
    await expect(syncAiWatchedFolders()).resolves.toBeNull();
    document.body.innerHTML = '<div id="ai-hf-search-status"></div>';
    api.post.mockResolvedValueOnce({ hardware_warning: true, warning_message: 'slow' });
    await pullHuggingFaceModel('org/x');
    expect(byId('ai-hf-search-status').textContent).toBe('⚠️ org/x is on the list: slow');
  });

  it('reports indexing a folder and the re-index progress', async () => {
    document.body.innerHTML =
      '<button id="btn-ai-run-index"></button><div id="ai-index-run-feedback"></div><span id="mgmt-sidebar-ai-badge"></span><span id="topbar-ai-accel-text"></span>';
    const post = vi.spyOn(api, 'post').mockRejectedValueOnce(new Error('busy'));
    const run = runAiPathIndex('/mnt/user/docs');
    expect(byId('ai-index-run-feedback').textContent).toBe(
      '⏳ Scanning /mnt/user/docs (Spindown-Safe Incremental Indexer)…'
    );
    expect(byId('btn-ai-run-index').textContent.trim()).toBe('⏳ Indexing…');
    await run;
    expect(byId('ai-index-run-feedback').textContent).toBe('⚠️ Indexing failed: busy');
    post.mockResolvedValueOnce(null);
    await runAiPathIndex(['/a', '/b']);
    updateAiReindexProgress({ total: 10, completed: 4, eta_sec: 30 });
    expect(byId('mgmt-sidebar-ai-badge').textContent).toBe('40% Re-index');
    expect(byId('topbar-ai-accel-text').textContent).toBe('Re-indexing 40% • ETA: 30s');
  });

  it('says in words how a result in Find matched and what can be done with it (kibcv-d)', () => {
    document.body.innerHTML = '<div id="ai-preview-inspector-pane"></div>';
    renderAiPreviewInspector({
      file_id: 1,
      file_path: '/mnt/user/Papers/a.pdf',
      file_category: 'documents',
      score: 0.7,
      is_favorite: true,
    });
    let pane = byId('ai-preview-inspector-pane').textContent;
    for (const w of [
      'Papers',
      'Strong match',
      'Found by the words in it.',
      'Open',
      'Show in folder',
      'Download',
      'Share…',
      'Favorited',
      'Ask about it',
    ])
      expect(pane).toContain(w);
    renderAiPreviewInspector({
      file_id: 2,
      file_path: '/mnt/user/b.jpg',
      file_category: 'photos',
      score: 0.4,
      meaning_match: true,
    });
    pane = byId('ai-preview-inspector-pane').textContent;
    expect(pane).toContain('Good match');
    expect(pane).toContain('Found by what is in the picture, not by its name.');
    expect(pane).toContain('Favorite');
    renderAiPreviewInspector({ file_id: 3, file_path: '/mnt/user/c.mp3', file_category: 'audio', score: 0.1 });
    pane = byId('ai-preview-inspector-pane').textContent;
    expect(pane).toContain('Loose match');
    expect(pane).toContain('Found by the words spoken in it.');
  });

  it('says what Find looked for, or why it found nothing', async () => {
    document.body.innerHTML =
      '<div id="ai-visual-intent-banner"></div><div><div id="ai-visual-results-grid"></div></div>';
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValueOnce({ results: [], parsed_intent: { auto_colors: ['red'], auto_scenes: ['beach'] } });
    const run = runAiVisualSearch('red beach');
    expect(byId('ai-visual-results-grid').textContent).toBe('Searching…');
    await run;
    const banner = byId('ai-visual-intent-banner');
    expect([...banner.querySelectorAll('.kibf-word')].map((w) => w.textContent)).toEqual(['beach', 'red']);
    expect(banner.textContent).toContain('Looked for');
    expect(/** @type {HTMLElement} */ (banner.querySelector('.kibf-dot')).style.background).toBe('red');
    expect(byId('ai-visual-results-grid').textContent.trim()).toBe(
      'Nothing Kib has read matches “red beach”. Try other words, or By words.'
    );
    post.mockResolvedValueOnce({ results: [], parsed_intent: { tokens: ['cat'], auto_colors: ['url(x)'] } });
    await runAiVisualSearch('cat');
    expect(
      /** @type {HTMLElement} */ (byId('ai-visual-intent-banner').querySelector('.kibf-dot')).style.background
    ).toBe('');
    post.mockRejectedValueOnce(new Error('no index'));
    await runAiVisualSearch('cat');
    expect(byId('ai-visual-results-grid').textContent).toBe('The search did not work: no index');
    post.mockRejectedValueOnce('down');
    await runAiVisualSearch('cat');
    expect(byId('ai-visual-results-grid').textContent).toBe('The search did not work: down');
  });
});
