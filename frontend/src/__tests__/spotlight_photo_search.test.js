import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn().mockResolvedValue({}),
    post: vi.fn().mockResolvedValue({}),
  },
}));

import { initSpotlight, spotlightMatches } from '../components/spotlight.js';

afterEach(() => {
  document.body.innerHTML = '';
  delete window.openManagementWindow;
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('spotlight photo & ask routing (r546, kibcv-d)', () => {
  it('photo: words search in Find photos and files', () => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <input type="search" id="ai-rag-query-input" value="" />
      <button type="button" id="btn-ai-rag-ask"></button>
    `;
    const openMgmt = vi.fn();
    window.openManagementWindow = openMgmt;
    const searched = vi.fn();
    document.getElementById('btn-ai-rag-ask').addEventListener('click', searched);

    initSpotlight();
    const [first] = spotlightMatches('photo: sunset over beach');
    expect(first?.id).toBe('dyn-kib-photo');
    first.run(); // Start's search runs the top result on Enter
    vi.advanceTimersByTime(100);

    expect(openMgmt).toHaveBeenCalledWith('mgmt-sec-ai', 'mgmt-pane-ai-visual');
    expect(/** @type {HTMLInputElement} */ (document.getElementById('ai-rag-query-input')).value).toBe(
      'sunset over beach'
    );
    expect(searched).toHaveBeenCalledTimes(1);
  });

  it('a question goes to Ask, which answers (Find shows results only)', () => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <textarea id="ai-chat-input"></textarea>
      <button type="button" id="btn-ai-chat-send"></button>
    `;
    const openMgmt = vi.fn();
    window.openManagementWindow = openMgmt;
    const sent = vi.fn();
    document.getElementById('btn-ai-chat-send').addEventListener('click', sent);

    initSpotlight();
    spotlightMatches('? when is the boiler serviced')[0].run();
    vi.advanceTimersByTime(100);

    expect(openMgmt).toHaveBeenCalledWith('mgmt-sec-ai', 'mgmt-pane-ai-chat');
    expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('ai-chat-input')).value).toBe(
      'when is the boiler serviced'
    );
    expect(sent).toHaveBeenCalledTimes(1);
  });
});
