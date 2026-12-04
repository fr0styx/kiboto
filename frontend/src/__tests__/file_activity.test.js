import { describe, it, expect } from 'vitest';
import { actionLabel } from '../components/file-activity.js';

describe('file activity (FEAT-12)', () => {
  it('names each action, and keeps one it does not know', () => {
    expect(actionLabel('rename')).toBe('Renamed');
    expect(actionLabel('delete_permanent')).toBe('Deleted for good');
    expect(actionLabel('unknown')).toBe('unknown');
  });
});
