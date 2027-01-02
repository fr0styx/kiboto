import { describe, it, expect, beforeEach, vi } from 'vitest';
import { fetchAndRenderSystemAbout, setUpdateChannel, applySystemUpdate } from '../components/management.js';
import { updateSteps } from '../components/management/system.js';
import { api } from '../api.js';

describe('System About & Software Updates Frontend Component', () => {
  beforeEach(async () => {
    // the chosen channel lives in the module: an earlier Edge test leaves it on Edge
    document.body.innerHTML = '';
    vi.spyOn(api, 'get').mockResolvedValue(null);
    vi.spyOn(api, 'put').mockResolvedValue({}); // the channel is the server's: saved before it shows
    await setUpdateChannel('stable').catch(() => {});
    vi.restoreAllMocks();
    localStorage.clear();
    document.body.innerHTML = `
      <div id="mgmt-pane-about">
        <span id="about-version-badge">v1.0.0 • Loading</span>
        <span id="about-chassis-model">-</span>
        <span id="about-host-platform">-</span>
        <span id="about-runtime-env">-</span>
        <span id="about-system-uptime">-</span>

        <button id="btn-channel-stable" class="active">Stable</button>
        <button id="btn-channel-edge">Edge</button>

        <div id="about-upd"><span class="about-upd-dot"></span><span id="about-upd-text"></span></div>
        <span id="update-status-icon">🔄</span>
        <div id="update-status-title">Checking for updates…</div>
        <div id="update-status-desc">Connecting…</div>
        <span id="update-last-checked">Never</span>

        <div id="update-details-box" style="display: none;">
          <h4 id="update-release-title">Release</h4>
          <a id="update-release-link" href="#">View on GitHub</a>
          <pre id="update-release-notes"></pre>
          <button id="btn-apply-system-update" style="display: none;">
            <span id="btn-apply-update-text">Install Update Now</span>
          </button>
          <div id="update-progress-overlay" style="display: none;">
            <div id="update-progress-title">Progress</div>
            <div id="update-progress-desc">Details</div>
          </div>
        </div>

        <button id="btn-check-updates">
          <span id="btn-check-updates-icon">🔄</span>
          <span id="btn-check-updates-text">Check for Updates</span>
        </button>
      </div>
    `;
    vi.restoreAllMocks();
    vi.spyOn(api, 'put').mockResolvedValue({});
  });

  it('a channel the server refused is put back, and the page is not reloaded for it (OS9-UI-23l)', async () => {
    vi.spyOn(api, 'put').mockRejectedValueOnce(new Error('offline'));
    const get = vi.spyOn(api, 'get').mockResolvedValue(null);
    expect(await setUpdateChannel('edge')).toBeNull();
    expect(localStorage.getItem('kiboto_update_channel')).toBe('stable');
    expect(get).not.toHaveBeenCalled();
  });

  it('ignores an earlier Stable read while Edge is being saved and offers the saved channel', async () => {
    const read = Promise.withResolvers();
    const save = Promise.withResolvers();
    vi.spyOn(api, 'put').mockReturnValueOnce(save.promise);
    const checks = [];
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/update-watch') return read.promise;
      if (url.startsWith('/api/system/updates?')) {
        checks.push(url);
        return { channel: 'edge', update_available: true, latest_version: '5c0639d' };
      }
      return null;
    });
    const opening = fetchAndRenderSystemAbout();
    const change = setUpdateChannel('edge');
    read.resolve({ channel: 'stable' });
    await opening;
    await fetchAndRenderSystemAbout(); // reopening while the write is pending must not read Stable again
    save.resolve({});
    await change;

    expect(checks).toEqual(['/api/system/updates?channel=edge&force=true']);
    expect(localStorage.getItem('kiboto_update_channel')).toBe('edge');
    expect(document.getElementById('btn-channel-edge').getAttribute('aria-pressed')).toBe('true');
    expect(document.getElementById('update-status-title').textContent).toContain('Edge');
    await applySystemUpdate();
    expect(document.getElementById('confirm-toast-ok')).not.toBeNull();
  });

  it('saves rapid channel choices in order and checks only the last one', async () => {
    const edge = Promise.withResolvers();
    const put = vi.spyOn(api, 'put').mockReturnValueOnce(edge.promise).mockResolvedValue({});
    const get = vi.spyOn(api, 'get').mockResolvedValue(null);
    const first = setUpdateChannel('edge');
    const last = setUpdateChannel('stable');
    const sent = put.mock.calls.length;
    edge.resolve({});
    await Promise.all([first, last]);
    expect(sent).toBe(1);
    expect(put.mock.calls.map(([, body]) => body.channel)).toEqual(['edge', 'stable']);
    expect(get).not.toHaveBeenCalledWith(expect.stringContaining('channel=edge'));
    expect(get).toHaveBeenCalledWith('/api/system/updates?channel=stable&force=true');
    expect(localStorage.getItem('kiboto_update_channel')).toBe('stable');
    expect(document.getElementById('btn-channel-stable').getAttribute('aria-pressed')).toBe('true');
  });

  it('keeps the last successful save when the next selection is refused', async () => {
    const edge = Promise.withResolvers();
    vi.spyOn(api, 'put').mockReturnValueOnce(edge.promise).mockRejectedValueOnce(new Error('offline'));
    const get = vi.spyOn(api, 'get').mockResolvedValue(null);
    const first = setUpdateChannel('edge');
    const last = setUpdateChannel('stable');
    edge.resolve({});
    await Promise.all([first, last]);
    expect(get).not.toHaveBeenCalled();
    expect(localStorage.getItem('kiboto_update_channel')).toBe('edge');
    expect(document.getElementById('btn-channel-edge').getAttribute('aria-pressed')).toBe('true');
    expect(document.getElementById('btn-check-updates').disabled).toBe(false);
  });

  it('leaves an interrupted check retryable when a new choice is refused', async () => {
    const read = Promise.withResolvers();
    vi.spyOn(api, 'get').mockImplementation(async (url) => (url === '/api/system/update-watch' ? read.promise : null));
    const opening = fetchAndRenderSystemAbout();
    vi.spyOn(api, 'put').mockRejectedValueOnce(new Error('offline'));
    await setUpdateChannel('edge');
    read.resolve({ channel: 'edge' });
    await opening;
    expect(document.getElementById('btn-check-updates').disabled).toBe(false);
    expect(document.getElementById('btn-channel-stable').getAttribute('aria-pressed')).toBe('true');
    expect(localStorage.getItem('kiboto_update_channel')).toBe('stable');
  });

  it('does not offer Edge where only releases are installed, and leaves a kept Edge choice', async () => {
    const asked = [];
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      asked.push(url);
      if (url === '/api/system/about') return { version: '2.0.7', tag: 'v2.0.7', releases_only: true };
      return { channel: 'stable', current_version: '2.0.7', latest_version: '2.0.7', update_available: false };
    });
    await setUpdateChannel('edge');
    expect(document.getElementById('btn-channel-edge').hidden).toBe(true);
    expect(localStorage.getItem('kiboto_update_channel')).toBe('stable');
    expect(asked.some((url) => url.includes('channel=edge'))).toBe(false);
    expect(asked.some((url) => url.startsWith('/api/system/updates') && url.includes('channel=stable'))).toBe(true);
  });

  it.each(['edge', 'preview'])(
    'allows retry when a releases-only machine cannot reset %s to Stable',
    async (channel) => {
      const put = vi.spyOn(api, 'put').mockRejectedValueOnce(new Error('Save failed')).mockResolvedValue({});
      const checks = [];
      vi.spyOn(api, 'get').mockImplementation(async (url) => {
        if (url === '/api/system/update-watch') return { channel };
        if (url === '/api/system/about') return { version: '2.1.5', releases_only: true };
        if (url.startsWith('/api/system/updates?')) {
          checks.push(url);
          return { channel: 'stable', current_version: '2.1.5', update_available: false };
        }
        return null;
      });

      await fetchAndRenderSystemAbout();
      expect(put).toHaveBeenCalledWith('/api/system/update-watch', { channel: 'stable' });
      expect(checks).toEqual([]);
      expect(document.getElementById('about-upd-text').textContent).toBe('Unable to check for updates');
      expect(document.getElementById('update-status-title').textContent).toBe('Unable to check for updates');
      expect(document.getElementById('update-status-desc').textContent).toContain('Save failed');
      expect(document.getElementById('btn-apply-system-update').style.display).toBe('none');
      expect(document.getElementById('btn-check-updates').disabled).toBe(false);
      expect(document.getElementById('btn-check-updates-text').textContent).toBe('Check now');
      expect(localStorage.getItem('kiboto_update_channel')).toBe(channel);

      await fetchAndRenderSystemAbout(true);
      expect(put).toHaveBeenCalledTimes(2);
      expect(checks).toEqual(['/api/system/updates?channel=stable&force=true']);
      expect(localStorage.getItem('kiboto_update_channel')).toBe('stable');
      expect(document.getElementById('about-upd-text').textContent).toBe('Kiboto is up to date');
      expect(document.getElementById('update-status-title').textContent).toBe('Kiboto is up to date');
      expect(document.getElementById('btn-check-updates').disabled).toBe(false);
    }
  );

  it('offers Edge everywhere else', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url === '/api/system/about'
        ? { version: '2.0.7', tag: 'v2.0.7', releases_only: false }
        : { channel: 'stable', current_version: '2.0.7', latest_version: '2.0.7', update_available: false }
    );
    await fetchAndRenderSystemAbout(true);
    expect(document.getElementById('btn-channel-edge').hidden).toBe(false);
  });

  it('renders system telemetry and up-to-date status cleanly on stable channel', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/about') {
        return {
          name: 'Kiboto Workbench',
          version: '1.8.0',
          tag: 'v1.8.0',
          commit: '5c0639d',
          release_channel: 'Stable',
          chassis_model: 'Zettlab D8 Ultra (8-Bay)',
          hostname: 'ZettTower',
          platform: 'Linux 6.12.13-Unraid',
          containerized: true,
          python_version: '3.12.15',
          uptime_secs: 90060, // 1d 1h 1m
        };
      }
      if (url.startsWith('/api/system/updates')) {
        return {
          channel: 'stable',
          current_version: '1.8.0',
          latest_version: '1.8.0',
          latest_tag: 'v1.8.0',
          update_available: false,
          checked_at: 1775685600,
        };
      }
      return null;
    });

    await fetchAndRenderSystemAbout();

    expect(document.getElementById('about-version-badge').textContent).toBe('v1.8.0 (5c0639d) • Stable');
    expect(document.getElementById('about-chassis-model').textContent).toBe('Zettlab D8 Ultra (8-Bay)');
    expect(document.getElementById('about-host-platform').textContent).toBe('ZettTower (Linux 6.12.13-Unraid)');
    expect(document.getElementById('about-runtime-env').textContent).toBe(
      'Kiboto Companion (container) (Python 3.12.15)'
    );
    expect(document.getElementById('about-system-uptime').textContent).toBe('1d 1h 1m');

    expect(document.getElementById('update-status-icon').textContent).toBe('✅');
    expect(document.getElementById('update-status-title').textContent).toBe('Kiboto is up to date');
    expect(document.getElementById('update-details-box').style.display).toBe('none');
    expect(document.getElementById('btn-check-updates-text').textContent).toBe('Check now');
  });

  it('explains a delayed release and keeps installation hidden', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/updates?')
        ? { update_available: false, update_basis: 'staged', rollout_at: 1775685600, latest_tag: 'v2.1.6' }
        : null
    );
    await fetchAndRenderSystemAbout();
    expect(document.getElementById('update-status-title').textContent).toBe('Stable release pending');
    expect(document.getElementById('update-status-desc').textContent).toContain('v2.1.6');
    expect(document.getElementById('btn-apply-system-update').style.display).toBe('none');
  });

  it('says when a channel has no eligible release yet', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/updates?') ? { update_available: false, error: 'release_unavailable' } : null
    );
    await fetchAndRenderSystemAbout();
    expect(document.getElementById('update-status-desc').textContent).toContain('No published release');
  });

  it('renders update available state with release notes and apply button on stable channel', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/about') {
        return {
          name: 'Kiboto Workbench',
          version: '1.7.0',
          tag: 'v1.7.0',
          release_channel: 'Stable',
          chassis_model: 'Zettlab D4 (4-Bay)',
          uptime_secs: 3660,
        };
      }
      if (url.startsWith('/api/system/updates')) {
        return {
          channel: 'stable',
          current_version: '1.7.0',
          latest_version: '1.8.0',
          latest_tag: 'v1.8.0',
          update_available: true,
          release_name: 'Kiboto v1.8.0 7-Pillar Architecture',
          release_url: 'https://github.com/fr0styx/kiboto/releases/tag/v1.8.0',
          release_notes: '## Improvements\n- 7-Pillar Mission Control\n- Containers Dedicated Window',
          checked_at: 1775685600,
        };
      }
      return null;
    });

    await fetchAndRenderSystemAbout(true);

    expect(document.getElementById('update-status-icon').textContent).toBe('🚀');
    expect(document.getElementById('update-status-title').textContent).toContain('Update Available: v1.8.0');
    expect(document.getElementById('update-details-box').style.display).toBe('block');
    expect(document.getElementById('update-release-title').textContent).toBe('Kiboto v1.8.0 7-Pillar Architecture');
    expect(document.getElementById('update-release-link').href).toBe(
      'https://github.com/fr0styx/kiboto/releases/tag/v1.8.0'
    );
    expect(document.getElementById('update-release-notes').textContent).toContain('7-Pillar Mission Control');
    expect(document.getElementById('btn-apply-system-update').style.display).toBe('flex');
    expect(document.getElementById('btn-apply-update-text').textContent).toContain('Install Release v1.8.0');
  });

  it('links to the releases page when an update names no release page', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/about')
        return { name: 'Kiboto', version: '1.7.0', tag: 'v1.7.0', release_channel: 'Stable', uptime_secs: 60 };
      if (url.startsWith('/api/system/updates')) {
        return {
          channel: 'stable',
          current_version: '1.7.0',
          latest_version: '1.8.0',
          latest_tag: 'v1.8.0',
          update_available: true,
        };
      }
      return null;
    });
    await fetchAndRenderSystemAbout(true);
    expect(document.getElementById('update-release-link').href).toBe('https://github.com/fr0styx/kiboto/releases');
    expect(document.getElementById('update-release-notes').textContent).toBe('No release notes provided.');
  });

  it('allows opting in to Edge channel to download latest commit features', async () => {
    const apiGetSpy = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/about') {
        return {
          name: 'Kiboto Workbench',
          version: '1.8.0',
          tag: 'v1.8.0',
          commit: 'ed8b87e',
          release_channel: 'Stable',
        };
      }
      if (url.includes('channel=edge')) {
        return {
          channel: 'edge',
          current_version: '1.8.0',
          current_commit: 'ed8b87e',
          latest_version: '5c0639d',
          latest_tag: 'main@5c0639d',
          update_available: true,
          release_name: 'main @ 5c0639d: fix(ci): restore ruff target-version',
          release_url: 'https://github.com/fr0styx/kiboto/commit/5c0639d',
          release_notes: 'Author: fr0styx\nCommit: 5c0639d\nMessage: fix(ci): restore ruff target-version',
          checked_at: 1775685600,
        };
      }
      return null;
    });

    await setUpdateChannel('edge');

    expect(localStorage.getItem('kiboto_update_channel')).toBe('edge');
    expect(apiGetSpy).toHaveBeenCalledWith(expect.stringContaining('channel=edge'));
    expect(document.getElementById('about-version-badge').textContent).toContain('Edge');
    expect(document.getElementById('update-status-title').textContent).toContain('Update Available (Edge): 5c0639d');
    expect(document.getElementById('update-release-notes').textContent).toContain(
      'fix(ci): restore ruff target-version'
    );
    expect(document.getElementById('btn-apply-update-text').textContent).toContain('Install Latest Commit (5c0639d)');
  });

  it('withholds installation when the registry did not return the digest', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/updates?')
        ? {
            channel: 'stable',
            update_available: true,
            latest_version: '9.0.0',
            digest_checked: true,
            registry_digest: null,
          }
        : null
    );
    await fetchAndRenderSystemAbout(true);
    expect(document.getElementById('update-status-desc').textContent).toContain('No published release');
    expect(document.getElementById('btn-apply-system-update').style.display).toBe('none');
  });

  it('keeps the version and digest visible when confirmation opened', async () => {
    const digest = 'sha256:' + '1'.repeat(64);
    let version = '9.1.0';
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/updates?')
        ? { channel: 'stable', update_available: true, latest_version: version, registry_digest: digest }
        : null
    );
    const post = vi.spyOn(api, 'post').mockResolvedValue({ auto_restarting: false });
    await fetchAndRenderSystemAbout(true);
    await applySystemUpdate();
    version = '9.2.0';
    await fetchAndRenderSystemAbout(true);
    document.getElementById('confirm-toast-ok').click();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        '/api/system/updates/apply',
        { channel: 'stable', confirmed_version: '9.1.0', confirmed_digest: digest },
        { confirmed: true }
      )
    );
  });

  it('triggers in-app system update when applySystemUpdate is called', async () => {
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      status: 'restarting',
      auto_restarting: true,
      message: 'Container recreating…',
    });

    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/updates?') ? { channel: 'edge', update_available: true } : null
    );
    await setUpdateChannel('edge');
    await applySystemUpdate();

    // Confirm update via custom OS modal
    const okBtn = document.getElementById('confirm-toast-ok');
    if (okBtn) okBtn.click();
    await Promise.resolve();

    expect(postSpy).toHaveBeenCalledWith(
      '/api/system/updates/apply',
      {
        channel: 'edge',
      },
      { confirmed: true }
    );
    expect(document.getElementById('update-progress-overlay').style.display).toBe('block');
  });

  it('talks about containers only where Kiboto runs in one', async () => {
    expect(Object.values(updateSteps(true)).join(' ')).not.toMatch(/container|image|docker|unraid/i);
    expect(updateSteps(false).getting).toContain('container image');
    document.getElementById('mgmt-pane-about').insertAdjacentHTML('beforeend', '<div id="update-on-host"></div>');
    const box = document.getElementById('update-on-host');
    let edition = 'os';
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url === '/api/system/about'
        ? { edition }
        : url.startsWith('/api/system/updates?')
          ? { update_available: true, latest_version: '2.1.6' }
          : null
    );
    vi.spyOn(api, 'post').mockReturnValue(new Promise(() => {}));
    await fetchAndRenderSystemAbout();
    expect(box.hidden).toBe(true);
    await applySystemUpdate();
    document.getElementById('confirm-toast-ok').click();
    await vi.waitFor(() =>
      expect(document.getElementById('update-progress-desc').textContent).toBe(updateSteps(true).getting)
    );
    edition = 'companion';
    await fetchAndRenderSystemAbout();
    expect(box.hidden).toBe(false);
  });

  it('withdraws an offer when a recheck fails, including an open confirmation', async () => {
    let failed = false;
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (!url.startsWith('/api/system/updates?')) return null;
      if (failed) throw new Error('Offline');
      return { channel: 'stable', update_available: true, latest_version: '3.0.0', checked_at: 1775685600 };
    });
    const post = vi.spyOn(api, 'post').mockResolvedValue({ auto_restarting: false });
    await fetchAndRenderSystemAbout(true);
    expect(document.getElementById('update-details-box').style.display).toBe('block');
    await applySystemUpdate();
    const ok = document.getElementById('confirm-toast-ok');
    expect(ok).not.toBeNull();
    failed = true;
    await fetchAndRenderSystemAbout(true);
    expect(document.getElementById('update-status-title').textContent).toBe('Unable to check for updates');
    expect(document.getElementById('update-details-box').style.display).toBe('none');
    expect(document.getElementById('btn-apply-system-update').style.display).toBe('none');
    expect(document.getElementById('update-last-checked').textContent).toBe('');
    ok.click();
    await Promise.resolve();
    expect(post).not.toHaveBeenCalled();
    document.getElementById('confirm-toast-modal')?.remove();
    await applySystemUpdate();
    expect(document.getElementById('confirm-toast-ok')).toBeNull();
  });

  it('does not let a different Edge digest override a failed version check or authorize an open confirmation', async () => {
    const edge = {
      channel: 'edge',
      update_available: true,
      latest_version: '5c0639d',
      digest_checked: true,
      update_basis: 'digest',
      registry_digest: 'sha256:' + '1'.repeat(64),
    };
    let response = edge;
    vi.spyOn(api, 'get').mockImplementation(async (url) => (url.startsWith('/api/system/updates?') ? response : null));
    const post = vi.spyOn(api, 'post').mockResolvedValue({ auto_restarting: false });
    await setUpdateChannel('edge');
    await applySystemUpdate();
    const ok = document.getElementById('confirm-toast-ok');
    expect(ok).not.toBeNull();
    response = { ...edge, error: 'Version lookup failed' };
    await fetchAndRenderSystemAbout(true);
    ok.click();
    await Promise.resolve();
    expect(post).not.toHaveBeenCalled();
    expect(document.getElementById('about-upd-text').textContent).toBe('Could not check for updates');
    expect(document.querySelector('.about-upd-dot').hidden).toBe(true);
    expect(document.getElementById('update-status-title').textContent).toBe('Could not check for updates');
    expect(document.getElementById('update-status-desc').textContent).toContain('Version lookup failed');
    expect(document.getElementById('update-details-box').style.display).toBe('none');
    expect(document.getElementById('btn-apply-system-update').style.display).toBe('none');
    document.getElementById('confirm-toast-modal')?.remove();
    await applySystemUpdate();
    expect(document.getElementById('confirm-toast-ok')).toBeNull();
  });

  it('clears a current release from both views immediately during a recheck', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/updates?') ? { update_available: false, current_version: '2.1.5' } : null
    );
    await fetchAndRenderSystemAbout();
    expect(document.getElementById('update-status-icon').textContent).toBe('✅');
    const recheck = fetchAndRenderSystemAbout(true);
    expect(document.getElementById('about-upd-text').textContent).toBe('Checking…');
    expect(document.getElementById('update-status-title').textContent).toBe('Checking…');
    expect(document.getElementById('update-status-title').style.color).toBe('');
    expect(document.getElementById('update-status-icon').textContent).not.toBe('✅');
    expect(document.getElementById('update-status-desc').textContent).toBe('');
    expect(document.getElementById('btn-check-updates').disabled).toBe(true);
    await recheck;
    expect(document.getElementById('btn-check-updates').disabled).toBe(false);
  });

  it('shows no success indicator or latest release for an unchecked response', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/updates?') ? { channel: 'stable', checked_at: 1775685600 } : null
    );
    await fetchAndRenderSystemAbout();
    expect(document.getElementById('about-upd-text').textContent).toBe('Not checked yet');
    expect(document.getElementById('update-status-title').textContent).toBe('Not checked yet');
    expect(document.getElementById('update-status-icon').textContent).not.toBe('✅');
    expect(document.getElementById('update-status-title').style.color).toBe('');
    expect(document.getElementById('update-status-desc').textContent).toBe('');
    expect(document.getElementById('update-last-checked').textContent).toBe('');
    expect(document.getElementById('btn-apply-system-update').style.display).toBe('none');
  });

  it('ignores a late successful offer after a newer check failed', async () => {
    let finish;
    let checks = 0;
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (!url.startsWith('/api/system/updates?')) return null;
      if (++checks > 1) throw new Error('Offline');
      return new Promise((resolve) => {
        finish = resolve;
      });
    });
    const first = fetchAndRenderSystemAbout(true);
    await vi.waitFor(() => expect(checks).toBe(1));
    await fetchAndRenderSystemAbout(true);
    finish({ update_available: true, channel: 'stable', latest_version: '3.0.0' });
    await first;
    expect(document.getElementById('update-status-title').textContent).toBe('Unable to check for updates');
    expect(document.getElementById('btn-apply-system-update').style.display).toBe('none');
    await applySystemUpdate();
    expect(document.getElementById('confirm-toast-ok')).toBeNull();
  });

  it('handles network failure gracefully', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('Network disconnected'));

    await fetchAndRenderSystemAbout();

    expect(document.getElementById('update-status-icon').textContent).toBe('⚠️');
    expect(document.getElementById('update-status-title').textContent).toBe('Unable to check for updates');
    expect(document.getElementById('update-status-desc').textContent).toBe('Network disconnected');
    expect(document.getElementById('btn-check-updates-text').textContent).toBe('Check now');
  });

  it('locks check updates button minWidth and prevents layout shift during checking', async () => {
    const btnCheck = document.getElementById('btn-check-updates');
    Object.defineProperty(btnCheck, 'offsetWidth', { configurable: true, value: 160 });

    vi.spyOn(api, 'get').mockImplementation(async () => {
      expect(parseInt(btnCheck.style.minWidth, 10)).toBeGreaterThanOrEqual(152);
      expect(btnCheck.disabled).toBe(true);
      return { channel: 'stable', update_available: false };
    });

    await fetchAndRenderSystemAbout();
    expect(parseInt(btnCheck.style.minWidth, 10)).toBe(160);
    expect(btnCheck.disabled).toBe(false);
  });
});
