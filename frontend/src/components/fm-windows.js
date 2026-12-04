/**
 * Bookkeeping for several File Explorer windows: which numbers are taken, which window was used
 * last, and which windows a change of folders concerns. Kept apart from the window class so it can
 * be read and tested on its own.
 */

/** True for a File Explorer window's dock id: "fm" for the first window, "fm-2", "fm-3", … */
export function isFmDockId(id) {
  return id === 'fm' || (typeof id === 'string' && /^fm-\d+$/.test(id));
}

/** The window number of a dock id ("fm" is 1, "fm-3" is 3), or 0 for something else. */
export function slotOf(dockId) {
  if (dockId === 'fm') return 1;
  const m = /^fm-(\d+)$/.exec(String(dockId || ''));
  return m ? Number(m[1]) : 0;
}

/** The lowest window number not in use. */
export function freeSlot(taken) {
  let n = 1;
  while (taken.has(n)) n++;
  return n;
}

/** Which windows were used, most recent first (by window id). */
export class RecentWindows {
  constructor() {
    /** @type {string[]} */
    this.order = [];
  }

  touch(id) {
    this.order = [id, ...this.order.filter((x) => x !== id)];
  }

  drop(id) {
    this.order = this.order.filter((x) => x !== id);
  }

  /** The most recently used of `ids`, or the first of them when none was used yet. */
  pick(ids) {
    const set = new Set(ids);
    return this.order.find((id) => set.has(id)) || ids[0] || null;
  }
}

function trim(p) {
  return String(p || '').replace(/\/+$/, '') || '/';
}

/**
 * Whether a window showing `path` should reload after a change to `dirs`. No list means a change
 * nobody described, so every window reloads (the old behaviour). A change inside a folder also
 * shows in its parent (its size and date), so the parent of each changed folder counts too.
 */
export function concerns(path, dirs) {
  if (!Array.isArray(dirs) || dirs.length === 0) return true;
  const here = trim(path);
  return dirs.some((d) => {
    const dir = trim(d);
    const parent = dir.slice(0, dir.lastIndexOf('/')) || '/';
    return dir === here || parent === here;
  });
}

/** The parent folder of each path, without repeats. */
export function parentsOf(paths) {
  return [
    ...new Set(
      (paths || []).map((p) =>
        trim(
          String(p)
            .replace(/\/+$/, '')
            .replace(/\/[^/]*$/, '')
        )
      )
    ),
  ];
}
