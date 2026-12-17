/**
 * Built-in native 3-pane Notes app (Wave 2).
 * Hybrid system-disk SQLite store (`notes.db`, FTS5, zero HDD wakes) with strictly private
 * "My Notes", shared "Household" (kids read-only, guests excluded), interactive Markdown
 * checklists, tags, 20-version revision history, 30-day Recently Deleted, `.md` export,
 * and optional per-notebook `.md` folder mirroring.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { formatDate, formatDateTime, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/notes-lazy.css';

await loadTexts('notes');

export const WIN_ID = 'notes-window';
export const DOCK_ID = 'notes';
export const ICON = '#i-notes';

const AUTOSAVE_MS = 650;
const SEARCH_DEBOUNCE_MS = 220;
const SAFE_LINK_RE = /^https?:\/\//i;
const CHECKLIST_LINE_RE = /^(\s*[-*+]\s+\[)([ xX])(\]\s*)(.*)$/;

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('nt.title', 'Notes');

/** @type {any} */
let _overview = null;
/** @type {'all' | 'pinned' | 'notebook' | 'tag' | 'deleted'} */
let _navMode = 'all';
let _activeNotebookId = '';
let _activeTag = '';
let _search = '';
let _selectedId = '';
/** @type {'edit' | 'split' | 'preview'} */
let _viewMode = 'split';
/** @type {'none' | 'history' | 'mirror'} */
let _drawer = 'none';
/** @type {any} */
let _draft = null;
let _dirty = false;
let _saving = false;
let _saveQueued = false;
let _busy = false;
let _errorMsg = '';
/** @type {any[]} */
let _revisions = [];
/** @type {any[]} */
let _deleted = [];
/** @type {{ mode: 'create' | 'rename', scope: 'personal' | 'household', notebookId: string, name: string } | null} */
let _nbForm = null;
/** @type {{ notebookId: string, enabled: boolean, folderPath: string } | null} */
let _mirrorForm = null;
let _overviewSeq = 0;
let _panelSeq = 0;
/** @type {ReturnType<typeof setTimeout> | null} */
let _saveTimer = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _searchTimer = null;

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function clearTimers() {
  if (_saveTimer) {
    clearTimeout(_saveTimer);
    _saveTimer = null;
  }
  if (_searchTimer) {
    clearTimeout(_searchTimer);
    _searchTimer = null;
  }
}

function escText(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function renderInlineMarkdown(text) {
  /** @type {string[]} */
  const slots = [];
  const stash = (markup) => {
    const idx = slots.push(markup) - 1;
    return `\u0000NTMK${idx}\u0000`;
  };
  let out = escText(text);
  out = out.replace(/`([^`]+)`/g, (_m, code) => stash(`<code>${code}</code>`));
  out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_m, label, url) => {
    const rawUrl = String(url || '').replace(/&amp;/g, '&');
    if (!SAFE_LINK_RE.test(rawUrl)) return label;
    return stash(`<a href="${escText(rawUrl)}" target="_blank" rel="noopener noreferrer">${label}</a>`);
  });
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>');
  out = out.replace(/~~([^~]+)~~/g, '<del>$1</del>');
  return out.replace(/\u0000NTMK(\d+)\u0000/g, (_m, i) => slots[Number(i)] || '');
}

/**
 * Renders Markdown safely with interactive checklist checkboxes bound to their exact line index.
 * @param {string} source
 * @param {boolean} editable
 */
export function renderNotePreviewHtml(source, editable) {
  const lines = String(source || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  /** @type {string[]} */
  const parts = [];
  /** @type {'ul' | 'ol' | 'check' | null} */
  let listKind = null;
  /** @type {string[]} */
  let para = [];
  /** @type {string[] | null} */
  let code = null;

  const flushPara = () => {
    if (para.length) parts.push(`<p>${renderInlineMarkdown(para.join(' '))}</p>`);
    para = [];
  };
  const flushList = () => {
    if (!listKind) return;
    parts.push(listKind === 'ol' ? '</ol>' : '</ul>');
    listKind = null;
  };

  lines.forEach((line, idx) => {
    if (code !== null) {
      if (/^\s*```/.test(line)) {
        parts.push(`<pre><code>${escText(code.join('\n'))}</code></pre>`);
        code = null;
      } else {
        code.push(line);
      }
      return;
    }
    if (/^\s*```/.test(line)) {
      flushPara();
      flushList();
      code = [];
      return;
    }

    const cl = CHECKLIST_LINE_RE.exec(line);
    if (cl) {
      flushPara();
      if (listKind !== 'check') {
        flushList();
        parts.push('<ul class="nt-checklist">');
        listKind = 'check';
      }
      const checked = cl[2].toLowerCase() === 'x';
      const labelHtml = renderInlineMarkdown(cl[4] || '');
      const plainLabel = escText(cl[4] || t('nt.checklist_item', 'Checklist item'));
      const disAttr = editable ? '' : ' disabled';
      const chkAttr = checked ? ' checked' : '';
      const doneCls = checked ? ' class="nt-check-done"' : '';
      parts.push(
        `<li class="nt-check-row"><label class="nt-check-label"><input type="checkbox" class="nt-check-box" data-nt-check-line="${idx}" aria-label="${plainLabel}"${chkAttr}${disAttr} /><span${doneCls}>${labelHtml}</span></label></li>`
      );
      return;
    }

    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    const ul = /^\s*[-*+]\s+(.*)$/.exec(line);
    const ol = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (heading) {
      flushPara();
      flushList();
      const lvl = heading[1].length;
      parts.push(`<h${lvl}>${renderInlineMarkdown(heading[2])}</h${lvl}>`);
    } else if (ul || ol) {
      flushPara();
      const kind = ul ? 'ul' : 'ol';
      if (listKind !== kind) {
        flushList();
        parts.push(`<${kind}>`);
        listKind = kind;
      }
      parts.push(`<li>${renderInlineMarkdown((ul || ol)[1])}</li>`);
    } else if (/^\s*>\s?/.test(line)) {
      flushPara();
      flushList();
      parts.push(`<blockquote>${renderInlineMarkdown(line.replace(/^\s*>\s?/, ''))}</blockquote>`);
    } else if (/^\s*(---|\*\*\*)\s*$/.test(line)) {
      flushPara();
      flushList();
      parts.push('<hr />');
    } else if (!line.trim()) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line.trim());
    }
  });

  if (code !== null) parts.push(`<pre><code>${escText(code.join('\n'))}</code></pre>`);
  flushPara();
  flushList();
  return parts.join('\n') || `<p class="nt-help">${escText(t('nt.empty_preview', 'Nothing written yet.'))}</p>`;
}

function notebooksList() {
  return Array.isArray(_overview?.notebooks) ? _overview.notebooks : [];
}

function notesList() {
  return Array.isArray(_overview?.notes) ? _overview.notes : [];
}

function tagsList() {
  return Array.isArray(_overview?.tags) ? _overview.tags : [];
}

function activeNotebook() {
  if (_navMode !== 'notebook' || !_activeNotebookId) return null;
  return notebooksList().find((nb) => nb.id === _activeNotebookId) || null;
}

function selectedNote() {
  if (!_selectedId) return null;
  return notesList().find((n) => n.id === _selectedId) || null;
}

function targetCreateNotebook() {
  const nb = activeNotebook();
  if (nb && nb.can_edit) return nb;
  return (
    notebooksList().find((x) => x.scope === 'personal' && x.can_edit) || notebooksList().find((x) => x.can_edit) || null
  );
}

function syncDraftFromNote(note) {
  if (!note) {
    _draft = null;
    _dirty = false;
    return;
  }
  _draft = {
    id: note.id,
    notebook_id: note.notebook_id,
    notebook_name: note.notebook_name,
    scope: note.scope,
    title: note.title || '',
    body: note.body || '',
    tags: Array.isArray(note.tags) ? [...note.tags] : [],
    pinned: Boolean(note.pinned),
    etag: note.etag || '',
    can_edit: Boolean(note.can_edit),
    updated_at: note.updated_at,
  };
  _dirty = false;
}

function overviewQueryPath() {
  const params = new URLSearchParams();
  if (_navMode === 'notebook' && _activeNotebookId) params.set('notebook_id', _activeNotebookId);
  if (_navMode === 'tag' && _activeTag) params.set('tag', _activeTag);
  if (_navMode === 'pinned') params.set('pinned', 'true');
  if (_search.trim()) params.set('q', _search.trim());
  const qs = params.toString();
  return qs ? `/api/notes/overview?${qs}` : '/api/notes/overview';
}

async function loadOverview({ preserveDraft = false, skipDetailRender = false } = {}) {
  const seq = ++_overviewSeq;
  const prevId = _selectedId;
  let selectionChanged = false;
  try {
    const res = await api.get(overviewQueryPath());
    if (seq !== _overviewSeq || !isOpen()) return;
    _overview = res;
    _errorMsg = '';
    const list = notesList();
    if (_navMode === 'notebook' && _activeNotebookId && !notebooksList().some((n) => n.id === _activeNotebookId)) {
      _navMode = 'all';
      _activeNotebookId = '';
    }
    const stillThere = _selectedId ? list.find((n) => n.id === _selectedId) : null;
    if (stillThere) {
      if (!preserveDraft || !_dirty) syncDraftFromNote(stillThere);
    } else if (list.length) {
      _selectedId = list[0].id;
      selectionChanged = _selectedId !== prevId;
      syncDraftFromNote(list[0]);
      if (_drawer === 'history') void loadRevisions(_selectedId);
    } else {
      _selectedId = '';
      selectionChanged = prevId !== '';
      syncDraftFromNote(null);
      _revisions = [];
    }
  } catch (err) {
    if (seq !== _overviewSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.load_failed', 'Could not load notes.');
    selectionChanged = true;
  }
  if (!isOpen()) return;
  if (skipDetailRender && !selectionChanged) {
    renderSidebar();
    renderList();
    renderStatusText();
  } else {
    renderAll();
  }
}

async function loadDeleted() {
  const seq = ++_panelSeq;
  try {
    const res = await api.get('/api/notes/deleted');
    if (seq !== _panelSeq || !isOpen()) return;
    _deleted = Array.isArray(res?.items) ? res.items : [];
    _errorMsg = '';
  } catch (err) {
    if (seq !== _panelSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.load_failed', 'Could not load notes.');
  }
  if (isOpen()) renderAll();
}

async function loadRevisions(noteId) {
  if (!noteId) {
    _revisions = [];
    renderDetail();
    return;
  }
  const seq = ++_panelSeq;
  try {
    const res = await api.get(`/api/notes/${encodeURIComponent(noteId)}/revisions`);
    if (seq !== _panelSeq || !isOpen()) return;
    _revisions = Array.isArray(res?.revisions) ? res.revisions : [];
  } catch (err) {
    if (seq !== _panelSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.history_failed', 'Could not load revision history.');
  }
  if (isOpen()) renderDetail();
}

function draftMatchesSnapshot(draft, snap) {
  if (!draft || !snap || draft.id !== snap.id) return false;
  if (draft.title !== snap.title || draft.body !== snap.body || Boolean(draft.pinned) !== Boolean(snap.pinned)) {
    return false;
  }
  const a = Array.isArray(draft.tags) ? draft.tags : [];
  const b = Array.isArray(snap.tags) ? snap.tags : [];
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

async function saveDraftNow({ silent = false } = {}) {
  if (_saveTimer) {
    clearTimeout(_saveTimer);
    _saveTimer = null;
  }
  if (!_draft || !_draft.can_edit || !_dirty) return;
  if (_saving) {
    _saveQueued = true;
    return;
  }
  const snap = {
    id: _draft.id,
    title: _draft.title,
    body: _draft.body,
    tags: Array.isArray(_draft.tags) ? [..._draft.tags] : [],
    pinned: Boolean(_draft.pinned),
    if_match: _draft.etag || '',
  };
  _saving = true;
  _saveQueued = false;
  renderStatusText();
  let needsFollowUp = false;
  try {
    const res = await api.put(`/api/notes/${encodeURIComponent(snap.id)}`, {
      title: snap.title,
      body: snap.body,
      tags: snap.tags,
      pinned: snap.pinned,
      if_match: snap.if_match,
    });
    if (!isOpen()) return;
    const saved = res?.note;
    if (saved && _draft && _draft.id === saved.id) {
      _draft.etag = saved.etag;
      _draft.updated_at = saved.updated_at;
      if (draftMatchesSnapshot(_draft, snap)) {
        _draft.tags = Array.isArray(saved.tags) ? [...saved.tags] : _draft.tags;
        _dirty = false;
      } else {
        _dirty = true;
        needsFollowUp = true;
      }
    }
    _errorMsg = '';
    if (!silent) showToast(t('nt.saved', 'Note saved'), 'success');
    await loadOverview({ preserveDraft: true, skipDetailRender: true });
    if (_drawer === 'history' && _selectedId === snap.id) void loadRevisions(snap.id);
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
    renderDetail();
  } finally {
    _saving = false;
    if (isOpen()) renderStatusText();
    if (isOpen() && (_saveQueued || needsFollowUp) && _dirty) {
      _saveQueued = false;
      void saveDraftNow({ silent: true });
    }
  }
}

function scheduleAutosave() {
  if (_saveTimer) clearTimeout(_saveTimer);
  _saveTimer = setTimeout(() => {
    _saveTimer = null;
    void saveDraftNow({ silent: true });
  }, AUTOSAVE_MS);
}

async function createNewNote() {
  if (_busy) return;
  if (_dirty) await saveDraftNow({ silent: true });
  const nb = targetCreateNotebook();
  if (!nb) return;
  _busy = true;
  try {
    const res = await api.post('/api/notes', {
      notebook_id: nb.id,
      scope: nb.scope,
      title: '',
      body: '',
      tags: _navMode === 'tag' && _activeTag ? [_activeTag] : [],
      pinned: _navMode === 'pinned',
    });
    if (!isOpen()) return;
    const created = res?.note;
    if (_navMode === 'deleted') _navMode = 'all';
    if (created) {
      _selectedId = created.id;
      syncDraftFromNote(created);
    }
    await loadOverview();
    const titleInput = /** @type {HTMLInputElement | null} */ (document.getElementById('nt-title-input'));
    titleInput?.focus();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function handleToggleChecklist(lineIndex, checked) {
  if (!_draft || !_draft.can_edit || _busy) return;
  const lines = String(_draft.body || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  if (lineIndex < 0 || lineIndex >= lines.length) return;
  const match = CHECKLIST_LINE_RE.exec(lines[lineIndex]);
  if (!match) return;
  lines[lineIndex] = `${match[1]}${checked ? 'x' : ' '}${match[3]}${match[4]}`;
  const nextBody = lines.join('\n');
  _draft.body = nextBody;

  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
  if (ta && ta.value !== _draft.body) ta.value = _draft.body;
  renderPreviewOnly();

  if (_saving) {
    _dirty = true;
    _saveQueued = true;
    renderStatusText();
    return;
  }
  if (_dirty) {
    _dirty = true;
    await saveDraftNow({ silent: true });
    return;
  }

  const noteId = _draft.id;
  const snapBody = nextBody;
  _saving = true;
  renderStatusText();
  let needsFollowUp = false;
  try {
    const res = await api.post(`/api/notes/${encodeURIComponent(noteId)}/checklist`, {
      line_index: lineIndex,
      checked,
    });
    if (!isOpen()) return;
    const saved = res?.note;
    if (saved && _draft && _draft.id === saved.id) {
      _draft.etag = saved.etag;
      _draft.updated_at = saved.updated_at;
      if (!_dirty && _draft.body === snapBody) {
        syncDraftFromNote(saved);
      } else {
        _dirty = true;
        needsFollowUp = true;
      }
    }
    await loadOverview({ preserveDraft: true, skipDetailRender: true });
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
    renderDetail();
  } finally {
    _saving = false;
    if (isOpen()) renderStatusText();
    if (isOpen() && (_saveQueued || needsFollowUp) && _dirty) {
      _saveQueued = false;
      void saveDraftNow({ silent: true });
    }
  }
}

async function togglePinCurrent() {
  if (!_draft || !_draft.can_edit || _busy) return;
  _draft.pinned = !_draft.pinned;
  _dirty = true;
  await saveDraftNow({ silent: true });
}

async function deleteCurrentNote() {
  if (!_draft || !_draft.can_edit || _busy) return;
  const noteId = _draft.id;
  clearTimers();
  _busy = true;
  try {
    await api.delete(`/api/notes/${encodeURIComponent(noteId)}`);
    if (!isOpen()) return;
    showToast(t('nt.deleted_toast', 'Moved to Recently deleted'), 'success');
    _selectedId = '';
    _draft = null;
    _dirty = false;
    _drawer = 'none';
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.delete_failed', 'Could not delete note.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function submitNotebookForm() {
  if (!_nbForm || _busy) return;
  const name = _nbForm.name.trim();
  if (!name) return;
  _busy = true;
  try {
    if (_nbForm.mode === 'create') {
      const res = await api.post('/api/notes/notebooks', { scope: _nbForm.scope, name });
      if (!isOpen()) return;
      _nbForm = null;
      showToast(t('nt.notebook_created', 'Notebook created'), 'success');
      if (res?.notebook?.id) {
        _navMode = 'notebook';
        _activeNotebookId = res.notebook.id;
      }
    } else {
      await api.put(`/api/notes/notebooks/${encodeURIComponent(_nbForm.notebookId)}`, { name });
      if (!isOpen()) return;
      _nbForm = null;
      showToast(t('nt.notebook_renamed', 'Notebook renamed'), 'success');
    }
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.notebook_failed', 'Could not update notebook.');
    renderAll();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function confirmDeleteNotebook(nb) {
  if (!nb || !nb.can_edit || _busy) return;
  showDangerConfirm(
    t('nt.delete_nb_title', 'Delete notebook?'),
    t('nt.delete_nb_msg', 'Notes inside "{name}" will move to Recently deleted for 30 days.', { name: nb.name }),
    async () => {
      _busy = true;
      try {
        await api.delete(`/api/notes/notebooks/${encodeURIComponent(nb.id)}`);
        if (!isOpen()) return;
        showToast(t('nt.notebook_deleted', 'Notebook deleted'), 'success');
        if (_activeNotebookId === nb.id) {
          _navMode = 'all';
          _activeNotebookId = '';
        }
        _drawer = 'none';
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('nt.notebook_failed', 'Could not update notebook.');
        renderAll();
      } finally {
        _busy = false;
        if (isOpen()) renderAll();
      }
    },
    null,
    { okText: t('nt.delete', 'Delete'), allowHtml: false }
  );
}

async function saveMirrorSettings() {
  if (!_mirrorForm || _busy) return;
  _busy = true;
  renderDetail();
  try {
    const res = await api.put(`/api/notes/notebooks/${encodeURIComponent(_mirrorForm.notebookId)}/mirror`, {
      enabled: _mirrorForm.enabled,
      folder_path: _mirrorForm.folderPath.trim(),
    });
    if (!isOpen()) return;
    const synced = Number(res?.notebook?.synced || 0);
    showToast(
      _mirrorForm.enabled
        ? t('nt.mirror_saved_on', 'Mirror enabled ({n, plural, one {# note} other {# notes}} synced)', { n: synced })
        : t('nt.mirror_saved_off', 'Folder mirroring turned off'),
      'success'
    );
    _errorMsg = '';
    await loadOverview({ preserveDraft: true });
    const updatedNb = notebooksList().find((x) => x.id === _mirrorForm?.notebookId);
    if (updatedNb && _mirrorForm) {
      _mirrorForm = {
        notebookId: updatedNb.id,
        enabled: Boolean(updatedNb.mirror_enabled),
        folderPath: updatedNb.mirror_path || '',
      };
    }
    renderDetail();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.mirror_failed', 'Could not update folder mirror.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function syncMirrorNow() {
  if (!_mirrorForm || _busy) return;
  _busy = true;
  renderDetail();
  try {
    const res = await api.post(`/api/notes/notebooks/${encodeURIComponent(_mirrorForm.notebookId)}/mirror/sync`, {});
    if (!isOpen()) return;
    showToast(
      t('nt.mirror_synced', 'Synced {n, plural, one {# note} other {# notes}} to folder', {
        n: Number(res?.synced || 0),
      }),
      'success'
    );
    _errorMsg = '';
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.mirror_failed', 'Could not sync folder mirror.');
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

/* --- Rendering -------------------------------------------------------------------------------- */

function renderStatusText() {
  const el = document.getElementById('nt-save-status');
  if (!el || !_draft) return;
  if (!_draft.can_edit) {
    el.textContent = t('nt.read_only', 'Read-only');
  } else if (_saving) {
    el.textContent = t('nt.saving', 'Saving…');
  } else if (_dirty) {
    el.textContent = t('nt.unsaved', 'Unsaved changes');
  } else {
    el.textContent = t('nt.saved_status', 'Saved');
  }
}

function renderPreviewOnly() {
  const pane = document.getElementById('nt-preview-pane');
  if (!pane || !_draft) return;
  pane.innerHTML = html`${raw(renderNotePreviewHtml(_draft.body || '', Boolean(_draft.can_edit)))}`;
}

function renderSidebar() {
  const el = document.getElementById('nt-sidebar');
  if (!el) return;
  const counts = _overview?.counts || { all: 0, pinned: 0, deleted: 0 };
  const canEditHousehold = Boolean(_overview?.me?.can_edit_household);
  const personalNbs = notebooksList().filter((n) => n.scope === 'personal');
  const householdNbs = notebooksList().filter((n) => n.scope === 'household');
  const tags = tagsList();

  const renderNbRows = (list) =>
    list.map((nb) => {
      const active = _navMode === 'notebook' && _activeNotebookId === nb.id;
      return html`<div class="nt-nav-row">
        <button type="button" class="nt-nav-btn ${active ? 'is-active' : ''}" data-nt-nav="notebook" data-nt-nb="${nb.id}">
          <span class="nt-nav-label">
            ${nb.mirror_enabled ? html`<span class="nt-mirror-dot" title="${t('nt.mirror_on_badge', 'Mirrored to folder')}"></span>` : ''}
            <span>${nb.name}</span>
          </span>
          <span class="nt-nav-count">${formatNumber(nb.note_count || 0)}</span>
        </button>
      </div>`;
    });

  const renderForm = (scope) => {
    if (!_nbForm || _nbForm.mode !== 'create' || _nbForm.scope !== scope) return '';
    return html`<form class="nt-nb-form" data-nt-nb-form="1">
      <input
        type="text"
        class="nt-input"
        id="nt-nb-name-input"
        maxlength="80"
        value="${_nbForm.name}"
        placeholder="${t('nt.notebook_name_ph', 'Notebook name')}"
        aria-label="${t('nt.notebook_name_ph', 'Notebook name')}"
      />
      <div class="nt-nb-form-actions">
        <button type="button" class="nt-btn" data-nt-act="cancel-nb-form">${t('nt.cancel', 'Cancel')}</button>
        <button type="submit" class="nt-btn nt-btn-primary">${t('nt.create', 'Create')}</button>
      </div>
    </form>`;
  };

  el.innerHTML = html`
    <div class="nt-side-section">
      <button type="button" class="nt-nav-btn ${_navMode === 'all' ? 'is-active' : ''}" data-nt-nav="all">
        <span class="nt-nav-label">${t('nt.all_notes', 'All Notes')}</span>
        <span class="nt-nav-count">${formatNumber(counts.all || 0)}</span>
      </button>
      <button type="button" class="nt-nav-btn ${_navMode === 'pinned' ? 'is-active' : ''}" data-nt-nav="pinned">
        <span class="nt-nav-label">${t('nt.pinned', 'Pinned')}</span>
        <span class="nt-nav-count">${formatNumber(counts.pinned || 0)}</span>
      </button>
    </div>

    <div class="nt-side-section">
      <div class="nt-side-head">
        <h2 class="nt-side-heading">${t('nt.my_notes', 'My Notes')}</h2>
        <button
          type="button"
          class="nt-side-add"
          data-nt-new-nb="personal"
          title="${t('nt.new_notebook', 'New notebook')}"
          aria-label="${t('nt.new_personal_nb', 'New personal notebook')}"
        >+ ${t('nt.new_short', 'New')}</button>
      </div>
      ${renderNbRows(personalNbs)}
      ${renderForm('personal')}
    </div>

    <div class="nt-side-section">
      <div class="nt-side-head">
        <h2 class="nt-side-heading">${t('nt.household', 'Household')}</h2>
        <button
          type="button"
          class="nt-side-add"
          data-nt-new-nb="household"
          ${!canEditHousehold ? raw('disabled') : raw('')}
          title="${canEditHousehold ? t('nt.new_household_nb', 'New household notebook') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
          aria-label="${t('nt.new_household_nb', 'New household notebook')}"
        >+ ${t('nt.new_short', 'New')}</button>
      </div>
      ${renderNbRows(householdNbs)}
      ${renderForm('household')}
    </div>

    ${
      tags.length
        ? html`<div class="nt-side-section">
            <div class="nt-side-head">
              <h2 class="nt-side-heading">${t('nt.tags', 'Tags')}</h2>
            </div>
            <div class="nt-tags-wrap">
              ${tags.map((tg) => {
                const active = _navMode === 'tag' && _activeTag === tg.name;
                return html`<button
                  type="button"
                  class="nt-tag-pill ${active ? 'is-active' : ''}"
                  data-nt-tag="${tg.name}"
                >#${tg.name} <span class="nt-nav-count">${formatNumber(tg.count || 0)}</span></button>`;
              })}
            </div>
          </div>`
        : ''
    }

    <div class="nt-side-footer">
      <button type="button" class="nt-nav-btn ${_navMode === 'deleted' ? 'is-active' : ''}" data-nt-nav="deleted">
        <span class="nt-nav-label">
          <span>${t('nt.recently_deleted', 'Recently Deleted')}</span>
          <span class="nt-trash-badge">${t('nt.retention_badge', '30d')}</span>
        </span>
        <span class="nt-nav-count">${formatNumber(counts.deleted || 0)}</span>
      </button>
    </div>
  `;
}

function renderList() {
  const itemsEl = document.getElementById('nt-list-items');
  const barSlot = document.getElementById('nt-nb-bar-slot');
  if (!itemsEl || !barSlot) return;
  const nb = activeNotebook();
  const canCreate = Boolean(targetCreateNotebook());
  const list = notesList();

  const newBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('nt-new-note-btn'));
  if (newBtn) {
    newBtn.disabled = !canCreate || _busy;
    newBtn.title = canCreate
      ? t('nt.new_note', 'New note')
      : t('nt.household_readonly', 'Only adults can edit Household notebooks');
  }

  const renameBar =
    _nbForm && _nbForm.mode === 'rename' && nb && _nbForm.notebookId === nb.id
      ? html`<form class="nt-nb-form" data-nt-nb-form="1">
          <input
            type="text"
            class="nt-input"
            id="nt-nb-name-input"
            maxlength="80"
            value="${_nbForm.name}"
            aria-label="${t('nt.rename_notebook', 'Rename notebook')}"
          />
          <div class="nt-nb-form-actions">
            <button type="button" class="nt-btn" data-nt-act="cancel-nb-form">${t('nt.cancel', 'Cancel')}</button>
            <button type="submit" class="nt-btn nt-btn-primary">${t('nt.save', 'Save')}</button>
          </div>
        </form>`
      : '';

  const nbSiblingCount = nb ? notebooksList().filter((x) => x.scope === nb.scope).length : 0;

  barSlot.innerHTML = html`
    ${
      nb
        ? html`<div class="nt-nb-bar">
            <span class="nt-nb-bar-title">${nb.name}</span>
            <div class="nt-nb-bar-acts">
              <button
                type="button"
                class="nt-btn"
                data-nt-act="rename-nb"
                ${!nb.can_edit ? raw('disabled') : raw('')}
                title="${nb.can_edit ? t('nt.rename_notebook', 'Rename notebook') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
              >${t('nt.rename', 'Rename')}</button>
              <button
                type="button"
                class="nt-btn ${nb.mirror_enabled ? 'nt-btn-active' : ''}"
                data-nt-act="open-mirror"
                ${!nb.can_edit ? raw('disabled') : raw('')}
                title="${nb.can_edit ? t('nt.mirror_settings', 'Markdown folder mirror') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
              >.md</button>
              <button
                type="button"
                class="nt-btn nt-btn-danger"
                data-nt-act="delete-nb"
                ${!nb.can_edit || nbSiblingCount <= 1 ? raw('disabled') : raw('')}
                title="${!nb.can_edit ? t('nt.household_readonly', 'Only adults can edit Household notebooks') : nbSiblingCount <= 1 ? t('nt.last_notebook_hint', 'Keep at least one notebook in this section') : t('nt.delete_notebook', 'Delete notebook')}"
              >${t('nt.delete', 'Delete')}</button>
            </div>
          </div>`
        : ''
    }
    ${renameBar}
  `;

  itemsEl.innerHTML = html`
    ${
      _navMode === 'deleted'
        ? html`<div class="nt-empty">
            <p class="nt-empty-title">${t('nt.trash_viewing', 'Viewing Recently Deleted')}</p>
            <p class="nt-empty-sub">${t('nt.deleted_sub', 'Deleted notes stay recoverable here for 30 days.')}</p>
          </div>`
        : list.length
          ? list.map((n) => {
              const selected = n.id === _selectedId;
              return html`<button
                type="button"
                class="nt-card ${selected ? 'is-selected' : ''}"
                data-nt-select="${n.id}"
              >
                <div class="nt-card-head">
                  <span class="nt-card-title">${n.title || t('nt.untitled', 'Untitled note')}</span>
                  ${n.pinned ? html`<span class="nt-pin-mark">${t('nt.pinned_badge', 'Pinned')}</span>` : ''}
                </div>
                <div class="nt-card-excerpt">${n.excerpt || t('nt.no_excerpt', 'No additional text')}</div>
                <div class="nt-card-meta">
                  <span>${formatDate(n.updated_at)}</span>
                  ${n.checklist_total > 0 ? html`<span class="nt-chip">${formatNumber(n.checklist_done)}/${formatNumber(n.checklist_total)}</span>` : ''}
                  ${(n.tags || []).slice(0, 3).map((tg) => html`<span class="nt-chip">#${tg}</span>`)}
                </div>
              </button>`;
            })
          : html`<div class="nt-empty">
              <p class="nt-empty-title">${t('nt.no_notes', 'No notes yet')}</p>
              <p class="nt-empty-sub">${t('nt.no_notes_sub', 'Create a note or try a different search filter.')}</p>
            </div>`
    }
  `;
}

function renderDrawer() {
  if (_drawer === 'none') return '';
  if (_drawer === 'history') {
    const canEdit = Boolean(_draft?.can_edit);
    return html`<aside class="nt-drawer" aria-label="${t('nt.history', 'Revision history')}">
      <div class="nt-drawer-head">
        <h3 class="nt-drawer-title">${t('nt.history_count', 'History ({n, plural, one {# revision} other {# revisions}})', { n: _revisions.length })}</h3>
        <button type="button" class="nt-btn" data-nt-act="close-drawer" aria-label="${t('nt.close', 'Close')}">×</button>
      </div>
      <div class="nt-drawer-body">
        ${
          _revisions.length
            ? _revisions.map(
                (r) => html`<div class="nt-rev-card">
                  <div class="nt-rev-meta">${formatDateTime(r.saved_at)}</div>
                  <div class="nt-rev-title">${r.title || t('nt.untitled', 'Untitled note')}</div>
                  <div class="nt-rev-excerpt">${r.excerpt || t('nt.no_excerpt', 'No additional text')}</div>
                  <div>
                    <button
                      type="button"
                      class="nt-btn"
                      data-nt-restore-rev="${r.id}"
                      ${!canEdit || _busy ? raw('disabled') : raw('')}
                      title="${canEdit ? t('nt.restore_rev', 'Restore this revision') : t('nt.read_only', 'Read-only')}"
                    >${t('nt.restore', 'Restore')}</button>
                  </div>
                </div>`
              )
            : html`<p class="nt-help">${t('nt.no_history', 'Automatic snapshots appear here after you edit this note.')}</p>`
        }
      </div>
    </aside>`;
  }

  if (_drawer === 'mirror' && _mirrorForm) {
    const nb = notebooksList().find((x) => x.id === _mirrorForm?.notebookId);
    return html`<aside class="nt-drawer" aria-label="${t('nt.mirror_settings', 'Markdown folder mirror')}">
      <div class="nt-drawer-head">
        <h3 class="nt-drawer-title">${t('nt.mirror_settings', 'Markdown folder mirror')}</h3>
        <button type="button" class="nt-btn" data-nt-act="close-drawer" aria-label="${t('nt.close', 'Close')}">×</button>
      </div>
      <div class="nt-drawer-body">
        <p class="nt-help">
          ${t('nt.mirror_help', 'Optionally mirror notes in "{name}" as .md files into a share folder. Drives are never woken unless mirroring is turned on.', { name: nb?.name || '' })}
        </p>
        <label class="nt-check-toggle">
          <input
            type="checkbox"
            id="nt-mirror-enabled"
            ${_mirrorForm.enabled ? raw('checked') : raw('')}
          />
          <span>${t('nt.mirror_enable', 'Mirror notebook to .md folder')}</span>
        </label>
        <label class="nt-field">
          <span class="nt-field-label">${t('nt.mirror_folder', 'Share folder path')}</span>
          <input
            type="text"
            id="nt-mirror-path"
            class="nt-input"
            value="${_mirrorForm.folderPath}"
            placeholder="${t('nt.mirror_folder_ph', '/mnt/user/Documents/Notes')}"
          />
        </label>
        <div class="nt-toolbar-left">
          <button
            type="button"
            class="nt-btn nt-btn-primary"
            data-nt-act="save-mirror"
            ${_busy ? raw('disabled') : raw('')}
            title="${t('nt.mirror_save', 'Save mirror settings')}"
          >${t('nt.save', 'Save')}</button>
          <button
            type="button"
            class="nt-btn"
            data-nt-act="sync-mirror"
            ${_busy || !nb?.mirror_enabled ? raw('disabled') : raw('')}
            title="${nb?.mirror_enabled ? t('nt.mirror_sync_now', 'Sync all notes now') : t('nt.mirror_enable_first', 'Enable and save mirroring first')}"
          >${t('nt.sync_now', 'Sync now')}</button>
        </div>
      </div>
    </aside>`;
  }
  return '';
}

function renderTrashPane() {
  return html`<div class="nt-trash-pane">
    <div class="nt-trash-head">
      <div>
        <h2 class="nt-trash-title">${t('nt.recently_deleted', 'Recently Deleted')}</h2>
        <p class="nt-help">${t('nt.deleted_sub', 'Deleted notes stay recoverable here for 30 days.')}</p>
      </div>
      <button
        type="button"
        class="nt-btn nt-btn-danger"
        data-nt-act="empty-deleted"
        ${!_deleted.length || _busy ? raw('disabled') : raw('')}
        title="${_deleted.length ? t('nt.empty_deleted', 'Empty Recently Deleted') : t('nt.no_deleted', 'Recently deleted is empty')}"
      >${t('nt.empty_deleted', 'Empty')}</button>
    </div>
    ${
      _deleted.length
        ? html`<div class="nt-trash-list">
            ${_deleted.map(
              (item) => html`<div class="nt-trash-item">
                <div class="nt-trash-info">
                  <span class="nt-card-title">${item.title || t('nt.untitled', 'Untitled note')}</span>
                  <span class="nt-rev-meta">${item.notebook_name || ''} · ${formatDateTime(item.deleted_at)}</span>
                </div>
                <div class="nt-trash-acts">
                  <button
                    type="button"
                    class="nt-btn"
                    data-nt-restore-del="${item.id}"
                    ${_busy ? raw('disabled') : raw('')}
                    title="${t('nt.restore', 'Restore')}"
                  >${t('nt.restore', 'Restore')}</button>
                  <button
                    type="button"
                    class="nt-btn nt-btn-danger"
                    data-nt-purge-del="${item.id}"
                    ${_busy ? raw('disabled') : raw('')}
                    title="${t('nt.delete_forever', 'Delete forever')}"
                  >${t('nt.delete_forever', 'Delete forever')}</button>
                </div>
              </div>`
            )}
          </div>`
        : html`<div class="nt-empty">
            <p class="nt-empty-title">${t('nt.no_deleted', 'Recently deleted is empty')}</p>
            <p class="nt-empty-sub">${t('nt.deleted_sub', 'Deleted notes stay recoverable here for 30 days.')}</p>
          </div>`
    }
  </div>`;
}

function renderDetail() {
  const el = document.getElementById('nt-detail-pane');
  if (!el) return;

  const errBanner = _errorMsg
    ? html`<div class="nt-banner-error" role="alert">
        <span>${_errorMsg}</span>
        <button type="button" class="nt-btn" data-nt-act="dismiss-error" aria-label="${t('nt.close', 'Close')}">×</button>
      </div>`
    : '';

  if (_navMode === 'deleted') {
    el.innerHTML = html`${errBanner}${renderTrashPane()}`;
    return;
  }

  if (!_draft) {
    el.innerHTML = html`${errBanner}
      <div class="nt-workspace">
        <div class="nt-empty">
          <h2 class="nt-empty-title">${t('nt.pick_note', 'Select a note')}</h2>
          <p class="nt-empty-sub">${t('nt.pick_note_sub', 'Choose a note from the list or start a new Markdown note.')}</p>
        </div>
        ${renderDrawer()}
      </div>`;
    return;
  }

  const canEdit = Boolean(_draft.can_edit);
  const showEditor = _viewMode === 'edit' || _viewMode === 'split';
  const showPreview = _viewMode === 'preview' || _viewMode === 'split';
  const gridCls = _viewMode === 'split' ? 'nt-editor-grid is-split' : 'nt-editor-grid';
  const scopeLabel = _draft.scope === 'household' ? t('nt.household', 'Household') : t('nt.my_notes', 'My Notes');

  el.innerHTML = html`
    ${errBanner}
    <div class="nt-toolbar">
      <div class="nt-toolbar-left">
        <span class="nt-chip">${scopeLabel} · ${_draft.notebook_name || ''}</span>
        <span id="nt-save-status" class="nt-status">${canEdit ? (_saving ? t('nt.saving', 'Saving…') : _dirty ? t('nt.unsaved', 'Unsaved changes') : t('nt.saved_status', 'Saved')) : t('nt.read_only', 'Read-only')}</span>
      </div>
      <div class="nt-toolbar-right">
        <div class="nt-seg" role="group" aria-label="${t('nt.view_mode', 'Editor view')}">
          <button type="button" class="nt-seg-btn ${_viewMode === 'edit' ? 'is-active' : ''}" data-nt-view="edit">${t('nt.mode_edit', 'Edit')}</button>
          <button type="button" class="nt-seg-btn ${_viewMode === 'split' ? 'is-active' : ''}" data-nt-view="split">${t('nt.mode_split', 'Split')}</button>
          <button type="button" class="nt-seg-btn ${_viewMode === 'preview' ? 'is-active' : ''}" data-nt-view="preview">${t('nt.mode_preview', 'Preview')}</button>
        </div>
        <button
          type="button"
          class="nt-btn"
          data-nt-act="add-check"
          ${!canEdit ? raw('disabled') : raw('')}
          title="${canEdit ? t('nt.insert_checklist', 'Insert checklist item') : t('nt.read_only', 'Read-only')}"
        >+ ${t('nt.checklist_short', 'Task')}</button>
        <button
          type="button"
          class="nt-btn ${_draft.pinned ? 'nt-btn-active' : ''}"
          data-nt-act="pin"
          ${!canEdit || _busy ? raw('disabled') : raw('')}
          title="${canEdit ? (_draft.pinned ? t('nt.unpin', 'Unpin note') : t('nt.pin', 'Pin note')) : t('nt.read_only', 'Read-only')}"
        >${_draft.pinned ? t('nt.pinned_badge', 'Pinned') : t('nt.pin_short', 'Pin')}</button>
        <button
          type="button"
          class="nt-btn ${_drawer === 'history' ? 'nt-btn-active' : ''}"
          data-nt-act="toggle-history"
          title="${t('nt.history', 'Revision history')}"
        >${t('nt.history_short', 'History')}</button>
        <button
          type="button"
          class="nt-btn"
          data-nt-act="open-note-mirror"
          ${!canEdit ? raw('disabled') : raw('')}
          title="${canEdit ? t('nt.mirror_settings', 'Markdown folder mirror') : t('nt.read_only', 'Read-only')}"
        >${t('nt.mirror_short', 'Mirror')}</button>
        <button
          type="button"
          class="nt-btn"
          data-nt-act="export-md"
          title="${t('nt.export_md', 'Export as .md')}"
        >${t('nt.export_short', 'Export .md')}</button>
        <button
          type="button"
          class="nt-btn nt-btn-danger"
          data-nt-act="delete-note"
          ${!canEdit || _busy ? raw('disabled') : raw('')}
          title="${canEdit ? t('nt.delete_note', 'Move note to Recently Deleted') : t('nt.read_only', 'Read-only')}"
        >${t('nt.delete', 'Delete')}</button>
      </div>
    </div>

    <div class="nt-editor-head">
      <input
        type="text"
        id="nt-title-input"
        class="nt-title-input"
        maxlength="240"
        value="${_draft.title}"
        placeholder="${t('nt.title_ph', 'Note title')}"
        aria-label="${t('nt.title_ph', 'Note title')}"
        ${!canEdit ? raw('readonly') : raw('')}
      />
      <div class="nt-tag-bar">
        ${(_draft.tags || []).map(
          (tg) => html`<span class="nt-tag-chip">
            #${tg}
            ${
              canEdit
                ? html`<button type="button" class="nt-tag-rm" data-nt-rm-tag="${tg}" aria-label="${t('nt.remove_tag', 'Remove tag {tag}', { tag: tg })}">×</button>`
                : ''
            }
          </span>`
        )}
        ${
          canEdit
            ? html`<input
                type="text"
                id="nt-tag-input"
                class="nt-tag-input"
                maxlength="40"
                placeholder="${t('nt.add_tag_ph', '+ Add #tag')}"
                aria-label="${t('nt.add_tag_ph', '+ Add #tag')}"
              />`
            : ''
        }
      </div>
    </div>

    <div class="nt-workspace">
      <div class="${gridCls}">
        ${
          showEditor
            ? html`<textarea
                id="nt-body-input"
                class="nt-textarea"
                placeholder="${t('nt.body_ph', 'Write in Markdown… Use - [ ] for interactive checklists and #tags.')}"
                aria-label="${t('nt.body_label', 'Note content')}"
                ${!canEdit ? raw('readonly') : raw('')}
              >${_draft.body}</textarea>`
            : ''
        }
        ${
          showPreview
            ? html`<div id="nt-preview-pane" class="nt-preview" role="region" aria-label="${t('nt.preview_label', 'Note preview')}">${raw(renderNotePreviewHtml(_draft.body || '', canEdit))}</div>`
            : ''
        }
      </div>
      ${renderDrawer()}
    </div>
  `;
}

function renderAll() {
  renderSidebar();
  renderList();
  renderDetail();
}

/* --- Window lifecycle & events ---------------------------------------------------------------- */

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-ntw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window notes-window" role="dialog" aria-labelledby="nt-win-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic nt-ic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="nt-win-title" data-i18n="nt.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'win-btn-min', 'window.minimize', 'Minimize')}
          ${ctl('max', 'win-btn-max', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'win-btn-close', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="nt-shell">
        <nav id="nt-sidebar" class="nt-sidebar" aria-label="${t('nt.notebooks_nav', 'Notebooks')}"></nav>
        <section id="nt-list-pane" class="nt-list-pane" aria-label="${t('nt.notes_list', 'Notes list')}">
          <div class="nt-list-top">
            <input
              type="search"
              id="nt-search-input"
              class="nt-search"
              value=""
              placeholder="${t('nt.search_ph', 'Search notes…')}"
              aria-label="${t('nt.search_ph', 'Search notes…')}"
            />
            <button
              type="button"
              id="nt-new-note-btn"
              class="nt-btn nt-btn-primary"
              data-nt-act="new-note"
              title="${t('nt.new_note', 'New note')}"
            >+ ${t('nt.new_note_short', 'Note')}</button>
          </div>
          <div id="nt-nb-bar-slot"></div>
          <div id="nt-list-items" class="nt-list"></div>
        </section>
        <section id="nt-detail-pane" class="nt-detail-pane" aria-label="${t('nt.editor_region', 'Note editor')}"></section>
      </div>
    </div>`
  );
  win = document.getElementById(WIN_ID);
  if (!win) return null;
  const header = win.querySelector('.os-window-header');
  if (header) makeDraggable?.(win, header);
  bindWindowEvents(win);
  return win;
}

function bindWindowEvents(win) {
  win.addEventListener('submit', (e) => {
    const form = e.target instanceof Element ? e.target.closest('[data-nt-nb-form]') : null;
    if (!form) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement | null} */ (form.querySelector('#nt-nb-name-input'));
    if (_nbForm && input) _nbForm.name = input.value;
    void submitNotebookForm();
  });

  win.addEventListener('input', (e) => {
    const target = e.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.id === 'nt-search-input' && target instanceof HTMLInputElement) {
      _search = target.value;
      if (_searchTimer) clearTimeout(_searchTimer);
      _searchTimer = setTimeout(() => {
        _searchTimer = null;
        if (_navMode !== 'deleted') void loadOverview({ preserveDraft: true, skipDetailRender: true });
      }, SEARCH_DEBOUNCE_MS);
      return;
    }
    if (target.id === 'nt-nb-name-input' && target instanceof HTMLInputElement && _nbForm) {
      _nbForm.name = target.value;
      return;
    }
    if (target.id === 'nt-mirror-path' && target instanceof HTMLInputElement && _mirrorForm) {
      _mirrorForm.folderPath = target.value;
      return;
    }
    if (target.id === 'nt-title-input' && target instanceof HTMLInputElement && _draft && _draft.can_edit) {
      _draft.title = target.value;
      _dirty = true;
      renderStatusText();
      scheduleAutosave();
      return;
    }
    if (target.id === 'nt-body-input' && target instanceof HTMLTextAreaElement && _draft && _draft.can_edit) {
      _draft.body = target.value;
      _dirty = true;
      renderStatusText();
      renderPreviewOnly();
      scheduleAutosave();
    }
  });

  win.addEventListener('change', (e) => {
    const target = e.target;
    if (!(target instanceof HTMLInputElement)) return;
    if (target.id === 'nt-mirror-enabled' && _mirrorForm) {
      _mirrorForm.enabled = target.checked;
      return;
    }
    const lineAttr = target.getAttribute('data-nt-check-line');
    if (lineAttr !== null) {
      const idx = Number.parseInt(lineAttr, 10);
      if (Number.isInteger(idx) && idx >= 0) void handleToggleChecklist(idx, target.checked);
    }
  });

  win.addEventListener('keydown', (e) => {
    const target = e.target;
    if (target instanceof HTMLInputElement && target.id === 'nt-tag-input' && (e.key === 'Enter' || e.key === ',')) {
      e.preventDefault();
      if (!_draft || !_draft.can_edit) return;
      const clean = target.value
        .trim()
        .replace(/^#+/, '')
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, '-')
        .replace(/^-+|-+$/g, '');
      if (clean && !_draft.tags.includes(clean)) {
        _draft.tags = [..._draft.tags, clean];
        _dirty = true;
        target.value = '';
        renderDetail();
        void saveDraftNow({ silent: true });
      }
    }
  });

  win.addEventListener('click', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    if (!target) return;

    const wbtn = target.closest('[data-ntw]')?.getAttribute('data-ntw');
    if (wbtn === 'close') {
      closeNotesApp();
      return;
    }
    if (wbtn === 'min') {
      win.classList.add('window-minimized');
      win.classList.remove('open');
      dm()?.minimize?.(DOCK_ID);
      return;
    }
    if (wbtn === 'max') {
      if (win.dataset.snapped === 'maximize') restoreWindowSnap(win, DOCK_ID);
      else applyWindowSnap(win, 'maximize', DOCK_ID);
      return;
    }

    const navBtn = target.closest('[data-nt-nav]');
    if (navBtn) {
      const mode = navBtn.getAttribute('data-nt-nav') || 'all';
      const nbId = navBtn.getAttribute('data-nt-nb') || '';
      void (async () => {
        if (_dirty) await saveDraftNow({ silent: true });
        _drawer = 'none';
        _nbForm = null;
        if (mode === 'deleted') {
          _navMode = 'deleted';
          _activeNotebookId = '';
          _activeTag = '';
          await loadDeleted();
        } else if (mode === 'notebook') {
          _navMode = 'notebook';
          _activeNotebookId = nbId;
          _activeTag = '';
          await loadOverview();
        } else if (mode === 'pinned') {
          _navMode = 'pinned';
          _activeNotebookId = '';
          _activeTag = '';
          await loadOverview();
        } else {
          _navMode = 'all';
          _activeNotebookId = '';
          _activeTag = '';
          await loadOverview();
        }
      })();
      return;
    }

    const tagBtn = target.closest('[data-nt-tag]');
    if (tagBtn) {
      const tg = tagBtn.getAttribute('data-nt-tag') || '';
      void (async () => {
        if (_dirty) await saveDraftNow({ silent: true });
        _navMode = 'tag';
        _activeTag = tg;
        _activeNotebookId = '';
        await loadOverview();
      })();
      return;
    }

    const newNbBtn = target.closest('[data-nt-new-nb]');
    if (newNbBtn) {
      const scope = newNbBtn.getAttribute('data-nt-new-nb') === 'household' ? 'household' : 'personal';
      _nbForm = { mode: 'create', scope, notebookId: '', name: '' };
      renderSidebar();
      /** @type {HTMLInputElement | null} */ (document.getElementById('nt-nb-name-input'))?.focus();
      return;
    }

    const selectCard = target.closest('[data-nt-select]');
    if (selectCard) {
      const id = selectCard.getAttribute('data-nt-select') || '';
      if (!id || id === _selectedId) return;
      void (async () => {
        if (_dirty) await saveDraftNow({ silent: true });
        _selectedId = id;
        const found = selectedNote();
        syncDraftFromNote(found);
        if (_drawer === 'history') await loadRevisions(id);
        renderAll();
      })();
      return;
    }

    const viewBtn = target.closest('[data-nt-view]');
    if (viewBtn) {
      const mode = viewBtn.getAttribute('data-nt-view');
      if (mode === 'edit' || mode === 'split' || mode === 'preview') {
        _viewMode = mode;
        renderDetail();
      }
      return;
    }

    const rmTag = target.closest('[data-nt-rm-tag]')?.getAttribute('data-nt-rm-tag');
    if (rmTag && _draft && _draft.can_edit) {
      _draft.tags = (_draft.tags || []).filter((x) => x !== rmTag);
      _dirty = true;
      renderDetail();
      void saveDraftNow({ silent: true });
      return;
    }

    const revRestore = target.closest('[data-nt-restore-rev]')?.getAttribute('data-nt-restore-rev');
    if (revRestore && _draft && _draft.can_edit && !_busy) {
      const revId = Number.parseInt(revRestore, 10);
      if (!Number.isInteger(revId)) return;
      void (async () => {
        _busy = true;
        renderDetail();
        try {
          const res = await api.post(
            `/api/notes/${encodeURIComponent(_draft.id)}/revisions/${encodeURIComponent(String(revId))}/restore`,
            {}
          );
          if (!isOpen()) return;
          if (res?.note) syncDraftFromNote(res.note);
          showToast(t('nt.rev_restored', 'Revision restored'), 'success');
          await loadOverview();
          await loadRevisions(_selectedId);
        } catch (err) {
          if (!isOpen()) return;
          _errorMsg = (err && err.message) || t('nt.restore_failed', 'Could not restore revision.');
          renderDetail();
        } finally {
          _busy = false;
          if (isOpen()) renderAll();
        }
      })();
      return;
    }

    const delRestore = target.closest('[data-nt-restore-del]')?.getAttribute('data-nt-restore-del');
    if (delRestore && !_busy) {
      void (async () => {
        _busy = true;
        renderDetail();
        try {
          await api.post(`/api/notes/deleted/${encodeURIComponent(delRestore)}/restore`, {});
          if (!isOpen()) return;
          showToast(t('nt.restored', 'Note restored'), 'success');
          await loadOverview();
          await loadDeleted();
        } catch (err) {
          if (!isOpen()) return;
          _errorMsg = (err && err.message) || t('nt.restore_failed', 'Could not restore note.');
          renderDetail();
        } finally {
          _busy = false;
          if (isOpen()) renderAll();
        }
      })();
      return;
    }

    const delPurge = target.closest('[data-nt-purge-del]')?.getAttribute('data-nt-purge-del');
    if (delPurge && !_busy) {
      showDangerConfirm(
        t('nt.purge_title', 'Delete note forever?'),
        t('nt.confirm_purge', 'Permanently delete this note? This cannot be undone.'),
        async () => {
          _busy = true;
          renderDetail();
          try {
            await api.delete(`/api/notes/deleted/${encodeURIComponent(delPurge)}`);
            if (!isOpen()) return;
            await loadOverview();
            await loadDeleted();
          } catch (err) {
            if (!isOpen()) return;
            _errorMsg = (err && err.message) || t('nt.delete_failed', 'Could not delete note.');
            renderDetail();
          } finally {
            _busy = false;
            if (isOpen()) renderAll();
          }
        },
        null,
        { okText: t('nt.delete_forever', 'Delete forever') }
      );
      return;
    }

    const act = target.closest('[data-nt-act]')?.getAttribute('data-nt-act');
    if (!act) return;
    if (act === 'new-note') {
      void createNewNote();
    } else if (act === 'cancel-nb-form') {
      _nbForm = null;
      renderAll();
    } else if (act === 'rename-nb') {
      const nb = activeNotebook();
      if (nb && nb.can_edit) {
        _nbForm = { mode: 'rename', scope: nb.scope, notebookId: nb.id, name: nb.name };
        renderList();
        /** @type {HTMLInputElement | null} */ (document.getElementById('nt-nb-name-input'))?.focus();
      }
    } else if (act === 'delete-nb') {
      confirmDeleteNotebook(activeNotebook());
    } else if (act === 'open-mirror') {
      const nb = activeNotebook();
      if (nb && nb.can_edit) {
        _mirrorForm = { notebookId: nb.id, enabled: Boolean(nb.mirror_enabled), folderPath: nb.mirror_path || '' };
        _drawer = 'mirror';
        renderDetail();
      }
    } else if (act === 'open-note-mirror') {
      const nb = notebooksList().find((x) => x.id === _draft?.notebook_id);
      if (nb && nb.can_edit) {
        _mirrorForm = { notebookId: nb.id, enabled: Boolean(nb.mirror_enabled), folderPath: nb.mirror_path || '' };
        _drawer = _drawer === 'mirror' ? 'none' : 'mirror';
        renderDetail();
      }
    } else if (act === 'save-mirror') {
      void saveMirrorSettings();
    } else if (act === 'sync-mirror') {
      void syncMirrorNow();
    } else if (act === 'add-check' && _draft && _draft.can_edit) {
      const prefix = _draft.body && !_draft.body.endsWith('\n') ? '\n' : '';
      _draft.body = `${_draft.body || ''}${prefix}- [ ] `;
      _dirty = true;
      renderDetail();
      const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
      if (ta) {
        ta.focus();
        ta.selectionStart = ta.selectionEnd = ta.value.length;
      }
      scheduleAutosave();
    } else if (act === 'pin') {
      void togglePinCurrent();
    } else if (act === 'toggle-history') {
      if (_drawer === 'history') {
        _drawer = 'none';
        renderDetail();
      } else {
        _drawer = 'history';
        renderDetail();
        void loadRevisions(_selectedId);
      }
    } else if (act === 'close-drawer') {
      _drawer = 'none';
      renderDetail();
    } else if (act === 'export-md' && _draft) {
      window.open(
        signedUrl(`/api/notes/${encodeURIComponent(_draft.id)}/export.md`, SHORT_URL_SECS),
        '_blank',
        'noopener'
      );
    } else if (act === 'delete-note') {
      void deleteCurrentNote();
    } else if (act === 'empty-deleted') {
      showDangerConfirm(
        t('nt.empty_title', 'Empty Recently Deleted?'),
        t('nt.confirm_empty', 'Permanently delete all notes in Recently Deleted? This cannot be undone.'),
        async () => {
          _busy = true;
          renderDetail();
          try {
            await api.delete('/api/notes/deleted');
            if (!isOpen()) return;
            await loadOverview();
            await loadDeleted();
          } catch (err) {
            if (!isOpen()) return;
            _errorMsg = (err && err.message) || t('nt.delete_failed', 'Could not delete note.');
            renderDetail();
          } finally {
            _busy = false;
            if (isOpen()) renderAll();
          }
        },
        null,
        { okText: t('nt.empty_deleted', 'Empty') }
      );
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderDetail();
    }
  });
}

function showWindow() {
  const win = ensureWindow();
  if (!win) return null;
  win.classList.remove('window-minimized');
  win.classList.add('open');
  const d = dm();
  if (d) {
    d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeNotesApp;
    d.restore?.(DOCK_ID);
  }
  bringToFront?.(win);
  return win;
}

export function closeNotesApp() {
  clearTimers();
  _overviewSeq += 1;
  _panelSeq += 1;
  _overview = null;
  _navMode = 'all';
  _activeNotebookId = '';
  _activeTag = '';
  _search = '';
  _selectedId = '';
  _viewMode = 'split';
  _drawer = 'none';
  _draft = null;
  _dirty = false;
  _saving = false;
  _saveQueued = false;
  _busy = false;
  _errorMsg = '';
  _revisions = [];
  _deleted = [];
  _nbForm = null;
  _mirrorForm = null;
  const win = document.getElementById(WIN_ID);
  dm()?.unregister?.(DOCK_ID);
  if (win) win.remove();
}

export async function openNotesApp() {
  const user = currentUser();
  if (!user || !canOpen('notes', user)) return;
  showWindow();
  await loadOverview();
}

export default { openNotesApp, closeNotesApp };
