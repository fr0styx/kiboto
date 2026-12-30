// Icons of the page's sprite (index.html) that no first screen shows: not the sign-in, the desktop,
// the dock, the top bar or the front screen. They come with the code that draws them instead of with
// the page (budgetmv, the first-load budget): each module below calls addLateIcons() when it loads,
// before it draws.
//   nvme    dashboard.js, chassis-visualizer.js (cache and system drives)
//   docker  management/apps-page.js, network-manager.js, settings-search/settings-search.js
//   refresh management.js (Settings' pages), management/settings-home.js
//   key     management.js (Keys for apps and scripts)
//   plus    management.js (Appearance, backup jobs)
//   folder  protect-nas.js (Folders to protect rows)
// An icon that a first screen shows stays in index.html, or it would blink in after the page.

export const LATE_ICON_IDS = ['i-nvme', 'i-docker', 'i-refresh', 'i-key', 'i-plus', 'i-user', 'i-folder'];

const SYMBOLS = `
    <symbol id="i-nvme" viewBox="0 0 24 24">
      <rect x="4" y="8" width="16" height="8" rx="1.5" fill="none" stroke="currentColor" stroke-width="2"/>
      <path d="M11 9.5l-2 3h3l-2 3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M17 10.5v3" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
    </symbol>
    <symbol id="i-docker" viewBox="0 0 24 24">
      <rect x="3" y="7" width="4" height="4" rx="0.5" fill="none" stroke="currentColor" stroke-width="1.8"/>
      <rect x="8.5" y="7" width="4" height="4" rx="0.5" fill="none" stroke="currentColor" stroke-width="1.8"/>
      <rect x="14" y="7" width="4" height="4" rx="0.5" fill="none" stroke="currentColor" stroke-width="1.8"/>
      <rect x="8.5" y="2" width="4" height="4" rx="0.5" fill="none" stroke="currentColor" stroke-width="1.8"/>
      <rect x="14" y="2" width="4" height="4" rx="0.5" fill="none" stroke="currentColor" stroke-width="1.8"/>
      <path d="M2 13v1c0 4.4 3.6 8 8 8h4.5c4.7 0 7.5-3.8 7.5-7.5 0-.5-.1-1-.2-1.5H2z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    </symbol>
    <symbol id="i-refresh" viewBox="0 0 24 24">
      <path d="M23 4v6h-6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M1 20v-6h6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    </symbol>
    <symbol id="i-key" viewBox="0 0 24 24">
      <path d="M21 2l-2 2m-1.5 1.5L14 9l-1.5-1.5-2 2 1.5 1.5-4 4A6 6 0 1 1 5 13l4-4 1.5 1.5 2-2L11 7l1.5-1.5L16 2h5v5l-2 2" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="7.5" cy="16.5" r="1.5" fill="currentColor"/>
    </symbol>
    <symbol id="i-plus" viewBox="0 0 24 24">
      <line x1="12" y1="5" x2="12" y2="19" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      <line x1="5" y1="12" x2="19" y2="12" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    </symbol>
    <symbol id="i-user" viewBox="0 0 24 24">
      <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="12" cy="7" r="4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    </symbol>
    <symbol id="i-folder" viewBox="0 0 24 24">
      <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    </symbol>`;

/** Adds the late icons to the page's sprite, once. */
export function addLateIcons() {
  if (typeof document === 'undefined' || document.getElementById(LATE_ICON_IDS[0])) return;
  // into the sprite index.html carries, so every <use href="#i-…"> finds them in one place
  /** @type {Element | null | undefined} */
  let defs = document.getElementById('i-kib')?.closest('defs');
  if (!defs) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('hidden', '');
    defs = svg.appendChild(document.createElementNS('http://www.w3.org/2000/svg', 'defs'));
    document.body.append(svg);
  }
  defs.insertAdjacentHTML('beforeend', SYMBOLS);
}
