import { describe, it, expect, beforeEach, vi } from 'vitest';
import { fetchAndRenderSystemAbout, setUpdateChannel } from '../components/management.js';
import { api } from '../api.js';

// The release channel is kept by the server, so a new sign-in, another browser and the daily
// update check all follow the one chosen in Settings.
describe('update channel lives on the server', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    document.body.innerHTML = `
      <button id="btn-channel-stable"></button><button id="btn-channel-beta"></button>
      <button id="btn-channel-edge"></button><span id="about-version-badge"></span>
      <div id="update-status-title"></div>`;
  });

  it('opens on the channel the server keeps, not the browser default', async () => {
    const asked = [];
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      asked.push(url);
      if (url === '/api/system/update-watch') return { channel: 'beta', daily: true };
      if (url === '/api/system/about') return { version: '2.1.2', tag: 'v2.1.2' };
      return { channel: 'beta', update_available: false };
    });
    await fetchAndRenderSystemAbout();
    expect(asked).toContain('/api/system/update-watch');
    expect(asked.some((u) => u.startsWith('/api/system/updates') && u.includes('channel=beta'))).toBe(true);
    expect(document.getElementById('btn-channel-beta').getAttribute('aria-pressed')).toBe('true');
  });

  it('saves a new choice on the server', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url === '/api/system/about' ? { version: '2.1.2', tag: 'v2.1.2' } : { channel: 'edge', update_available: false }
    );
    const put = vi.spyOn(api, 'put').mockResolvedValue({ channel: 'edge' });
    await setUpdateChannel('edge');
    expect(put).toHaveBeenCalledWith('/api/system/update-watch', { channel: 'edge' });
  });

  it('keeps the browser choice when the server cannot say', async () => {
    localStorage.setItem('kiboto_update_channel', 'beta');
    vi.spyOn(api, 'put').mockResolvedValue({});
    await setUpdateChannel('beta').catch(() => {});
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/system/update-watch') throw new Error('403');
      if (url === '/api/system/about') return { version: '2.1.2', tag: 'v2.1.2' };
      return { channel: 'beta', update_available: false };
    });
    await fetchAndRenderSystemAbout();
    expect(document.getElementById('btn-channel-beta').getAttribute('aria-pressed')).toBe('true');
  });
});
