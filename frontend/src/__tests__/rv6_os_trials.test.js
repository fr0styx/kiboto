/** Kiboto OS: the firewall's turn-on as a trial, an update still being made ready, and the
 *  replace plan of an encrypted pool. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { renderFirewallCard, trialLine, drawTrial } from '../components/firewall-card.js';
import { notReadyReason } from '../components/management/update-status.js';
import { whyNot } from '../components/drive-replace.js';
import { applySystemUpdate, fetchAndRenderSystemAbout } from '../components/management.js';

const flush = () => new Promise((r) => setTimeout(r, 10));
const NONE = {
  web: false,
  ssh: false,
  smb: false,
  nfs: false,
  webdav: false,
  sftp: false,
  tailscale: false,
  apps: false,
};

describe('turning the firewall on is a trial', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    drawTrial(document.body, null); // no clock left running
    document.body.innerHTML = '';
  });

  it('says how long is left, and that it turned off again after', () => {
    expect(trialLine(42)).toContain('turns off again by itself in 42 seconds');
    expect(trialLine(0)).toBe('Nobody kept the firewall on, so it turned off again by itself.');
  });

  it('shows the trial, keeps the firewall on from the page, and draws what the server holds', async () => {
    document.body.innerHTML = '<section id="firewall-card" hidden></section>';
    let st = { enabled: false, outside: NONE, possible: true, why_not: '', rules: '', trial: { seconds_left: 60 } };
    vi.spyOn(api, 'get').mockImplementation(async () => st);
    const post = vi.spyOn(api, 'post').mockImplementation(async () => {
      st = { ...st, enabled: true, trial: null };
      return st;
    });
    await renderFirewallCard();
    const box = /** @type {HTMLElement} */ (document.getElementById('firewall-card'));
    expect(box.querySelector('#fw-trial-text')?.textContent).toContain('60 seconds');
    expect(/** @type {HTMLButtonElement} */ (box.querySelector('#fw-toggle')).disabled).toBe(true);
    /** @type {HTMLButtonElement} */ (box.querySelector('#fw-trial-keep')).click();
    await flush();
    expect(post).toHaveBeenCalledWith('/api/security/firewall/keep', {});
    expect(box.querySelector('#fw-trial')).toBeNull();
    expect(box.querySelector('#fw-status')?.textContent).toContain('On:');
  });

  it('turns it off again from the page, and says a refusal', async () => {
    document.body.innerHTML = '<section id="firewall-card" hidden></section>';
    const st = { enabled: false, outside: NONE, possible: true, why_not: '', rules: '', trial: { seconds_left: 30 } };
    vi.spyOn(api, 'get').mockResolvedValue(st);
    const post = vi.spyOn(api, 'post').mockRejectedValue(new Error('the root service did not answer'));
    await renderFirewallCard();
    const box = /** @type {HTMLElement} */ (document.getElementById('firewall-card'));
    /** @type {HTMLButtonElement} */ (box.querySelector('#fw-trial-back')).click();
    await flush();
    expect(post).toHaveBeenCalledWith('/api/security/firewall/back', {});
    expect(box.querySelector('#fw-error')?.textContent).toContain('did not answer');
  });

  it('when the time is up only closing is left', async () => {
    vi.useFakeTimers();
    document.body.innerHTML = '<div class="fw-head"></div>';
    const box = /** @type {HTMLElement} */ (drawTrial(document.body, { seconds_left: 2 }));
    vi.advanceTimersByTime(3000);
    expect(box.querySelector('#fw-trial-text')?.textContent).toContain('turned off again by itself');
    expect(/** @type {HTMLElement} */ (box.querySelector('#fw-trial-keep')).hidden).toBe(true);
    expect(box.querySelector('#fw-trial-back')?.textContent).toBe('Close');
  });
});

describe('an update still being made ready', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('reads a result of after the click only', () => {
    expect(notReadyReason(null, 100)).toBe('');
    expect(notReadyReason({ result: 'updated', at: 200 }, 100)).toBe('');
    expect(notReadyReason({ result: 'not_applied', at: 50, reason: 'old' }, 100)).toBe('');
    expect(notReadyReason({ result: 'not_applied', at: 200, reason: 'no room' }, 100)).toBe('no room');
    expect(notReadyReason({ result: 'not_applied', at: 200 }, 100)).toBe('it could not be made ready');
  });

  it('says it is still getting ready and keeps watching until the result says it was not applied', async () => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <button id="btn-apply-system-update"></button>
      <div id="update-progress-overlay" style="display:none">
        <div id="update-progress-title"></div><div id="update-progress-desc"></div>
      </div>`;
    vi.spyOn(api, 'post').mockResolvedValue({ status: 'preparing', since: 100, auto_restarting: true });
    const get = vi
      .spyOn(api, 'get')
      .mockImplementation(async (url) =>
        url.startsWith('/api/system/updates?')
          ? { update_available: true, latest_version: '2.1.6' }
          : { result: 'not_applied', at: 150, reason: 'its packages could not be installed' }
      );
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    await fetchAndRenderSystemAbout();
    await applySystemUpdate();
    /** @type {HTMLElement} */ (document.getElementById('confirm-toast-ok'))?.click();
    await vi.advanceTimersByTimeAsync(10);
    expect(document.getElementById('update-progress-desc')?.textContent).toContain('still getting the update ready');
    await vi.advanceTimersByTimeAsync(1500 * 3); // a healthy page while it gets ready is not "done"
    expect(document.getElementById('update-progress-overlay')?.style.display).toBe('block');
    await vi.advanceTimersByTimeAsync(1500);
    expect(get).toHaveBeenCalledWith('/api/system/updates/last-result');
    expect(document.getElementById('update-progress-overlay')?.style.display).toBe('none');
    expect(document.body.textContent).toContain('its packages could not be installed');
    vi.unstubAllGlobals();
  });
});

describe('the replace plan of an encrypted pool', () => {
  it('says a drive is replaced once it is gone', () => {
    expect(whyNot('luks_working')).toContain('replaced once it is gone');
  });
});
