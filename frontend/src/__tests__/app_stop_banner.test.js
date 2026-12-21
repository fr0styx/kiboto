import { expect, it, vi } from 'vitest';
import { hideStop, nextStop } from '../components/app-stop-banner.js';
import { appOf } from '../components/app-rows.js';

it('a new failed part of a stack still appears when storage is blocked', () => {
  const first = { id: 'db', condition: { kind: 'crashed', finished_at: 'first' } };
  const second = { id: 'web', condition: { kind: 'crashed', finished_at: 'next' } };
  vi.stubGlobal('kibotoUser', { user: { username: 'alex' } });
  vi.stubGlobal('localStorage', null);
  try {
    const undo = hideStop(nextStop([appOf('shop', [first])]));
    expect(nextStop([first])).toBeUndefined();
    const both = appOf('shop', [first, second]);
    expect(nextStop([both])).toBe(second);
    const restore = hideStop(nextStop([both]));
    expect(nextStop([both])).toBeUndefined();
    restore();
    expect(nextStop([both])).toBe(second);
    undo();
    expect(nextStop([first])).toBe(first);
  } finally {
    vi.unstubAllGlobals();
  }
});

it('hides one incident across grouped and detailed views, preserving the previous dismissal on Undo', () => {
  const failure = (id, when) => ({ id, condition: { kind: 'crashed', finished_at: when } });
  const db = failure('db', '10:00');
  const web = failure('web', '10:00');
  const group = [appOf('shop', [db, web])];
  vi.stubGlobal('kibotoUser', { username: 'casey' });
  try {
    expect(nextStop(group)).toBe(db);
    const undoDb = hideStop(nextStop(group));
    expect(nextStop([db, web])).toBe(web);
    expect(nextStop(group)).toBe(web);
    const undoWeb = hideStop(nextStop(group));
    expect(nextStop(group)).toBeUndefined();
    undoWeb();
    expect(nextStop(group)).toBe(web);
    expect(nextStop([db])).toBeUndefined();
    const replacement = failure('db-2', '10:00');
    expect(nextStop([replacement])).toBe(replacement);
    undoDb();
    expect(nextStop(group)).toBe(db);
  } finally {
    localStorage.removeItem('kiboto_hidden_stops:casey');
    vi.unstubAllGlobals();
  }
});
