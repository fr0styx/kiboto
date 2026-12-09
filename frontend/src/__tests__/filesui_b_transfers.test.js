// Files (filesui-b): a drag moves within one place and copies to another (Shift moves, Alt copies,
// the target says which), and the transfer tray in the status bar.
import { describe, it, expect, afterEach } from 'vitest';
import { setPlaces } from '../components/fm-places.js';
import { placeKey, dropAction, dropWord, markDrop } from '../components/fm-drop.js';
import { trayTasks, drawTray } from '../components/fm-transfer-tray.js';

afterEach(() => {
  setPlaces(null);
  document.body.innerHTML = '';
});

const PLACES = {
  home: { path: '/mnt/user/homes/sam' },
  shared: [
    { name: 'Films', path: '/mnt/user/Films' },
    { name: 'Photos', path: '/mnt/user/Photos/' },
  ],
  pools: [{ name: 'fast', path: '/mnt/fast' }],
  array: { path: '/mnt/user' },
};

describe('move or copy', () => {
  it('knows the place of a path', () => {
    setPlaces(PLACES);
    expect(placeKey('/mnt/user/Films/2024/a.mkv')).toBe('/mnt/user/Films');
    expect(placeKey('/mnt/user/Photos')).toBe('/mnt/user/Photos');
    expect(placeKey('/mnt/user/homes/sam/notes.txt')).toBe('/mnt/user/homes/sam');
    expect(placeKey('/mnt/user/other/x')).toBe('/mnt/user'); // the main pool
    setPlaces(null);
    expect(placeKey('/mnt/disk1/a/b')).toBe('/mnt/disk1'); // no names known: the first two folders
  });

  it('moves within one place, copies to another; Shift moves and Alt copies', () => {
    setPlaces(PLACES);
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/user/Films/Old')).toBe('move');
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/user/Photos')).toBe('copy');
    expect(dropAction(['/mnt/user/Films/a.mkv', '/mnt/fast/b.mkv'], '/mnt/user/Films')).toBe('copy'); // one is elsewhere
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/fast', { shiftKey: true })).toBe('move');
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/user/Films/Old', { altKey: true })).toBe('copy');
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/user/Films/Old', {}, 'copy')).toBe('copy'); // Alt at the start
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/fast', { shiftKey: true, altKey: true })).toBe('move');
    expect([dropWord('move'), dropWord('copy')]).toEqual(['Move here', 'Copy here']);
  });

  it('the folder under the pointer says what a drop there does', () => {
    setPlaces(PLACES);
    const el = document.createElement('div');
    const drag = { paths: ['/mnt/user/Films/a.mkv'], action: 'move' };
    expect(markDrop(el, drag, '/mnt/user/Films/Old', {})).toBe('move');
    expect(el.dataset.drop).toBe('Move here');
    expect(markDrop(el, drag, '/mnt/fast', {})).toBe('copy');
    expect(el.dataset.drop).toBe('Copy here');
    expect(markDrop(el, null, '/mnt/fast', {})).toBe('move'); // files from the computer: an upload
    expect(el.dataset.drop).toBeUndefined();
    expect(markDrop(null, null, '/mnt/fast', { altKey: true })).toBe('copy');
  });
});

describe('the transfer tray', () => {
  /** A transfer list as transfer-center.js keeps it, with its own buttons. */
  function center(tasks) {
    return {
      tasks: new Map(tasks.map((tk) => [tk.id, tk])),
      percentOf: (tk) => (tk.total_bytes ? (tk.processed_bytes / tk.total_bytes) * 100 : null),
      actsOf: (tk) =>
        tk.status === 'running'
          ? [
              ['pause', 'Pause'],
              ['cancel', 'Cancel'],
            ]
          : [],
    };
  }

  it('shows running transfers first, then failed or stopped ones, never finished ones', () => {
    const c = center([
      { id: 'a', status: 'completed' },
      { id: 'b', status: 'failed' },
      { id: 'c', status: 'running' },
      { id: 'd', status: 'interrupted' },
      { id: 'e', status: 'paused' },
    ]);
    expect(trayTasks(c).map((tk) => tk.id)).toEqual(['c', 'e', 'b', 'd']);
    expect(trayTasks(c, new Set(['b'])).map((tk) => tk.id)).toEqual(['c', 'e', 'd']);
  });

  it('draws two at most, with All transfers saying how many there are', () => {
    document.body.innerHTML = '<div class="fm-statusbar"><span class="fm-status-tray"></span></div>';
    const el = /** @type {HTMLElement} */ (document.querySelector('.fm-status-tray'));
    const c = center([
      {
        id: 'a',
        status: 'running',
        kind: 'copy',
        sources: ['/x'],
        destination: '/mnt/user/Films',
        total_bytes: 4,
        processed_bytes: 1,
      },
      { id: 'b', status: 'pending', kind: 'move', sources: ['/y'], destination: '/mnt/user/Old' },
      { id: 'c', status: 'failed', kind: 'copy', error: 'disk full', sources: ['/z'], destination: '/d' },
    ]);
    expect(drawTray(el, c)).toBe(3);
    const rows = [...el.querySelectorAll('.fm-tray-row')];
    expect(rows.length).toBe(2);
    expect(rows[0].querySelector('progress').getAttribute('value')).toBe('25');
    expect(rows[1].querySelector('progress').hasAttribute('value')).toBe(false); // size not known yet
    expect([...rows[0].querySelectorAll('[data-act]')].map((b) => b.getAttribute('data-act'))).toEqual([
      'pause',
      'cancel',
    ]);
    expect(el.querySelector('.fm-tray-all').textContent).toBe('All transfers (3)');
    expect(drawTray(el, center([c.tasks.get('c')]))).toBe(1);
    expect(el.querySelector('.fm-tray-row.is-stopped [data-act="hide"]')).not.toBeNull();
    expect(el.querySelector('.fm-tray-all').textContent).toBe('All transfers');
    expect(drawTray(el, center([]))).toBe(0);
    expect(el.children.length).toBe(0);
    expect(el.closest('.fm-statusbar').classList.contains('has-tray')).toBe(false);
  });
});
