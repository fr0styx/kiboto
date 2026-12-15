// NUX-15: the AI answers (knowledge search, chat replies, chat markdown) use classes from
// Mission Control's sheet instead of inline styles; each part still renders with them.
import { windowPane } from './helpers/window-pane.js';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { runAiVisualSearch, selectAiConversation, _formatChatMarkdown } from '../components/management/ai.js';
import { api } from '../api.js';

beforeEach(() => {
  vi.restoreAllMocks();
});
afterEach(() => {
  document.body.innerHTML = '';
});

describe('AI answers on classes (NUX-15)', () => {
  it('a failed search says so in the real Find pane, which shows results only (kibcv-d)', async () => {
    document.body.innerHTML = windowPane('mgmt-pane-ai-rag');
    vi.spyOn(api, 'post').mockRejectedValue(new Error('index busy'));
    await runAiVisualSearch('pancakes');
    const grid = document.getElementById('ai-visual-results-grid');
    expect(grid.querySelector('.kibf-none.is-error')?.textContent).toContain('The search did not work: index busy');
    expect(document.getElementById('ai-rag-answer-card')).toBeNull(); // no answer above the results
    document.body.innerHTML = '';
    await expect(runAiVisualSearch('pancakes')).resolves.toBeNull(); // no pane: nothing to write, no error
  });

  it('shows photo cards in a saved chat, with and without a thumbnail', async () => {
    document.body.innerHTML = '<div id="ai-chat-active-title"></div><div id="ai-chat-messages-list"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({
      conversation: {
        id: 'p1',
        title: 'Beach',
        messages: [
          { role: 'user', content: 'Beach photos?' },
          {
            role: 'assistant',
            content: 'Two photos.',
            photos: [
              { path: '/srv/a.jpg', name: 'a.jpg', file_id: 7 },
              { path: '/srv/b.jpg', name: 'b.jpg' },
            ],
          },
        ],
      },
    });
    await selectAiConversation('p1');
    const cards = document.querySelectorAll('.ai-chat-photo-card');
    expect(cards).toHaveLength(2);
    expect(cards[0].querySelector('img').getAttribute('src')).toBe('/api/media/thumbnail/7');
    expect(cards[1].querySelector('.kibc-ph-none')).not.toBeNull();
  });

  it('turns file references into links, with and without a line', () => {
    const html = _formatChatMarkdown('See [^1: /srv/notes.txt#L12] and [^2: /srv/todo.md].');
    const box = document.createElement('div');
    box.innerHTML = html;
    const pills = box.querySelectorAll('.ai-citation-inline-pill');
    expect([...pills].map((p) => p.dataset.path)).toEqual(['/srv/notes.txt', '/srv/todo.md']);
    expect(pills[0].textContent).toContain('L12');
  });
});
