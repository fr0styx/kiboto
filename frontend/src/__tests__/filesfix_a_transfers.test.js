// filesfix-a, part 3 (the Files trial): a copy that finished with failed items stays in the tray as
// "Finished: N items failed" with Details and Hide, in plain words and without system paths; a
// cancel says how many files were already copied and where.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { setPlaces } from '../components/fm-places.js';
import { trayTasks, drawTray, openFailedDetails } from '../components/fm-transfer-tray.js';
import { taskStatus, failedCount, errorWords, transferCenter } from '../components/transfer-center.js';
import { showToast } from '../toast.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

afterEach(() => {
  setPlaces(null);
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

const PARTIAL = {
  id: 'p',
  status: 'completed',
  kind: 'copy',
  sources: ['/mnt/user/Big'],
  destination: '/mnt/user/Dest3',
  error: '1 item(s) failed: It, or the folder it was going to, is not there any more',
  result: {
    transferred: 0,
    failed: 1,
    errors: [
      { path: '/mnt/user/Big', code: 'gone', error: 'It, or the folder it was going to, is not there any more' },
    ],
  },
};
const CANCELLED = {
  id: 'c',
  status: 'cancelled',
  kind: 'copy',
  sources: ['/mnt/user/Big'],
  destination: '/mnt/user/Dest1',
  processed_files: 2694,
};
const center = (tasks) => ({
  tasks: new Map(tasks.map((tk) => [tk.id, tk])),
  percentOf: () => null,
  actsOf: () => [],
});

describe('a transfer that ended with problems (filesfix-a)', () => {
  it('says how many items failed, and why in words, without a path', () => {
    expect(failedCount(PARTIAL)).toBe(1);
    expect(taskStatus(PARTIAL)).toBe('Finished: 1 item failed');
    // an older server's message loses its system details
    const old = { status: 'failed', error: "[Errno 20] Not a directory: '/mnt/user/a.part' -> '/mnt/user/a'" };
    expect(taskStatus(old)).toBe('Failed: Not a directory');
    expect(errorWords('full')).toBe('The drive is full');
    expect(taskStatus({ status: 'failed', result: { errors: [{ code: 'no_permission' }] } })).toBe(
      'Failed: Kiboto may not write there'
    );
  });

  it('a cancel says how many files were already copied, and where', () => {
    expect(taskStatus(CANCELLED)).toBe('Cancelled. 2694 files were already copied to Dest1.');
    expect(taskStatus({ ...CANCELLED, kind: 'move' })).toBe('Cancelled. 2694 files were already moved to Dest1.');
    expect(taskStatus({ ...CANCELLED, processed_files: 0 })).toBe('Cancelled');
  });

  it('stays in the tray with Details and Hide until hidden; a plain finish or cancel goes', () => {
    const c = center([PARTIAL, CANCELLED, { id: 'd', status: 'completed' }, { id: 'e', status: 'cancelled' }]);
    expect(trayTasks(c).map((tk) => tk.id)).toEqual(['p', 'c']);
    document.body.innerHTML = '<div class="fm-statusbar"><span class="fm-status-tray"></span></div>';
    const el = /** @type {HTMLElement} */ (document.querySelector('.fm-status-tray'));
    drawTray(el, c);
    const row = /** @type {HTMLElement} */ (el.querySelector('.fm-tray-row[data-id="p"]'));
    expect(row.textContent).toContain('Finished: 1 item failed');
    expect([...row.querySelectorAll('[data-act]')].map((b) => b.getAttribute('data-act'))).toEqual(['details', 'hide']);
    expect(el.querySelector('.fm-tray-row[data-id="c"] [data-act="hide"]')).not.toBeNull();
    expect(el.textContent).not.toContain('/mnt/');
  });

  it('Details lists each failed item by name and place, with its reason', () => {
    setPlaces({ array: { path: '/mnt/user' } });
    const dlg = openFailedDetails({ ...PARTIAL, result: { ...PARTIAL.result, failed: 3 } });
    const text = dlg.body.textContent;
    expect(text).toContain('Big');
    expect(text).toContain('Shared folders');
    expect(text).toContain('is not there any more');
    expect(text).toContain('And 2 more items.');
    expect(text).not.toContain('/mnt/');
    dlg.close();
  });

  it('the toast for a partial copy names no path and points to the list', () => {
    transferCenter.watch.set('p2', { onDone: null });
    transferCenter.finished({ ...PARTIAL, id: 'p2' });
    const [said, kind] = vi.mocked(showToast).mock.calls.at(-1);
    expect(kind).toBe('warning');
    expect(said).toContain('1 item failed. Details are in the transfer list.');
    expect(said).not.toContain('/mnt/');
    // a cancel that had copied files already says so in its toast
    transferCenter.watch.set('c2', { onDone: null });
    transferCenter.finished({ ...CANCELLED, id: 'c2' });
    const [told, how] = vi.mocked(showToast).mock.calls.at(-1);
    expect(how).toBe('info');
    expect(told).toContain('2694 files were already copied to Dest1.');
  });
});
