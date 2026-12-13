/** filesui-c: Files on a phone — Home's Pinned row scrolls sideways with its cue, Recent says what and
 *  when, and selecting puts a two-line bar at the bottom with 44 px targets. */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect } from 'vitest';
import { homeHtml } from '../components/fm-home.js';

const now = Date.now() / 1000;

describe('Files on a phone (filesui-c)', () => {
  it('Recent says when and in which folder, from memory (filescv-a: the boards; what was done is its title)', () => {
    document.body.classList.add('phone-shell');
    const box = document.createElement('div');
    box.innerHTML = homeHtml({
      places: null,
      pinned: [{ name: 'Holidays', path: '/mnt/user/Holidays' }],
      recent: [{ name: 'notes.txt', path: '/mnt/user/notes.txt', is_dir: false, mtime: now - 20, _recent: 'opened' }],
    });
    expect(box.querySelector('.fm-home-recent .fm-home-sub').textContent).toBe('Just now · user');
    expect(box.querySelector('.fm-home-recent .fm-home-tile').getAttribute('title')).toBe('Opened');
    expect(box.querySelector('.fm-home-recent .fm-home-title-note').textContent).toBe('From memory · wakes no drive');
    expect(box.querySelector('.fm-home-pinned .fm-home-row .fm-home-tile').textContent).toContain('Holidays');
    expect(box.querySelectorAll('.fm-home-title')[1].textContent).toBe('Recent'); // the heading is the name only
    document.body.classList.remove('phone-shell');
  });

  it('the phone rules give Pinned its sideways row and the selection bar 44 px targets (filescv-a: its actions in one row at the bottom)', () => {
    const css = fs.readFileSync(path.join(process.cwd(), 'frontend/src/styles/26-file-explorer-folder.css'), 'utf8');
    const phone = css.slice(css.indexOf('/* filesui-c: Home'));
    expect(phone).toMatch(/body\.phone-shell \.fm-home-pinned \.fm-home-row \{[^}]*overflow-x: auto/);
    const board = fs.readFileSync(path.join(process.cwd(), 'frontend/src/styles/27-file-explorer-board.css'), 'utf8');
    expect(board).toMatch(/body\.phone-shell \.fm-selection-bar \.fm-sel-clear \{[^}]*width: 44px/);
    expect(board).toMatch(/body\.phone-shell \.fm-sel-acts > \.fm-sel-btn \{[^}]*min-height: 52px/);
    expect(board).toMatch(/body\.phone-shell \.fm-sel-acts \.fm-sel-label \{[^}]*display: block/);
  });
});
