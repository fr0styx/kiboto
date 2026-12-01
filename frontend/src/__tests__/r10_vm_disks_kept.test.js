import { describe, it, expect } from 'vitest';
import { isExistingDisk, diskLabel, disksFromRows } from '../components/vm/edit-modal.js';

function row({ existing, name = '', size, bus = 'virtio', path = '', format = '', was = 0 }) {
  const el = document.createElement('div');
  el.innerHTML = `<input class="disk-name" value="${name}"><input class="disk-size" value="${size}"><select class="disk-bus"><option value="${bus}" selected>${bus}</option></select>`;
  if (existing) {
    el.dataset.size = String(was);
    el.dataset.name = existing === true ? '' : existing;
    if (path) el.dataset.path = path;
    if (format) el.dataset.format = format;
  }
  return el;
}

describe('VM edit keeps each disk (D2)', () => {
  it('knows a disk that is there already and shows a name for one made without', () => {
    expect(isExistingDisk({ name: '', size_gb: 50 })).toBe(true);
    expect(isExistingDisk({})).toBe(false);
    expect(isExistingDisk(null)).toBe(false);
    expect(diskLabel({ name: 'media' }, 1)).toBe('media');
    expect(diskLabel({ path: '/vms/vm-1/extra_disk_1.qcow2' }, 1)).toBe('extra_disk_1');
    expect(diskLabel({}, 3)).toBe('data-disk-3');
  });

  it('sends a disk that is there with its file and stored size, and a bigger size to resize', () => {
    const { disks, grow } = disksFromRows([
      row({ existing: true, name: 'shown', size: 80, path: '/vms/vm-1/extra_disk_1.qcow2', was: 50, format: 'qcow2' }),
      row({ existing: 'media', name: 'media', size: 100, path: '/vms/vm-1/media.qcow2', was: 100 }),
      row({ existing: false, name: 'backup', size: 20 }),
      row({ existing: false, name: '', size: 20 }),
    ]);
    expect(disks).toEqual([
      { name: '', size_gb: 50, bus: 'virtio', path: '/vms/vm-1/extra_disk_1.qcow2', format: 'qcow2' },
      { name: 'media', size_gb: 100, bus: 'virtio', path: '/vms/vm-1/media.qcow2' },
      { name: 'backup', size_gb: 20, bus: 'virtio' },
    ]);
    expect(grow).toEqual([{ disk_index: 1, new_size_gb: 80 }]);
  });
});
