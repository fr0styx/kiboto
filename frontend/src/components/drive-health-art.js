/**
 * Drive Health, the drawn NAS front (boards DrivesFront, DrivesFrontPhone): the drawing parts, once.
 *
 * Every part is an SVG <symbol> in one hidden <svg> per window (DEFS, drawn by drive-health.js); a
 * drive's picture is a <use> of it, never a copy. The colours are CSS variables set in
 * drive-health-lazy.css from the theme's tokens, so the drawing follows every theme, light and dark:
 * the theme's surfaces give the case, the sleds and the slots, the status tokens give the lights.
 * The state of one drive is a class on its button (st-ok, st-watch, st-soon, st-sleep, st-cant),
 * which sets --led, --led-ring, --glow, --shine, --moon and --dim; the symbols read them through
 * the <use>. The words are HTML on top (drive-health-home.js), never SVG text.
 */
import { raw } from '../html.js';

// the gradients read the drawing colours where the hidden <svg> sits: inside the window
const STOPS = (id, a, b, x2 = 0) =>
  `<linearGradient id="dhf-g-${id}" x1="0" y1="0" x2="${x2}" y2="1"><stop offset="0" class="dhf-s-${a}"/><stop offset="1" class="dhf-s-${b}"/></linearGradient>`;

const LENS = `<symbol id="dhf-lens" viewBox="0 0 20 12" overflow="visible">
<rect x="1" y="1" width="18" height="10" rx="5" filter="url(#dhf-f-glow)" class="dhf-glow"/>
<rect x="2" y="2.5" width="16" height="7" rx="3.5" stroke-width="1.4" class="dhf-led"/>
<rect x="4.5" y="3.6" width="6" height="1.8" rx=".9" class="dhf-shine"/></symbol>`;

const MOON_PATH = 'M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z';

// a 3.5" sled seen from the front, 140 x 210: recess, face, grooves, vents, grip, dim layer, moon, light
const SLED = `<symbol id="dhf-sled" viewBox="0 0 140 210">
<rect width="140" height="210" rx="10" class="dhf-rc"/>
<rect x="4" y="4" width="132" height="202" rx="8" fill="url(#dhf-g-face)" class="dhf-ed"/>
<rect x="8" y="5" width="124" height="1.3" rx=".65" class="dhf-sh"/>
<rect x="9" y="30" width="1.6" height="132" rx=".8" class="dhf-gr"/><rect x="129.4" y="30" width="1.6" height="132" rx=".8" class="dhf-gr"/>
<rect x="14" y="34" width="112" height="30" rx="5" class="dhf-vb"/><rect x="18" y="37" width="104" height="24" fill="url(#dhf-p-vent)"/>
<rect x="12" y="166" width="116" height="34" rx="9" fill="url(#dhf-g-grip)" class="dhf-ed"/>
<rect x="14" y="167" width="112" height="1" rx=".5" class="dhf-sh"/>
<rect x="30" y="175" width="80" height="16" rx="8" class="dhf-gi"/>
<path d="M42 179.5v7M50 179.5v7M58 179.5v7M66 179.5v7M74 179.5v7M82 179.5v7M90 179.5v7M98 179.5v7" class="dhf-ri"/>
<circle cx="20.5" cy="183" r="3.2" class="dhf-gi"/>
<rect x="4" y="4" width="132" height="202" rx="8" class="dhf-dim"/>
<use href="#dhf-moon" x="99" y="12.5" width="10" height="10" class="dhf-moonmark"/>
<use href="#dhf-lens" x="110" y="11.5" width="20" height="12"/></symbol>`;

// the phone's small sled, 54 x 100
const MINI = `<symbol id="dhf-mini" viewBox="0 0 54 100">
<rect width="54" height="100" rx="7" class="dhf-rc"/>
<rect x="2" y="2" width="50" height="96" rx="5.5" fill="url(#dhf-g-face)" class="dhf-ed"/>
<rect x="5" y="2.8" width="44" height="1" rx=".5" class="dhf-sh"/>
<rect x="6" y="19" width="42" height="12" rx="3" class="dhf-vb"/><rect x="8" y="20" width="38" height="10" fill="url(#dhf-p-vmini)"/>
<rect x="6" y="81" width="42" height="14" rx="5" fill="url(#dhf-g-grip)" class="dhf-ed"/>
<rect x="14" y="85" width="26" height="6" rx="3" class="dhf-gi"/>
<rect x="2" y="2" width="50" height="96" rx="5.5" class="dhf-dim"/>
<use href="#dhf-moon" x="26" y="5.5" width="8" height="8" class="dhf-moonmark"/>
<use href="#dhf-lens" x="35" y="4.5" width="15" height="9"/></symbol>`;

// an empty bay: the open slot, its guide rails and the connector at the back (large, then small)
const EMPTY = `<symbol id="dhf-empty" viewBox="0 0 140 210">
<rect width="140" height="210" rx="10" fill="url(#dhf-g-depth)"/>
<rect x=".5" y=".5" width="139" height="209" rx="9.5" class="dhf-rim"/>
<path d="M9.5 14v182M130.5 14v182" class="dhf-rail"/>
<path d="M7 49h5M7 105h5M7 161h5M128 49h5M128 105h5M128 161h5" class="dhf-notch"/>
<rect x="38" y="176" width="40" height="8" rx="1.5" class="dhf-port"/><rect x="82" y="176" width="20" height="8" rx="1.5" class="dhf-port"/>
<path d="M42 180h32M86 180h12" class="dhf-pin"/></symbol>
<symbol id="dhf-empty-mini" viewBox="0 0 54 100">
<rect width="54" height="100" rx="7" fill="url(#dhf-g-depth)"/>
<rect x=".5" y=".5" width="53" height="99" rx="6.5" class="dhf-rim"/>
<path d="M5.5 18v76M48.5 18v76" class="dhf-rail dhf-thin"/>
<rect x="14" y="86" width="16" height="4" rx="1" class="dhf-port"/><rect x="32" y="86" width="8" height="4" rx="1" class="dhf-port"/></symbol>`;

// an M.2 2280 stick in its socket, 172 x 44: board, key notch, gold fingers, controller, two NAND
// chips, a few parts and the standoff screw; and the heat a hot stick gives off (drawn over it)
const M2 = `<symbol id="dhf-m2" viewBox="0 0 172 44">
<path d="M10 2H160V17A5 5 0 0 0 160 27V42H10Z" fill="url(#dhf-g-pcb)" class="dhf-pcb"/>
<path d="M12 3.2H158" class="dhf-trace"/>
<path d="M12 5.75h5M12 8.35h5M12 10.95h5M12 13.55h5M12 16.15h5M12 18.75h5M12 21.35h5M12 23.95h5M12 26.55h5M12 35.15h5M12 37.75h5" class="dhf-gold"/>
<rect x="9" y="29" width="9" height="3.6" rx=".6" class="dhf-key"/>
<rect x="0" y="4" width="12" height="36" rx="2" class="dhf-cn"/>
<rect x="24" y="11" width="22" height="22" rx="1.6" fill="url(#dhf-g-chip)" class="dhf-chip"/>
<rect x="54" y="7" width="40" height="30" rx="1.6" fill="url(#dhf-g-chip)" class="dhf-chip"/>
<rect x="100" y="7" width="40" height="30" rx="1.6" fill="url(#dhf-g-chip)" class="dhf-chip"/>
<path d="M48.5 9.9h3M48.5 31.9h3M95.5 9.9h3M95.5 33.9h3M145 9.9h3" class="dhf-smd"/>
<circle cx="160" cy="22" r="4.2" class="dhf-screw"/><path d="M157.6 22h4.8" class="dhf-slot"/></symbol>
<symbol id="dhf-heat" viewBox="0 -8 172 52" overflow="visible">
<rect x="8" y="0" width="156" height="44" rx="5" filter="url(#dhf-f-glow)" class="dhf-halo"/>
<path d="M29 0q-2.2-2 0-4t0-4M35 0q-2.2-2 0-4t0-4M41 0q-2.2-2 0-4t0-4" class="dhf-wisp"/></symbol>`;

// a portable USB disk, 64 x 84, its light at the bottom; and the cable to the NAS's USB-A port
const USB = `<symbol id="dhf-usb" viewBox="0 0 64 84">
<rect x="24" y="2" width="16" height="7" rx="1.6" class="dhf-cn"/>
<rect x="2" y="7" width="60" height="75" rx="10" fill="url(#dhf-g-usb)" class="dhf-ucase"/>
<path d="M32 58V28M32 49l-7-6v-4M32 45l7-6v-3" class="dhf-logo"/>
<path d="M28.6 30.5L32 25l3.4 5.5z" class="dhf-logo-f"/><circle cx="25" cy="37.4" r="2.2" class="dhf-logo-f"/>
<rect x="37.4" y="33" width="3.4" height="3.4" class="dhf-logo-f"/><circle cx="32" cy="59.5" r="2.6" class="dhf-logo-f"/>
<use href="#dhf-lens" x="22" y="68" width="20" height="12"/></symbol>
<symbol id="dhf-cable" viewBox="0 0 78 96" overflow="visible">
<rect x="0" y="2" width="22" height="12" rx="2" class="dhf-cn dhf-ed"/>
<rect x="3" y="6" width="16" height="3.4" rx=".8" class="dhf-metal dhf-half"/>
<rect x="20" y="4" width="9" height="8" rx="1" class="dhf-metal"/>
<rect x="28" y="3" width="10" height="10" rx="2.5" class="dhf-plug"/>
<path d="M38 8C52 8 46 14 46 22" class="dhf-wire"/>
<use href="#dhf-usb" x="14" y="16" width="64" height="80"/></symbol>`;

// the verdict icons beside the words (check, eye, triangle, moon, question mark) and the thermometer
const ICON = (id, d) => `<symbol id="dhf-i-${id}" viewBox="0 0 24 24">${d}</symbol>`;
const ICONS = [
  ICON('ok', '<path d="M5 12l5 5 9-10"/>'),
  ICON('watch', '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),
  ICON('soon', '<path d="M12 3l10 18H2zM12 10v4M12 17v.5"/>'),
  ICON('sleep', `<path d="${MOON_PATH}"/>`),
  ICON(
    'cant',
    '<circle cx="12" cy="12" r="9"/><path d="M9.6 9.4a2.5 2.5 0 1 1 3.4 2.4c-.6.3-1 .8-1 1.4v.6M12 17v.4"/>'
  ),
  ICON('temp', '<path d="M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0z"/>'),
].join('');

/** The hidden <svg> with every part, once per window. */
export const DEFS = raw(
  `<svg class="dhf-defs" width="0" height="0" aria-hidden="true" focusable="false"><defs>
${STOPS('face', 'sh', 'sl')}${STOPS('grip', 'sl', 'gl')}${STOPS('depth', 'rc', 'rl')}${STOPS('pcb', 'ph', 'pl')}${STOPS('chip', 'ch', 'cl')}${STOPS('usb', 'uh', 'ul', 1)}
<pattern id="dhf-p-vent" patternUnits="userSpaceOnUse" x="18" y="37" width="8" height="6"><rect x="1" y="1" width="6" height="3" rx="1.5" class="dhf-hole"/><rect x="1.6" y="4.3" width="4.8" height=".7" rx=".35" class="dhf-sh"/></pattern>
<pattern id="dhf-p-vmini" patternUnits="userSpaceOnUse" x="8" y="20" width="5" height="4"><rect x=".6" y=".6" width="3.8" height="2" rx="1" class="dhf-hole"/></pattern>
<filter id="dhf-f-glow" x="-1" y="-1" width="3" height="3"><feGaussianBlur stdDeviation="2.4"/></filter>
<symbol id="dhf-moon" viewBox="0 0 24 24"><path d="${MOON_PATH}" class="dhf-mc"/></symbol>
${LENS}${SLED}${MINI}${EMPTY}${M2}${USB}${ICONS}</defs></svg>`
);

/** One part as a picture: `<svg><use></svg>`, hidden from screen readers (the button says it all). */
export const art = (cls, id, box) =>
  raw(`<svg class="${cls}" viewBox="${box}" aria-hidden="true" focusable="false"><use href="#dhf-${id}"/></svg>`);

/** The status light alone (legend, M.2 label, USB line). */
export const lens = () => art('dhf-lens', 'lens', '0 0 20 12');

/** An icon from the set: ok, watch, soon, sleep, cant, temp. */
export const icon = (id) => art('dhf-ic', `i-${id}`, '0 0 24 24');

/** The moon beside a sleeping drive's light in the legend. */
export const moon = () => art('dhf-moonic', 'moon', '0 0 24 24');

/** An M.2 stick; a hot one with its halo and heat over the controller. */
export const stick = (hot) =>
  raw(
    `<svg class="dhf-m2" viewBox="0 -8 172 52" aria-hidden="true" focusable="false">${hot ? '<use href="#dhf-heat"/>' : ''}<use href="#dhf-m2" width="172" height="44"/></svg>`
  );

/** The drive's state as the drawing's class: one map from the verdict look (drive-health-home.js look()). */
export const STATE = {
  'is-ok': 'st-ok',
  'is-watch': 'st-watch',
  'is-soon': 'st-soon',
  'is-now': 'st-soon',
  'is-asleep': 'st-sleep',
  'is-unknown': 'st-cant',
};

/** The icon beside a verdict word, by the drawing's state. */
export const VERDICT_ICON = {
  'st-ok': 'ok',
  'st-watch': 'watch',
  'st-soon': 'soon',
  'st-sleep': 'sleep',
  'st-cant': 'cant',
};
