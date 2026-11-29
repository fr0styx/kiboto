import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn().mockResolvedValue({}),
    post: vi.fn().mockResolvedValue({}),
  },
}));

import { filterSpotlightResults, initSpotlight, openSpotlight } from '../components/spotlight.js';

afterEach(() => {
  document.body.innerHTML = '';
  delete window.openManagementWindow;
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('spotlight photo & ask routing (r546)', () => {
  it('populates #ai-visual-search-input and #ai-rag-query-input on photo: queries', () => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <input type="text" id="ai-rag-query-input" value="" />
      <input type="hidden" id="ai-visual-search-input" value="" />
      <button type="button" id="btn-ai-visual-search"></button>
      <button type="button" id="btn-ai-rag-ask"></button>
    `;
    const openMgmt = vi.fn();
    window.openManagementWindow = openMgmt;
    const visClicked = vi.fn();
    document.getElementById('btn-ai-visual-search').addEventListener('click', visClicked);

    initSpotlight();
    openSpotlight();
    filterSpotlightResults('photo: sunset over beach');

    const firstResult = document.querySelector('#spotlight-results .spotlight-result-item');
    expect(firstResult).not.toBeNull();
    /** @type {HTMLElement} */ (firstResult).click();
    vi.advanceTimersByTime(100);

    expect(openMgmt).toHaveBeenCalledWith('mgmt-sec-ai', 'mgmt-pane-ai-visual');
    expect(/** @type {HTMLInputElement} */ (document.getElementById('ai-visual-search-input')).value).toBe(
      'sunset over beach'
    );
    expect(/** @type {HTMLInputElement} */ (document.getElementById('ai-rag-query-input')).value).toBe(
      'sunset over beach'
    );
    expect(visClicked).toHaveBeenCalledTimes(1);
  });

  it('falls back to legacy #ai-visual-query-input when #ai-visual-search-input is absent', () => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <input type="text" id="ai-visual-query-input" value="" />
      <button type="button" id="btn-ai-visual-search"></button>
    `;
    window.openManagementWindow = vi.fn();
    const visClicked = vi.fn();
    document.getElementById('btn-ai-visual-search').addEventListener('click', visClicked);

    initSpotlight();
    openSpotlight();
    filterSpotlightResults('img: red car');
    /** @type {HTMLElement} */ (document.querySelector('#spotlight-results .spotlight-result-item')).click();
    vi.advanceTimersByTime(100);

    expect(/** @type {HTMLInputElement} */ (document.getElementById('ai-visual-query-input')).value).toBe('red car');
    expect(visClicked).toHaveBeenCalledTimes(1);
  });
});
