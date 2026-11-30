import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiPost = vi.fn(() => Promise.resolve({}));
const toastSpy = vi.fn();

vi.mock('../api.js', () => ({
  api: { post: (...a) => apiPost(...a), get: vi.fn(), delete: vi.fn() },
  auth: { user: { username: 'alice' } },
}));
vi.mock('../toast.js', () => ({
  showToast: (...a) => toastSpy(...a),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
}));

import * as aiFmt from '../components/management/ai-formatters.js';
import * as fmHelpers from '../components/fm-helpers.js';

describe('Batch 5.4b (r589): ai-formatters.js & fm-helpers.js extracted modules', () => {
  beforeEach(() => {
    apiPost.mockClear();
    toastSpy.mockClear();
    document.body.innerHTML = '';
  });

  it('exercises all ai-formatters helpers', () => {
    expect(aiFmt.unsupportedHtml(null)).toBe('');
    expect(aiFmt.unsupportedHtml({ sentences: [{ supported: true, text: 'ok' }] })).toBe('');
    expect(aiFmt.unsupportedHtml({ sentences: [{ supported: false, text: '<bad>' }] })).toContain('&lt;bad&gt;');

    expect(aiFmt.aiHistoryKey({ username: 'Bob' })).toBe('kiboto_ai_search_history:bob');
    expect(aiFmt.aiHistoryKey({ id: 'u7' })).toBe('kiboto_ai_search_history:u7');
    expect(aiFmt.aiHistoryKey(null)).toBe('');

    expect(
      aiFmt.fitBadge({ fit_badge_text: { key: 'x' }, fit_badge: 'Fits', fit_status: 'best_match' }, false, true)
    ).toContain('★');
    expect(aiFmt.fitBadge({ fit_badge_text: { key: 'x' }, fit_badge: 'Big' }, true, false)).toContain('⚠️');
    expect(aiFmt.fitBadge({ fit_badge: 'Custom' }, false, false)).toBe('Custom');
    expect(aiFmt.fitBadge({}, true, false)).toContain("Doesn't fit");
    expect(aiFmt.fitBadge({}, false, true)).toContain('Recommended');
    expect(aiFmt.fitBadge({}, false, false)).toContain('Fits');

    expect(aiFmt.activeWord(true)).toContain('too big');
    expect(aiFmt.activeWord(false)).toContain('Active');

    const mw = aiFmt.modelWords({
      warning_message: 'RAM tight',
      why_recommended: 'Fast',
      use_case: 'Chat',
      target_device: 'iGPU',
    });
    expect(mw.warning).toBe('RAM tight');
    expect(aiFmt.modelWords({}).warning).toContain('more memory');

    expect(aiFmt.learnReason('parse_error')).toContain('could not open');
    expect(aiFmt.learnReason('encrypted pdf')).toBe('encrypted pdf');

    aiFmt.renderScheduleZone('UTC'); // missing element no-op
    document.body.innerHTML = '<div id="ai-schedule-zone"></div>';
    aiFmt.renderScheduleZone('America/New_York');
    expect(document.getElementById('ai-schedule-zone').textContent).toContain('America/New_York');
    aiFmt.renderScheduleZone('');
    expect(document.getElementById('ai-schedule-zone').hidden).toBe(true);

    expect(aiFmt.citationPage({ page: 4 })).toBe('p. 4');
    expect(aiFmt.citationPage({ page: 0 })).toBe('');

    expect(aiFmt.extractCategoryCount([1, 2])).toBe(2);
    expect(aiFmt.extractCategoryCount({ count: 5 })).toBe(5);
    expect(aiFmt.extractCategoryCount({ items: [1, 2, 3] })).toBe(3);
    expect(aiFmt.extractCategoryCount('7')).toBe(7);
    expect(aiFmt.extractCategoryCount(null)).toBe(0);
  });

  it('exercises all fm-helpers functions', () => {
    expect(fmHelpers.prefetchThumbs({ current: '/mnt/a', dirs: [{ name: 'pic.jpg', is_dir: false }] })).toBe(true);
    expect(apiPost).toHaveBeenCalledWith('/api/fs/thumbs/prefetch', { path: '/mnt/a' });
    expect(fmHelpers.prefetchThumbs({ current: '/mnt/a', dirs: [{ name: 'doc.txt', is_dir: false }] })).toBe(false);

    expect(fmHelpers.formatBytes(1024)).toContain('1');
    expect(fmHelpers.fsUploadUrl('/mnt/a', 'x.txt')).toContain('x.txt');
    expect(fmHelpers.renameBody('/mnt/a/x', ' y ')).toEqual({ path: '/mnt/a/x', new_name: 'y' });

    expect(fmHelpers.shownName('/mnt/a/.RecycleBin/12345_note.txt')).toBe('note.txt');
    expect(fmHelpers.shownName('/mnt/a/x', { original_path: '/mnt/a/orig.md' })).toBe('orig.md');
    expect(fmHelpers.allInBin(['/mnt/a/.RecycleBin/1_x'])).toBe(true);
    expect(fmHelpers.allInBin([])).toBe(false);

    expect(fmHelpers.binConfirmText(['/mnt/a/.RecycleBin/1_x'])).toContain('deleted for good');
    expect(fmHelpers.binConfirmText(['/mnt/a/x'])).toContain('Recycle Bin');
    expect(fmHelpers.binConfirmText(['/mnt/a/.RecycleBin/1_x', '/mnt/a/.RecycleBin/2_y'])).toContain(
      'deleted for good'
    );
    expect(fmHelpers.binConfirmText(['/mnt/a/x', '/mnt/a/y'])).toContain('Recycle Bin');

    const row = fmHelpers.gridMessage('Empty');
    expect(row.getAttribute('role')).toBe('row');
    expect(row.textContent).toBe('Empty');

    fmHelpers.organizeResultToasts(
      { success_count: 2, kept_count: 1, failed_count: 1, failures: [{ code: 'no_link' }] },
      4
    );
    expect(toastSpy).toHaveBeenCalledTimes(3);
    fmHelpers.organizeResultToasts({}, 1);

    expect(fmHelpers.loadFailReason({ detail: { message: 'locked' } })).toBe('locked');
    expect(fmHelpers.loadFailReason({ detail: 'bad' })).toBe('bad');
    expect(fmHelpers.loadFailReason({ status: 403 })).toContain("don't have access");
    expect(fmHelpers.loadFailReason({ status: 404 })).toContain('not there');
    expect(fmHelpers.loadFailReason({ message: 'boom' })).toBe('boom');
    expect(fmHelpers.loadFailReason({})).toContain('Failed to load');

    expect(fmHelpers.firstOpenSize(1400, 900)).toEqual({ width: 1000, height: 640 });
    expect(fmHelpers.firstOpenSize(400, 300)).toEqual({ width: 480, height: 320 });

    const pop = document.createElement('div');
    fmHelpers.placePopover(pop, { left: 100, right: 600, top: 500, bottom: 520 });
    expect(pop.style.left).toMatch(/px$/);

    const btn = document.createElement('button');
    document.body.appendChild(btn);
    expect(fmHelpers.shareAnchorRect(btn)).toBeDefined();
    expect(fmHelpers.shareAnchorRect(null)).toBeDefined();

    const openMgmt = vi.fn();
    /** @type {any} */ (window).openManagementWindow = openMgmt;
    fmHelpers.openShareLinksSettings();
    expect(openMgmt).toHaveBeenCalledWith('mgmt-sec-away', 'mgmt-pane-network-wireguard');

    const modal = document.createElement('div');
    modal.innerHTML = '<button id="fm-share-away"></button>';
    const closeSpy = vi.fn();
    fmHelpers.showAwayButton(modal, { public_url: '' }, closeSpy);
    const awayBtn = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-away'));
    expect(awayBtn.hidden).toBe(false);
    awayBtn.click();
    expect(closeSpy).toHaveBeenCalled();
    fmHelpers.showAwayButton(document.createElement('div'), {}, closeSpy);
  });
});
