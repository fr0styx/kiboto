/** Solid windows save power by default. A saved wallpaper speed is independent of the window material. */
export const MOTION_KEY = 'kiboto_wallpaper_motion'; // gitleaks:allow (a storage key name)
export const VALID_MOTIONS = new Set(['still', 'gentle', 'lively']);

/** @returns {'still' | 'gentle' | 'lively'} */
export function readWallpaperMotion() {
  try {
    const value = localStorage.getItem(MOTION_KEY);
    if (value === 'still' || value === 'gentle' || value === 'lively') return value;
  } catch {
    // Private browsing can deny access to local storage.
  }
  return typeof document !== 'undefined' && document.body?.dataset.performanceMode === 'eco' ? 'still' : 'gentle';
}
