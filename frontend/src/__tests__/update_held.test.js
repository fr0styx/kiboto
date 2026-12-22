/**
 * An update held back by running light machines (update-held.js, Settings › Updates): the machines' names in
 * place of the install bar, and "Stop them and update", which asks first and sends stop_light_machines.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import { applySystemUpdate, fetchAndRenderSystemAbout, setUpdateChannel } from '../components/management.js';
import { heldBy, renderUpdateHeld, stopQuestion } from '../components/management/update-held.js';

const DIGEST = 'sha256:' + '2'.repeat(64);
const offer = (held) => ({
  channel: 'stable',
  update_available: true,
  latest_version: '2.1.6',
  latest_tag: 'v2.1.6',
  registry_digest: DIGEST,
  ...(held ? { held_by: held } : {}),
});

function page() {
  document.body.innerHTML = `
    <span id="update-status-icon"></span><div id="update-status-title"></div><div id="update-status-desc"></div>
    <span id="update-last-checked"></span>
    <button id="btn-channel-stable" class="active">Stable</button>
    <div id="update-details-box" style="display: none;">
      <h4 id="update-release-title"></h4><a id="update-release-link" href="#"></a><pre id="update-release-notes"></pre>
      <div class="upd-held" id="update-held" role="status" hidden></div>
      <div class="kb-box" id="update-apply-bar" style="display:flex">
        <button id="btn-apply-system-update" style="display: none;"><span id="btn-apply-update-text"></span></button>
      </div>
      <div id="update-progress-overlay" style="display: none;">
        <div id="update-progress-title"></div><div id="update-progress-desc"></div>
      </div>
    </div>
    <button id="btn-check-updates"><span id="btn-check-updates-icon"></span><span id="btn-check-updates-text"></span></button>`;
}

describe('an update held back by running light machines', () => {
  beforeEach(async () => {
    vi.spyOn(api, 'put').mockResolvedValue({});
    vi.spyOn(api, 'get').mockResolvedValue(null);
    await setUpdateChannel('stable').catch(() => {});
    vi.restoreAllMocks();
    vi.spyOn(api, 'put').mockResolvedValue({});
    page();
  });
  afterEach(() => vi.restoreAllMocks());

  it('names only what holds an offered update', () => {
    expect(heldBy(offer(['debian-1', 'web']))).toEqual(['debian-1', 'web']);
    expect(heldBy({ ...offer(['web']), update_available: false })).toEqual([]);
    expect(heldBy(offer())).toEqual([]);
    expect(heldBy(offer(['', null, 'web']))).toEqual(['web']);
    expect(heldBy(null)).toEqual([]);
  });

  it('shows the names in place of the install bar, and the bar again when nothing holds it', () => {
    const install = vi.fn();
    expect(renderUpdateHeld(offer(['debian-1', 'web']), install)).toEqual(['debian-1', 'web']);
    const box = document.getElementById('update-held');
    const bar = document.getElementById('update-apply-bar');
    expect(box.hidden).toBe(false);
    expect(bar.style.display).toBe('none');
    expect(box.querySelector('.upd-held-title').textContent).toBe(
      'This update waits because 2 light machines are running'
    );
    expect(box.querySelector('.upd-held-desc').textContent).toContain('Running now: debian-1, web.');
    box.querySelector('[data-held-go]').click();
    expect(install).toHaveBeenCalledWith(['debian-1', 'web']);
    renderUpdateHeld(offer(), install);
    expect(box.hidden).toBe(true);
    expect(box.children.length).toBe(0);
    expect(bar.style.display).toBe('flex');
    expect(bar.dataset.held).toBe('');
  });

  it('says one machine in the singular', () => {
    renderUpdateHeld(offer(['web']), vi.fn());
    expect(document.querySelector('.upd-held-title').textContent).toBe(
      'This update waits because 1 light machine is running'
    );
  });

  it('draws nothing more when the page has no place for it', () => {
    document.body.innerHTML = '';
    expect(renderUpdateHeld(offer(['web']), vi.fn())).toEqual(['web']);
  });

  it('the Updates page shows it after a check, and Stop them and update asks first then sends the switch', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/updates?') ? offer(['debian-1', 'web']) : null
    );
    const post = vi.spyOn(api, 'post').mockResolvedValue({ auto_restarting: false });
    await fetchAndRenderSystemAbout(true);
    const box = document.getElementById('update-held');
    await vi.waitFor(() => expect(box.hidden).toBe(false));
    box.querySelector('[data-held-go]').click();
    await vi.waitFor(() => expect(document.getElementById('confirm-toast-ok')).not.toBeNull());
    expect(document.body.textContent).toContain(stopQuestion(['debian-1', 'web']));
    document.getElementById('confirm-toast-ok').click();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        '/api/system/updates/apply',
        {
          channel: 'stable',
          confirmed_version: '2.1.6',
          confirmed_digest: DIGEST,
          stop_light_machines: true,
        },
        { confirmed: true }
      )
    );
  });

  it('the plain install still sends no switch', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => (url.startsWith('/api/system/updates?') ? offer() : null));
    const post = vi.spyOn(api, 'post').mockResolvedValue({ auto_restarting: false });
    await fetchAndRenderSystemAbout(true);
    expect(document.getElementById('update-held').hidden).toBe(true);
    await applySystemUpdate();
    document.getElementById('confirm-toast-ok').click();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        '/api/system/updates/apply',
        { channel: 'stable', confirmed_version: '2.1.6', confirmed_digest: DIGEST },
        { confirmed: true }
      )
    );
  });
});
