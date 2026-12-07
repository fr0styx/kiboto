/**
 * The preview pane beside the list (FM phase 2): the selected picture, a video's poster frame, a
 * PDF's first page or the start of a text file, with its name, kind, size and date. Off until the
 * person turns it on in the View menu; this browser remembers the choice. Not on a phone.
 */
import { api } from '../api.js';
import { signedUrl } from '../signed-url.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { formatBytes } from './fm-helpers.js';
import { kindWord } from './file-kind.js';
import { previewUrl, thumbKind } from './viewer-kit.js';

const KEY = 'kiboto_fm_preview'; // gitleaks:allow (a storage key name)
const WAIT_MS = 120;
const TEXT_MAX = 4000;
const TEXT_RE =
  /\.(txt|md|markdown|log|csv|tsv|json|ya?ml|ini|cfg|conf|toml|xml|html?|css|js|mjs|ts|py|sh|env|srt|vtt|nfo)$/i;

/** Whether the person turned the pane on. */
export function previewWanted() {
  try {
    return localStorage.getItem(KEY) === '1';
  } catch {
    return false;
  }
}

function remember(on) {
  try {
    localStorage.setItem(KEY, on ? '1' : '0');
  } catch {
    /* a private window: the pane stays as it is until the page closes */
  }
}

/** What the pane shows for an item: 'picture', 'poster', 'pdf', 'text' or 'facts' (no picture). */
export function previewKind(item) {
  if (!item || item.is_dir) return 'facts';
  const kind = thumbKind(item.name);
  if (kind === 'image' || kind === 'vector') return 'picture';
  if (kind === 'video') return 'poster';
  if (/\.pdf$/i.test(item.name)) return 'pdf';
  if (TEXT_RE.test(item.name) && !(Number(item.size) > 1024 * 1024)) return 'text';
  return 'facts';
}

function line(cls, text) {
  const el = document.createElement('div');
  el.className = cls;
  el.textContent = text;
  return el;
}

export class PreviewPane {
  /** @param {any} win the window @param {HTMLElement} el its pane */
  constructor(win, el) {
    this.win = win;
    this.el = el;
    this.on = false;
    this._timer = null;
    this._shownPath = '';
    this._asked = 0;
  }

  /** Turns the pane on or off (`on` left out: the other way); the View menu's button follows. */
  toggle(on = null) {
    this.on = on === null ? !this.on : Boolean(on);
    this.el.hidden = !this.on;
    remember(this.on);
    const btn = this.win.windowEl?.querySelector(':scope > .fm-toolbar .fm-preview-btn');
    btn?.classList.toggle('active', this.on);
    btn?.setAttribute('aria-pressed', this.on ? 'true' : 'false');
    this._shownPath = '';
    if (this.on) this.show(this.win);
    return this.on;
  }

  /** Shows what `side` (the window or its second pane) has selected, a moment later. */
  show(side) {
    if (!this.on) return;
    clearTimeout(this._timer);
    this._timer = setTimeout(() => this.draw(side), WAIT_MS);
  }

  /** The one selected item of `side`, or null. */
  selected(side) {
    const paths = side?.selectedPaths;
    if (!paths || paths.size !== 1) return null;
    const [p] = [...paths];
    return (side.fileList || []).find((f) => f.path === p) || null;
  }

  draw(side) {
    const item = this.selected(side);
    const count = side?.selectedPaths?.size || 0;
    if (item && item.path === this._shownPath) return;
    this._shownPath = item ? item.path : '';
    if (!item) {
      const text = count
        ? t('fmprev.many', '{n, plural, one {# item selected} other {# items selected}}', { n: count })
        : t('fmprev.none', 'Select a file to see it here.');
      this.el.replaceChildren(line('fm-prev-empty', text));
      return;
    }
    const pic = document.createElement('div');
    pic.className = 'fm-prev-picture';
    const kind = previewKind(item);
    if (kind === 'picture' || kind === 'poster') {
      const img = document.createElement('img');
      img.alt = item.name;
      img.loading = 'lazy';
      img.decoding = 'async';
      img.src = /\.(svg|ico|gif)$/i.test(item.name)
        ? signedUrl(`/api/fs/download?path=${encodeURIComponent(item.path)}`)
        : previewUrl(item.path, 640);
      img.addEventListener('error', () => img.remove());
      pic.append(img);
      if (kind === 'poster') pic.append(line('fm-prev-play', '▶'));
    } else if (kind === 'pdf') {
      const frame = document.createElement('iframe');
      frame.title = t('fmprev.pdf', 'First page of {name}', { name: item.name });
      frame.src = signedUrl(
        `/api/fs/download?path=${encodeURIComponent(item.path)}#page=1&toolbar=0&navpanes=0&view=FitH`
      );
      pic.append(frame);
    } else if (kind === 'text') {
      const pre = document.createElement('pre');
      pre.className = 'fm-prev-text';
      pre.textContent = t('common.loading', 'Loading…');
      pic.append(pre);
      this.readText(item, pre);
    } else {
      pic.append(line('fm-prev-icon', item.is_dir ? '📁' : '📄'));
    }
    const facts = document.createElement('div');
    facts.className = 'fm-prev-facts';
    facts.append(
      line('fm-prev-name', item.name),
      line(
        'fm-prev-meta',
        item.is_dir ? t('fm.kind_folder', 'Folder') : `${kindWord(item)} · ${formatBytes(item.size || 0)}`
      ),
      line('fm-prev-meta', item.mtime ? formatDateTime(item.mtime) : '')
    );
    this.el.replaceChildren(pic, facts);
  }

  /** The start of a text file, as text (never as markup). */
  async readText(item, pre) {
    const mine = ++this._asked;
    try {
      const res = await api.get(`/api/fs/preview?path=${encodeURIComponent(item.path)}`);
      if (mine !== this._asked) return;
      const text = res?.type === 'text' ? String(res.content || '') : '';
      pre.textContent = text ? text.slice(0, TEXT_MAX) : t('fmprev.no_text', 'No preview for this file.');
    } catch (err) {
      if (mine === this._asked) pre.textContent = err?.message || String(err);
    }
  }
}
