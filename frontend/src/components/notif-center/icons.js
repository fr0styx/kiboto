/** The Notification Center's line icons, for the panel, its menu and its Settings. */
import { html } from '../../html.js';

/** Line icons of the board (24-px paths, drawn with the stroke). */
export const PATHS = {
  drive: 'M3 6h18v5H3z M3 13h18v5H3z M7 8.5h.01 M7 15.5h.01',
  backup: 'M3 12a9 9 0 1 0 3-6.7L3 8 M3 3v5h5',
  app: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  cal: 'M3 5h18v16H3z M3 10h18 M8 3v4 M16 3v4',
  files: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  phone: 'M8 2h8a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z M11 18h2',
  laptop: 'M4 5h16v10H4z M2 19h20',
  update: 'M12 3v12 M7 10l5 5 5-5 M5 21h14',
  kib: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z',
  bolt: 'M13 2L4 14h7l-1 8 9-12h-7z',
  camera: 'M3 7h4l2-3h6l2 3h4v12H3z M12 16a3 3 0 1 0 0-6 3 3 0 0 0 0 6z',
  lock: 'M5 11h14v10H5z M8 11V7a4 4 0 0 1 8 0v4',
  moon: 'M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z',
  sliders: 'M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12 M16 4v4 M10 10v4 M18 16v4',
  checks: 'M2 12l5 5L17 7 M12 15l2 2 8-10',
  chevron: 'M6 9l6 6 6-6',
  mail: 'M3 5h18v14H3z M3 6l9 7 9-7',
  check: 'M5 12l5 5L20 7',
  back: 'M15 6l-6 6 6 6',
  close: 'M6 6l12 12 M18 6L6 18',
  more: 'M5 12h.01 M12 12h.01 M19 12h.01',
  belloff:
    'M13.7 21a2 2 0 0 1-3.4 0 M18.6 13A17.9 17.9 0 0 1 18 8 M6.3 6.3A5.9 5.9 0 0 0 6 8c0 7-3 9-3 9h14 M18 8a6 6 0 0 0-9.3-5 M3 3l18 18',
  clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 7v5l3 2',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z M20 20l-4-4',
};

/** An inline line icon. */
export function icon(name, cls = 'ncx-svg') {
  return html`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${PATHS[name] || PATHS.app}"/></svg>`;
}
