import { describe, it, expect, vi, afterEach } from 'vitest';
import { scrollMotion } from '../utils.js';

afterEach(() => vi.unstubAllGlobals());

describe('scrolls and reduced motion (OS9-UI-23l)', () => {
  it('jumps instead of gliding when the person asked for less motion', () => {
    vi.stubGlobal('matchMedia', (q) => ({ matches: q.includes('reduce') }));
    expect(scrollMotion()).toBe('auto');
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    expect(scrollMotion()).toBe('smooth');
  });
});
