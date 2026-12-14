// 13 Dec: the filter chips scrolled sideways with no scrollbar, so in a narrow window a mouse could
// not reach the last chips ("In: Media" was cut off). The row wraps onto a second line instead.
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const BOARD = readFileSync(path.resolve(__dirname, '../styles/27-file-explorer-board.css'), 'utf8');

describe('the Files filter chips in a narrow window', () => {
  it('wrap onto another line instead of scrolling out of sight', () => {
    expect(BOARD).toMatch(/\.fm-subbar > \.fm-find-row:not\(\[hidden\]\) \{ display: flex; flex-wrap: wrap;/);
    const row = BOARD.match(/\.fm-subbar > \.fm-find-row \{[^}]*\}/)?.[0] || '';
    expect(row).not.toMatch(/overflow-x: auto|scrollbar-width: none/);
    expect(row).toMatch(/min-height: 48px/);
  });

  it('let the row grow, and keep a selection from moving what is under it', () => {
    expect(BOARD).toMatch(/\.fm-subbar \{ position: relative; flex: 0 0 auto; min-height: 48px;/);
    expect(BOARD).not.toMatch(/\.fm-subbar \{[^}]*[^-]height: 48px;/);
    expect(BOARD).toMatch(/\.fm-subbar\.is-selecting > \.fm-find-row \{ visibility: hidden; \}/);
  });
});
