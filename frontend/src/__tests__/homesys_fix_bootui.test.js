// Boot copies page wording after the VM trial: Delete is refused before the server's 409 for a copy
// that still holds private folders; Make permanent's confirmation names each person once and says
// which copy their folder is in; its dialog uses no bin icon.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const get = vi.fn();
const post = vi.fn();
const showDangerConfirm = vi.fn();
const showConfirmToast = vi.fn();
const showToast = vi.fn();
vi.mock('../api.js', () => ({ api: { get, post, delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showConfirmToast, showDangerConfirm, showToast }));

const dlg = await import('../components/management/boot-copies.js');

const sam = { path: '/mnt/storage/homes/sam', person: 'sam' };
const env = (holds) => ({
  root_fs: 'btrfs',
  supports_boot_envs: true,
  menu_entries: true,
  snapshots: [{ name: '@kiboto-pre-rollback-1', kind: 'rollback', made_at: 1, holds }],
});

describe('Delete on a copy that holds private folders', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    showDangerConfirm.mockReset();
    document.body.innerHTML = '';
  });

  it('is refused before the server is asked, and says why', () => {
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env([{ ...sam, back: true }])));
    const del = document.querySelector('[data-hbe-delete]');
    expect(del?.hasAttribute('disabled')).toBe(true);
    expect(del?.getAttribute('title')).toContain('Bring its private folders back first');
    // the reason is text on the page too (a tooltip never shows on touch), and the button's description
    const why = document.querySelector('[data-hbe-delete-why]');
    expect(why?.textContent).toContain('Bring its private folders back first');
    expect(del?.getAttribute('aria-describedby')).toBe(why?.id);
    // the bring-back comes first
    const buttons = [...document.querySelectorAll('.hbe-copy button')];
    expect(buttons.indexOf(document.querySelector('[data-hbe-bring]'))).toBeLessThan(buttons.indexOf(del));
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env([{ ...sam, back: false }])));
    expect(document.querySelector('[data-hbe-delete]')?.getAttribute('title')).toContain('cannot come back');
    expect(document.querySelector('[data-hbe-delete-why]')?.textContent).toContain('cannot come back');
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env([])));
    expect(document.querySelector('[data-hbe-delete]')?.hasAttribute('disabled')).toBe(false);
    expect(document.querySelector('[data-hbe-delete]')?.hasAttribute('aria-describedby')).toBe(false);
    expect(document.querySelector('[data-hbe-delete-why]')).toBeNull();
  });

  it('a click on it asks nothing and sends nothing', async () => {
    get.mockResolvedValue(env([{ ...sam, back: true }]));
    document.body.innerHTML = '<div id="machine-boot-mount" hidden></div>';
    const box = /** @type {HTMLElement} */ (await dlg.renderBootCopies());
    expect(box.hidden).toBe(false);
    const del = box.querySelector('[data-hbe-delete]');
    del?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(post).not.toHaveBeenCalled();
  });
});

describe('the Make permanent confirmation', () => {
  it('names each person once, with the copy their folder is in', () => {
    const lines = dlg.folderLines({
      move: [
        { ...sam, from: '@rootfs' },
        { path: '/mnt/storage/homes/joe', person: 'joe', from: '@kiboto-pre-2.1.1-1' },
      ],
      stay: [
        { ...sam, from: '@kiboto-pre-2.1.1-1', why: 'same_place' },
        { path: '/mnt/storage/homes/ann', person: 'ann', from: '@rootfs', why: 'not_empty' },
        { path: '/mnt/storage/homes/ann', person: 'ann', from: '@kiboto-pre-2.1.1-1', why: 'same_place' },
        { path: '/srv/x', person: '', from: '@kiboto-pre-2.1.1-1', why: 'not_empty' },
      ],
    });
    expect(lines.move).toBe('sam (from the current system; the older one stays in this copy), joe (from this copy)');
    expect(lines.stay).toBe(
      'ann (in the current system, kept as a copy, and an older one in this copy), /srv/x (in this copy)'
    );
    expect(dlg.folderLines({ stay: [{ ...sam, from: '@rootfs' }] }).stay).toBe(
      'sam (in the current system, kept as a copy)'
    );
    expect(dlg.folderLines({ move: [{ ...sam, from: '@rootfs' }] }).move).toBe('sam (from the current system)');
    expect(dlg.folderLines(null)).toEqual({ move: '', stay: '' });
  });

  it('says an account made again since once, not as both gone and back', () => {
    const page = document.createElement('div');
    page.innerHTML = dlg.promoteConfirmHtml({
      accounts: { added: [], removed: [], remade: ['sam'], role: [], password: [] },
      folders: { move: [{ ...sam, from: '@rootfs' }], stay: [{ ...sam, from: '@kiboto-pre-x-1' }] },
    });
    const text = page.textContent || '';
    expect(text).toContain('Accounts deleted and made again since');
    expect(text).not.toContain('Accounts made since');
    expect(text).not.toContain('Accounts deleted since');
    expect(text.match(/sam/g)?.length).toBe(2); // the account line and the folder line
    expect(text).not.toContain('stay where they are');
  });

  it('asks without the bin icon', async () => {
    get.mockResolvedValue({ name: 'c', accounts: null, keys: [] });
    await dlg.confirmPromote('@kiboto-pre-x-1', vi.fn());
    expect(showConfirmToast.mock.calls.at(-1)[4]).toMatchObject({ allowHtml: true, icon: '📌', destructive: false });
    dlg.bringBack('@kiboto-pre-x-1', vi.fn());
    expect(showConfirmToast.mock.calls.at(-1)[4]).toMatchObject({ icon: '📂', destructive: false });
  });
});
