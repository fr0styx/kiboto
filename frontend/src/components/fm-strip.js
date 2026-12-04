/**
 * The strips above a File Explorer list (Recycle Bin, disc image, live folder, text search, a
 * pool's part, earlier versions). Each has its own class and is looked for only above its own
 * pane's list: they shared the Recycle Bin's class, so the bin took over another strip and broke,
 * and in split view one pane hid the other's.
 */

/**
 * The pane's list header and its strip of class `cls`, when there is one.
 * @param {any} fm the File Explorer pane (a window or the split view's other side)
 * @param {string} cls
 * @returns {{ header: HTMLElement | null, bar: HTMLElement | null }}
 */
export function paneStrip(fm, cls) {
  const header = /** @type {HTMLElement | null} */ (fm?.colMtime?.closest?.('.fm-header-row') || null);
  const box = header?.parentElement;
  const bar = /** @type {HTMLElement | null} */ (box ? box.querySelector(`:scope > .${cls}`) : null);
  return { header, bar };
}

/**
 * A new strip of class `cls` (with the strips' shared look), put above the pane's list header.
 * @param {HTMLElement} header
 * @param {string} cls
 * @param {string} [role]
 */
export function newStrip(header, cls, role = 'note') {
  const bar = document.createElement('div');
  bar.className = `fm-strip ${cls}`;
  if (role) bar.setAttribute('role', role);
  header.before(bar);
  return bar;
}
