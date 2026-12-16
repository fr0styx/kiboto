/**
 * App Center's line icons (appcv-a): the sidebar's places, each catalog category, and the coloured
 * tile an app wears where the catalog's logo is not to hand (offline, or a logo that did not load).
 * Paths are drawn on a 24-unit grid with a 2-unit stroke; colours come from the sheet (tokens).
 */
import { html } from '../html.js';

/** The sidebar's own places. */
export const NAV_PATHS = {
  discover: 'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18z M15.5 8.5l-2 5-5 2 2-5z',
  installed: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  updates: 'M20 12a8 8 0 1 1-2.3-5.7 M20 4v5h-5',
  own: 'M7 3h10a4 4 0 0 1 4 4v10a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4V7a4 4 0 0 1 4-4z M12 8v8 M8 12h8',
  settings:
    'M12 9a3 3 0 1 0 0 6 3 3 0 1 0 0-6z M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-2.9 1.2V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-2.9-1.2l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1A1.7 1.7 0 0 0 3.1 14H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.2-2.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1A1.7 1.7 0 0 0 10 3.1V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 2.9 1.2l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.4 1.9 1.7 1.7 0 0 0 1.6 1h.1a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.6 1z',
  folder: 'M3 7h6l2 2h10v10H3z',
  pin: 'M9 4h6l-1 6 3 3H7l3-3z M12 13v7',
  plus: 'M12 5v14 M5 12h14',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 1 0 0-14z M20 20l-4-4',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M8.5 12l2.5 2.5 4.5-5',
  back: 'M15 18l-6-6 6-6',
  more: 'M5 12h.01 M12 12h.01 M19 12h.01',
  close: 'M6 6l12 12 M18 6L6 18',
  warn: 'M12 3l10 18H2z M12 10v4 M12 17h.01',
  check: 'M5 12l5 5 9-10',
  link: 'M7 17L17 7 M9 7h8v8',
  chevron: 'M9 6l6 6-6 6',
  chip: 'M7 7h10v10H7z M10 3v4 M14 3v4 M10 17v4 M14 17v4 M3 10h4 M3 14h4 M17 10h4 M17 14h4',
  globe: 'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18z M3 12h18 M12 3c3 3.5 3 14.5 0 18 M12 3c-3 3.5-3 14.5 0 18',
  plug: 'M9 3v5 M15 3v5 M6 8h12v3a6 6 0 0 1-12 0z M12 17v4',
  parts: 'M4 4h7v7H4z M13 13h7v7h-7z M13 7.5h3.5V11 M11 16.5H7.5V13',
};

/** Each catalog category's sign (catalog-view.js CATALOG_CATEGORIES). */
export const CAT_PATHS = {
  media: 'M3 5h18v14H3z M10 9l5 3-5 3z',
  photos: 'M4 8h3l2-3h6l2 3h3v11H4z M12 10a3 3 0 1 0 0 6 3 3 0 1 0 0-6',
  cloud: 'M7 18h10a4 4 0 0 0 .5-8 6 6 0 0 0-11.5 2A3 3 0 0 0 7 18z',
  productivity: 'M6 3h9l4 4v14H6z M14 3v5h5 M9 13h7 M9 17h7',
  automation: 'M3 11l9-7 9 7v9H3z M9 20v-6h6v6',
  network: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z',
  monitoring: 'M4 20V10 M10 20V4 M16 20v-7 M22 20H2',
  downloads: 'M12 4v11 M7 10l5 5 5-5 M5 20h14',
  dev: 'M8 9l-4 3 4 3 M16 9l4 3-4 3 M13 6l-2 12',
  ai: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z M19 16l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z',
  games: 'M6 9h12a3 3 0 0 1 3 3v3a2 2 0 0 1-4 1l-1-2H8l-1 2a2 2 0 0 1-4-1v-3a3 3 0 0 1 3-3z',
  utilities: 'M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.5-.5-.5-2.5z',
  other: 'M3 7l9-4 9 4v10l-9 4-9-4z M3 7l9 4 9-4 M12 11v10',
  picks: 'M12 3l2.6 5.6 6.1.7-4.5 4.2 1.2 6L12 16.6 6.6 19.5l1.2-6-4.5-4.2 6.1-.7z',
};

/** An inline line icon: `name` from NAV_PATHS, or a path of its own. */
export function iconSvg(name, cls = 'aps-ic') {
  const d = NAV_PATHS[name] || name;
  return html`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="${d}"></path></svg>`;
}

/** A category's sign as a line icon. */
export function catSvg(cat, cls = 'aps-ic') {
  return iconSvg(CAT_PATHS[cat] || CAT_PATHS.other, cls);
}
