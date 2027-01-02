import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import { mayUse } from '../route-access.js';
import { loadHostIntegration } from '../components/management/host-integration.js';

vi.mock('../api.js', () => ({ api: { get: vi.fn() } }));
vi.mock('../route-access.js', () => ({ mayUse: vi.fn() }));

const sample = {
  edition: 'companion',
  platform: 'unraid',
  version: '7.2.1',
  storage: 'host',
  docker: 'connected',
  vm: 'denied',
  devices: 'detected',
  ups: 'reading',
  shutdown: 'unraid',
  checked_at: 1800000000,
  stale: false,
};
const root = () => document.getElementById('hw-host-integration');
const text = () => root().textContent;
const show = async (values) => {
  vi.mocked(api.get).mockResolvedValueOnce({ ...sample, ...values });
  await loadHostIntegration();
};

describe('Settings → Hardware → Host integration', () => {
  beforeEach(() => {
    document.body.innerHTML = '<section id="hw-host-integration" hidden></section>';
    document.documentElement.dataset.edition = 'companion';
    vi.mocked(mayUse).mockReturnValue(true);
  });

  afterEach(() => {
    delete document.documentElement.dataset.edition;
    document.body.replaceChildren();
    vi.resetAllMocks();
  });

  it('only asks for a snapshot for administrators on Companion', async () => {
    vi.mocked(mayUse).mockReturnValue(false);
    await loadHostIntegration();
    expect(mayUse).toHaveBeenCalledWith(['system:config']);
    vi.mocked(mayUse).mockReturnValue(true);
    document.documentElement.dataset.edition = 'os';
    await loadHostIntegration();
    expect(api.get).not.toHaveBeenCalled();
    delete document.documentElement.dataset.edition;
    await show({ edition: 'os' });
    expect(root().hidden).toBe(true);
  });

  it('names the detected host, its capabilities and explicit restrictions without enabling anything', async () => {
    await show({});
    expect(root().hidden).toBe(false);
    expect(api.get).toHaveBeenCalledWith('/api/system/host-integration', { cache: 'no-store' });
    expect(text()).toContain('Unraid · 7.2.1');
    expect(text()).toContain('Host-managed storage');
    expect(text()).toContain('Permission denied');
    expect(text()).toContain('optional permissions');
    expect(text()).toContain('Receiving readings');
    expect(text()).toContain('Unraid · Verified');
    expect(text()).toContain('Last successful check');
    expect(root().querySelectorAll('button')).toHaveLength(1);
  });

  it('distinguishes a reading from a verified path and never interpolates raw diagnostic text', async () => {
    await show({
      platform: 'generic_linux',
      version: '<img src=x>',
      storage: 'kiboto',
      shutdown: 'failed',
      vm: 'missing',
      docker: 'offline',
    });
    expect(text()).toContain('Kiboto-managed storage');
    expect(text()).toContain('No response');
    expect(text()).toContain('Not detected');
    expect(text()).toContain('Receiving readings');
    expect(text()).toContain('Not verified');
    expect(root().querySelector('img')).toBeNull();
    for (const change of [{ ups: 'off' }, { stale: true }, { platform: 'truenas' }]) {
      await show(change);
      expect(text()).not.toContain('Unraid · Verified');
    }
  });

  it.each(['unraid', 'truenas', 'unknown'])('does not verify Kiboto shutdown on %s', async (platform) => {
    await show({ platform, shutdown: 'kiboto' });
    expect(text()).toContain('Receiving readings');
    expect(text()).toContain('Not verified');
    expect(text()).not.toContain('Kiboto · Verified');
  });

  it('distinguishes fresh and stale readings on a Kiboto-managed host', async () => {
    const linux = { platform: 'generic_linux', shutdown: 'kiboto' };
    await show(linux);
    expect(text()).toContain('Kiboto · Verified');
    await show({ ...linux, stale: true });
    expect(text()).not.toContain('Receiving readings');
    expect(text()).toContain('Not verified');
  });

  it('shows stale, empty and uncertain evidence without promising a safe shutdown', async () => {
    await show({
      platform: 'unknown',
      version: null,
      storage: 'unknown',
      docker: 'unknown',
      devices: 'unknown',
      vm: 'unknown',
      ups: 'unknown',
      stale: true,
      checked_at: null,
    });
    expect(text()).toContain('Host unknown');
    expect(text()).toContain('out of date');
    expect(text()).toContain('Last successful check · Unknown');
    expect(text()).toContain('Not verified');
    expect(root().querySelector('.kb-state--ok')).toBeNull();
  });

  it('allows a keyboard retry after failure and keeps the same focused button while checking', async () => {
    vi.mocked(api.get).mockRejectedValueOnce(new Error('private'));
    await loadHostIntegration();
    expect(text()).toContain('Couldn’t load');
    expect(text()).not.toContain('private');
    const button = root().querySelector('button');
    button.focus();
    vi.mocked(api.get).mockResolvedValueOnce(sample);
    button.click();
    button.click();
    expect(text()).toContain('Checking…');
    expect(api.get).toHaveBeenCalledTimes(2);
    await vi.waitFor(() => expect(text()).toContain('Unraid · Verified'));
    expect(document.activeElement).toBe(button);
    expect(button.hasAttribute('aria-disabled')).toBe(false);
  });

  it('does not restore a previous account’s snapshot after permissions change', async () => {
    const pending = show({});
    vi.mocked(mayUse).mockReturnValue(false);
    await loadHostIntegration();
    await pending;
    expect(root().hidden).toBe(true);
    expect(text()).toBe('');
  });
});
