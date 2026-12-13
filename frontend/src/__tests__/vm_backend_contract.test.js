/** The VM page against the VM backend's real answers (3 Dec): the clipboard that cannot be read on
 *  demand, folders shared over virtio 9p, autostart as an object, refusals with text_key at the top of
 *  the error body, and USB sticks the server marks as radios. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { openVmCreateWizard } from '../components/vm/create-wizard.js';
import { createPayload, looksLikeRadioStick } from '../components/vm/create-choices.js';
import { clipGet, extraItems, mountConsoleExtras } from '../components/vm/console-extras.js';
import { editExtraHtml, editExtraPayload } from '../components/vm/edit-extra.js';
import { autostartOf, clipboardOn, mountCommand, refusalText } from '../components/vm/words.js';
import { openVmConnectModal } from '../components/vm/connect-modal.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
/** An error as api.js throws it for a JSON error body. */
const apiError = (status, body) =>
  Object.assign(new Error(body.detail || 'failed'), { status, error: body.error, body });

const HOW =
  "The machine's clipboard comes to the console when it changes: copy in the machine, then paste from the console.";

describe('the clipboard the server cannot read on demand', () => {
  beforeEach(() => vi.clearAllMocks());

  it('says how to get the text (the 409 text_key) as a hint, and copies nothing', async () => {
    const write = vi.fn();
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: write }, configurable: true });
    api.get.mockRejectedValue(
      apiError(409, { error: 'vm_clipboard_read', detail: HOW, text_key: 'srv.vmx_clip_get_console', params: {} })
    );
    await clipGet('v1');
    expect(api.get).toHaveBeenCalledWith('/api/vms/v1/agent/clipboard');
    expect(write).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledTimes(1);
    const [text, tone] = showToast.mock.calls[0];
    expect(tone).toBe('info');
    expect(text).toContain('copy in the machine');
    expect(text).not.toContain('was not shared');
  });

  it('never writes an empty clipboard when the answer has no text', async () => {
    const write = vi.fn();
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: write }, configurable: true });
    api.get.mockResolvedValue({ supported: false });
    await clipGet('v1');
    expect(write).not.toHaveBeenCalled();
    expect(showToast.mock.calls[0][1]).toBe('info');
  });

  it('offers the clipboard by the machine’s clipboard channel, the guest tools only on an older server', () => {
    expect(clipboardOn({ clipboard: { channel: true }, agent: { connected: false } })).toBe(true);
    expect(clipboardOn({ clipboard: { channel: false }, agent: { connected: true } })).toBe(false);
    expect(clipboardOn({ agent: { connected: true } })).toBe(true);
    document.body.innerHTML =
      '<div id="cw"><div class="vm-console-toolbar"><button class="btn-console-act" id="btn-vnc-popout"></button></div></div>';
    vmState.list = [{ id: 'v1', state: 'running', clipboard: { channel: true }, agent: { connected: false } }];
    mountConsoleExtras(document.getElementById('cw'), 'v1');
    expect(document.querySelector('[data-cmd="clip-send"]')).not.toBeNull();
    expect(extraItems(false).map((i) => i.cmd)).not.toContain('clip-get');
  });

  it('turns the clipboard channel on in the machine’s settings (off by default)', () => {
    document.body.innerHTML = `<div id="m">${editExtraHtml({ firmware: 'uefi', clipboard: { channel: false } })}</div>`;
    const m = document.getElementById('m');
    const box = m.querySelector('#vm-edit-clip-channel');
    expect(box.checked).toBe(false);
    box.checked = true;
    expect(editExtraPayload(m).clipboard_channel).toBe(true);
  });
});

describe('folders shared over virtio 9p', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vmState.list = [];
    vmState.networks = [];
    vmState.telemetry = { cpu_capacity: { host_threads: 4 }, memory_budget: { safe_slider_max_gb: 6 } };
  });

  it('gives the 9p mount command, never virtiofs', () => {
    expect(mountCommand('my media')).toBe('sudo mount -t 9p -o trans=virtio,version=9p2000.L my_media /mnt/my_media');
    vmState.list = [
      { id: 'v1', name: 'web', state: 'running', host_shares: [{ host_path: '/mnt/p/media', mount_tag: 'media' }] },
    ];
    openVmConnectModal('v1');
    const text = document.body.innerHTML;
    expect(text).toContain('mount -t 9p');
    expect(text).not.toContain('virtiofs');
  });

  it('lists the folders from /vms/share-folders and sends their mount tag', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/share-folders')
        return {
          host: 'nas',
          folders: [
            {
              name: 'Family Photos',
              path: '/mnt/pool/photos',
              mount_tag: 'Family_Photos',
              linux_hint: 'sudo mount -t 9p -o trans=virtio,version=9p2000.L Family_Photos /mnt/Family_Photos',
            },
          ],
        };
      if (url === '/api/vms/networks') return [{ id: 'nat' }];
      if (url === '/api/vms/catalog') return [{ id: 'deb', name: 'Debian 13', category: 'linux', downloaded: true }];
      if (url === '/api/storage/shares') throw new Error('not asked');
      return [];
    });
    openVmCreateWizard();
    await flush();
    const wiz = document.getElementById('modal-vm-wizard');
    wiz.querySelector('[data-choice="download"]').click();
    wiz.querySelector('[data-wiz="next"]').click(); // Customize first (vmui-a)
    const entry = wiz.querySelector('input[name="vmx-entry"]');
    if (entry) entry.checked = true;
    wiz.querySelector('[data-wiz="next"]').click();
    expect(wiz.textContent).toContain('mount -t 9p');
    expect(wiz.textContent).not.toContain('virtiofs');
    expect(api.get).not.toHaveBeenCalledWith('/api/storage/shares');
    const body = createPayload({
      choice: 'own',
      hw: { vcpus: 2, ram_gb: 2, disk_size_gb: 20, os_family: 'linux' },
      shares: [{ name: 'Family Photos', path: '/mnt/pool/photos', tag: 'Family_Photos' }],
    });
    expect(body.host_shares).toEqual([
      expect.objectContaining({ host_path: '/mnt/pool/photos', mount_tag: 'Family_Photos', driver: '9p' }),
    ]);
  });
});

describe('answers that changed shape', () => {
  it('reads autostart as the server’s object', () => {
    expect(autostartOf({ autostart: { on: false, order: 3, delay_s: 20 } })).toEqual({
      on: false,
      order: 3,
      delay: 20,
    });
  });

  it('words a start refusal from text_key at the top of the error body (ApiError extra)', () => {
    const err = apiError(409, {
      error: 'vm_device_held',
      detail: 'Zigbee stick is in use by ha, which is running.',
      text: { msg_key: 'srv.vmx_device_held', params: { device: 'Zigbee stick', vm: 'ha' } },
      text_key: 'srv.vmx_device_held',
      params: { device: 'Zigbee stick', vm: 'ha' },
    });
    expect(refusalText(err)).toBe('Zigbee stick is in use by ha, which is running. Shut ha down first.');
  });
});

describe('USB sticks the server marks as radios', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vmState.list = [];
    vmState.networks = [];
  });

  it('trusts the server’s radio mark and reads the list from /vms/usb-picker', async () => {
    const stick = {
      vendor_id: '1cf1',
      product_id: '0030',
      description: 'USB device',
      radio: 'zigbee',
      maybe_radio: false,
    };
    expect(looksLikeRadioStick(stick)).toBe(true);
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/usb-picker')
        return [
          stick,
          { vendor_id: '046d', product_id: 'c52b', description: 'Receiver', radio: null, maybe_radio: false },
        ];
      if (url === '/api/vms/usb-devices') throw new Error('not asked');
      if (url === '/api/vms/catalog')
        return [{ id: 'haos', name: 'Home Assistant OS', category: 'appliance', downloaded: true }];
      return [];
    });
    openVmCreateWizard();
    await flush();
    const wiz = document.getElementById('modal-vm-wizard');
    wiz.querySelector('[data-choice="haos"]').click();
    wiz.querySelector('[data-wiz="next"]').click(); // Customize first (vmui-a)
    const boxes = [...wiz.querySelectorAll('input[data-usb]')];
    expect(boxes.map((b) => [b.dataset.usb, b.checked])).toEqual([
      ['1cf1:0030', true],
      ['046d:c52b', false],
    ]);
    expect(api.get).not.toHaveBeenCalledWith('/api/vms/usb-devices');
  });
});
