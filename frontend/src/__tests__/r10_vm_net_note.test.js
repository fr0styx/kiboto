import { describe, it, expect } from 'vitest';
import { netNoteHtml } from '../components/vm/slow-mode.js';

describe('a VM on the private network instead of the home one says so (C8)', () => {
  it('shows the note on a running machine whose bridge did not come up', () => {
    expect(netNoteHtml({ state: 'running', network_fell_back: true })).toContain('On the private network');
    expect(netNoteHtml({ state: 'paused', network_fell_back: true })).toContain('role="note"');
  });

  it('says nothing otherwise', () => {
    expect(netNoteHtml({ state: 'stopped', network_fell_back: true })).toBe('');
    expect(netNoteHtml({ state: 'running', network_fell_back: false })).toBe('');
    expect(netNoteHtml(null)).toBe('');
  });
});
