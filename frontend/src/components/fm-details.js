/**
 * Files' one details panel (filesui-b), in place of the Inspector, the Preview pane and the
 * Properties dialog, which each showed the name, size and date their own way. For what is selected
 * (or the folder in view) it shows a preview, the facts, "Who can open this" in plain words (Read &
 * write, Read only or No access per person), its links and its earlier versions. The Linux
 * permissions and their editor are for administrators only, under "For experts". Beside the list
 * on a computer, remembered by this browser; a dialog on a phone. A folder's size is counted on
 * awake drives only, never woken.
 */
import { api } from '../api.js';
import { signedUrl } from '../signed-url.js';
import { t } from '../i18n.js';
import { formatDateTime, formatNumber } from '../format.js';
import { copyTextToClipboard } from '../utils.js';
import { showToast } from '../toast.js';
import { formatBytes } from './fm-helpers.js';
import { kindWord } from './file-kind.js';
import { previewUrl, thumbKind, thumbUrl } from './viewer-kit.js';
import { kindIcon, kindOf, relativeDate } from './fm-kinds.js';
import { canMakeLinks, currentUser } from './fm-view-prefs.js';
import { asleepAt, getPlaces, placeOf } from './fm-places.js';
import { hasVersions } from './fm-actions.js';
import { canPlayHere, describeMedia, mediaInfoUrl } from './media-support.js';
import { openFmDialog } from './fm-dialog.js';
import { KibotoEventBus } from '../event-bus.js';

const STORE = 'kiboto_fm_preview'; // the Preview pane's choice carries over (gitleaks:allow, a storage name)
const WAIT_MS = 120;
const TEXT_MAX = 4000;
const PENDING_MS = 2500;
const PENDING_TRIES = 8;
const TEXT_RE =
  /\.(txt|md|markdown|log|csv|tsv|json|ya?ml|ini|cfg|conf|toml|xml|html?|css|js|mjs|ts|py|sh|env|srt|vtt|nfo)$/i;

/** Whether the person keeps the panel open (this browser remembers). */
export function detailsWanted() {
  try {
    return localStorage.getItem(STORE) === '1';
  } catch {
    return false;
  }
}

function remember(on) {
  try {
    localStorage.setItem(STORE, on ? '1' : '0');
  } catch {
    /* a private window: the panel stays as it is until the page closes */
  }
}

/** True for a person who looks after the server (the server says so with its scopes). */
export function isAdmin(user = currentUser()) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes('system:config') || scopes.includes('shares:manage');
}

/** What the preview shows for an item: 'picture', 'poster', 'pdf', 'text' or 'icon'. */
export function previewKind(item) {
  if (!item || item.is_dir) return 'icon';
  const kind = thumbKind(item.name);
  if (kind === 'image' || kind === 'vector') return 'picture';
  if (kind === 'video') return 'poster';
  if (/\.pdf$/i.test(item.name)) return 'pdf';
  if (TEXT_RE.test(item.name) && !(Number(item.size) > 1024 * 1024)) return 'text';
  return 'icon';
}

/** The folder an item is in. */
export function parentOf(path) {
  const p = String(path || '').replace(/\/+$/, '');
  return p.slice(0, p.lastIndexOf('/')) || '/';
}

/** A folder's size as words, from one answer of /api/fs/folder-sizes. */
export function sizeWords(answer) {
  if (!answer) return t('fmprop.counting', 'Counting…');
  const items = t('fmprop.items', '{n, plural, one {# item} other {# items}}', { n: Number(answer.items) || 0 });
  if (answer.state === 'ok') return `${formatBytes(answer.bytes || 0)} · ${items}`;
  if (answer.state === 'too_big')
    return t('fmprop.at_least', 'At least {what}', { what: `${formatBytes(answer.bytes || 0)} · ${items}` });
  if (answer.state === 'asleep') return t('fmprop.asleep', "Its disk is asleep, so it wasn't counted.");
  if (answer.state === 'denied') return t('fmprop.denied', "You can't see everything inside, so it wasn't counted.");
  return t('fmprop.counting', 'Counting…');
}

/** The shared folder `path` is in: the one with the longest path that holds it. */
export function shareOf(shares, path) {
  const p = String(path || '');
  let best = null;
  for (const sh of shares || []) {
    const root = String(sh?.path || '').replace(/\/+$/, '');
    if (!root || !(p === root || p.startsWith(`${root}/`))) continue;
    if (!best || root.length > String(best.path).length) best = sh;
  }
  return best;
}

/** "Read & write", "Read only" or "No access". */
export function levelWord(level) {
  if (level === 'write') return t('fmdet.rw', 'Read & write');
  if (level === 'read') return t('fmdet.ro', 'Read only');
  return t('fmdet.no_access', 'No access');
}

/**
 * The rows of "Who can open this": the person reading it first, as "You" (the board FilesFolder),
 * then each person (administrators as they really can) and each group, those who may change it first.
 * @param {any[]} people from /storage/share-access/who
 * @param {Record<string, string>} [groups] a share's groups and their level
 * @param {string} [me] the reader's user name
 * @returns {Array<{ name: string, level: string, face?: string, me?: boolean }>}
 */
export function whoRows(people, groups = {}, me = '') {
  const rank = { write: 0, read: 1, none: 2 };
  const self = String(me || '').toLowerCase();
  const rows = (people || []).map((p) => {
    const name = String(p.name || p.username || '');
    // off an encrypted folder's own list: they don't open it, whatever their access (admins too)
    const level = p.off_list ? 'none' : p.admin ? 'write' : ['write', 'read'].includes(p.level) ? p.level : 'none';
    if (self && String(p.username || '').toLowerCase() === self)
      return { name: t('fmdet.you', 'You'), level, face: name, me: true };
    return p.admin ? { name: t('fmdet.admin', '{name} (administrator)', { name }), level } : { name, level };
  });
  for (const [name, level] of Object.entries(groups || {}))
    rows.push({
      name: t('fmdet.group', 'Group {name}', { name }),
      level: level === 'write' || level === 'read' ? level : 'none',
    });
  return rows.sort(
    (a, b) =>
      Number(Boolean(b.me)) - Number(Boolean(a.me)) || rank[a.level] - rank[b.level] || a.name.localeCompare(b.name)
  );
}

/** The modes and owner in words: who may read, change, open. */
export function modeWords(human, owner, group) {
  const part = (bits) => {
    const can = [];
    if (bits[0] === 'r') can.push(t('fmprop.read', 'read'));
    if (bits[1] === 'w') can.push(t('fmprop.change', 'change'));
    return can.length ? can.join(' + ') : t('fmprop.nothing', 'nothing');
  };
  const m = String(human || '');
  if (m.length < 10) return '';
  return [
    t('fmprop.owner_may', 'Owner {name}: {what}', { name: owner || '?', what: part(m.slice(1, 4)) }),
    t('fmprop.group_may', 'Group {name}: {what}', { name: group || '?', what: part(m.slice(4, 7)) }),
    t('fmprop.others_may', 'Everyone else: {what}', { what: part(m.slice(7, 10)) }),
  ].join(' · ');
}

/**
 * What the panel is about for `side` (the window or its second pane): the one item selected,
 * several, or the folder in view when nothing is (or when `here` asks for it).
 */
export function detailsTarget(side, here = false) {
  const paths = side?.selectedPaths || new Set();
  const list = side?.fileList || [];
  if (!here && paths.size === 1) {
    const [p] = [...paths];
    const item = list.find((f) => f.path === p);
    if (item) return { kind: 'one', item };
  }
  if (!here && paths.size > 1) return { kind: 'many', items: list.filter((f) => paths.has(f.path)) };
  const path = String(side?.currentPath || '/');
  const place = placeOf(path);
  const name = place && place.path === path ? place.name : path.split('/').filter(Boolean).pop() || '/';
  return { kind: 'folder', item: { path, name, is_dir: true } };
}

// ---------- the parts ----------

function el(tag, cls = '', text = '') {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text) n.textContent = text;
  return n;
}

function section(title) {
  const box = el('section', 'fm-det-section');
  box.append(el('h4', 'fm-det-title', title));
  return box;
}

function fact(list, key, value) {
  const dt = el('dt', 'fm-det-key', key);
  const dd = el('dd', 'fm-det-val');
  if (value instanceof Node) dd.append(value);
  else dd.textContent = String(value ?? '');
  list.append(dt, dd);
  return dd;
}

function smallButton(label, onClick, cls = '') {
  const b = el('button', `btn-pill-toggle is-small${cls ? ` ${cls}` : ''}`, label);
  /** @type {HTMLButtonElement} */ (b).type = 'button';
  b.addEventListener('click', onClick);
  return b;
}

/** The picture at the top: a photo, a video's frame, a PDF's first page, a text's start or an icon. */
function previewPart(item, alive) {
  const pic = el('div', 'fm-det-picture');
  const kind = previewKind(item);
  if (kind === 'picture' || kind === 'poster') {
    const img = /** @type {HTMLImageElement} */ (el('img'));
    img.alt = item.name;
    img.decoding = 'async';
    img.src = /\.(svg|ico|gif)$/i.test(item.name)
      ? signedUrl(`/api/fs/download?path=${encodeURIComponent(item.path)}`)
      : previewUrl(item.path, 640);
    img.addEventListener('error', () => img.remove());
    pic.append(img);
    if (kind === 'poster') pic.append(el('span', 'fm-det-play', '▶'));
  } else if (kind === 'pdf') {
    const frame = /** @type {HTMLIFrameElement} */ (el('iframe'));
    frame.title = t('fmprev.pdf', 'First page of {name}', { name: item.name });
    frame.src = signedUrl(
      `/api/fs/download?path=${encodeURIComponent(item.path)}#page=1&toolbar=0&navpanes=0&view=FitH`
    );
    pic.append(frame);
  } else if (kind === 'text') {
    const pre = el('pre', 'fm-det-text', t('common.loading', 'Loading…'));
    pic.append(pre);
    api
      .get(`/api/fs/preview?path=${encodeURIComponent(item.path)}`)
      .then((res) => {
        if (!alive()) return;
        const text = res?.type === 'text' ? String(res.content || '') : '';
        pre.textContent = text ? text.slice(0, TEXT_MAX) : t('fmprev.no_text', 'No preview for this file.');
      })
      .catch((err) => {
        if (alive()) pre.textContent = err?.message || String(err);
      });
  } else pic.append(el('span', 'fm-det-icon', item.is_dir ? '📁' : '📄'));
  return pic;
}

/** Several items: up to three of their pictures stacked, each a little turned (a picture only from an awake drive). */
function stackPart(items) {
  const stack = el('div', 'fm-det-stack');
  items.slice(0, 3).forEach((item, i) => {
    const card = el('span', `fm-det-stack-card is-${i}`);
    if (thumbKind(item.name) && !item.is_dir && !asleepAt(item.path)) {
      const img = /** @type {HTMLImageElement} */ (el('img'));
      img.alt = '';
      img.decoding = 'async';
      img.src = thumbUrl(item.path, item.mtime);
      img.addEventListener('error', () => img.replaceWith(kindTile(item)));
      card.append(img);
    } else card.append(kindTile(item));
    stack.prepend(card);
  });
  return stack;
}

function kindTile(item) {
  const span = el('span', 'fm-det-stack-kind');
  span.innerHTML = kindIcon(kindOf(item), 28); // a fixed picture built in fm-kinds.js
  return span;
}

/** Asks for a folder's size until it is counted (or the panel moved on); fills `out`. */
async function folderSize(path, out, alive, tries = PENDING_TRIES) {
  let answer;
  try {
    const res = await api.post('/api/fs/folder-sizes', { paths: [path] });
    answer = res?.sizes?.[path] || null;
  } catch (err) {
    if (alive()) out.textContent = err?.message || String(err);
    return null;
  }
  if (!alive()) return answer;
  out.textContent = sizeWords(answer);
  if (answer?.state === 'pending' && tries > 1)
    setTimeout(() => alive() && folderSize(path, out, alive, tries - 1), PENDING_MS);
  return answer;
}

/** Where it lives: the place's name and the rest of the path, with Open folder and Copy the path. */
function wherePart(item, ctx) {
  const box = el('span', 'fm-det-where');
  const dir = parentOf(item.path);
  const place = placeOf(dir);
  const shown = place ? `${place.name}${dir.slice(place.path.length).replace(/\//g, ' › ')}` : dir;
  box.append(el('span', 'fm-det-path', shown));
  if (ctx.onShowFolder && dir !== ctx.side?.currentPath)
    box.append(
      smallButton(t('fmprop.open_folder', 'Open the folder it is in'), () => ctx.onShowFolder(item), 'is-ghost')
    );
  box.append(smallButton(t('fmprop.copy_path', 'Copy the path'), () => copyTextToClipboard(item.path), 'is-ghost'));
  return box;
}

function factsPart(target, ctx) {
  const box = section(t('fmdet.facts', 'About'));
  const list = el('dl', 'fm-det-facts');
  box.append(list);
  if (target.kind === 'many') {
    manyFacts(list, target.items, ctx);
    return box;
  }
  const item = target.item;
  if (target.kind === 'folder') {
    fact(list, t('fmprop.kind', 'Type'), t('fm.kind_folder', 'Folder'));
    fact(
      list,
      t('fmdet.inside', 'Inside'),
      t('fmprop.items', '{n, plural, one {# item} other {# items}}', { n: Number(ctx.side?.total) || 0 })
    );
    const space = placeOf(item.path)?.place?.space;
    if (space && typeof space.free === 'number') fact(list, t('fmdet.free', 'Free space'), formatBytes(space.free));
    return box;
  }
  fact(list, t('fmprop.kind', 'Type'), item.is_dir ? t('fm.kind_folder', 'Folder') : kindWord(item));
  const size = fact(list, item.is_dir ? t('fmprop.size_inside', 'Size and contents') : t('fmprop.size', 'Size'), '');
  if (item.is_dir) {
    size.textContent = t('fmprop.counting', 'Counting…');
    if (!ctx.inBin) folderSize(item.path, size, ctx.alive);
  } else {
    size.textContent = formatBytes(item.size || 0);
    if (Number(item.size) >= 1024)
      size.textContent += ` (${t('fmprop.bytes', '{exact} bytes', { exact: formatNumber(Number(item.size)) })})`;
  }
  const when = fact(
    list,
    ctx.inBin ? t('fm.col_deleted', 'Deleted') : t('fmprop.changed', 'Changed'),
    item.mtime ? formatDateTime(item.mtime) : '–'
  );
  when.title = item.mtime ? formatDateTime(item.mtime) : '';
  if (ctx.inBin && item.original_path) fact(list, t('fm.col_from', 'From'), item.original_path);
  else fact(list, t('fmprop.where', 'Where it lives'), wherePart(item, ctx));
  if (thumbKind(item.name) === 'video') mediaFacts(item, list, ctx.alive);
  return box;
}

/** "2 photos and 1 video": the kinds of several items, the most first. */
export function kindsWords(items) {
  const counts = new Map();
  for (const f of items) {
    const k = f.is_dir
      ? 'folder'
      : (thumbKind(f.name) === 'image' && 'photo') || (thumbKind(f.name) === 'video' && 'video') || 'file';
    counts.set(k, (counts.get(k) || 0) + 1);
  }
  const say = {
    photo: (n) => t('fmdet.n_photos', '{n, plural, one {# photo} other {# photos}}', { n }),
    video: (n) => t('fmdet.n_videos', '{n, plural, one {# video} other {# videos}}', { n }),
    folder: (n) => t('fmdet.n_folders', '{n, plural, one {# folder} other {# folders}}', { n }),
    file: (n) => t('fmdet.n_files', '{n, plural, one {# file} other {# files}}', { n }),
  };
  const parts = [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([k, n]) => say[k](n));
  if (parts.length < 2) return parts[0] || '';
  return t('fmdet.and', '{a} and {b}', { a: parts.slice(0, -1).join(', '), b: parts[parts.length - 1] });
}

/** Several items: what they are, their size together, when they changed, and where they are. */
function manyFacts(list, items, ctx) {
  fact(list, t('fmdet.what', 'What'), kindsWords(items));
  const files = items.filter((f) => !f.is_dir);
  const bytes = files.reduce((n, f) => n + (Number(f.size) || 0), 0);
  const size = formatBytes(bytes);
  fact(
    list,
    t('fmprop.size', 'Size'),
    files.length === items.length ? t('fmdet.together', '{size} together', { size }) : size
  );
  const times = items.map((f) => Number(f.mtime) || 0).filter(Boolean);
  if (times.length) {
    const [a, b] = [Math.min(...times), Math.max(...times)].map((x) => relativeDate(x));
    fact(list, t('fmprop.changed', 'Changed'), a === b ? a : t('fmdet.range', '{from} to {to}', { from: a, to: b }));
  }
  const dirs = [...new Set(items.map((f) => parentOf(f.path)))];
  if (dirs.length === 1) fact(list, t('fmdet.where_short', 'Where'), whereWords(dirs[0]));
  else if (ctx.side?.currentPath)
    fact(
      list,
      t('fmdet.where_short', 'Where'),
      t('fmdet.several_folders', '{n, plural, one {In # folder} other {In # folders}}', { n: dirs.length })
    );
}

/** A folder in place names ("My files › Holidays"). */
function whereWords(dir) {
  const place = placeOf(dir);
  return place ? `${place.name}${dir.slice(place.path.length).replace(/\//g, ' › ')}` : dir;
}

/** A video's duration, size and codecs, and whether this browser plays it as it is. */
function mediaFacts(item, list, alive) {
  api
    .get(mediaInfoUrl(item.path))
    .then((info) => {
      if (!alive()) return;
      for (const [label, value] of describeMedia(info, canPlayHere(info, item.name))) fact(list, label, value);
    })
    .catch(() => {
      /* no details for this video: the rest of the panel is still right */
    });
}

/** What a person may do there, in plain words (the board FilesFolder): change and delete, only look, or not see it. */
export function plainLevel(level, many = false) {
  if (level === 'write') return t('fmdet.can_change', 'Can change and delete');
  if (level === 'read') return t('fmdet.can_look', 'Can only look');
  return many ? t('fmdet.cant_see_these', 'Can’t see these') : t('fmdet.cant_see', 'Can’t see it');
}

function whoList(rows, many = false) {
  const ul = el('ul', 'fm-det-who');
  for (const r of rows) {
    const li = el('li', `fm-det-who-row is-${r.level}`);
    const face = el(
      'span',
      `fm-det-avatar${r.everyone ? ' is-everyone' : ''}`,
      r.everyone
        ? '…'
        : String(r.face || r.name)
            .slice(0, 1)
            .toUpperCase()
    );
    face.setAttribute('aria-hidden', 'true');
    const words = el('span', 'fm-det-who-words');
    words.append(el('span', 'fm-det-who-name', r.name), el('span', 'fm-det-who-level', plainLevel(r.level, many)));
    li.append(face, words);
    ul.append(li);
  }
  return ul;
}

/** The person's own name, for the face on their "You" row. */
function myName() {
  const u = currentUser();
  return String(u?.display_name || u?.name || u?.username || u?.user?.username || '');
}

/** The reader's user name, to say "You" on their own row. */
function myUsername() {
  const u = currentUser();
  return String(u?.username || u?.user?.username || '');
}

/** "Change who can open <folder> ›": Settings › Shared folders, where an administrator decides it. */
function changeWhoLink(name) {
  const b = el('button', 'fm-det-link-btn', t('fmdet.change_who', 'Change who can open {name} ›', { name }));
  /** @type {HTMLButtonElement} */ (b).type = 'button';
  b.addEventListener('click', () =>
    /** @type {any} */ (window).openManagementWindow?.('mgmt-sec-shares', 'mgmt-pane-storage-shares')
  );
  return b;
}

/** Who can open it: everyone named for administrators, the person's own access for the rest. */
export async function whoPart(target, ctx) {
  const box = section(
    target.kind === 'many' ? t('fmdet.who_these', 'Who can open these') : t('fmdet.who', 'Who can open this')
  );
  const many = target.kind === 'many';
  const path = many ? ctx.side?.currentPath || '' : target.item.path;
  const home = getPlaces()?.home?.path;
  if (home && (path === home || path.startsWith(`${home}/`))) {
    box.append(
      whoList(
        [
          { name: t('fmdet.you', 'You'), level: 'write', face: myName() },
          { name: t('fmdet.everyone_else', 'Everyone else at home'), level: 'none', everyone: true },
        ],
        many
      ),
      el('p', 'fm-det-muted', t('fmdet.only_you', 'Only you, in your own folder (administrators can reach it too).'))
    );
    return box;
  }
  if (!isAdmin()) {
    box.append(
      whoList([
        { name: t('fmdet.you', 'You'), level: ctx.side?.canWrite === false ? 'read' : 'write', face: myName() },
      ]),
      el('p', 'fm-det-muted', t('fmprop.ask_admin', 'An administrator can see who else can open it.'))
    );
    return box;
  }
  const wait = el('p', 'fm-det-muted', t('common.loading', 'Loading…'));
  box.append(wait);
  try {
    const [access, who] = await Promise.all([
      api.get('/api/storage/share-access'),
      api.get('/api/storage/share-access/who'),
    ]);
    if (!ctx.alive()) return box;
    const share = shareOf(access?.shares, path);
    wait.remove();
    if (!share) {
      box.append(
        el('p', 'fm-det-text', t('fmprop.no_share', 'It is not in a shared folder: only administrators reach it here.'))
      );
      return box;
    }
    const people = (who?.shares || []).find((s) => s.name === share.name)?.people || [];
    box.append(
      el('p', 'fm-det-muted', t('fmprop.in_share', 'In the shared folder {name}.', { name: share.name })),
      whoList(whoRows(people, share.groups, myUsername()), many),
      changeWhoLink(share.name)
    );
    if (who?.host)
      box.append(el('p', 'fm-det-muted', t('fmdet.host', 'Over the network, {host} decides.', { host: who.host })));
  } catch (err) {
    wait.textContent = t('fmprop.who_failed', "Who can open it couldn't be read: {error}", {
      error: err?.message || String(err),
    });
  }
  return box;
}

/** The links made for it, or "No link yet" with Share… where the person may make one. */
async function linksPart(item, ctx) {
  const box = section(t('fmdet.links', 'Links'));
  const items = Array.isArray(item) ? item : [item];
  const paths = new Set(items.map((i) => i.path));
  const share = () => ctx.onShare?.(Array.isArray(item) ? items : item);
  const none =
    items.length > 1 ? t('fmdet.no_link_these', 'No link for these yet.') : t('fmdet.no_link', 'No link for this yet.');
  try {
    const all = await api.get('/api/fs/share-links');
    if (!ctx.alive()) return box;
    const mine = (Array.isArray(all) ? all : all?.links || []).filter((l) => paths.has(l.path));
    if (mine.length) {
      const { linkState } = await import('./shared-links.js');
      const ul = el('ul', 'fm-det-links');
      for (const l of mine)
        ul.append(
          el(
            'li',
            `fm-det-link${l.is_active === false ? ' is-ended' : ''}`,
            `${l.label || (l.kind === 'upload' ? t('links.kind_upload', 'Send me files') : t('fmdet.link', 'Link'))} · ${linkState(l)}`
          )
        );
      box.append(ul);
    } else box.append(el('p', 'fm-det-muted', none));
  } catch {
    box.append(el('p', 'fm-det-muted', none));
  }
  if (ctx.onShare && ctx.side?.canWrite !== false) box.append(smallButton(t('fmmenu.share', 'Share…'), share));
  return box;
}

/** Earlier versions: a button when the server knows of some (asked without waking a drive). */
async function versionsPart(item, ctx) {
  const box = section(t('fmdet.versions', 'Earlier versions'));
  const note = el('p', 'fm-det-muted', t('common.loading', 'Loading…'));
  box.append(note);
  const has = await hasVersions(item.path, item.mtime);
  if (!ctx.alive()) return box;
  if (has && ctx.onVersions)
    note.replaceWith(smallButton(t('fm.versions_menu', 'Earlier versions…'), () => ctx.onVersions(item)));
  else note.textContent = t('fmdet.no_versions', 'No earlier versions were found.');
  return box;
}

/** The SHA-256 checksum, worked out when asked (it reads the whole file). */
function checksumPart(item, ctx) {
  const box = section(t('fmmenu.checksum', 'Checksum (SHA-256)'));
  const out = el('code', 'fm-det-sha');
  const btn = smallButton(t('fm.i_compute', 'Work it out'), async () => {
    btn.disabled = true;
    btn.textContent = t('ui.calculating', 'Calculating…');
    try {
      const res = await api.post('/api/fs/checksum', { path: item.path, algorithm: 'sha256' });
      if (!ctx.alive()) return;
      out.textContent = String(res?.checksum || '');
      btn.remove();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = t('fm.i_compute', 'Work it out');
      showToast(err?.message || String(err), 'error');
    }
  });
  btn.classList.add('fm-det-sha-btn');
  box.append(btn, out);
  return box;
}

/** For administrators: the Linux permissions in words and the editor. */
function expertsPart(item, ctx) {
  const box = /** @type {HTMLDetailsElement} */ (el('details', 'fm-det-experts'));
  box.append(el('summary', 'fm-det-title', t('fmdet.experts', 'For experts')));
  const list = el('dl', 'fm-det-facts');
  box.append(list);
  box.addEventListener('toggle', async () => {
    if (!box.open || box.dataset.read) return;
    box.dataset.read = '1';
    try {
      const p = await api.get(`/api/fs/permissions?path=${encodeURIComponent(item.path)}`);
      if (!ctx.alive()) return;
      fact(list, t('fmprop.mode', 'Mode'), `${p.mode_octal || ''} (${p.mode_human || ''})`);
      fact(list, t('fmprop.owned_by', 'Owner and group'), `${p.owner || '?'} : ${p.group || '?'}`);
      box.append(el('p', 'fm-det-muted', modeWords(p.mode_human, p.owner, p.group)));
    } catch (err) {
      box.append(el('p', 'fm-det-muted', err?.message || String(err)));
    }
  });
  box.append(
    smallButton(t('fm.i_edit_perms', 'Change permissions'), () =>
      import('./fm-perm-editor.js').then((m) => m.openPermEditor(item))
    )
  );
  return box;
}

/**
 * Fills `box` with the details of `target` for `side`. `ctx` carries what the window can do:
 * onShowFolder, onShare, onVersions, and `checksum` to work the checksum out at once.
 * @param {HTMLElement} box
 * @param {any} side
 * @param {{ kind: string, item?: any, items?: any[] }} target
 * @param {{ onShowFolder?: (item: any) => void, onShare?: (item: any) => void, onVersions?: (item: any) => void, checksum?: boolean }} [opts]
 */
export function fillDetails(box, side, target, opts = {}) {
  const fill = String(Number(box.dataset.fill || 0) + 1);
  box.dataset.fill = fill;
  const ctx = {
    ...opts,
    side,
    inBin: Boolean(side?._inBin),
    alive: () => box.isConnected && box.dataset.fill === fill,
  };
  const head = el('div', 'fm-det-head');
  if (target.kind === 'many') {
    head.classList.add('is-many');
    head.append(
      el(
        'div',
        'fm-det-name',
        t('fmdet.n_items', '{n, plural, one {# item} other {# items}}', { n: target.items?.length || 0 })
      ),
      stackPart(target.items || [])
    );
  } else {
    head.append(previewPart(target.item, ctx.alive), el('div', 'fm-det-name', target.item.name));
  }
  const parts = [head, factsPart(target, ctx)];
  box.replaceChildren(...parts);
  if (ctx.inBin) return ctx;
  const later = [whoPart(target, ctx)];
  if (target.kind === 'one') {
    if (canMakeLinks()) later.push(linksPart(target.item, ctx)); // kids and guests make no links
    later.push(versionsPart(target.item, ctx));
  } else if (target.kind === 'many') {
    if (canMakeLinks()) later.push(linksPart(target.items || [], ctx));
    const v = section(t('fmdet.versions', 'Earlier versions'));
    v.append(el('p', 'fm-det-muted', t('fmdet.versions_pick_one', 'Open one item to see its earlier copies.')));
    later.push(Promise.resolve(v));
  }
  // each part takes its place in order as it is ready; a part that is late never moves another
  const slots = later.map(() => el('div', 'fm-det-slot'));
  box.append(...slots);
  later.forEach((p, i) => p.then((part) => ctx.alive() && slots[i].replaceWith(part)));
  if (target.kind === 'one' && !target.item.is_dir) {
    const sum = checksumPart(target.item, ctx);
    box.append(sum);
    if (opts.checksum) /** @type {HTMLButtonElement | null} */ (sum.querySelector('.fm-det-sha-btn'))?.click();
  }
  if (target.kind !== 'many' && isAdmin()) box.append(expertsPart(target.item, ctx));
  return ctx;
}

/** The panel beside the list (a computer). */
export class DetailsPanel {
  /** @param {any} win the window @param {HTMLElement} el its aside */
  constructor(win, el) {
    this.win = win;
    this.el = el;
    this.on = false;
    this._timer = null;
    this._shown = '';
    this.body = document.createElement('div');
    this.body.className = 'fm-det-body';
    const close = smallButton('✕', () => this.toggle(false), 'is-ghost fm-det-close');
    close.title = t('fmdet.close', 'Close the details');
    close.setAttribute('aria-label', close.title);
    el.replaceChildren(close, this.body);
    // a link made or stopped in the share sheet shows here at once (it waited for another selection)
    const onLinks = () => {
      if (!this.el.isConnected) return KibotoEventBus.off('fm:links', onLinks);
      this._shown = '';
      if (this.on) this.draw(this.win);
      return null;
    };
    KibotoEventBus.on('fm:links', onLinks);
  }

  /** Turns the panel on or off (`on` left out: the other way); the View menu's entry follows. */
  toggle(on = null) {
    this.on = on === null ? !this.on : Boolean(on);
    this.el.hidden = !this.on;
    remember(this.on);
    const btn = this.win.windowEl?.querySelector('.fm-toolbar .fm-details-btn');
    btn?.classList.toggle('active', this.on);
    btn?.setAttribute('aria-pressed', this.on ? 'true' : 'false');
    this._shown = '';
    if (this.on) this.draw(this.win);
    return this.on;
  }

  /** Shows what `side` has selected, a moment later. */
  show(side) {
    if (!this.on) return;
    clearTimeout(this._timer);
    this._timer = setTimeout(() => this.draw(side), WAIT_MS);
  }

  /**
   * Draws the details now: of `opts.item` (a search result too), else of what `side` has selected;
   * `opts.here` for the folder in view, `opts.checksum` to work the checksum out.
   */
  draw(side, opts = {}) {
    if (!this.on) return null;
    const target = opts.item ? { kind: 'one', item: opts.item } : detailsTarget(side, Boolean(opts.here));
    const key = `${target.kind}|${target.item?.path || ''}|${target.items?.length || 0}|${target.item?.mtime || ''}`;
    if (key === this._shown && !opts.checksum) return null;
    this._shown = key;
    return fillDetails(this.body, side, target, { ...this.win.detailsActions?.(side), ...opts });
  }
}

/** The details as a dialog (a phone, where there is no room beside the list). */
export function openDetailsDialog(side, target, opts = {}) {
  const title =
    target.kind === 'many'
      ? t('fmdet.open', 'Details')
      : t('fmdet.title', 'Details of {name}', { name: target.item.name });
  const dlg = openFmDialog({ id: 'fm-details', title });
  dlg.body.classList.add('fm-det-body');
  fillDetails(dlg.body, side, target, opts);
  return dlg;
}
