import { describe, it, expect, beforeEach, vi } from 'vitest';
import {
  channelName,
  fetchAndRenderSystemAbout,
  setUpdateChannel,
  applySystemUpdate,
} from '../components/management/system.js';
import { api } from '../api.js';

// The Preview channel (22 Dec 2026): Stable / Preview / Edge; Preview replaces Beta, and a kept Beta is Preview.
const PAGE = `
  <span id="about-version-badge"></span>
  <span class="ab-xs-muted" id="update-channel-sub">Once a day …</span>
  <span class="ab-xs-muted" id="update-channel-os-note" hidden>Kiboto OS …</span>
  <button id="btn-channel-stable" class="active">Stable</button>
  <button id="btn-channel-preview">Preview</button>
  <button id="btn-channel-edge">Edge</button>
  <span id="update-status-icon"></span>
  <div id="update-status-title"></div>
  <div id="update-status-desc"></div>
  <span id="update-last-checked"></span>
  <div id="update-details-box" style="display: none;">
    <h4 id="update-release-title"></h4>
    <a id="update-release-link" href="#">View on GitHub</a>
    <pre id="update-release-notes"></pre>
    <button id="btn-apply-system-update" style="display: none;"><span id="btn-apply-update-text"></span></button>
    <div id="update-progress-overlay" style="display: none;">
      <div id="update-progress-title"></div><div id="update-progress-desc"></div>
    </div>
  </div>
  <button id="btn-check-updates"><span id="btn-check-updates-icon"></span><span id="btn-check-updates-text"></span></button>`;

const ABOUT = { version: '2.1.5', tag: 'v2.1.5', commit: '4e1c2b7', releases_only: false };
const AVAILABLE = {
  channel: 'preview',
  current_version: '2.1.5',
  current_commit: '4e1c2b7',
  latest_version: '9b3d0f2',
  latest_tag: 'preview@9b3d0f2',
  update_available: true,
  release_name: "Preview @ 9b3d0f2: Photos: albums shared with friends' boxes",
  release_url: 'https://github.com/fr0styx/kiboto/compare/4e1c2b7...9b3d0f2',
  published_at: '2026-12-22T02:14:09Z',
  release_notes: 'Commit: 9b3d0f2\nMessage: Photos',
  registry_digest: 'sha256:' + '5'.repeat(64),
  checked_at: 1797906000,
};

function serve({ about = ABOUT, update = AVAILABLE, watch = null } = {}) {
  const asked = [];
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    asked.push(url);
    if (url === '/api/system/about') return about;
    if (url === '/api/system/update-watch') return watch;
    if (url.startsWith('/api/system/updates?')) return update;
    return null;
  });
  return asked;
}

const text = (id) => document.getElementById(id).textContent;

describe('the Preview update channel', () => {
  beforeEach(async () => {
    vi.restoreAllMocks();
    document.body.innerHTML = PAGE;
    vi.spyOn(api, 'get').mockResolvedValue(null);
    vi.spyOn(api, 'put').mockResolvedValue({});
    await setUpdateChannel('stable');
    vi.restoreAllMocks();
    localStorage.clear();
    document.body.innerHTML = PAGE;
    vi.spyOn(api, 'put').mockResolvedValue({});
  });

  it('reads Beta, the channel before Preview, as Preview', () => {
    expect(channelName('beta')).toBe('preview');
    expect(channelName('preview')).toBe('preview');
    expect(channelName('edge')).toBe('edge');
    expect(channelName('nightly')).toBe('');
  });

  it('follows a server that still says Beta as Preview', async () => {
    const asked = serve({ watch: { channel: 'beta', daily: true } });
    await fetchAndRenderSystemAbout(true);
    expect(asked.some((u) => u.includes('channel=preview'))).toBe(true);
    expect(document.getElementById('btn-channel-preview').classList.contains('active')).toBe(true);
    expect(localStorage.getItem('kiboto_update_channel')).toBe('preview');
  });

  it('keeps Preview on the server when it is chosen', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    serve();
    await setUpdateChannel('preview');
    expect(put).toHaveBeenCalledWith('/api/system/update-watch', { channel: 'preview' });
    expect(text('about-version-badge')).toBe('v2.1.5 (4e1c2b7) • Preview');
  });

  it('offers a newer Preview build with its date and the changes since this one', async () => {
    serve();
    await setUpdateChannel('preview');
    expect(text('update-status-title')).toBe('Update available (Preview): 9b3d0f2');
    expect(text('update-status-desc')).toMatch(
      /^Each day's newest change that passed every check, including the install tests\. This one is from .+2026/
    );
    expect(document.getElementById('update-release-link').href).toBe(AVAILABLE.release_url);
    // one time, written the same way in the line above and in the box (the person's local time)
    const when = text('update-status-desc').match(/This one is from (.+)\.$/)[1];
    expect(text('update-release-notes')).toBe(`Commit: 9b3d0f2\nDate: ${when}\nMessage: Photos`);
    expect(text('btn-apply-update-text')).toBe('Install Preview (9b3d0f2)');
    expect(document.getElementById('btn-apply-system-update').style.display).toBe('flex');
  });

  it('installs exactly the offered commit and build', async () => {
    serve();
    await setUpdateChannel('preview');
    const post = vi.spyOn(api, 'post').mockResolvedValue({ auto_restarting: false });
    await applySystemUpdate();
    document.getElementById('confirm-toast-ok').click();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        '/api/system/updates/apply',
        { channel: 'preview', confirmed_version: '9b3d0f2', confirmed_digest: AVAILABLE.registry_digest },
        { confirmed: true }
      )
    );
  });

  it('says when it is up to date with Preview, or newer than it', async () => {
    serve({ update: { ...AVAILABLE, update_available: false, current_commit: '9b3d0f2' } });
    await setUpdateChannel('preview');
    expect(text('update-status-title')).toBe('Kiboto is up to date with Preview');
    expect(text('update-status-desc')).toBe('You are running the newest change that passed every check (9b3d0f2).');
    serve({ update: { ...AVAILABLE, update_available: false, running_newer: true } });
    await fetchAndRenderSystemAbout(true);
    expect(text('update-status-desc')).toBe("This version is newer than Preview's newest build (9b3d0f2).");
  });

  it('says when Preview has no build yet', async () => {
    serve({ update: { channel: 'preview', update_available: false, error: 'release_unavailable' } });
    await setUpdateChannel('preview');
    expect(text('update-status-desc')).toBe('Preview has no build that passed every check yet. Check again later.');
  });

  it('on Kiboto OS shows only Stable, says why, and a kept Preview goes back to Stable', async () => {
    const asked = serve({ about: { ...ABOUT, releases_only: true }, update: { channel: 'stable' } });
    await setUpdateChannel('preview');
    expect(document.getElementById('btn-channel-preview').hidden).toBe(true);
    expect(document.getElementById('btn-channel-edge').hidden).toBe(true);
    expect(document.getElementById('update-channel-sub').hidden).toBe(true);
    expect(document.getElementById('update-channel-os-note').hidden).toBe(false);
    expect(localStorage.getItem('kiboto_update_channel')).toBe('stable');
    expect(asked.some((u) => u.includes('channel=preview'))).toBe(false);
  });

  it('shows all three channels everywhere else', async () => {
    serve({ update: { channel: 'stable', update_available: false } });
    await fetchAndRenderSystemAbout(true);
    for (const ch of ['stable', 'preview', 'edge'])
      expect(document.getElementById(`btn-channel-${ch}`).hidden).toBe(false);
    expect(document.getElementById('update-channel-sub').hidden).toBe(false);
    expect(document.getElementById('update-channel-os-note').hidden).toBe(true);
  });
});
