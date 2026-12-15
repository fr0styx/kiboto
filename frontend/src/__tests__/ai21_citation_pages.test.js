// AI-21: a citation from a PDF says which page it is on.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { citationPage, selectAiConversation } from '../components/management/ai.js';
import { api } from '../api.js';

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('citation pages (AI-21)', () => {
  it('names the page of a PDF passage and nothing otherwise', () => {
    expect(citationPage({ page: 4 })).toBe('p. 4');
    expect(citationPage({ page: 0 })).toBe('');
    expect(citationPage({})).toBe('');
  });

  it('shows the page on chat sources (Find shows results only, kibcv-d)', async () => {
    const cite = {
      path: '/srv/lease.pdf',
      name: 'lease.pdf',
      breadcrumb: 'Rent',
      excerpt: 'Rent is due monthly.',
      score: 0.9,
      page: 3,
    };
    document.body.innerHTML = '<div id="ai-chat-active-title"></div><div id="ai-chat-messages-list"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({
      conversation: {
        id: 'r1',
        title: 'Rent',
        messages: [
          { role: 'user', content: 'Rent?' },
          { role: 'assistant', content: 'Monthly [1].', citations: [cite] },
        ],
      },
    });
    await selectAiConversation('r1');
    expect(document.getElementById('ai-chat-messages-list').textContent).toContain('Rent · p. 3');
  });
});
