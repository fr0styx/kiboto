import { describe, it, expect, vi, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { FileManagerWindow } from '../components/file-manager.js';

afterEach(() => vi.restoreAllMocks());

const P = FileManagerWindow.prototype;
const fake = (extra = {}) => ({
  list: document.createElement('div'),
  viewport: document.createElement('div'),
  spacer: document.createElement('div'),
  pathInput: document.createElement('input'),
  loadPath: vi.fn(),
  pane: { resetSelection: vi.fn() },
  updateSelectionToolbar: vi.fn(),
  ...extra,
});

/** The banner's parts, in the order they show: icon, sentence, buttons. */
function parts(list) {
  const row = list.querySelector('[role="row"]');
  const banner = row?.querySelector('.fm-banner');
  return {
    row,
    banner,
    order: banner ? [...banner.children].map((el) => el.className) : [],
    text: banner?.querySelector('.fm-banner-text')?.textContent,
    buttons: banner ? [...banner.querySelectorAll('.fm-banner-actions button')] : [],
  };
}

describe('A folder not opened is a warning banner across the file area', () => {
  it('asleep: icon, the sentence, then "Wake it and open" at the end, over every column', () => {
    const fm = fake({ currentPath: '/mnt/user/Photos' });
    P.showAsleep.call(fm, '/mnt/user/Films', true, false);
    const { row, banner, order, text, buttons } = parts(fm.list);
    expect(row.classList.contains('fm-msg-row')).toBe(true); // the icon view gives it every column
    expect(banner.classList.contains('fm-asleep')).toBe(true);
    expect(banner.getAttribute('role')).toBe('status');
    expect(order).toEqual(['fm-banner-icon', 'fm-banner-text', 'fm-banner-actions']);
    expect(banner.querySelector('.fm-banner-icon').getAttribute('aria-hidden')).toBe('true');
    expect(text).toBe("This folder's disk is asleep, so it wasn't opened.");
    expect(buttons.map((b) => b.textContent)).toEqual(['Wake it and open']);
    buttons[0].click();
    expect(fm.loadPath).toHaveBeenCalledWith('/mnt/user/Films', true, false);
    expect(fm.pathInput.value).toBe('/mnt/user/Films');
  });

  it('load failed: the same banner, as an alert, with Try again and Back at the end', () => {
    const fm = fake({ currentPath: '/mnt/user/Photos' });
    P.showLoadFailed.call(fm, '/mnt/user/Gone', 'It is not there any more.');
    const { row, banner, order, text, buttons } = parts(fm.list);
    expect(row.classList.contains('fm-msg-row')).toBe(true);
    expect(banner.classList.contains('fm-load-failed')).toBe(true);
    expect(banner.getAttribute('role')).toBe('alert');
    expect(order).toEqual(['fm-banner-icon', 'fm-banner-text', 'fm-banner-actions']);
    expect(text).toBe("This folder couldn't be opened: It is not there any more.");
    expect(buttons.map((b) => b.textContent)).toEqual(['Try again', 'Back to Photos']);
  });

  it('the stylesheet spans the row over the icon grid and colours it as a warning', () => {
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/49-file-explorer-layout.css'), 'utf8');
    expect(css).toMatch(/\.fm-list > \.fm-msg-row \{ grid-column: 1 \/ -1; \}/);
    const banner = css.slice(css.indexOf('.fm-banner {'), css.indexOf('}', css.indexOf('.fm-banner {')));
    expect(banner).toContain('border: 1px solid var(--kb-text-warn)');
    expect(banner).toContain('var(--warn)');
    expect(banner).not.toContain('flex-direction: column'); // no narrow centred column again
  });
});
