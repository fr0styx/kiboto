import { describe, it, expect, vi, beforeEach } from 'vitest';
import { partBar } from '../components/fm-part-bar.js';

function explorer() {
  const windowEl = document.createElement('div');
  windowEl.innerHTML = '<div class="fm-header-row"><span class="col-mtime"></span></div>';
  document.body.append(windowEl);
  return { windowEl, colMtime: windowEl.querySelector('.col-mtime') };
}

const PART = { whole_folder: { path: '/mnt/user/vault/Photos/Trip', on: 'ark' } };

describe('a pool’s part of a shared folder', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('says only part of the folder is here and opens the whole folder', () => {
    const fm = explorer();
    const go = vi.fn();
    const bar = partBar(fm, PART, go);
    expect(bar.hidden).toBe(false);
    expect(bar.nextElementSibling.classList.contains('fm-header-row')).toBe(true);
    expect(bar.querySelector('.fm-part-note').textContent).toContain('ark');
    bar.querySelector('.fm-part-go').click();
    expect(go).toHaveBeenCalledWith('/mnt/user/vault/Photos/Trip');
  });

  it('is one bar, updated for the next folder and hidden for a whole one', () => {
    const fm = explorer();
    const go = vi.fn();
    partBar(fm, PART, go);
    partBar(fm, { whole_folder: { path: '/mnt/user/vault/Other', on: 'disk1' } }, go);
    expect(fm.windowEl.querySelectorAll('.fm-part-bar').length).toBe(1);
    fm.windowEl.querySelector('.fm-part-go').click();
    expect(go).toHaveBeenLastCalledWith('/mnt/user/vault/Other');
    expect(partBar(fm, { dirs: [] }, go)).toBeNull();
    expect(fm.windowEl.querySelector('.fm-part-bar').hidden).toBe(true);
  });

  it('draws nothing without a list header, or without a whole folder', () => {
    expect(partBar({ windowEl: document.createElement('div') }, PART, vi.fn())).toBeNull();
    expect(partBar(explorer(), null, vi.fn())).toBeNull();
    const fm = explorer();
    const bar = partBar(fm, { whole_folder: { path: '/mnt/user/x' } }, vi.fn());
    expect(bar.querySelector('.fm-part-note').textContent).not.toContain('{drive}');
  });
});
