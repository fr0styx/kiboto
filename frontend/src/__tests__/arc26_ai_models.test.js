/** ARC-26, kibcv-d: the Hugging Face model list: which models show, in which order, the one in use,
 *  whether each fits, and what can be done with it. */
import { describe, it, expect, beforeEach } from 'vitest';
import { renderAiLlmRecommendations } from '../components/management/ai.js';

const byId = (id) => document.getElementById(id);
const order = () =>
  [...byId('ai-llm-recommendations-grid').querySelectorAll('[data-model-id].kexp-model')].map((o) => o.dataset.modelId);
const row = (id) => byId('ai-llm-recommendations-grid').querySelector(`li[data-model-id="${id}"]`);
const sortBy = (v) => {
  byId('ai-models-sort-select').value = v;
  byId('ai-models-sort-select').dispatchEvent(new Event('change'));
};
const MODELS = [
  { id: 'a', name: 'A', release_timestamp: 1_780_000_000, downloads: 10, est_ram_gb: 8, recommended: false },
  {
    id: 'b',
    name: 'B',
    release_timestamp: 1_770_000_000,
    downloads: 900,
    est_ram_gb: 2,
    recommended: true,
    target_device: 'GPU (iGPU)/x',
  },
  { id: 'c', name: 'C', release_timestamp: 1_775_000_000, downloads: 50, vram_or_ram_gb: 4 },
  { id: 'old', name: 'Old', release_timestamp: 1_740_000_000 },
  {
    id: 'big',
    name: 'Big',
    release_timestamp: 1_781_000_000,
    fits_hardware: false,
    installed: false,
    ollama_tag: 'big:1',
  },
  { id: 'hf', name: 'Hf', release_timestamp: 1_768_000_000, source: 'huggingface_hub', hf_repo: 'org/hf' },
  { id: 'old2', name: 'Old2', release_date_str: 'March 2025' },
];

describe('AI model list', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <span id="ai-llm-advisor-headline"></span><span id="ai-llm-advisor-summary"></span>
      <select id="ai-models-sort-select"><option value="date">d</option><option value="recommended">r</option><option value="downloads">n</option><option value="size_asc">s</option><option value="size_desc">S</option></select>
      <ul id="ai-llm-recommendations-grid"></ul>
      <span id="ai-active-llm-label"></span><span id="ai-active-llm-pill"></span><span id="ai-chat-active-model-badge"></span>
      <button class="ai-hf-filter-btn" data-hf-filter="all"></button><button class="ai-hf-filter-btn" data-hf-filter="compatible"></button>
      <button class="ai-hf-filter-btn" data-hf-filter="warning"></button>`;
  });

  it('shows 2026 models newest first, each with its facts, whether it fits and what to do', () => {
    renderAiLlmRecommendations({ models: MODELS, headline: 'Good fit', hardware_summary: '16 GB RAM' }, 'b');
    expect(order()).toEqual(['big', 'a', 'c', 'b', 'hf']);
    expect(byId('ai-llm-advisor-headline').textContent).toBe('Good fit');
    expect(byId('ai-active-llm-label').textContent).toBe('b');
    expect(byId('ai-chat-active-model-badge').textContent).toBe('🤖 b (GPU)');
    // the pills are filters with their counts
    expect(document.querySelector('[data-hf-filter="all"]').textContent).toBe('2026 on · 5');
    expect(document.querySelector('[data-hf-filter="compatible"]').textContent).toBe('Fits here · 4');
    expect(document.querySelector('[data-hf-filter="warning"]').textContent).toBe('Too big · 1');
    expect(document.querySelector('[data-hf-filter="all"]').getAttribute('aria-pressed')).toBe('true');
    expect(row('b').textContent).toContain('In use');
    expect(row('b').querySelector('.btn-ai-remove-model')).toBeNull(); // the one in use is not removed
    expect(row('a').textContent).toContain('Installed · About 8 GB');
    expect(row('a').querySelector('.btn-ai-activate-model')?.textContent).toBe('Use this model');
    expect(row('a').querySelector('.btn-ai-remove-model')?.getAttribute('aria-label')).toBe('Remove model A');
    expect(row('big').querySelector('.kexp-fit')?.textContent).toBe('Too big');
    expect(row('big').querySelector('.btn-ai-install-model')?.textContent).toBe('Download anyway');
    expect(row('hf').querySelector('.btn-ai-pull-hf-card')?.textContent).toBe('Download');
    expect(row('hf').querySelector('.btn-ai-remove-model')).toBeNull();
  });

  it('marks a model in use even when it is too big', () => {
    renderAiLlmRecommendations({ models: MODELS }, 'big');
    expect(row('big').dataset.active).toBe('1');
    expect(row('big').textContent).toContain('In use');
  });

  it('sorts by recommendation, downloads and size', () => {
    const fit = MODELS.filter((m) => ['a', 'b', 'c'].includes(m.id));
    renderAiLlmRecommendations({ models: fit }, 'a');
    sortBy('recommended');
    expect(order()[0]).toBe('b');
    sortBy('downloads');
    expect(order()).toEqual(['b', 'c', 'a']);
    sortBy('size_asc');
    expect(order()).toEqual(['b', 'c', 'a']);
    sortBy('size_desc');
    expect(order()).toEqual(['a', 'c', 'b']);
    sortBy('date');
    expect(order()).toEqual(['a', 'c', 'b']);
  });

  it('says so when no model matches', () => {
    renderAiLlmRecommendations({ models: [] }, '');
    expect(byId('ai-llm-recommendations-grid').textContent).toBe('No models match this filter.');
    renderAiLlmRecommendations();
  });
});
