import { describe, it, expect, vi, afterEach } from 'vitest';
import { FileManagerWindow } from '../components/file-manager.js';
import { api } from '../api.js';

// jsdom has no layout: give the path bar a width and make each piece take 60px
function fakeExplorer(path, width) {
  const box = document.createElement('div');
  Object.defineProperty(box, 'clientWidth', { get: () => box._width ?? width });
  Object.defineProperty(box, 'scrollWidth', { get: () => box.children.length * 60 });
  document.body.appendChild(box);
  const pathInput = document.createElement('input');
  document.body.appendChild(pathInput);
  return { breadcrumbs: box, pathInput, currentPath: path, loadPath: vi.fn() };
}
const render = (fm) => FileManagerWindow.prototype.renderBreadcrumbs.call(fm);
const texts = (fm) => Array.from(fm.breadcrumbs.children).map((c) => c.textContent);

describe('File Explorer path bar', () => {
  const deep = '/mnt/user/vault/Movies/(500) Days of Summer (2009)';
  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('shows every folder as a button, with a › between two folders', () => {
    const fm = fakeExplorer(deep, 2000);
    render(fm);
    expect(texts(fm)).toEqual([
      '/',
      'mnt',
      '›',
      'user',
      '›',
      'vault',
      '›',
      'Movies',
      '›',
      '(500) Days of Summer (2009)',
    ]);
    expect([...fm.breadcrumbs.children].every((c) => c.tagName === 'BUTTON')).toBe(true);
    expect(fm.breadcrumbs.querySelector('.fm-breadcrumb-ellipsis')).toBeNull();
    const last = fm.breadcrumbs.lastElementChild;
    expect(last.getAttribute('aria-current')).toBe('location');
    fm.breadcrumbs.children[3].click(); // "user"
    expect(fm.loadPath).toHaveBeenCalledWith('/mnt/user');
  });

  it('shortens the folder name only when the folded path still does not fit, and lets it go again when it does', () => {
    const fm = fakeExplorer(deep, 4 * 60);
    render(fm);
    expect(texts(fm)).toEqual(['/', 'mnt', '›', 'user', '›', '…', '›', '(500) Days of Summer (2009)']);
    expect(fm.breadcrumbs.classList.contains('is-squeezed')).toBe(true);
    fm.breadcrumbs._width = 2000; // the window grows
    fm._fitBreadcrumbs();
    expect(fm.breadcrumbs.classList.contains('is-squeezed')).toBe(false);
    expect(fm.breadcrumbs.querySelector('.fm-breadcrumb-ellipsis')).toBeNull();
  });

  it('does not shorten the folder name when folding is enough', () => {
    const fm = fakeExplorer(deep, 8 * 60);
    render(fm);
    expect(fm.breadcrumbs.classList.contains('is-squeezed')).toBe(false);
  });

  it('folds only as many middle folders as needed, keeping the place under /mnt and the last', () => {
    const fm = fakeExplorer(deep, 8 * 60);
    render(fm);
    expect(texts(fm)).toEqual(['/', 'mnt', '›', 'user', '›', '…', '›', '(500) Days of Summer (2009)']);
    fm.breadcrumbs.querySelector('.fm-breadcrumb-ellipsis').click();
    const menu = document.getElementById('fm-crumb-menu');
    expect([...menu.querySelectorAll('.fm-crumb-item')].map((b) => b.textContent.trim())).toEqual([
      '📁vault',
      '📁Movies',
    ]);
    menu.querySelectorAll('.fm-crumb-item')[1].click();
    expect(fm.loadPath).toHaveBeenCalledWith('/mnt/user/vault/Movies');
    expect(document.getElementById('fm-crumb-menu')).toBeNull();
  });

  it('a pool’s folder keeps the pool’s name in sight', () => {
    const fm = fakeExplorer('/mnt/tank/vault/Media/Photos/Trip', 8 * 60);
    render(fm);
    expect(texts(fm).slice(0, 6)).toEqual(['/', 'mnt', '›', 'tank', '›', '…']);
  });

  it('outside /mnt only the first folder stays', () => {
    const fm = fakeExplorer('/boot/config/plugins/one/two', 8 * 60);
    render(fm);
    expect(texts(fm).slice(0, 4)).toEqual(['/', 'boot', '›', '…']);
  });

  it('does not fold before the bar has a size, and has no separator right after the root', () => {
    const fm = fakeExplorer(deep, 0);
    render(fm);
    expect(texts(fm).slice(0, 3)).toEqual(['/', 'mnt', '›']);
    expect(fm.breadcrumbs.querySelector('.fm-breadcrumb-ellipsis')).toBeNull();
  });

  it('a › opens the folders inside, read without waking a disk, and Esc closes it', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({
      dirs: [
        { name: '..', path: '/mnt', is_dir: true },
        { name: 'b', path: '/mnt/user/b', is_dir: true },
        { name: 'a', path: '/mnt/user/a', is_dir: true },
        { name: '.hidden', path: '/mnt/user/.hidden', is_dir: true },
        { name: 'file.txt', path: '/mnt/user/file.txt', is_dir: false },
      ],
    });
    const fm = fakeExplorer('/mnt/user/vault', 2000);
    render(fm);
    const sep = fm.breadcrumbs.children[4]; // the › after "user"
    expect(sep.getAttribute('aria-label')).toBe('Folders in user');
    sep.click();
    await vi.waitFor(() => expect(document.getElementById('fm-crumb-menu')).not.toBeNull());
    expect(get).toHaveBeenCalledWith('/api/browse?path=%2Fmnt%2Fuser&dirs_only=1', { _confirmRetry: true });
    const menu = document.getElementById('fm-crumb-menu');
    expect(menu.getAttribute('role')).toBe('menu');
    expect([...menu.querySelectorAll('.fm-crumb-item-name')].map((n) => n.textContent)).toEqual(['a', 'b']);
    expect(sep.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement).toBe(menu.querySelector('.fm-crumb-item'));
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.getElementById('fm-crumb-menu')).toBeNull();
    expect(document.activeElement).toBe(sep);
    sep.click(); // a second › opens it again; a click on the same › while open closes it
    await vi.waitFor(() => expect(document.getElementById('fm-crumb-menu')).not.toBeNull());
    await sep.click();
    await vi.waitFor(() => expect(document.getElementById('fm-crumb-menu')).toBeNull());
  });

  it('a sleeping disk is named in the menu instead of being woken; an empty folder says so', async () => {
    const get = vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('asleep'), { status: 428 }));
    const fm = fakeExplorer('/mnt/disk1/vault', 2000);
    render(fm);
    fm.breadcrumbs.children[4].click();
    await vi.waitFor(() => expect(document.getElementById('fm-crumb-menu')).not.toBeNull());
    expect(document.getElementById('fm-crumb-menu').textContent).toContain('Its disk is asleep');
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(document.getElementById('fm-crumb-menu')).toBeNull();
    get.mockResolvedValue({ dirs: [] });
    fm.breadcrumbs.children[4].click();
    await vi.waitFor(() =>
      expect(document.getElementById('fm-crumb-menu')?.textContent).toContain('No folders inside')
    );
    get.mockRejectedValue(Object.assign(new Error('no'), { status: 403 }));
    window.dispatchEvent(new Event('resize'));
    fm.breadcrumbs.children[2].click();
    await vi.waitFor(() =>
      expect(document.getElementById('fm-crumb-menu')?.textContent).toContain("Couldn't read this folder")
    );
  });

  it('above the server’s folders a › is a plain mark, not a menu that would be refused', () => {
    window._fmRoots = ['/mnt/user'];
    const fm = fakeExplorer('/mnt/user/vault', 2000);
    render(fm);
    const seps = [...fm.breadcrumbs.querySelectorAll('.fm-crumb-sep')];
    expect(seps.map((s) => s.tagName)).toEqual(['SPAN', 'BUTTON']); // after "mnt" a mark, after "user" a menu
    fm.breadcrumbs.children[0].click(); // "/" is not shown by this server: its main folder opens
    expect(fm.loadPath).toHaveBeenCalledWith('/mnt/user');
    delete window._fmRoots;
  });

  it('a click on the empty part of the bar is for typing a path, a click on the last folder too', () => {
    const fm = fakeExplorer(deep, 2000);
    render(fm);
    fm.breadcrumbs.lastElementChild.click();
    expect(document.activeElement).toBe(fm.pathInput);
    expect(fm.loadPath).not.toHaveBeenCalled();
  });

  it('a drop on a folder of the path goes to that folder', () => {
    const fm = fakeExplorer(deep, 2000);
    fm.dropOnto = vi.fn();
    render(fm);
    const crumb = fm.breadcrumbs.children[3];
    const over = new Event('dragover', { bubbles: true, cancelable: true });
    crumb.dispatchEvent(over);
    expect(crumb.classList.contains('fm-crumb-drop-hover')).toBe(true);
    crumb.dispatchEvent(new Event('dragleave'));
    expect(crumb.classList.contains('fm-crumb-drop-hover')).toBe(false);
    crumb.dispatchEvent(new Event('drop', { bubbles: true, cancelable: true }));
    expect(fm.dropOnto).toHaveBeenCalledWith(expect.anything(), '/mnt/user');
  });
});
