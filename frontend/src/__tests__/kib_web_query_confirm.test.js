/** Ask Kib asks before a web search whose words come from an earlier answer from the files: it
 * shows the exact search text, which the person sends as it is, edits, or cancels. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { sendAiChatMessage, webQueryCard } from '../components/management/ai.js';
import { api } from '../api.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

describe('the web search card', () => {
  it('sends the text as it is, or as edited', () => {
    const onSend = vi.fn();
    const card = webQueryCard('Kowalski Plumbing reviews', { onSend, onCancel: vi.fn() });
    const input = /** @type {HTMLInputElement} */ (card.querySelector('input'));
    expect(input.value).toBe('Kowalski Plumbing reviews');
    expect(card.querySelector('label')?.getAttribute('for')).toBe(input.id);
    input.value = '  plumber reviews  ';
    /** @type {HTMLButtonElement} */ (card.querySelector('[data-aiweb-send]')).click();
    expect(onSend).toHaveBeenCalledWith('plumber reviews');
    expect(card.textContent).toBe('Searching the web for: plumber reviews');
  });

  it('sends nothing when the field is emptied, and cancels', () => {
    const onSend = vi.fn();
    const onCancel = vi.fn();
    const card = webQueryCard('Maria Gonzalez', { onSend, onCancel });
    const input = /** @type {HTMLInputElement} */ (card.querySelector('input'));
    input.value = ' ';
    input.dispatchEvent(new Event('input'));
    const send = /** @type {HTMLButtonElement} */ (card.querySelector('[data-aiweb-send]'));
    expect(send.disabled).toBe(true);
    send.click();
    expect(onSend).not.toHaveBeenCalled();
    /** @type {HTMLButtonElement} */ (card.querySelector('[data-aiweb-cancel]')).click();
    expect(onCancel).toHaveBeenCalled();
    expect(card.textContent).toBe('Not searched.');
  });
});

describe('the chat round trip', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <input type="checkbox" id="ai-chat-web-toggle" checked />
      <input id="ai-chat-input" /><button id="btn-ai-chat-send"></button>
      <div id="ai-chat-messages-list"></div>
      <span id="ai-chat-active-title"></span><div id="ai-conversations-list"></div>`;
    vi.spyOn(api, 'get').mockResolvedValue({ conversations: [], messages: [] });
  });
  afterEach(() => vi.restoreAllMocks());

  it('shows the card instead of an answer, then asks again with the approved text', async () => {
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValueOnce({ status: 'web_query_confirm', web_query: 'Kowalski Plumbing reviews' })
      .mockResolvedValueOnce({ status: 'ok', reply: 'Found reviews.' });
    const list = /** @type {HTMLElement} */ (document.getElementById('ai-chat-messages-list'));
    const first = await sendAiChatMessage('and reviews?');
    expect(first.status).toBe('web_query_confirm');
    expect(post.mock.calls[0][1].web_query).toBeUndefined();
    const card = /** @type {HTMLElement} */ (list.querySelector('.ai-web-confirm'));
    expect(card).toBeTruthy();
    expect(list.querySelectorAll('.ai-chat-msg-assistant')).toHaveLength(0);
    /** @type {HTMLInputElement} */ (card.querySelector('input')).value = 'plumber reviews';
    /** @type {HTMLButtonElement} */ (card.querySelector('[data-aiweb-send]')).click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    expect(post.mock.calls[1][1]).toEqual(
      expect.objectContaining({ message: 'and reviews?', web_query: 'plumber reviews', allow_web_search: true })
    );
    await vi.waitFor(() => expect(list.querySelectorAll('.ai-chat-msg-assistant')).toHaveLength(1));
    // the question is on the screen once
    expect(list.querySelectorAll('.ai-chat-msg-user')).toHaveLength(1);
  });
});
