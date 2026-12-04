/**
 * What one File Explorer pane shows, apart from the window around it: the folder, its back and
 * forward history, the listing, the selection and the search. A window holds one pane today
 * (`win.pane`); tabs and split view put several panes in one window, each with its own state.
 * The window reads and writes these through properties of the same names (`win.currentPath`,
 * `win.selectedPaths`, …), so code written against the window keeps working.
 */

export class ExplorerPane {
  /** @param {string} path */
  constructor(path) {
    this.currentPath = path;
    /** @type {string[]} */
    this.history = [];
    this.historyIndex = -1;
    /** @type {any[]} every entry the server sent, hidden ones too */
    this.allEntries = [];
    /** @type {any[]} what the list shows, in order */
    this.fileList = [];
    /** @type {any[]} the shown entries before a search narrowed them */
    this.rawFileList = [];
    /** @type {Set<string>} */
    this.selectedPaths = new Set();
    this.lastSelectedIndex = -1;
    this.selectionAnchorIndex = -1;
    this.searchQuery = '';
    this.isSearching = false;
    this.lastSearch = '';
    /** null while the server has not said (an older server never does) */
    /** @type {boolean | null} */
    this.canWrite = null;
    this.total = 0;
    /** @type {any} results the server found (a search, or the Recent place), shown instead of the folder */
    this.serverSearch = null;
    this.inBin = false;
    /** where the list was scrolled when its tab was left */
    this.scrollTop = 0;
    /** the search's filters: a kind of file, changed since, a size, and where to look */
    this.filters = { type: '', when: '', size: '', scope: 'here' };
  }

  /** Records a visit to `path`: a new place cuts the forward history, as in a browser. */
  visit(path) {
    if (this.historyIndex === -1) {
      this.history = [path];
      this.historyIndex = 0;
    } else if (this.history[this.historyIndex] !== path) {
      this.history = this.history.slice(0, this.historyIndex + 1);
      this.history.push(path);
      this.historyIndex = this.history.length - 1;
    }
  }

  /** The folder one step back, moving the history; null at the start. */
  stepBack() {
    if (this.historyIndex <= 0) return null;
    this.historyIndex--;
    return this.history[this.historyIndex];
  }

  /** The folder one step forward, moving the history; null at the end. */
  stepForward() {
    if (this.historyIndex >= this.history.length - 1) return null;
    this.historyIndex++;
    return this.history[this.historyIndex];
  }

  resetSelection() {
    this.selectedPaths.clear();
    this.lastSelectedIndex = -1;
    this.selectionAnchorIndex = -1;
  }

  /** Keeps only the selected paths that are still listed; returns how many stayed. */
  keepListedSelection() {
    const listed = new Set(this.allEntries.map((f) => f.path));
    this.selectedPaths = new Set([...this.selectedPaths].filter((p) => listed.has(p)));
    return this.selectedPaths.size;
  }
}

/**
 * The window's pane; one made at first use for a window built without the constructor.
 * @returns {ExplorerPane}
 */
export function paneOf(win) {
  if (!win.pane) win.pane = new ExplorerPane('');
  return win.pane;
}
