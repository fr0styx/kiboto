/** kibcv-d: Kib Settings › For experts in plain sections: where Kib runs, what it read in words, the
 *  helpers set, the reading hours, Pause and Resume in one place, and Find's small Immich card. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { windowPane } from './helpers/window-pane.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));
const { api } = await import('../api.js');
const x = await import('../components/management/kib-experts.js');
const { updateAiSyncProgressUi } = await import('../components/management/ai.js');
const im = await import('../components/immich-settings.js');
// the Immich switch loads kib-settings.js on change: loaded here, so a busy machine's first transform of it is not
// inside the test's 1-second wait for the save
await import('../components/kib-settings.js');

const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));
const HTML = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');

describe('For experts (kibcv-d)', () => {
  beforeEach(() => {
    document.body.innerHTML = windowPane('mgmt-pane-ai-index');
  });
  afterEach(() => {
    vi.restoreAllMocks();
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('says where Kib runs, best first, with each place’s state', () => {
    const npu = x.tiersOf({
      tier_number: 1,
      name: 'Intel AI Boost NPU (/dev/accel/accel0)',
      fallback_chain: [
        { tier: 1, available: true },
        { tier: 2, available: true, name: 'Arc iGPU' },
        { tier: 3, available: true },
      ],
    });
    expect(npu.map((r) => [r.title, r.sub, r.state])).toEqual([
      ['The AI chip', 'Intel AI Boost NPU', 'In use'],
      ['The graphics chip', 'Arc iGPU', 'Ready if needed'],
      ['The processor', 'If nothing faster is free', 'Always there'],
    ]);
    const cpu = x.tiersOf({ has_npu: false, has_igpu: false });
    expect(cpu.map((r) => r.state)).toEqual(['Not here', 'Not here', 'In use']);
    const gpu = x.tiersOf({ has_igpu: true, name: 'Arc (renderD128)', secondary_gpu: '' });
    expect(gpu[1]).toMatchObject({ active: true, sub: 'Arc' });
    const html = x.tiersHtml(npu);
    expect(html).toContain('kexp-tier is-on');
    expect(x.tiersHtml(cpu)).toContain('is-none');
  });

  it('says what Kib read in words, leaving out kinds with none, and how many helpers are set', () => {
    expect(x.totalsWords({ total_photos: 9812, total_docs: 1, total_videos: 0, total_recipes: 48 })).toBe(
      '9,812 photos, 1 document, 48 recipes'
    );
    expect(x.totalsWords({ total_documents: 2, total_videos: 1 })).toBe('2 documents, 1 video');
    expect(x.totalsWords()).toBe('');
    expect(x.helpersSet({ rerank_endpoint: 'http://kiboto-ovms:9000', photo_vector_host: ' ' })).toBe(1);
    expect(x.helpersSet()).toBe(0);
  });

  it('fills the pane from the status, and shows the reading hours only while the switch is on', () => {
    x.renderExperts(null); // nothing yet: nothing drawn
    x.renderExperts({
      hardware: { tier_number: 3 },
      index_stats: { total_photos: 3 },
      config: { rerank_endpoint: 'http://192.0.2.5:9000', transcribe_endpoint: 'http://192.0.2.6' },
    });
    expect(byId('kexp-tiers').querySelectorAll('li')).toHaveLength(3);
    expect(byId('kexp-totals').textContent).toBe('3 photos');
    expect(byId('kexp-helpers-n').textContent).toBe('2 of 3 set');
    const sw = /** @type {HTMLInputElement} */ (byId('ai-schedule-enabled-toggle'));
    const start = /** @type {HTMLInputElement} */ (byId('ai-schedule-start-input'));
    sw.checked = false;
    sw.dispatchEvent(new Event('change'));
    expect(byId('kexp-times').hidden).toBe(true);
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    expect(byId('kexp-times').hidden).toBe(false);
    start.value = '02:30';
    start.dispatchEvent(new Event('change'));
    expect(byId('kexp-when-words').textContent).toMatch(/^02:30 to /);
  });

  it('Pause and Resume take one place, and Pause says why it cannot be pressed', () => {
    const pause = /** @type {HTMLButtonElement} */ (byId('btn-ai-index-pause'));
    const resume = /** @type {HTMLButtonElement} */ (byId('btn-ai-index-resume'));
    updateAiSyncProgressUi({ state: 'idle' }, {});
    expect([pause.hidden, pause.disabled, pause.title, resume.hidden]).toEqual([
      false,
      true,
      'Nothing is being read now',
      true,
    ]);
    updateAiSyncProgressUi({ state: 'running' }, {});
    expect([pause.hidden, pause.disabled, pause.title]).toEqual([false, false, '']);
    updateAiSyncProgressUi({ state: 'paused' }, {});
    expect([pause.hidden, resume.hidden, resume.disabled]).toEqual([true, false, false]);
  });

  it('the pane has the board’s sections and one "Read everything again"', () => {
    const pane = HTML.slice(HTML.indexOf('id="mgmt-pane-ai-index"'));
    expect(pane).toContain('data-i18n="kexp.read_all"');
    expect(pane).not.toContain('id="btn-ai-trigger-reindex"');
    expect(document.querySelectorAll('#mgmt-pane-ai-index .ai-hf-filter-btn')).toHaveLength(3);
  });
});

describe('Find’s Immich card (kibcv-d)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('says who it is connected as, with the switch for photo searches; off when the person turned it off', () => {
    expect(im.searchesImmich()).toBe(true);
    let html = im.immichCardHtml({ connected: true, user: 'Sam' }, false);
    expect(html).toContain('Connected as Sam');
    expect(html).toContain('id="kibf-im-search" checked');
    expect(html).toContain('Change or disconnect');
    /** @type {any} */ (globalThis).kibotoUser = { preferences: { kib: { immich_search: false } } };
    expect(im.searchesImmich()).toBe(false);
    html = im.immichCardHtml({ connected: true }, false);
    expect(html).toContain('Your Immich is connected.');
    expect(html).not.toContain(' checked');
    html = im.immichCardHtml({ connected: false }, false);
    expect(html).toContain('Not connected');
    expect(html).toContain('Connect my Immich');
    expect(html).not.toContain('kibf-im-search');
  });

  it('draws the small card in Find, and its switch saves the person’s choice', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', preferences: { kib: {} } };
    document.body.innerHTML = '<div class="kibf-immich"><div id="immich-settings-mount"></div></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ connected: true, user: 'Sam' });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await im.renderImmichSettings(byId('immich-settings-mount'));
    const sw = /** @type {HTMLInputElement} */ (byId('kibf-im-search'));
    expect(sw.checked).toBe(true);
    sw.checked = false;
    sw.dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith(
        '/api/auth/me/preferences',
        expect.objectContaining({ kib: expect.objectContaining({ immich_search: false }) })
      )
    );
    expect(im.searchesImmich()).toBe(false);
  });
});
