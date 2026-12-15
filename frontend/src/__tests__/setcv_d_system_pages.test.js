/** setcv-d: System's own pages (Date and time, Diagnostics …) live in a section that loads when first
 *  opened; a link to one of them loads it and shows that page, while the old name of the section
 *  (mgmt-sec-system, once Backup's home) still opens Backup. */
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { initManagement } from '../components/management.js';
import { api } from '../api.js';

const shown = (id) => /** @type {HTMLElement | null} */ (document.getElementById(id))?.style.display;

describe("System's pages that load on first use", () => {
  beforeAll(() => {
    vi.spyOn(api, 'get').mockResolvedValue({});
    vi.spyOn(api, 'post').mockResolvedValue({});
    Element.prototype.scrollIntoView = vi.fn();
    document.body.innerHTML = `
      <div id="management-modal-overlay"><div id="management-window"><div id="management-window-header"><span id="management-header-title-text"></span></div>
        <div class="mgmt-content-pane">
          <div id="mgmt-sec-system-group" class="mgmt-detail-card">
            <div id="mgmt-pane-backups" class="mgmt-tab-pane"></div>
          </div>
          <div id="mgmt-sec-system" class="mgmt-detail-card" data-lazy-section="mgmt-sec-system" style="display: none"></div>
        </div></div></div>`;
    try {
      initManagement();
    } catch (_) {
      /* parts of the window this test doesn't build */
    }
  });

  it('a link to Diagnostics loads the section and shows its page', async () => {
    window.openManagementWindow('mgmt-sec-system', 'mgmt-pane-sys-diag');
    await vi.waitFor(() => expect(document.getElementById('mgmt-pane-sys-diag')).not.toBeNull());
    await vi.waitFor(() => expect(shown('mgmt-sec-system')).toBe('block'));
    expect(shown('mgmt-sec-system-group')).toBe('none');
    expect(document.getElementById('machine-diag-mount')).not.toBeNull();
  });

  it('the old name alone still opens Backup', () => {
    window.openManagementWindow('mgmt-sec-system');
    expect(shown('mgmt-sec-system-group')).toBe('block');
    expect(shown('mgmt-pane-backups')).toBe('block');
    expect(shown('mgmt-sec-system')).toBe('none');
  });
});
