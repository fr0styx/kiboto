/** VMs decision 5: ready-made disks (Home Assistant OS) for a new machine. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { loadIsos } from '../components/vm/isos.js';
import { vmState } from '../components/vm/state.js';
import { api } from '../api.js';

describe('ready-made disks (VMs decision 5)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('the installer list also reads the ready-made disks', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.includes('disk-images') ? [{ name: 'haos.qcow2' }] : [{ name: 'a.iso' }]
    );
    await loadIsos();
    expect(vmState.isos.map((i) => i.name)).toEqual(['a.iso']);
    expect(vmState.diskImages.map((i) => i.name)).toEqual(['haos.qcow2']);
  });
});
