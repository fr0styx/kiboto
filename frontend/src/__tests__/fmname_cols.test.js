// Files' list: the Name column keeps a readable width. At the default 1000 × 640 window with the
// details panel open the fixed columns (Who 130, Changed 128, Size 76, ··· 40) took all but 14 px of
// the list and no names showed. The other columns now give way first, by the list's own width.
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';

const BOARD = readFileSync(path.join(process.cwd(), 'frontend/src/styles/27-file-explorer-board.css'), 'utf8');

/** The body of `@container fmlist (max-width: Npx) { … }`, or '' when there is none. */
function block(max) {
  const m = BOARD.match(new RegExp(`@container fmlist \\(max-width: ${max}px\\) \\{([\\s\\S]*?)\\n\\}`));
  return m ? m[1] : '';
}
/** A `flex-basis` or `flex: 0 0 N` width from the board for one column. */
function basis(re) {
  const m = BOARD.match(re);
  return m ? Number(m[1]) : NaN;
}

describe('Files list columns (fmname-1)', () => {
  it('the list itself is the container the columns follow, not the window', () => {
    expect(BOARD).toMatch(/\.fm-main-pane \{ container-name: fmlist; \}/);
  });

  it('Name has a floor of about 140 px in the board list', () => {
    const m = BOARD.match(/\.fm-main-pane :is\(\.fm-header-row, \.fm-row\) \.fm-col-name \{ min-width: (\d+)px; \}/);
    expect(m).not.toBeNull();
    expect(Number(m?.[1])).toBeGreaterThanOrEqual(140);
  });

  it('Who goes first, then Changed gets shorter', () => {
    expect(block(600)).toMatch(/\.fm-col-who \{ display: none; \}/);
    expect(block(480)).toMatch(/\.fm-col-mtime \{ flex-basis: 92px; \}/);
    expect(block(480)).toMatch(
      /:is\(\.fm-col-mtime, \.fm-col-size, \.fm-col-type\) \{ flex-shrink: 1; min-width: 0; \}/
    );
  });

  it('at every list width from 430 px up, the columns that stay leave Name at least 140 px', () => {
    const check = 34; // the checkbox column (.fm-col-check)
    const more = 40; // the "···" column (49-file-explorer-layout.css)
    const pad = 2 * 12 + 2 * 8; // the list's and the row's side padding in the board
    const who = basis(/\.fm-col-who \{ order: 3; flex: 0 0 (\d+)px;/);
    const mtime = basis(/\.fm-row \.fm-col-mtime \{ order: 4; flex-basis: (\d+)px; \}/);
    const size = basis(/\.fm-row \.fm-col-size \{ order: 5; flex-basis: (\d+)px; \}/);
    const short = basis(/\.fm-col-mtime \{ flex-basis: (\d+)px; \}\n/);
    expect([who, mtime, size, short].every(Number.isFinite)).toBe(true);
    for (let w = 430; w <= 1400; w += 2) {
      const others = check + more + size + (w <= 600 ? 0 : who) + (w <= 480 ? short : mtime);
      expect(w - pad - others, `list ${w} px`).toBeGreaterThanOrEqual(140);
    }
  });

  it('the 1000 px window with the details panel (a 462 px list) shows names again', () => {
    // measured on the test server before the fix: list 462 px, Name 14 px
    const w = 462;
    const name = w - 40 - (34 + 40 + 76 + 92);
    expect(name).toBeGreaterThanOrEqual(140);
  });
});
