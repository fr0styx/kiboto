import { describe, it, expect, vi } from 'vitest';
import { FmContextMenu } from '../components/file-manager-helpers.js';
import { fillDetails, detailsTarget } from '../components/fm-details.js';
import { api } from '../api.js';

function windowWith(item) {
  return {
    selectedPaths: new Set([item.path]),
    fileList: [item],
    currentPath: '/mnt/user',
    currentSortBy: 'name',
    currentSortDir: 'asc',
    openDetails: vi.fn(),
  };
}

describe('Get info (folder size and how many items)', () => {
  it('is in the menu for one item and opens the details', () => {
    const fm = windowWith({ name: 'Photos', path: '/mnt/user/Photos', is_dir: true });
    const menu = new FmContextMenu(fm);
    menu.show(new MouseEvent('contextmenu', { clientX: 1, clientY: 1 }), fm.fileList[0]);
    expect(document.querySelector('#fm-context-menu [data-act="info"]').textContent).toContain('Details');
    menu.hide();
    menu.targetItem = fm.fileList[0];
    menu.handleAction('info');
    expect(fm.openDetails).toHaveBeenCalledWith(fm.fileList[0]);
  });

  it('counts a folder at once, on awake drives only', async () => {
    const path = '/mnt/user/Photos';
    const post = vi.spyOn(api, 'post').mockResolvedValue({ sizes: { [path]: { state: 'ok', bytes: 2048, items: 4 } } });
    vi.spyOn(api, 'get').mockResolvedValue({});
    const fm = windowWith({ name: 'Photos', path, is_dir: true, mtime: 1 });
    const box = document.createElement('div');
    document.body.append(box);
    fillDetails(box, fm, detailsTarget(fm));
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/fs/folder-sizes', { paths: [path] }));
    await vi.waitFor(() => expect(box.textContent).toContain('2 KB · 4 items'));
    expect(post).not.toHaveBeenCalledWith('/api/fs/folder-size', expect.anything()); // the old count could wake a drive
    post.mockRestore();
  });

  it('a sleeping drive is never woken: it says so, with no button that would wake it', async () => {
    const path = '/mnt/user/Old';
    const post = vi.spyOn(api, 'post').mockResolvedValue({ sizes: { [path]: { state: 'asleep' } } });
    vi.spyOn(api, 'get').mockResolvedValue({});
    const fm = windowWith({ name: 'Old', path, is_dir: true });
    const box = document.createElement('div');
    document.body.append(box);
    fillDetails(box, fm, detailsTarget(fm));
    await vi.waitFor(() => expect(box.textContent).toContain("Its disk is asleep, so it wasn't counted."));
    expect([...box.querySelectorAll('button')].some((b) => /wake/i.test(b.textContent))).toBe(false);
    post.mockRestore();
  });
});
