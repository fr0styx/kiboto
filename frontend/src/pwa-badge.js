/** App icon unread badge helper (split from pwa.js so pwa.js stays lazy on first load). */
let _badge = -1;

/** The unread count on the installed app's icon (nothing in a browser tab or where unsupported). */
export function setAppBadge(count, nav = /** @type {any} */ (globalThis.navigator)) {
  const n = Math.max(0, count | 0);
  if (!nav || n === _badge) return;
  _badge = n;
  try {
    const done = n > 0 ? nav.setAppBadge?.(n) : nav.clearAppBadge?.();
    done?.catch?.(() => {});
  } catch {
    /* not supported here */
  }
}
