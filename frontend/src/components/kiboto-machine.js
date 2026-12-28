/**
 * The large machine on Kiboto's full-screen pages: a display with Kib's eyes over the drive tray (the
 * approved design's drawing). It shows only the drives this machine reports; a bay with none, or bays
 * that could not be read, are drawn plain. Its colours are styles/themes/full-page.css.
 */
import { api } from '../api.js';
import { formatBytes } from '../format.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';

const MAX_BAYS = 12; // more would be too narrow to draw
const PLAIN = Array.from({ length: 5 }, () => ({ kind: 'empty' }));

const EYES = {
  happy: '<path class="km-smile" d="M114 98q17-30 34 0M192 98q17-30 34 0"/>',
  unsure: '<rect x="118" y="76" width="26" height="34" rx="13"/><rect x="196" y="86" width="26" height="14" rx="7"/>',
  sleep: '<path class="km-asleep" d="M116 94h30M194 94h30"/>',
};

/** The bays to draw from GET /api/chassis/config: a drive's size, the system disk, or an empty bay. */
export function baysFrom(config) {
  const bays = (config?.bays || []).map((b) =>
    b.disk
      ? {
          kind: 'drive',
          text: Number(b.disk.size_bytes) > 0 ? formatBytes(b.disk.size_bytes, { si: true, decimals: 0 }) : '',
        }
      : { kind: 'empty', text: t('rpage.bay_free', 'Free') }
  );
  if ((config?.nvme_slots || []).some((s) => s.disk?.role === 'os')) bays.push({ kind: 'system', text: 'Kiboto' });
  return bays.length && bays.length <= MAX_BAYS ? bays : PLAIN;
}

/** Reads the bays, for a page that may not wait long: plain ones when there is no answer in time. */
export async function readMachineBays(waitMs = 1500) {
  const late = new Promise((resolve) => setTimeout(() => resolve(null), waitMs));
  return baysFrom(await Promise.race([api.get('/api/chassis/config').catch(() => null), late]));
}

function bayMarkup({ kind, text = '' }, i, n) {
  const gap = 8;
  const w = (272 - gap * (n - 1)) / n;
  const x = 34 + i * (w + gap);
  const mid = x + w / 2;
  // from six bays on, "8 TB" is wider than its bay: the number and the unit stand on two lines
  const split = n > 5 ? text.split(/\s+/) : [text];
  const size = n > 8 ? 9 : n > 5 ? 11 : 14;
  // a word that would touch the sides of a narrow bay ("Libre", "Kiboto") is left out: the bay's look says it
  const fits = n <= 5 || Math.max(...split.map((p) => p.length)) * size * 0.56 <= w - 4;
  const parts = fits ? split : [];
  const words = parts
    .map((p, k) => `<tspan x="${mid}" y="${246 + (k - (parts.length - 1) / 2) * (size + 2)}">${escapeHtml(p)}</tspan>`)
    .join('');
  return `<g class="km-bay is-${kind}"><rect x="${x}" y="196" width="${w}" height="92" rx="7"/>${
    kind === 'empty'
      ? ''
      : `<rect class="km-lip" x="${x + Math.min(7, w / 5)}" y="204" width="${w - 2 * Math.min(7, w / 5)}" height="5" rx="2.5"/><circle cx="${mid}" cy="276" r="3.4"/>`
  }${text && fits ? `<text font-size="${size}">${words}</text>` : ''}</g>`;
}

/**
 * The machine as markup.
 * @param {'happy' | 'unsure' | 'sleep'} mood Kib's eyes on the display
 * @param {{ kind: string, text?: string }[]} bays from readMachineBays()
 * @param {'wait' | 'ok' | 'off'} light the light on its front
 */
export function machinePicture(mood, bays = PLAIN, light = 'wait') {
  return `<svg class="km" viewBox="0 0 340 318" aria-hidden="true" focusable="false">
    <ellipse class="km-shadow" cx="170" cy="306" rx="140" ry="9"/>
    <path class="km-top" d="M46 8H294A40 40 0 0 1 334 48V166A8 8 0 0 1 326 174H14A8 8 0 0 1 6 166V48A40 40 0 0 1 46 8Z"/>
    <path class="km-tray" d="M14 182H326A8 8 0 0 1 334 190V262A40 40 0 0 1 294 302H46A40 40 0 0 1 6 262V190A8 8 0 0 1 14 182Z"/>
    <path class="km-shine" d="M46 8H294A40 40 0 0 1 332 36Q330 18 294 15H46Q10 18 8 36A40 40 0 0 1 46 8Z"/>
    <rect class="km-screen" x="42" y="38" width="256" height="106" rx="26"/>
    <g class="km-eyes">${EYES[mood]}</g>
    ${bays.map((b, i) => bayMarkup(b, i, bays.length)).join('')}
    <circle class="km-light is-${light}" cx="311" cy="160" r="5"/></svg>`;
}
