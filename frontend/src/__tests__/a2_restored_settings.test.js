import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/management/net-trial.js', () => ({ showNetTrial: vi.fn() }));

import { api } from '../api.js';
import { showNetTrial } from '../components/management/net-trial.js';
import { offerLines, renderRestoredSettings } from '../components/management/restored-settings.js';

const OFFER = {
  from: 1,
  items: [
    { kind: 'network', files: ['05-kiboto-enp1s0.network'], ports: ['enp1s0'], missing: ['eth9'] },
    { kind: 'ntp', value: ['time.example.org'] },
    { kind: 'arc_max', value: 4 * 1024 ** 3 },
  ],
};

describe('settings of the machine from the backup (A2)', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="host-set-card"></div>';
    vi.clearAllMocks();
  });

  it('says what each item would change, and which ports are not here', () => {
    const lines = offerLines(OFFER);
    expect(lines[0]).toContain('enp1s0');
    expect(lines[1]).toContain('eth9');
    expect(lines[2]).toContain('time.example.org');
    expect(lines[3]).toContain('4.0 GB');
  });

  it('draws nothing without an offer', async () => {
    api.get.mockResolvedValue({ offer: null });
    expect(await renderRestoredSettings()).toBeNull();
    expect(document.getElementById('restored-settings-card')).toBeNull();
  });

  it('puts them back on a click and shows the network trial', async () => {
    api.get.mockResolvedValue({ offer: OFFER });
    api.post.mockResolvedValue({ applied: ['ntp', 'arc_max', 'network'], trial: { canary_id: 'k', timeout_sec: 120 } });
    const box = await renderRestoredSettings();
    expect(box.textContent).toContain('Settings of the machine from the backup');
    await box.querySelector('#mset-apply').onclick();
    expect(api.post).toHaveBeenCalledWith('/api/system/machine/restored-settings', {
      kinds: ['network', 'ntp', 'arc_max'],
    });
    expect(showNetTrial).toHaveBeenCalled();
  });

  it('is dismissed for good with Not on this machine', async () => {
    api.get.mockResolvedValue({ offer: OFFER });
    api.delete.mockResolvedValue({ offer: null });
    const box = await renderRestoredSettings();
    await box.querySelector('#mset-dismiss').onclick();
    expect(api.delete).toHaveBeenCalledWith('/api/system/machine/restored-settings');
    expect(document.getElementById('restored-settings-card')).toBeNull();
  });
});
