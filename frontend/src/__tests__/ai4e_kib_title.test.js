/**
 * AI decision 8 named Settings → Kib "Kib". Kib's settings left Settings for the gear in Kib's window
 * (setui-b): an old link to that page opens the window at its settings and leaves Settings' title alone.
 */
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { initManagement } from '../components/management.js';
import { api } from '../api.js';

describe('Settings → Kib', () => {
  beforeAll(() => {
    vi.spyOn(api, 'get').mockResolvedValue({});
    vi.spyOn(api, 'post').mockResolvedValue({});
    Element.prototype.scrollIntoView = vi.fn();
    document.body.innerHTML = `
      <div id="management-modal-overlay"><div id="management-window"><div id="management-window-header"><span id="management-header-title-text"></span></div>
        <div class="mgmt-content-pane">
          <div id="mgmt-sec-ai" class="mgmt-detail-card">
            <button class="mgmt-inner-tab active" id="mgmt-tab-ai-index" data-tab-target="mgmt-pane-ai-index"></button>
            <div id="mgmt-pane-ai-index" class="mgmt-tab-pane"><div id="kib-status-mount"></div></div>
          </div>
        </div></div></div>`;
    try {
      initManagement();
    } catch (_) {
      /* parts of the window this test doesn't build */
    }
  });

  it('opens Kib’s own settings, in its window', () => {
    const openKib = vi.fn();
    /** @type {any} */ (window).openKibWindow = openKib;
    for (const id of ['mgmt-sec-ai', 'ai', 'settings/apps/kib', 'mgmt-pane-ai-index']) {
      openKib.mockClear();
      window.openManagementWindow(id);
      expect(openKib, id).toHaveBeenCalledWith('settings');
    }
    expect(document.getElementById('management-header-title-text')?.textContent).toBe('');
    expect(/** @type {HTMLElement} */ (document.getElementById('mgmt-sec-ai')).style.display).not.toBe('block');
    delete (/** @type {any} */ (window).openKibWindow);
  });
});
