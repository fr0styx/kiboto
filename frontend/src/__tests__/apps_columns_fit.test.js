import { describe, it, expect, afterEach, vi } from 'vitest';
import { readStyleCss } from './helpers/read-style-css.js';
import { fitAppsColumns } from '../components/apps-columns-fit.js';
import { setLanguage } from '../i18n.js';

const TABLE = `<style>#containers-manager-window td { padding: 0 4px; }</style><div id="containers-manager-window"><table class="docker-table"><thead><tr>
  <th data-sort-col="name"></th><th class="cw-th-open"></th><th class="cwm-x-3">Actions</th></tr></thead>
  <tbody id="cw-docker-containers-tbody"></tbody></table></div>`;

/** Lays the page out as a browser would: the header drawn, each button as wide as its label. */
function drawn(widthOf) {
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(132);
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function () {
    return /** @type {DOMRect} */ ({ width: widthOf(this), height: 28, top: 0, left: 0, right: 0, bottom: 0 });
  });
}

afterEach(async () => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
  await setLanguage('en');
});

describe('the Apps list fits its button columns to the language', () => {
  it('makes the actions column as wide as its widest button with the menu, and Open as wide as Open', () => {
    document.body.innerHTML = TABLE;
    const seen = [];
    drawn((el) => {
      if (el.classList.contains('docker-actions-btn-group')) {
        const label = el.querySelector('.cw-main-label').textContent;
        seen.push(label);
        return label.length * 8 + 50;
      }
      return el.classList.contains('cw-open-btn') ? 61 : 0;
    });
    const table = document.querySelector('table');
    expect(fitAppsColumns(table)).toBe(true);
    expect(seen).toEqual(['Resume', 'Stop', 'Restart', 'Start']); // every button a row can show
    expect(table.style.getPropertyValue('--cw-act-w')).toBe(`${7 * 8 + 50 + 8 + 2}px`); // the cell's padding and a pixel each side
    expect(table.style.getPropertyValue('--cw-open-w')).toBe('71px');
    expect(table.querySelector('tfoot')).toBeNull(); // the measuring row is gone again
  });

  it('measures once per language, and again in German, where the words are longer', async () => {
    document.body.innerHTML = TABLE;
    drawn((el) =>
      el.classList.contains('docker-actions-btn-group')
        ? el.querySelector('.cw-main-label').textContent.length * 8 + 50
        : 0
    );
    const table = document.querySelector('table');
    fitAppsColumns(table);
    const english = table.style.getPropertyValue('--cw-act-w');
    table.style.setProperty('--cw-act-w', 'kept');
    expect(fitAppsColumns(table)).toBe(true);
    expect(table.style.getPropertyValue('--cw-act-w')).toBe('kept'); // not measured twice
    await setLanguage('de');
    fitAppsColumns(table);
    const german = table.style.getPropertyValue('--cw-act-w');
    expect(parseInt(german, 10)).toBeGreaterThan(parseInt(english, 10)); // "Neu starten", "Fortsetzen"
  });

  it('waits while the header is not drawn (a hidden window, the phone cards)', () => {
    document.body.innerHTML = TABLE;
    const table = document.querySelector('table');
    expect(fitAppsColumns(table)).toBe(false); // no layout: nothing measured, nothing set
    expect(table.style.getPropertyValue('--cw-act-w')).toBe('');
    expect(fitAppsColumns(null)).toBe(false);
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(132);
    expect(fitAppsColumns(table)).toBe(false); // drawn, but the buttons measured nothing
    expect(table.dataset.colsFitFor).toBeUndefined();
  });

  it('the sheet takes the measured widths, with the old ones until then', () => {
    const css = readStyleCss();
    expect(css).toContain('th.cwm-x-3 { width: var(--cw-act-w, 132px); }');
    expect(css).toContain('th.cw-th-open { width: var(--cw-open-w, 72px); }');
  });
});
