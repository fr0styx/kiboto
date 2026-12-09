/** setui-b: English says "virtualization" (US, as everywhere else) and the VM host page starts in plain words. */
import { describe, it, expect } from 'vitest';
import en from '../locales/en.js';
import { hostHtml } from '../components/vm/settings-page.js';

describe('virtual machine host words', () => {
  it('uses one spelling of virtualization in English', () => {
    const british = Object.entries(en).filter(([, v]) => /virtualis/i.test(String(v)));
    expect(british).toEqual([]);
    expect(en['vmset.kvm']).toBe('Hardware virtualization');
  });

  it('says what the host page is for before its technical terms', () => {
    const intro = String(en['mw.hardware_assisted_virtualization_status_vhost_ne']);
    const [plain] = intro.split('In technical terms');
    expect(plain).toContain('virtual machines');
    expect(plain).not.toMatch(/vhost|hardware-assisted|reservation/i);
  });

  it('the host facts moved into the Virtual Machines settings, the plain words first', () => {
    const box = document.createElement('div');
    box.innerHTML = String(hostHtml({ cpu_capacity: { host_threads: 8 }, vhost_net: true, bridges: [] }));
    const hint = box.querySelector('.vmx-hint')?.textContent || '';
    expect(hint.indexOf('virtual machines')).toBeLessThan(hint.indexOf('vhost-net'));
    expect([...box.querySelectorAll('dt')].map((d) => d.textContent)).toEqual([
      'Processor threads',
      'Faster networking (vhost-net)',
      'Network bridges',
    ]);
    expect(box.querySelector('dd:last-child')?.textContent).toBe('None found');
    expect(hostHtml(null)).toBe('');
    expect(hostHtml({})).toBe('');
  });
});
