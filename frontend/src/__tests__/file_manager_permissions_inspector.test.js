/**
 * The Linux permissions editor (filesui-b: "For experts" in Files' details, administrators only):
 * the mode as a number and as nine tick boxes kept in step, the owner and group, system folders
 * left alone, and "Give to this folder's people".
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { openPermEditor, isGuardedSystemDir, octalOf, humanMode, parseMode } from '../components/fm-perm-editor.js';
import { api } from '../api.js';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn().mockResolvedValue({ status: 'ok', path: '/mnt/user/test.txt' }),
  },
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
}));

const REPORT = { name: 'report.pdf', path: '/mnt/user/documents/report.pdf', is_dir: false };
const q = (sel) => /** @type {any} */ (document.querySelector(`#fm-perm-editor ${sel}`));

describe('the permissions editor', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    api.get.mockResolvedValue({ mode_octal: '0644', mode_human: '-rw-r--r--', owner: 'sam', group: 'users' });
  });

  it('isGuardedSystemDir correctly identifies system and appdata protected paths', () => {
    expect(isGuardedSystemDir('/boot/config/plugins')).toBe(true);
    expect(isGuardedSystemDir('/appdata/db/data')).toBe(true);
    expect(isGuardedSystemDir('/mnt/user/appdata/nextcloud')).toBe(true);
    expect(isGuardedSystemDir('/etc/passwd')).toBe(true);
    expect(isGuardedSystemDir('/sys/devices')).toBe(true);
    expect(isGuardedSystemDir('/mnt/user/documents/file.txt')).toBe(false);
    expect(isGuardedSystemDir('/mnt/user/media/movies')).toBe(false);
  });

  it('reads modes both ways', () => {
    expect(octalOf(0o755)).toBe('0755');
    expect(humanMode(0o755, true)).toBe('drwxr-xr-x');
    expect(humanMode(0o640)).toBe('-rw-r-----');
    expect([parseMode('755'), parseMode('0644'), parseMode('999'), parseMode('')]).toEqual([0o755, 0o644, null, null]);
  });

  it('shows what is set now and keeps the number and the tick boxes in step', async () => {
    await openPermEditor(REPORT);
    expect(api.get).toHaveBeenCalledWith('/api/fs/permissions?path=%2Fmnt%2Fuser%2Fdocuments%2Freport.pdf');
    expect(q('.fm-perm-octal').value).toBe('0644');
    expect(q('.fm-perm-owner').value).toBe('sam');
    expect(q('.fm-perm-group').value).toBe('users');
    const bits = [...document.querySelectorAll('#fm-perm-editor .fm-perm-bit')];
    q('.fm-perm-octal').value = '0755';
    q('.fm-perm-octal').dispatchEvent(new Event('input'));
    expect(bits.slice(0, 3).map((b) => b.checked)).toEqual([true, true, true]);
    expect(q('.fm-perm-human').textContent).toBe('-rwxr-xr-x');
    bits[1].checked = false; // the owner may no longer change it
    bits[1].dispatchEvent(new Event('change'));
    expect(q('.fm-perm-octal').value).toBe('0555');
  });

  it('calls api.put to update POSIX permissions on user confirmation', async () => {
    await openPermEditor(REPORT);
    q('.fm-perm-octal').value = '0640';
    q('.fm-perm-owner').value = 'appuser';
    const apply = [...document.querySelectorAll('#fm-perm-editor .fm-clash-actions button')].find(
      (b) => b.textContent === 'Apply permissions'
    );
    apply.click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledWith('/api/fs/permissions', {
      path: '/mnt/user/documents/report.pdf',
      mode_octal: '0640',
      owner: 'appuser',
      group: 'users',
      recursive: false,
    });
    await vi.waitFor(() => expect(document.getElementById('fm-perm-editor')).toBeNull());
  });

  it('disables permission modifications on guarded paths such as /appdata', async () => {
    await openPermEditor({ name: 'my.cnf', path: '/mnt/user/appdata/mysql/my.cnf', is_dir: false });
    expect(q('.fm-perm-guarded').textContent).toContain('A system folder');
    expect(q('.fm-perm-octal').disabled).toBe(true);
    const apply = [...document.querySelectorAll('#fm-perm-editor .fm-clash-actions button')].find(
      (b) => b.textContent === 'Apply permissions'
    );
    expect(apply.disabled).toBe(true);
  });

  describe("a folder: what is still the system's goes to the folder's people", () => {
    async function open(path, isDir = true) {
      document.body.innerHTML = '';
      await openPermEditor({ name: path.split('/').pop(), path, is_dir: isDir });
      return [...document.querySelectorAll('#fm-perm-editor .fm-clash-actions button')].find(
        (b) => b.textContent === "Give to this folder's people"
      );
    }

    it("hands what is still the system's to the folder's people and says how many", async () => {
      const { showToast } = await import('../toast.js');
      api.post.mockResolvedValueOnce({ status: 'ok', seen: 12, given: 3 });
      const btn = await open('/mnt/user/documents/Holiday');
      expect(btn.title).toContain('still belong to the system');
      btn.click();
      await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
      expect(api.post).toHaveBeenCalledWith('/api/fs/permissions/like-folder', { path: '/mnt/user/documents/Holiday' });
      expect(showToast.mock.calls[0][0]).toContain("3 items now belong to this folder's people");
      expect(showToast.mock.calls[0][1]).toBe('success');
      expect(btn.disabled).toBe(false);
    });

    it("says so when nothing was the system's, and when it could not be done", async () => {
      const { showToast } = await import('../toast.js');
      api.post.mockResolvedValueOnce({ status: 'ok', seen: 4, given: 0 });
      const btn = await open('/mnt/user/documents/Holiday');
      btn.click();
      await vi.waitFor(() => expect(showToast).toHaveBeenCalledTimes(1));
      expect(showToast.mock.calls[0][0]).toContain('Nothing in here still belonged to the system');
      api.post.mockRejectedValueOnce(new Error('forbidden'));
      btn.click();
      await vi.waitFor(() => expect(showToast).toHaveBeenCalledTimes(2));
      expect(showToast.mock.calls[1]).toEqual(['Failed updating permissions: forbidden', 'error']);
      expect(btn.disabled).toBe(false);
    });

    it('is offered for a folder only, and not for a protected one', async () => {
      expect(await open('/mnt/user/documents/report.pdf', false)).toBeUndefined();
      expect(await open('/mnt/user/appdata/mysql')).toBeUndefined();
      expect(document.querySelector('#fm-perm-editor .fm-perm-recursive')).toBeNull();
      expect(await open('/mnt/user/documents/Holiday')).toBeDefined();
      expect(document.querySelector('#fm-perm-editor .fm-perm-recursive')).not.toBeNull();
    });
  });

  it('every tick box says who and what they may do', async () => {
    await openPermEditor(REPORT);
    const names = [...document.querySelectorAll('#fm-perm-editor .fm-perm-bit')].map((c) =>
      c.getAttribute('aria-label')
    );
    expect(names).toHaveLength(9);
    expect(names[0]).toBe('Owner: may read');
    expect(names[4]).toBe('Group: may change');
    expect(names[8]).toBe('Everyone else: may run it, or open the folder');
    expect(new Set(names).size).toBe(9);
  });
});
