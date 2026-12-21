import { expect, it, vi } from 'vitest';
import { hideStop, nextStop } from '../components/app-stop-banner.js';
import { appOf } from '../components/app-rows.js';

it('a new failed part of a stack still appears when storage is blocked', () => {
  const first = { id: 'db', condition: { kind: 'crashed', finished_at: 'first' } };
  const second = { id: 'web', condition: { kind: 'crashed', finished_at: 'next' } };
  vi.stubGlobal('kibotoUser', { user: { username: 'alex' } });
  vi.stubGlobal('localStorage', null);
  try {
    const undo = hideStop(appOf('shop', [first]));
    expect(nextStop([first])).toBeUndefined();
    const both = appOf('shop', [first, second]);
    expect(nextStop([both])).toBe(both);
    undo();
    expect(nextStop([first])).toBe(first);
  } finally {
    vi.unstubAllGlobals();
  }
});
