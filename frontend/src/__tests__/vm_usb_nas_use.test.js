/** VMs report 26: USB devices this Kiboto uses are marked, and adding one asks first. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import * as toast from '../toast.js';
import { usbUseNote, confirmUsbUse } from '../components/vm/usb-use.js';

describe('USB devices this Kiboto uses (VMs report 26)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('names what this Kiboto uses the device for', () => {
    expect(usbUseNote({ nas_use: 'storage' })).toBe('used by this Kiboto: a USB drive');
    expect(usbUseNote({ nas_use: 'ups' })).toBe('used by this Kiboto: the UPS');
    expect(usbUseNote({ nas_use: '' })).toBe('');
    expect(usbUseNote(null)).toBe('');
  });

  it('adds a free device at once and asks first for one this Kiboto uses', () => {
    const ask = vi.spyOn(toast, 'showConfirmToast').mockImplementation((msg, ok) => {
      ok();
    });
    const add = vi.fn();
    expect(confirmUsbUse({ nas_use: '' }, add)).toBe(false);
    expect(add).toHaveBeenCalledTimes(1);
    expect(confirmUsbUse({ nas_use: 'ups' }, add)).toBe(true);
    expect(ask.mock.calls[0][0]).toContain('shut down safely on a power cut');
    expect(confirmUsbUse({ nas_use: 'storage' }, add)).toBe(true);
    expect(ask.mock.calls[1][0]).toContain('it may be the boot drive');
    expect(add).toHaveBeenCalledTimes(3);
  });

  it('never adds the network adapter this Kiboto itself runs on (OS10-APPSVM-6)', () => {
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const ask = vi.spyOn(toast, 'showConfirmToast').mockImplementation(() => {});
    const add = vi.fn();
    expect(usbUseNote({ nas_use: 'network' })).toContain("can't be given to a machine");
    expect(confirmUsbUse({ nas_use: 'network' }, add)).toBe(true);
    expect(add).not.toHaveBeenCalled();
    expect(ask).not.toHaveBeenCalled();
    expect(said.mock.calls[0][0]).toContain('drop off the network');
    expect(said.mock.calls[0][1]).toBe('error');
  });
});
