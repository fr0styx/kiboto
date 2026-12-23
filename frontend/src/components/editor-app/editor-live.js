/**
 * Editing together in Editor (later-editor): each open file that may be changed joins its room on the server
 * (backend/api/editor_live.py) once the person turns on Edit together. Edits go to the room as text operations
 * (editor-ot.js) and come back from the others moved past whatever was typed meanwhile, so nothing is lost;
 * the others' cursors and selections are drawn over the text. Loaded by editor-app.js with import() only when
 * the setting is on; its words are the Editor's.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { apply, compose, diffOp, moveIndex, transform } from './editor-ot.js';

/** @typedef {import('./editor-ot.js').TextOp} TextOp */
/** @typedef {{ cid: string, name: string, colour: number, sel: [number, number] }} LivePerson */
/** @typedef {'connecting' | 'live' | 'paused' | 'refused' | 'full' | 'held'} LiveStatus */

const SOCKET_PATH = '/api/fs/editor/live/ws';
const RETRY_MS = [1000, 2000, 4000, 8000, 15000];
const SEL_DELAY_MS = 80;
const SAVE_WAIT_MS = 30000;
const SHOWN_FACES = 3;
const COLOURS = 6;

/**
 * What the Editor lends this module: its tabs' redraws.
 * @type {{ activeTab: () => any, changed: (tab: any, sel: [number, number, string] | null) => void,
 *   header: (tab: any) => void, banners: (tab: any) => void, saved: (tab: any) => void, all: () => void }}
 */
const hooks = {
  activeTab: () => null,
  changed: () => {},
  header: () => {},
  banners: () => {},
  saved: () => {},
  all: () => {},
};

/** @param {Partial<typeof hooks>} given */
export function setHooks(given) {
  Object.assign(hooks, given);
}

/** @type {Map<string, Session>} */
const sessions = new Map();

function newKey() {
  const bytes = new Uint8Array(12);
  globalThis.crypto.getRandomValues(bytes);
  return `ck-${Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')}`;
}

function textareaOf(tab) {
  if (hooks.activeTab()?.id !== tab.id) return null;
  return /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
}

/** A message from the room, or null when it is not one. */
function readMessage(data) {
  try {
    const msg = JSON.parse(String(data));
    return msg && typeof msg === 'object' ? msg : null;
  } catch {
    return null;
  }
}

function isNoop(/** @type {TextOp} */ op) {
  return op.every((s) => typeof s === 'number' && s > 0);
}

class Session {
  constructor(tab) {
    this.tab = tab;
    this.ck = newKey();
    this.seq = 0;
    this.rev = 0;
    this.savedRev = 0;
    this.room = '';
    this.me = '';
    /** the room's text at this.rev */
    this.server = tab.content;
    /** the text in this tab: the room's plus what is on its way */
    this.local = tab.content;
    /** @type {TextOp | null} sent, not yet acknowledged */
    this.out = null;
    this.outSeq = 0;
    /** @type {TextOp | null} typed while waiting */
    this.buf = null;
    /** @type {Map<string, LivePerson>} */
    this.people = new Map();
    /** @type {LiveStatus} */
    this.status = 'connecting';
    /** @type {WebSocket | null} */
    this.ws = null;
    this.tries = 0;
    this.joined = false;
    this.closed = false;
    this.selDirty = false;
    /** @type {ReturnType<typeof setTimeout> | null} */
    this.selTimer = null;
    /** @type {ReturnType<typeof setTimeout> | null} */
    this.retryTimer = null;
    /** @type {null | { force: boolean }} */
    this.wantSave = null;
    /** @type {null | ((ok: boolean) => void)} */
    this.saveDone = null;
  }

  open() {
    return this.ws !== null && this.ws.readyState === 1;
  }

  send(msg) {
    if (this.open()) /** @type {WebSocket} */ (this.ws).send(JSON.stringify(msg));
  }

  async connect() {
    if (this.closed) return;
    const ticket = await api
      .post('/api/auth/ticket')
      .then((res) => String(res?.ticket || ''))
      .catch(() => '');
    if (this.closed) return;
    if (!ticket) {
      this.lost(1006);
      return;
    }
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}${SOCKET_PATH}?ticket=${encodeURIComponent(ticket)}`);
    this.ws = ws;
    ws.onopen = () => {
      const resume = this.room ? { room: this.room, rev: this.rev, saved_rev: this.savedRev } : {};
      ws.send(JSON.stringify({ t: 'join', path: this.tab.path, ck: this.ck, ...resume }));
    };
    ws.onmessage = (e) => {
      const msg = readMessage(e.data);
      if (msg && !this.closed) this.handle(msg);
    };
    ws.onclose = (e) => {
      if (this.ws === ws) this.lost(e.code);
    };
  }

  /** @param {number} code */
  lost(code) {
    this.ws = null;
    if (this.closed) return;
    this.finishSave(false);
    if (code === 4403 || code === 4404 || code === 1008) this.status = 'refused';
    else if (code === 4429) this.status = 'full';
    else {
      if (code === 4400) this.room = ''; // the room could not follow this tab: start again from its text
      this.status = this.joined ? 'paused' : 'connecting';
      const wait = RETRY_MS[Math.min(this.tries, RETRY_MS.length - 1)];
      this.tries += 1;
      this.retryTimer = setTimeout(() => void this.connect(), code === 4400 ? 0 : wait);
    }
    this.redraw();
  }

  stop() {
    this.closed = true;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (this.selTimer) clearTimeout(this.selTimer);
    this.finishSave(false);
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      ws.onclose = null;
      ws.close(1000);
    }
  }

  redraw() {
    hooks.header(this.tab);
    hooks.banners(this.tab);
    refreshCard(this.tab);
    paint(this.tab);
  }

  /** @param {any} msg */
  handle(msg) {
    const kind = msg.t;
    if (kind === 'hello' || kind === 'reset') this.welcome(msg, kind === 'reset');
    else if (kind === 'resumed') this.resumed(msg);
    else if (kind === 'ack') this.acked(msg);
    else if (kind === 'op') this.remote(msg);
    else if (kind === 'sel') this.moved(msg);
    else if (kind === 'people') this.setPeople(msg.people);
    else if (kind === 'saved') this.saved(msg);
    else if (kind === 'disk') {
      this.tab.conflict = true;
      this.redraw();
    } else if (kind === 'err') this.failed(msg);
  }

  welcome(msg, reset) {
    const tab = this.tab;
    const mine = !reset && (this.out || this.buf || tab.dirty) ? this.local : null;
    const first = !this.joined;
    if (first && tab.dirty && (msg.saved !== null || (msg.people || []).length > 1) && mine !== msg.doc) {
      // others are in with their own changes: this tab's unsaved text stays out of their room
      this.stop();
      this.status = 'held';
      this.redraw();
      return;
    }
    this.joined = true;
    this.room = msg.room;
    this.rev = msg.rev;
    this.savedRev = typeof msg.saved_rev === 'number' ? msg.saved_rev : msg.rev;
    this.me = msg.me;
    this.server = msg.doc;
    this.out = null;
    this.buf = null;
    this.status = 'live';
    this.tries = 0;
    tab.etag = msg.etag;
    tab.eol = tab.savedEol = msg.eol === 'crlf' ? 'crlf' : 'lf';
    tab.encoding = tab.savedEncoding = tab.reopenEncoding = msg.encoding || tab.encoding;
    tab.savedContent = typeof msg.saved === 'string' ? msg.saved : msg.doc;
    tab.conflict = Boolean(msg.disk);
    if (reset) tab.savedHere = false;
    this.setPeople(msg.people, false);
    if (mine !== null && mine !== msg.doc) {
      // this tab's text stays as it is and goes to the room as one change
      this.local = msg.doc;
      this.edit(diffOp(msg.doc, mine));
      hooks.changed(tab, null);
    } else this.replaceLocal(msg.doc);
    this.redraw();
  }

  resumed(msg) {
    this.me = msg.me;
    this.status = 'live';
    this.tries = 0;
    this.tab.conflict = Boolean(msg.disk);
    if (typeof msg.saved === 'string') {
      this.tab.savedContent = msg.saved;
      this.savedRev = msg.saved_rev;
      this.tab.etag = msg.etag;
      hooks.changed(this.tab, null);
    }
    this.setPeople(msg.people, false);
    if (this.out) this.sendOut();
    else this.flushSel();
    this.trySave();
    this.redraw();
  }

  acked(msg) {
    if (!this.out) return;
    this.server = apply(this.server, this.out);
    this.rev = msg.rev;
    this.out = null;
    if (this.buf) {
      this.out = this.buf;
      this.buf = null;
      this.outSeq = ++this.seq;
      this.sendOut();
    } else this.flushSel();
    this.trySave();
  }

  remote(msg) {
    /** @type {TextOp} */
    let op = msg.op;
    this.server = apply(this.server, op);
    this.rev = msg.rev;
    if (this.out) [this.out, op] = transform(this.out, op);
    if (this.buf) [this.buf, op] = transform(this.buf, op);
    for (const p of this.people.values()) p.sel = [moveIndex(op, p.sel[0]), moveIndex(op, p.sel[1])];
    const who = this.people.get(msg.cid);
    if (who && Array.isArray(msg.sel)) who.sel = this.toLocal(msg.sel);
    this.applyLocal(op);
  }

  moved(msg) {
    const who = this.people.get(msg.cid);
    if (!who || !Array.isArray(msg.sel)) return;
    who.sel = this.toLocal(msg.sel);
    paint(this.tab);
  }

  /** A selection in the room's text, in this tab's text. @returns {[number, number]} */
  toLocal(sel) {
    let [a, h] = sel.map((n) => (Number.isInteger(n) ? n : 0));
    for (const op of [this.out, this.buf]) {
      if (op) [a, h] = [moveIndex(op, a), moveIndex(op, h)];
    }
    return [a, h];
  }

  setPeople(list, redraw = true) {
    const next = new Map();
    for (const p of Array.isArray(list) ? list : []) {
      if (!p || typeof p.cid !== 'string') continue;
      const old = this.people.get(p.cid);
      const sel = old ? old.sel : this.toLocal(Array.isArray(p.sel) ? p.sel : [0, 0]);
      next.set(p.cid, { cid: p.cid, name: String(p.name || '?'), colour: Number(p.colour) % COLOURS || 0, sel });
    }
    this.people = next;
    if (redraw) this.redraw();
  }

  saved(msg) {
    const tab = this.tab;
    this.savedRev = msg.rev;
    tab.savedContent = typeof msg.saved === 'string' ? msg.saved : this.server;
    tab.etag = msg.etag;
    tab.savedEol = tab.eol = msg.eol === 'crlf' ? 'crlf' : 'lf';
    tab.savedEncoding = tab.encoding = tab.reopenEncoding = msg.encoding || tab.encoding;
    if (typeof msg.size === 'number') tab.size = msg.size;
    if (typeof msg.mtime_ns === 'number') tab.mtimeMs = Math.floor(msg.mtime_ns / 1e6);
    tab.conflict = false;
    tab.savedHere = true;
    const mine = msg.by === this.me;
    if (mine) {
      tab.error = '';
      this.finishSave(true);
      showToast(t('ed.saved_toast', 'Saved {name}', { name: tab.name }), 'success');
    }
    hooks.changed(tab, null);
    if (mine) hooks.saved(tab);
    this.redraw();
  }

  failed(msg) {
    const tab = this.tab;
    if (msg.code === 'editor_conflict') tab.conflict = true;
    else tab.error = String(msg.msg || '') || t('ed.save_failed', 'Could not save this file.');
    this.finishSave(false);
    hooks.all();
  }

  finishSave(ok) {
    const done = this.saveDone;
    this.saveDone = null;
    this.wantSave = null;
    if (!done) return;
    this.tab.saving = false;
    done(ok);
  }

  trySave() {
    if (!this.wantSave || this.buf || !this.open()) return;
    this.send({ t: 'save', force: this.wantSave.force, eol: this.tab.eol, encoding: this.tab.encoding });
    this.wantSave = null;
  }

  /** A change typed or made here. @param {TextOp} op */
  edit(op) {
    if (isNoop(op)) return;
    for (const p of this.people.values()) p.sel = [moveIndex(op, p.sel[0]), moveIndex(op, p.sel[1])];
    this.local = apply(this.local, op);
    if (!this.out) {
      this.out = op;
      this.outSeq = ++this.seq;
      this.sendOut();
    } else this.buf = this.buf ? compose(this.buf, op) : op;
  }

  sendOut() {
    this.send({ t: 'op', rev: this.rev, op: this.out, seq: this.outSeq, sel: this.buf ? null : mySel(this.tab) });
    this.selDirty = false;
  }

  noteSel() {
    if (this.selTimer) clearTimeout(this.selTimer);
    this.selTimer = setTimeout(() => {
      this.selTimer = null;
      this.selDirty = true;
      this.flushSel();
    }, SEL_DELAY_MS);
  }

  flushSel() {
    if (!this.selDirty || this.out || this.buf || !this.open()) return;
    const sel = mySel(this.tab);
    if (!sel) return;
    this.selDirty = false;
    this.send({ t: 'sel', rev: this.rev, sel });
  }

  replaceLocal(text) {
    if (text === this.tab.content) {
      this.local = text;
      return;
    }
    this.local = this.tab.content;
    this.applyLocal(diffOp(this.tab.content, text));
  }

  /** @param {TextOp} op */
  applyLocal(op) {
    const ta = textareaOf(this.tab);
    const sel = ta
      ? /** @type {[number, number, string]} */ ([
          moveIndex(op, ta.selectionStart),
          moveIndex(op, ta.selectionEnd),
          ta.selectionDirection || 'none',
        ])
      : null;
    this.local = apply(this.local, op);
    this.tab.content = this.local;
    hooks.changed(this.tab, sel);
    paint(this.tab);
  }
}

/** This tab's own selection, anchor first. @returns {[number, number] | null} */
function mySel(tab) {
  const ta = textareaOf(tab);
  if (!ta) return null;
  return ta.selectionDirection === 'backward'
    ? [ta.selectionEnd, ta.selectionStart]
    : [ta.selectionStart, ta.selectionEnd];
}

/** @returns {Session | null} */
function sessionOf(tab) {
  return tab ? sessions.get(tab.id) || null : null;
}

/** Whether this tab is in its room (or on its way back to it). */
export function isLive(tab) {
  const s = sessionOf(tab);
  return Boolean(s && (s.status === 'live' || s.status === 'paused'));
}

/** The tab's current live session status, or null if none. @returns {LiveStatus | null} */
export function statusOf(tab) {
  return sessionOf(tab)?.status || null;
}

/** Joins the file's room. A file with no folder yet, or one this person may not change, stays alone. */
export function start(tab) {
  if (!tab?.path || !tab.writable) return;
  const old = sessionOf(tab);
  if (old && !old.closed && old.status !== 'refused' && old.status !== 'full') return;
  old?.stop();
  const s = new Session(tab);
  sessions.set(tab.id, s);
  void s.connect();
  refreshCard(tab);
}

export function stop(tab) {
  const s = sessionOf(tab);
  if (!s) return;
  s.stop();
  sessions.delete(tab.id);
  document.getElementById('ed-live-layer')?.remove();
}

export function stopAll() {
  for (const s of sessions.values()) s.stop();
  sessions.clear();
  document.getElementById('ed-live-layer')?.remove();
}

/** The tab's text changed here (typing, a paste, Replace, Format, Revert). */
export function local(tab) {
  const s = sessionOf(tab);
  if (!s || !s.joined || s.status === 'held') return;
  if (s.local === tab.content) return;
  s.edit(diffOp(s.local, tab.content));
  paint(tab);
}

/** The cursor or selection moved here. */
export function selected(tab) {
  sessionOf(tab)?.noteSel();
}

/** Saves the room's text once for everyone. @returns {Promise<boolean>} */
export function save(tab, { force = false } = {}) {
  const s = sessionOf(tab);
  if (!s || s.status !== 'live') {
    tab.error = t('edtog.save_paused', 'Editing together is reconnecting. Try saving again in a moment.');
    hooks.all();
    return Promise.resolve(false);
  }
  return new Promise((resolve) => {
    s.finishSave(false);
    s.saveDone = resolve;
    s.wantSave = { force };
    tab.saving = true;
    hooks.header(tab);
    s.trySave();
    setTimeout(() => {
      if (s.saveDone !== resolve) return;
      tab.error = t('ed.save_failed', 'Could not save this file.');
      s.finishSave(false);
      hooks.all();
    }, SAVE_WAIT_MS);
  });
}

/** Reads the file from disk again, for everyone in the room. */
export function reload(tab) {
  const s = sessionOf(tab);
  if (!s || !s.open()) return false;
  s.send({ t: 'reload' });
  return true;
}

const initial = (/** @type {string} */ name) => (Array.from(name.trim())[0] || '?').toUpperCase();

function others(s) {
  return [...s.people.values()].filter((p) => p.cid !== s.me);
}

/** The people in the header: whose faces, and whether the room is live or on its way back. */
export function chipHtml(tab) {
  const s = sessionOf(tab);
  if (!s || (s.status !== 'live' && s.status !== 'paused')) return '';
  const them = others(s);
  const names = them.map((p) => p.name).join(', ');
  const label = them.length
    ? t('edtog.chip', 'Editing together with {names}', { names })
    : t('edtog.chip_alone', 'Editing together: no one else is here yet');
  const faces = them
    .slice(0, SHOWN_FACES)
    .map((p) => html`<span class="ed-live-face" data-edl-c="${p.colour}">${initial(p.name)}</span>`);
  const more =
    them.length > SHOWN_FACES ? html`<span class="ed-live-face is-more">+${them.length - SHOWN_FACES}</span>` : '';
  const paused = s.status === 'paused';
  return html`<button type="button" class="ed-live-chip${paused ? ' is-paused' : ''}" data-ed-act="show-people" aria-label="${label}" title="${label}">
    ${faces.length ? html`<span class="ed-live-faces" aria-hidden="true">${faces}${more}</span>` : ''}
    <span class="ed-live-dot" aria-hidden="true"></span>
    <span class="ed-live-word">${paused ? t('edtog.paused_short', 'Paused') : t('edtog.live', 'Live')}</span>
  </button>`;
}

function statusLine(tab, s) {
  if (!tab.path) return t('edtog.no_path', 'Save the file to a folder to edit it together.');
  if (!tab.writable) return t('edtog.read_only', 'Only people who may change this file can edit it together.');
  if (!s) return t('edtog.unsaved', 'Save or revert your changes to join the others.');
  if (s.status === 'connecting') return t('edtog.connecting', 'Connecting…');
  if (s.status === 'paused') return t('edtog.paused', 'Editing together paused. Reconnecting…');
  if (s.status === 'refused') return t('edtog.refused', 'This file cannot be edited together right now.');
  if (s.status === 'full') return t('edtog.full', 'Too many people have this file open. You are editing alone.');
  if (s.status === 'held') return t('edtog.unsaved', 'Save or revert your changes to join the others.');
  const n = others(s).length;
  return n
    ? t(
        'edtog.with',
        '{count, plural, one {# other person is} other {# other people are}} here. Changes merge as you type.',
        {
          count: n,
        }
      )
    : t('edtog.alone', 'No one else has this file open. Others who may change it join when they open it.');
}

/** The Editing together card at the top of File details. */
export function cardHtml(tab) {
  if (!tab) return '';
  const s = sessionOf(tab);
  const warn = s && (s.status === 'paused' || s.status === 'refused' || s.status === 'full' || s.status === 'held');
  const people = s && s.status === 'live' ? [...s.people.values()] : [];
  return html`<section class="ed-card ed-live-card" id="ed-live-card">
    <h2 class="ed-card-title">${t('edtog.card', 'Editing together')}</h2>
    <p class="ed-card-note${warn ? ' is-warn' : ''}">${statusLine(tab, s)}</p>
    ${
      people.length
        ? html`<ul class="ed-live-people">
            ${people.map(
              (p) => html`<li class="ed-live-person" data-edl-c="${p.colour}">
                <span class="ed-live-face" aria-hidden="true">${initial(p.name)}</span>
                <span class="ed-live-name">${p.name}</span>
                ${p.cid === s?.me ? html`<span class="ed-live-you">${t('edtog.you', 'You')}</span>` : ''}
              </li>`
            )}
          </ul>`
        : ''
    }
  </section>`;
}

function refreshCard(tab) {
  if (hooks.activeTab()?.id !== tab.id) return;
  const card = document.getElementById('ed-live-card');
  if (card) card.outerHTML = String(cardHtml(tab));
}

/** The banner while the room is out of reach. */
export function bannerHtml(tab) {
  const s = sessionOf(tab);
  if (!s || s.status !== 'paused') return '';
  return html`<div class="ed-banner is-warn" role="status">
    <span class="ed-banner-msg">${t('edtog.paused', 'Editing together paused. Reconnecting…')}</span>
  </div>`;
}

/**
 * The others' selections and cursors over the text: the same text as the code under it, but see-through,
 * with their stretches marked and a named caret at each cursor.
 * @param {string} text @param {LivePerson[]} people
 */
export function layerHtml(text, people) {
  const marks = people
    .map((p) => {
      const [a, h] = p.sel.map((n) => Math.max(0, Math.min(n, text.length)));
      return { from: Math.min(a, h), to: Math.max(a, h), head: h, p };
    })
    .sort((x, y) => x.from - y.from);
  const points = new Set([0, text.length]);
  for (const m of marks) [m.from, m.to, m.head].forEach((n) => points.add(n));
  const sorted = [...points].sort((x, y) => x - y);
  let out = '';
  for (let i = 0; i < sorted.length; i += 1) {
    const at = sorted[i];
    for (const m of marks) {
      if (m.head !== at) continue;
      const top = !text.slice(0, at).includes('\n');
      out += html`<span class="ed-live-caret${top ? ' is-top' : ''}" data-edl-c="${m.p.colour}"><span class="ed-live-flag">${m.p.name}</span></span>`;
    }
    const next = sorted[i + 1];
    if (next === undefined) break;
    const piece = text.slice(at, next);
    const cover = marks.find((m) => m.from <= at && next <= m.to && m.from < m.to);
    out += cover ? html`<span class="ed-live-sel" data-edl-c="${cover.p.colour}">${piece}</span>` : html`${piece}`;
  }
  return raw(`${out}\n`);
}

/** Draws the others' cursors on the open file. */
export function paint(tab) {
  const s = sessionOf(tab);
  const ta = textareaOf(tab);
  if (!s || !ta) return;
  let layer = document.getElementById('ed-live-layer');
  const them = s.status === 'live' ? others(s) : [];
  if (!layer) {
    if (!them.length) return;
    document
      .getElementById('ed-highlight')
      ?.insertAdjacentHTML(
        'afterend',
        '<pre class="ed-highlight ed-live-layer" id="ed-live-layer" aria-hidden="true"></pre>'
      );
    layer = document.getElementById('ed-live-layer');
    if (!layer) return;
  }
  layer.innerHTML = String(layerHtml(tab.content, them));
  layer.scrollTop = ta.scrollTop;
  layer.scrollLeft = ta.scrollLeft;
}

export function _resetForTesting() {
  stopAll();
  Object.assign(hooks, {
    activeTab: () => null,
    changed: () => {},
    header: () => {},
    banners: () => {},
    saved: () => {},
    all: () => {},
  });
}
