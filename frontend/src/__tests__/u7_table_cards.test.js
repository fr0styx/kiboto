import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, beforeEach } from 'vitest';
import { labelCells, watchTableCardsIn, CARD_TABLES } from '../side-scroll.js';

const TABLE = `<div class="kb-datatable-wrap"><table class="kb-datatable">
  <thead><tr><th>Name</th><th> Size </th><th class="is-end">Actions</th></tr></thead>
  <tbody>
    <tr><td>media</td><td>2 TB</td><td><button>Open</button></td></tr>
    <tr><td colspan="3">Nothing here yet</td></tr>
  </tbody></table></div>`;
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('wide tables become cards on a phone (U7)', () => {
  beforeEach(() => {
    document.body.innerHTML = `<div id="win">${TABLE}</div>`;
  });

  it('heads each cell with its column and leaves a spanning cell alone', () => {
    const table = /** @type {HTMLTableElement} */ (document.querySelector('table'));
    expect(labelCells(table)).toBe(3);
    expect(table.hasAttribute('data-cards')).toBe(true);
    const cells = [...table.querySelectorAll('tbody td')].map((td) => td.getAttribute('data-label'));
    expect(cells).toEqual(['Name', 'Size', 'Actions', null]);
  });

  it('a table without headings is left as it is', () => {
    document.body.innerHTML = '<div class="kb-datatable-wrap"><table><tbody><tr><td>x</td></tr></tbody></table></div>';
    const table = /** @type {HTMLTableElement} */ (document.querySelector('table'));
    expect(labelCells(table)).toBe(0);
    expect(table.hasAttribute('data-cards')).toBe(false);
  });

  it('labels rows drawn later and headings that change language', async () => {
    const stop = watchTableCardsIn(document.getElementById('win'));
    const body = /** @type {HTMLElement} */ (document.querySelector('tbody'));
    body.insertAdjacentHTML('beforeend', '<tr><td>docs</td><td>1 GB</td><td></td></tr>');
    await flush();
    expect(body.lastElementChild?.firstElementChild?.getAttribute('data-label')).toBe('Name');
    /** @type {HTMLElement} */ (document.querySelector('th')).textContent = 'Nom';
    await flush();
    expect(body.firstElementChild?.firstElementChild?.getAttribute('data-label')).toBe('Nom');
    stop();
    body.insertAdjacentHTML('beforeend', '<tr><td>late</td></tr>');
    await flush();
    expect(body.lastElementChild?.firstElementChild?.hasAttribute('data-label')).toBe(false);
    expect(watchTableCardsIn(null)()).toBeUndefined();
  });

  it('covers the wide tables and has phone rules that show the headings', () => {
    expect(CARD_TABLES).toContain('.kb-datatable-wrap > table');
    expect(CARD_TABLES).toContain('.users-table-wrap > table');
    const css = fs.readFileSync(path.join(process.cwd(), 'frontend/src/styles/61-touch.css'), 'utf8');
    const phone = css.slice(css.indexOf('@media (max-width: 600px)', css.indexOf('U7')));
    expect(phone).toContain('table[data-cards] > thead { display: none; }');
    expect(phone).toContain('content: attr(data-label)');
  });
});
