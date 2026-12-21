/**
 * The folder tree in Files' sidebar (ftree-1, fmside-1): each place of the sidebar that holds folders
 * (My files, the shared folders, the drives, the system's folders) gets a chevron in front of it and
 * its folders nested under it, one level at a time; one tree per section of the sidebar, its places
 * drawn as the sidebar draws them. Off until the person turns it on in Files' Settings › For me ›
 * Look; never on a phone. Loaded only when it is on. The folders the person opened are remembered
 * with their account and opened again (without waking a drive); the folder on screen is brought into
 * view in the sidebar, which alone scrolls.
 *
 * - A level is read when it opens, with the same listing and the same checks as the folder itself
 *   (GET /api/browse, folders only), so it shows only the folders the person may see.
 * - Nothing is read until the person opens a place: drawing the tree reads no drive. Opening a place
 *   by hand asks to wake a sleeping drive, as opening its folder does; the levels opened on their own
 *   (the way to the folder on screen) never wake one (no_wake: a sleeping drive answers "asleep").
 * - The WAI-ARIA tree pattern: role=tree, treeitems with aria-level, aria-expanded and aria-selected
 *   (the folder on screen), one Tab stop, arrow keys, Home and End, Enter opens the folder.
 * - A drop on a folder moves or copies there, as a drop on a place does (the sidebar's own handlers).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';

/** The most folders one level shows; the rest are one "more" row that opens the folder. */
export const LEVEL_MAX = 500;

const CHEVRON =
  '<svg viewBox="0 0 24 24" width="12" height="12" stroke="currentColor" stroke-width="2.5" fill="none" stroke-linecap="round" aria-hidden="true"><path d="M9 6l6 6-6 6"></path></svg>';

function trim(p) {
  return String(p || '').replace(/\/+$/, '') || '/';
}

function parentOf(p) {
  const s = trim(p);
  return s.slice(0, s.lastIndexOf('/')) || '/';
}

function under(path, top) {
  return path === top || path.startsWith(top === '/' ? '/' : `${top}/`);
}

/**
 * A place, and how the sidebar draws its row: `inner` is the markup after the chevron (its icon, name
 * and free space), `title` its tooltip; a `leaf` place opens no level (a place another section lists).
 * @typedef {{ path: string, name: string, asleep?: boolean, inner?: any, title?: string, leaf?: boolean }} Place
 * @typedef {{ id: string, path: string, name: string, level: number, setsize: number, posinset: number,
 *   expanded: boolean | null, busy: boolean, asleep: boolean, more: number, place?: Place }} Row
 */

/**
 * What the tree knows and shows, apart from the page: the places, each read level, which folders
 * are open, the folder on screen and the row with the keyboard's focus. Tested on its own.
 */
export class TreeModel {
  constructor() {
    /** @type {Place[]} */
    this.roots = [];
    /** @type {Map<string, { list: Place[], more: number }>} the folders read under each folder */
    this.kids = new Map();
    /** @type {Set<string>} */
    this.open = new Set();
    /** @type {Set<string>} levels being read */
    this.busy = new Set();
    /** @type {Set<string>} folders whose drive answered "asleep" */
    this.asleep = new Set();
    this.current = '';
    this.focus = '';
    /** @type {Set<string>} places that open no level */
    this.leaves = new Set();
  }

  /** @param {Place[]} places */
  setRoots(places) {
    const seen = new Set();
    this.roots = (places || [])
      .filter((p) => p && p.path && !seen.has(trim(p.path)) && seen.add(trim(p.path)))
      .map((p) => ({
        path: trim(p.path),
        name: String(p.name || p.path),
        asleep: Boolean(p.asleep),
        ...(p.inner ? { inner: p.inner, title: p.title } : {}),
      }));
    this.leaves = new Set((places || []).filter((p) => p?.path && p.leaf).map((p) => trim(p.path)));
  }

  /** The folders read under `path` (`more`: how many were left out). */
  setKids(path, list, more = 0) {
    this.kids.set(trim(path), {
      list: (list || []).map((k) => ({ path: trim(k.path), name: String(k.name || '') })),
      more: Math.max(0, more),
    });
  }

  /** The place `path` is in (the deepest one), or null outside them all. */
  rootOf(path) {
    const p = trim(path);
    let best = null;
    for (const r of this.roots) if (under(p, r.path) && (!best || r.path.length > best.path.length)) best = r;
    return best;
  }

  /** The folders to open to show `path`: its place and every folder down to its parent. */
  chain(path) {
    const root = this.rootOf(path);
    if (!root) return [];
    const p = trim(path);
    const out = [];
    for (let at = p === root.path ? '' : parentOf(p); at && under(at, root.path); at = parentOf(at)) {
      out.unshift(at);
      if (at === root.path) break;
    }
    return out;
  }

  /** Whether a folder is open; a level read with no folders in it is a leaf (null). */
  state(path) {
    if (this.leaves.has(path)) return null;
    const k = this.kids.get(path);
    if (k && !k.list.length && !k.more) return null;
    return this.open.has(path);
  }

  /** The rows on screen, in order: each open folder's level under it. @returns {Row[]} */
  rows() {
    /** @type {Row[]} */
    const out = [];
    const walk = (list, level, more, parent) => {
      const setsize = list.length + (more ? 1 : 0);
      list.forEach((p, i) => {
        const expanded = this.state(p.path);
        out.push({
          id: p.path,
          path: p.path,
          name: p.name,
          level,
          setsize,
          posinset: i + 1,
          expanded,
          busy: this.busy.has(p.path),
          // a place marked asleep whose level was read since is awake now
          asleep: this.asleep.has(p.path) || (Boolean(/** @type {any} */ (p).asleep) && !this.kids.has(p.path)),
          more: 0,
          ...(level === 1 ? { place: p } : {}),
        });
        const k = this.kids.get(p.path);
        if (expanded && k) walk(k.list, level + 1, k.more, p.path);
      });
      if (more)
        out.push({
          id: `+${parent}`,
          path: parent,
          name: '',
          level,
          setsize,
          posinset: setsize,
          expanded: null,
          busy: false,
          asleep: false,
          more,
        });
    };
    walk(this.roots, 1, 0, '');
    return out;
  }
}

/**
 * What a key does on the row `focusId` (the WAI-ARIA tree pattern), or null for a key the tree
 * leaves alone: { focus } moves the focus, { expand } / { collapse } open or close a folder, and
 * { open } opens a folder in the window.
 * @param {Row[]} rows
 * @param {string} focusId
 * @param {string} key
 */
export function keyAction(rows, focusId, key) {
  if (!rows.length) return null;
  const i = Math.max(
    0,
    rows.findIndex((r) => r.id === focusId)
  );
  const r = rows[i];
  switch (key) {
    case 'ArrowDown':
      return { focus: rows[Math.min(i + 1, rows.length - 1)].id };
    case 'ArrowUp':
      return { focus: rows[Math.max(i - 1, 0)].id };
    case 'Home':
      return { focus: rows[0].id };
    case 'End':
      return { focus: rows[rows.length - 1].id };
    case 'ArrowRight': {
      if (r.expanded === false) return { expand: r.id };
      const next = rows[i + 1];
      return r.expanded && next && next.level > r.level ? { focus: next.id } : {};
    }
    case 'ArrowLeft': {
      if (r.expanded === true) return { collapse: r.id };
      for (let j = i - 1; j >= 0; j--) if (rows[j].level < r.level) return { focus: rows[j].id };
      return {};
    }
    case 'Enter':
      return { open: r.path };
    default:
      return null;
  }
}

/** One level of folders, as the folder's own listing gives them to this person. */
export async function listFolders(path, wake) {
  const q = new URLSearchParams({ path, dirs_only: '1', hidden: '0', sort: 'name', limit: String(LEVEL_MAX) });
  if (!wake) q.set('no_wake', 'true');
  const res = await api.get(`/api/browse?${q}`, { ttlMs: 15000 });
  const list = (Array.isArray(res?.dirs) ? res.dirs : [])
    .filter((e) => e && e.is_dir && e.name && e.name !== '..')
    .map((e) => ({ name: String(e.name), path: String(e.path || `${trim(path)}/${e.name}`) }));
  const page = Array.isArray(res?.dirs) ? res.dirs.length : 0;
  const total = typeof res?.total === 'number' ? res.total : page; // past this page: one "more" row
  return { list, more: Math.max(0, total - page) };
}

/** Whether a failed read means the drive sleeps (and was not woken). */
function sleeps(err) {
  return err?.status === 409 && (err?.error === 'drive_asleep' || err?.asleep === true);
}

/**
 * The tree on the page. `open(path)` opens a folder in the window, `wireDrop(row)` gives a row the
 * sidebar's drop handling, `icon` is the folder picture's markup.
 */
export class FolderTree {
  /**
   * `label` names the tree for a screen reader; `onToggle(path, open)` hears a folder the person opened
   * or closed (to remember it).
   * @param {{ open: (path: string) => any, wireDrop?: (el: HTMLElement) => void, icon?: string, label?: string,
   *   onToggle?: (path: string, open: boolean) => void,
   *   list?: (path: string, wake: boolean) => Promise<{ list: Place[], more: number }> }} opts
   */
  constructor(opts) {
    this.opts = opts;
    this.list = opts.list || listFolders;
    this.model = new TreeModel();
    /** @type {Row[]} */
    this.rows = [];
    this._ticket = 0;
    this._gone = false;
    this._seen = ''; // the folder last brought into view
    this.el = document.createElement('div');
    this.el.className = 'fm-ftree';
    this.el.setAttribute('role', 'tree');
    this.el.setAttribute('aria-label', opts.label || t('fm.folders', 'Folders'));
    this.el.addEventListener('click', (e) => this._click(e));
    this.el.addEventListener('keydown', (e) => this._key(e));
    // the keys go on from the row that has the focus, however it got there (Tab, a click, a script)
    this.el.addEventListener('focusin', (e) => {
      const row = /** @type {HTMLElement} */ (e.target).closest?.('.fm-ftree-row');
      if (row) this.model.focus = row.getAttribute('data-id') || this.model.focus;
    });
  }

  /** Puts the tree in its place in the sidebar (drawn again each time the sidebar is). */
  attach(host) {
    if (!host || this._gone) return;
    host.replaceChildren(this.el);
    this.render();
  }

  /** @param {Place[]} places */
  setRoots(places) {
    this.model.setRoots(places);
  }

  destroy() {
    this._gone = true;
    this._ticket++;
    this.el.remove();
  }

  /** Reads a folder's level; `wake`: the person asked, so a sleeping drive may be woken (they are asked first). */
  async load(path, wake) {
    const m = this.model;
    if (m.busy.has(path)) return false;
    m.busy.add(path);
    this.render();
    try {
      const { list, more } = await this.list(path, wake);
      if (this._gone) return false;
      m.asleep.delete(path);
      m.setKids(path, list, more);
      return true;
    } catch (err) {
      if (this._gone) return false;
      if (sleeps(err)) m.asleep.add(path); // not woken: it stays closed, marked asleep
      else if ([400, 403, 404].includes(err?.status)) m.setKids(path, [], 0); // not for this person, or gone: a leaf
      // anything else (a wake not wanted, no answer): it stays closed, to try again
      m.open.delete(path);
      return false;
    } finally {
      m.busy.delete(path);
      if (!this._gone) this.render();
    }
  }

  /** Opens or closes a folder; `byPerson`: a click or a key (a sleeping drive is asked about). */
  async toggle(path, byPerson = true) {
    const m = this.model;
    if (m.leaves.has(path)) return;
    if (byPerson) this.opts.onToggle?.(path, !m.open.has(path));
    if (m.open.has(path)) {
      m.open.delete(path);
      if (m.focus !== path && under(m.focus, path)) m.focus = path;
      this.render();
      return;
    }
    m.open.add(path);
    if (byPerson || !m.kids.has(path)) {
      this.render();
      await this.load(path, byPerson);
    } else this.render();
  }

  /**
   * The folder on screen: its row is marked and the way to it opened. Levels already read are not
   * read again; new ones are read without waking a drive.
   */
  async reveal(path) {
    const m = this.model;
    const here = path ? trim(path) : '';
    const ticket = ++this._ticket;
    m.current = here && m.rootOf(here) ? here : '';
    // the Tab stop follows the folder on screen while the person is not in the tree
    const follow = () => {
      if (m.current && !this.el.contains(document.activeElement)) m.focus = m.current;
      this.render();
    };
    follow();
    for (const at of m.current ? m.chain(m.current) : []) {
      if (ticket !== this._ticket || this._gone) return;
      if (m.asleep.has(at) || m.leaves.has(at)) return;
      m.open.add(at);
      if (!m.kids.has(at) && !(await this.load(at, false))) return;
    }
    if (ticket !== this._ticket) return;
    follow();
    this.bringIntoView();
  }

  /**
   * The folders the person had open (remembered with their account), opened again from the top down
   * without waking a drive: one on a sleeping drive, or under a folder that stayed closed, stays closed.
   * @param {string[]} paths
   */
  async restore(paths) {
    const m = this.model;
    const want = [...new Set((paths || []).map(trim))]
      .filter((p) => m.rootOf(p) && !m.leaves.has(p))
      .sort((a, b) => a.split('/').length - b.split('/').length);
    for (const p of want) {
      if (this._gone) return;
      const top = /** @type {Place} */ (m.rootOf(p)).path;
      if ((p !== top && !m.open.has(parentOf(p))) || m.asleep.has(p) || m.open.has(p)) continue;
      m.open.add(p);
      if (!m.kids.has(p)) await this.load(p, false);
    }
    this.render();
  }

  /**
   * The folder on screen, once it has a row, scrolled into sight inside the sidebar (the sidebar
   * alone moves, never the page); once per folder, so the person's own scrolling is left alone.
   */
  bringIntoView() {
    const m = this.model;
    const row = m.current && this._seen !== m.current ? this._row(m.current) : null;
    const box = /** @type {HTMLElement | null} */ (this.el.closest('.fm-tree-scroll'));
    if (!row || !box || !row.getClientRects().length) return; // in a folded section: when it opens
    this._seen = m.current;
    const r = row.getBoundingClientRect();
    const b = box.getBoundingClientRect();
    if (r.top < b.top) box.scrollTop -= b.top - r.top + 8;
    else if (r.bottom > b.bottom) box.scrollTop += r.bottom - b.bottom + 8;
  }

  /** Folders that changed (a new folder, a rename, a move): open levels among them are read again. */
  changed(dirs) {
    const m = this.model;
    if (!Array.isArray(dirs) || !dirs.length) {
      for (const p of [...m.kids.keys()]) if (!m.open.has(p)) m.kids.delete(p); // read again when opened
      return;
    }
    const hit = new Set(dirs.flatMap((d) => [trim(d), parentOf(d)]));
    for (const p of hit) {
      if (!m.kids.has(p)) continue;
      if (m.open.has(p)) this.load(p, false);
      else m.kids.delete(p);
    }
  }

  render() {
    if (this._gone) return;
    const m = this.model;
    const rows = m.rows();
    this.rows = rows;
    if (!rows.some((r) => r.id === m.focus)) m.focus = rows.find((r) => r.path === m.current)?.id || rows[0]?.id || '';
    const hadFocus = this.el.contains(document.activeElement);
    const icon = raw(this.opts.icon || '');
    const sleepy = t('fmhome.asleep', 'Asleep');
    this.el.innerHTML = html`${rows.map((r) => {
      const on = !r.more && r.path === m.current;
      const name = r.more ? t('ftree.more', '{n} more: open the folder', { n: r.more }) : r.name;
      // a place is drawn as its section draws it; a folder with the folder picture and its name
      const inside = r.place?.inner
        ? raw(String(r.place.inner))
        : html`${r.more ? '' : html`<span class="fm-tree-icon" aria-hidden="true">${icon}</span>`}<span class="fm-tree-label">${name}</span>`;
      return html`<div class="fm-tree-item fm-ftree-row${on ? ' active' : ''}${r.busy ? ' is-busy' : ''}" role="treeitem" data-id="${r.id}" data-path="${r.path}"${raw(r.more ? ' data-more="1"' : '')} aria-level="${r.level}" aria-setsize="${r.setsize}" aria-posinset="${r.posinset}" aria-selected="${String(on)}"${raw(on ? ' aria-current="true"' : '')}${raw(r.expanded === null ? '' : ` aria-expanded="${r.expanded}"`)}${raw(r.busy ? ' aria-busy="true"' : '')} tabindex="${r.id === m.focus ? '0' : '-1'}" title="${r.place?.title || name}"><span class="fm-ftree-chev${r.expanded === null ? ' is-leaf' : ''}" aria-hidden="true">${raw(r.expanded === null ? '' : CHEVRON)}</span>${inside}${r.asleep ? html`<span class="fm-place-asleep">${sleepy}</span>` : ''}</div>`;
    })}`;
    this.el.hidden = !rows.length;
    if (this.opts.wireDrop)
      this.el.querySelectorAll('.fm-ftree-row:not([data-more])').forEach((row) => this.opts.wireDrop?.(row));
    if (hadFocus) this._focusRow(m.focus);
  }

  _row(id) {
    return (
      /** @type {HTMLElement | null} */ (
        [...this.el.querySelectorAll('.fm-ftree-row')].find((r) => r.getAttribute('data-id') === id) || null
      )
    );
  }

  _focusRow(id) {
    const m = this.model;
    m.focus = id;
    this.el.querySelectorAll('.fm-ftree-row').forEach((r) => {
      r.setAttribute('tabindex', r.getAttribute('data-id') === id ? '0' : '-1');
    });
    this._row(id)?.focus();
  }

  _click(e) {
    const target = /** @type {HTMLElement} */ (e.target);
    const row = /** @type {HTMLElement | null} */ (target.closest?.('.fm-ftree-row'));
    if (!row) return;
    e.stopPropagation();
    const id = row.getAttribute('data-id') || '';
    const path = row.getAttribute('data-path') || '';
    this.model.focus = id;
    // the chevron opens and closes; the rest of the row opens the folder in the window
    if (target.closest('.fm-ftree-chev') && row.hasAttribute('aria-expanded')) {
      this.toggle(path, true);
      return;
    }
    this._focusRow(id);
    this.opts.open(path);
  }

  _key(e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const act = keyAction(this.rows, this.model.focus, e.key);
    if (!act) return;
    e.preventDefault();
    e.stopPropagation();
    if (act.focus) this._focusRow(act.focus);
    else if (act.expand) this.toggle(act.expand, true);
    else if (act.collapse) this.toggle(act.collapse, true);
    else if (act.open) this.opts.open(act.open);
  }
}
