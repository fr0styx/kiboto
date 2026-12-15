import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { mountTool, secureBootLabel } from '../components/management/security-hw-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openHardwareSecurityDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('security-hw-dialog', () => {
  it('formats secure boot state labels including empty input', () => {
    expect(secureBootLabel('enabled')).toBe('Enabled');
    expect(secureBootLabel('disabled')).toBe('Disabled');
    expect(secureBootLabel('legacy_bios')).toContain('Legacy BIOS');
    expect(secureBootLabel('efi_unknown')).toContain('UEFI');
    expect(secureBootLabel('')).toContain('UEFI');
  });

  it('renders full and minimal hardware security payloads, refreshes', async () => {
    api.get.mockResolvedValue({
      tpm_present: true,
      tpm_version: '2.0',
      tpm_devices: ['tpm0'],
      secure_boot: 'enabled',
      entropy_bits: 256,
      entropy_pool_bits: 256,
      hw_rng: 'tpm-rng-0',
      aes_ni: true,
      crypto_flags: ['aes', 'sha_ni', 'avx2'],
    });

    const dlg = await openHardwareSecurityDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/hardware-security');
    expect(dlg.textContent).toContain('TPM 2.0');
    expect(dlg.textContent).toContain('tpm-rng-0');
    expect(dlg.textContent).toContain('sha_ni');

    api.get.mockResolvedValue({
      tpm_present: false,
      tpm_version: '',
      tpm_devices: [],
      secure_boot: 'legacy_bios',
      entropy_bits: 0,
      entropy_pool_bits: 0,
      hw_rng: '',
      aes_ni: false,
      crypto_flags: [],
    });
    dlg.refresh();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('Not detected');
    expect(dlg.textContent).toContain('kernel CSPRNG only');
  });

  it('handles and API failure variants', async () => {
    api.get.mockResolvedValue({
      tpm_present: true,
      tpm_version: '',
      tpm_devices: null,
      crypto_flags: null,
      aes_ni: false,
    });
    const dlgOk = await openHardwareSecurityDialog();

    api.get.mockRejectedValue('raw sec err');
    const dlgStr = await openHardwareSecurityDialog();
    expect(dlgStr.querySelector('#hsec-error').textContent).toContain('raw sec err');

    api.get.mockRejectedValue(new Error('Hardware security unavailable'));
    const dlg = await openHardwareSecurityDialog();
    expect(dlg.querySelector('#hsec-error').textContent).toContain('Hardware security unavailable');
  });
});
