/** setui-b: English says "virtualization" (US, as everywhere else) and the VM host page starts in plain words. */
import { describe, it, expect } from 'vitest';
import en from '../locales/en.js';

describe('virtual machine host words', () => {
  it('uses one spelling of virtualization in English', () => {
    const british = Object.entries(en).filter(([, v]) => /virtualis/i.test(String(v)));
    expect(british).toEqual([]);
    expect(en['mvm.virt_ext']).toBe('Hardware virtualization');
  });

  it('says what the host page is for before its technical terms', () => {
    const intro = String(en['mw.hardware_assisted_virtualization_status_vhost_ne']);
    const [plain] = intro.split('In technical terms');
    expect(plain).toContain('virtual machines');
    expect(plain).not.toMatch(/vhost|hardware-assisted|reservation/i);
  });
});
