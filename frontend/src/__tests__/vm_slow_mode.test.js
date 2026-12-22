/** VMs decision 4 (a): without hardware virtualization machines start in slow mode, and say so. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { isSlow, slowNoteHtml, slowStartText } from '../components/vm/slow-mode.js';

describe('slow mode (VMs decision 4 a)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('a running or paused machine started without KVM is slow', () => {
    expect(isSlow({ state: 'running', acceleration: 'tcg' })).toBe(true);
    expect(isSlow({ state: 'paused', acceleration: 'tcg' })).toBe(true);
    expect(isSlow({ state: 'stopped', acceleration: 'tcg' })).toBe(false);
    expect(isSlow({ state: 'running', acceleration: 'kvm' })).toBe(false);
    expect(isSlow(null)).toBe(false);
    expect(slowNoteHtml({ state: 'running', acceleration: 'tcg' }, 'Enable VT-x <in BIOS>')).toContain(
      'title="Enable VT-x &lt;in BIOS&gt;"'
    );
    expect(slowNoteHtml({ state: 'running', acceleration: 'tcg' })).not.toContain('title=');
    expect(slowNoteHtml({ state: 'running', acceleration: 'kvm' })).toBe('');
    expect(slowStartText({ acceleration: 'tcg' }, 'web', 'Enable VT-x.')).toBe(
      "web started in slow mode: this Kiboto can't use hardware virtualization. Enable VT-x."
    );
    expect(slowStartText({ acceleration: 'tcg' }, 'web')).toBe(
      "web started in slow mode: this Kiboto can't use hardware virtualization."
    );
    expect(slowStartText({ acceleration: 'kvm' }, 'web')).toBe('');
    expect(slowStartText(null, 'web')).toBe('');
  });
});
