/**
 * Transfers: progress for copy, move, merge, duplicate, archive, upload and delete.
 *
 * Server tasks (/api/fs/transfer/async, /api/fs/archive/*) stream their progress over
 * /api/fs/transfers/stream; uploads and deletes run in the browser and report here directly.
 * One list and one stream serve every File Explorer window. They are shown in the top bar's ⇅
 * panel (jobs-centre.js), with the other jobs: File Explorer's Transfers button opens it on the
 * person's own running work, an operation that takes longer than a moment makes the ⇅ button
 * pulse (it no longer pops a window open), and a toast reports how each operation ended.
 */
import { api, auth } from '../api.js';
import { signedUrl } from '../signed-url.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { formatBytes } from '../format.js';

const PULSE_AFTER_MS = 700; // quick operations finish without the ⇅ button calling for a look
const ACTIVE = new Set(['pending', 'running', 'paused']);
// a transfer's status in the ⇅ panel's words (jobs-centre.js STATUS): the server's jobs use these
const JOB_STATUS = {
  pending: 'queued',
  running: 'running',
  paused: 'paused',
  completed: 'done',
  failed: 'error',
  cancelled: 'cancelled',
  interrupted: 'interrupted',
};

const baseName = (p) =>
  String(p || '')
    .replace(/\/+$/, '')
    .split('/')
    .pop() || '/';

/** "1:05" or "1:02:05" */
/**
 * Files leaving an open encrypted folder for a cloud folder that doesn't encrypt them (409
 * leaves_encryption): the person is asked, and `retry` sends the request again with their yes.
 * True when it asked.
 */
export function askLeavingEncryption(err, retry) {
  if (err?.error !== 'leaves_encryption') return false;
  showConfirmToast(t('cloudf.leave_title', 'Leave the encrypted folder?'), err.message, retry, null, {
    okText: t('cloudf.leave_btn', 'Copy anyway'),
    destructive: true,
  });
  return true;
}

export function formatDuration(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** What a task is doing, in words: "Copying 3 item(s) to Movies". */
export function taskLabel(task) {
  if (task.label) return task.label;
  const count = (task.sources || []).length || 1;
  const dest = baseName(task.destination);
  switch (task.kind || task.action) {
    case 'move':
      return t('transfers.moving', 'Moving {count} item(s) to {dest}', { count, dest });
    case 'duplicate':
      return t('transfers.duplicating', 'Duplicating {count} item(s)', { count });
    case 'archive_create':
      return t('transfers.zipping', 'Creating {name}', { name: baseName(task.destination) });
    case 'archive_extract':
      return t('transfers.extracting', 'Extracting {name}', { name: baseName((task.sources || [])[0]) });
    default:
      return t('transfers.copying', 'Copying {count} item(s) to {dest}', { count, dest });
  }
}

/** How many items of a finished transfer failed (an older server says so only in its error). */
export function failedCount(task) {
  const told = Number(task?.result?.failed) || (task?.result?.errors || []).length;
  return told || Number(/^(\d+) item/.exec(String(task?.error || ''))?.[1] || 0);
}

/** One failed item's reason in the person's language, from the server's code; never a path. */
export function errorWords(code, fallback = '') {
  switch (code) {
    case 'no_permission':
      return t('transfers.err_permission', 'Kiboto may not write there');
    case 'full':
      return t('transfers.err_full', 'The drive is full');
    case 'read_only':
      return t('transfers.err_read_only', 'The drive is read-only');
    case 'gone':
      return t('transfers.err_gone', 'It, or the folder it was going to, is not there any more');
    case 'name_too_long':
      return t('transfers.err_name', 'The name is too long for that drive');
    case 'drive_error':
      return t('transfers.err_drive', 'The drive could not read or write it');
    case 'into_itself':
      return t('transfers.err_into_itself', 'A folder cannot go into itself');
    default:
      return plainText(fallback) || t('transfers.err_other', 'It could not be copied or moved');
  }
}

/** A message from an older server without its system details: "[Errno 20] Not a directory:
 *  '/mnt/…'" becomes "Not a directory". */
function plainText(said) {
  return String(said || '')
    .replace(/\[Errno \d+\]\s*/g, '')
    .replace(/:?\s*'[^']*'(\s*->\s*'[^']*')?/g, '')
    .replace(/\s*\/\S+/g, '')
    .trim();
}

/** Why a transfer failed, in words: its first item's reason. */
function whyFailed(task) {
  const first = (task.result?.errors || [])[0];
  return first ? errorWords(first.code, first.error) : errorWords('', task.error);
}

/** The status line under the title. */
export function taskStatus(task) {
  const s = task.status;
  if (s === 'completed') {
    const failed = failedCount(task);
    if (failed)
      return t('transfers.done_failed', 'Finished: {n, plural, one {# item} other {# items}} failed', { n: failed });
    const skipped = task.result?.skipped || 0;
    const base = skipped
      ? t('transfers.done_skipped', 'Done, {count} skipped', { count: skipped })
      : t('transfers.done', 'Done');
    return task.error ? `${base}. ${plainText(task.error)}` : base;
  }
  if (s === 'failed') return t('transfers.failed', 'Failed: {error}', { error: whyFailed(task) });
  if (s === 'cancelled') return cancelledText(task);
  if (s === 'interrupted') return t('transfers.interrupted', 'Stopped by a restart');
  const parts = [];
  if (s === 'paused') parts.push(t('transfers.paused', 'Paused'));
  if (task.total_files > 1) {
    parts.push(
      t('transfers.progress_files', '{done} of {total} files', {
        done: task.processed_files || 0,
        total: task.total_files,
      })
    );
  }
  if (task.total_bytes > 0) {
    parts.push(
      t('transfers.progress_bytes', '{done} of {total}', {
        done: formatBytes(task.processed_bytes || 0),
        total: formatBytes(task.total_bytes),
      })
    );
  }
  if (!parts.length && s !== 'paused') parts.push(t('transfers.counting', 'Counting files…'));
  if (s === 'running' && task.speed_bps > 1024) parts.push(`${formatBytes(task.speed_bps)}/s`);
  if (s === 'running' && task.eta_seconds > 0)
    parts.push(t('transfers.time_left', '{time} left', { time: formatDuration(task.eta_seconds) }));
  return parts.join(' · ');
}

/** "Cancelled. 2,694 files were already copied to Films.": what a cancel left behind, and where. */
function cancelledText(task) {
  const n = Number(task.processed_files) || 0;
  if (!n) return t('transfers.cancelled', 'Cancelled');
  const dest = baseName(task.destination);
  return (task.kind || task.action) === 'move'
    ? t(
        'transfers.cancelled_moved',
        'Cancelled. {n, plural, one {# file was} other {# files were}} already moved to {dest}.',
        { n, dest }
      )
    : t(
        'transfers.cancelled_copied',
        'Cancelled. {n, plural, one {# file was} other {# files were}} already copied to {dest}.',
        { n, dest }
      );
}

/** The folders a server task touched: where it went and where its items came from. A task that
 *  names none reloads every window, as before. */
export function taskDirs(task) {
  if (Array.isArray(task?.dirs) && task.dirs.length) return task.dirs; // the server says which
  const trim = (p) => String(p || '').replace(/\/+$/, '') || '/';
  const out = new Set();
  const dest = task?.destination || task?.destination_dir;
  if (dest) out.add(trim(task.kind === 'archive_create' ? String(dest).replace(/\/[^/]*$/, '') : dest));
  for (const s of task?.sources || [])
    out.add(
      trim(
        String(s)
          .replace(/\/+$/, '')
          .replace(/\/[^/]*$/, '')
      )
    );
  return [...out];
}

class TransferCenter {
  constructor() {
    this.tasks = new Map(); // id -> task (server tasks and local ones)
    this.watch = new Map(); // id -> { onDone, toast } for operations started in this browser
    this.local = new Map(); // id -> { cancel }
    this._panelOpen = false; // the ⇅ panel is shown (jobs-centre.js says so: jobs:shown)
    this.source = null;
    this._retryMs = 0; // the wait before reconnecting a stream the browser gave up on
    this._retryTimer = null;
    this._idleHideTimer = null;
    this._pausedWhileHidden = false;
    this._locked = false;
    this._wired = false;
    this._seq = 0;
    this._renderQueued = false;
  }

  // ---------- the ⇅ panel ----------

  /** Follows whether the ⇅ panel is shown, for File Explorer's button (pressed while it shows). */
  wirePanel() {
    if (this._panelWired) return;
    this._panelWired = true;
    KibotoEventBus.on('jobs:shown', (shown) => {
      this._panelOpen = Boolean(shown);
      document
        .querySelectorAll('.fm-btn-transfers-toggle')
        .forEach((b) => b.classList.toggle('active', this._panelOpen));
    });
  }

  get isOpen() {
    this.wirePanel();
    return this._panelOpen;
  }

  /** Opens the ⇅ panel on the person's own running work (Now, Mine), or closes it. Opening it
   * connects to the live list: from Start, the top bar or a link no File Explorer window has done
   * that yet. */
  toggle(show = null) {
    this.wirePanel();
    const open = show === null ? !this._panelOpen : show;
    if (open) this.connect();
    KibotoEventBus.emit(open ? 'jobs:open' : 'jobs:close', { tab: 'now', scope: 'mine' });
    return open;
  }

  async clearFinished() {
    for (const [id, task] of this.tasks) {
      // one a restart stopped waits for Resume or Dismiss, on the server too (clear_completed_tasks)
      if (!ACTIVE.has(task.status) && task.status !== 'interrupted') this.tasks.delete(id);
    }
    try {
      await api.delete('/api/fs/transfers/completed');
    } catch (_) {
      // nothing to clear on the server, or no permission: the list is cleared here anyway
    }
    this.render();
  }

  async onAction(e) {
    const btn = e.target instanceof Element ? e.target.closest('button[data-act]') : null;
    if (!btn) return;
    e.stopPropagation();
    const { act, id } = btn.dataset;
    if (this.local.has(id)) {
      if (act === 'cancel') this.local.get(id).cancel?.();
      return;
    }
    const failed = (err) =>
      showToast(
        t('transfers.action_failed', 'Could not {action} this transfer: {error}', { action: act, error: err.message }),
        'error'
      );
    const run = async () => {
      const res = await api.post(`/api/fs/transfers/${encodeURIComponent(id)}/${act}`, {});
      if (this.tasks.get(id)?.status !== 'interrupted') return;
      // REL-25: a transfer stopped by a restart is replaced by its rerun, or gone
      this.tasks.delete(id);
      if (res?.task) this.follow(res.task);
      if (act === 'undo' && res?.kept?.length) {
        showToast(
          t('transfers.undo_kept', 'Undone. Kept, because they were merged into existing folders: {names}', {
            names: res.kept.join(', '),
          }),
          'info'
        );
      }
      this.render();
    };
    if (act === 'undo') {
      showConfirmToast(
        t(
          'transfers.undo_confirm',
          'Undo this transfer? Copies go to Trash and moved items go back. Items merged into folders that already existed stay where they are.'
        ),
        () => run().catch(failed)
      );
      return;
    }
    try {
      await run();
    } catch (err) {
      failed(err);
    }
  }

  queueRender() {
    if (this._renderQueued) return;
    this._renderQueued = true;
    (window.requestAnimationFrame || ((fn) => setTimeout(fn, 16)))(() => {
      this._renderQueued = false;
      this.render();
    });
  }

  render() {
    // the ⇅ panel (jobs-centre.js) lists the transfers with the server's jobs and counts them
    KibotoEventBus.emit('transfers:changed', this);
    // File Explorer's Transfers button keeps its count
    const active = Array.from(this.tasks.values()).filter((tk) => ACTIVE.has(tk.status)).length;
    document.querySelectorAll('.fm-transfers-count-badge').forEach((badge) => {
      badge.textContent = active ? String(active) : '';
      badge.style.display = active ? 'inline-block' : 'none';
    });
  }

  /** How far a task is, 0 to 100, or null while its size is not known yet. */
  percentOf(task) {
    const s = task.status;
    if (s === 'completed') return 100;
    let pct = Number(task.percent) || 0;
    if (task.total_bytes > 0) pct = Math.max(pct, (task.processed_bytes / task.total_bytes) * 100);
    else if (task.total_files > 0) pct = Math.max(pct, (task.processed_files / task.total_files) * 100);
    else if (ACTIVE.has(s)) return null;
    return Math.max(0, Math.min(100, pct));
  }

  /** The buttons a task offers, as [action, label]: the same the Transfers panel had. */
  actsOf(task) {
    const s = task.status;
    const isLocal = this.local.has(task.id);
    const acts = [];
    if (!isLocal && s === 'running') acts.push(['pause', t('transfers.pause', 'Pause')]);
    if (!isLocal && s === 'paused') acts.push(['resume', t('transfers.resume', 'Resume')]);
    if (!isLocal && s === 'interrupted') {
      acts.push(['resume', t('transfers.resume', 'Resume')]);
      if (task.can_undo) acts.push(['undo', t('transfers.undo', 'Undo')]);
      acts.push(['dismiss', t('transfers.dismiss', 'Dismiss')]);
    }
    if (ACTIVE.has(s) && (!isLocal || this.local.get(task.id)?.cancel))
      acts.push(['cancel', t('transfers.cancel', 'Cancel')]);
    return acts;
  }

  /**
   * One task as a row of the ⇅ panel (jobs-centre.js), in the shape of the server's jobs: copies,
   * moves and archives from the server, uploads and deletes running in this browser (`mine`).
   */
  asJob(task) {
    const s = task.status;
    const isLocal = this.local.has(task.id);
    const skipped = task.result?.skipped || 0;
    let detail = '';
    if (ACTIVE.has(s)) detail = taskStatus(task);
    else if (s === 'completed' && (skipped || task.error)) detail = taskStatus(task);
    else if (s === 'failed') detail = task.error || '';
    return {
      id: String(task.id),
      kind: isLocal ? task.kind : 'transfer',
      title: taskLabel(task),
      status: JOB_STATUS[s] || 'running',
      owner: isLocal ? null : task.owner,
      mine: isLocal,
      percent: this.percentOf(task),
      detail,
      file: ACTIVE.has(s) ? task.current_file || '' : '',
      started_at: task.created_at || task.started_at || null,
      finished_at: task.completed_at || null,
      acts: this.actsOf(task),
    };
  }

  /** Every task as a row of the ⇅ panel. */
  asJobs() {
    return Array.from(this.tasks.values()).map((task) => this.asJob(task));
  }

  // ---------- server tasks ----------

  hasActiveTransfers() {
    for (const task of this.tasks.values()) {
      if (ACTIVE.has(task.status)) return true;
    }
    return false;
  }

  _hasAuth() {
    return typeof auth?.hasToken === 'function' ? auth.hasToken() : true;
  }

  _stopForSignOut() {
    if (this._idleHideTimer) {
      clearTimeout(this._idleHideTimer);
      this._idleHideTimer = null;
    }
    if (this._retryTimer) {
      clearTimeout(this._retryTimer);
      this._retryTimer = null;
    }
    this._retryMs = 0;
    this._pausedWhileHidden = false;
    if (this.source) {
      try {
        this.source.close();
      } catch (_) {
        /* ignore close errors */
      }
      this.source = null;
    }
  }

  /** Pause an idle SSE connection when the tab stays hidden >30s with no active transfers. */
  _onVisibilityChange() {
    if (typeof document === 'undefined') return;
    if (document.hidden) {
      if (this._idleHideTimer || !this.source) return;
      this._idleHideTimer = setTimeout(() => {
        this._idleHideTimer = null;
        if (document.hidden && this.source && !this.hasActiveTransfers()) {
          try {
            this.source.close();
          } catch (_) {
            /* ignore close errors */
          }
          this.source = null;
          this._pausedWhileHidden = true;
        }
      }, 30000);
      return;
    }
    if (this._idleHideTimer) {
      clearTimeout(this._idleHideTimer);
      this._idleHideTimer = null;
    }
    if (this._pausedWhileHidden) {
      this._pausedWhileHidden = false;
      if (!this._locked && this._hasAuth()) this.connect();
    }
  }

  /** Locking ends the stream and a refused reconnect (423, a proxy's 502) closes it for good:
   * a closed stream is opened again after a growing wait, and at once after unlocking (OS9-UI-4). */
  wireReconnect() {
    if (this._wired) return;
    this._wired = true;
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', () => this._onVisibilityChange());
    }
    KibotoEventBus.on('auth:logout', () => this._stopForSignOut());
    KibotoEventBus.on('auth:required', () => this._stopForSignOut());
    KibotoEventBus.on('auth:locked', () => {
      this._locked = true;
    });
    KibotoEventBus.on('auth:unlocked', () => {
      this._locked = false;
      this._pausedWhileHidden = false;
      if (!this._hasAuth()) return;
      if (this.source && this.source.readyState !== 2) return; // still open
      clearTimeout(this._retryTimer);
      this._retryTimer = null;
      this._retryMs = 0;
      this.source = null;
      this.connect();
    });
  }

  onStreamError(source) {
    if (this.source !== source || source.readyState !== 2) return; // the browser retries an open one itself
    this.source = null;
    if (this._locked || this._pausedWhileHidden || this._retryTimer || !this._hasAuth()) return;
    this._retryMs = Math.min(60000, this._retryMs ? this._retryMs * 2 : 2000);
    this._retryTimer = setTimeout(() => {
      this._retryTimer = null;
      if (!this._locked && !this._pausedWhileHidden && this._hasAuth()) this.connect();
    }, this._retryMs);
  }

  connect() {
    this.wireReconnect();
    this._pausedWhileHidden = false;
    if (this.source || typeof EventSource === 'undefined') return;
    try {
      const source = new EventSource(signedUrl('/api/fs/transfers/stream'));
      this.source = source;
      source.addEventListener('error', () => this.onStreamError(source));
      this.source.addEventListener('snapshot', (e) => {
        this._retryMs = 0;
        try {
          for (const task of JSON.parse(e.data).tasks || []) this.update(task);
        } catch (_) {
          // a malformed event: the next update brings the full task again
        }
      });
      this.source.addEventListener('task_update', (e) => {
        try {
          const data = JSON.parse(e.data);
          if (data && data.task) this.update(data.task);
        } catch (_) {
          // as above
        }
      });
      // a change made elsewhere (another window, another browser): the windows showing those folders reload
      this.source.addEventListener('fs_change', (e) => {
        try {
          const data = JSON.parse(e.data);
          if (data && Array.isArray(data.dirs)) KibotoEventBus.emit('fm:refresh', { dirs: data.dirs });
        } catch (_) {
          // as above
        }
      });
      // a folder a window follows changed (live folders, ADR 0019): fm-live.js reloads it or offers Refresh
      this.source.addEventListener('dir_changed', (e) => {
        try {
          const data = JSON.parse(e.data);
          if (data && Array.isArray(data.dirs)) KibotoEventBus.emit('fm:live', data);
        } catch (_) {
          // as above
        }
      });
    } catch (_) {
      this.source = null;
    }
  }

  update(task) {
    const prev = this.tasks.get(task.id);
    const merged = { ...prev, ...task };
    if (prev?.label && !task.label) merged.label = prev.label;
    this.tasks.set(task.id, merged);
    if (!ACTIVE.has(merged.status)) this.finished(merged);
    this.queueRender();
  }

  /** Follows an operation started here: the ⇅ button pulses if it takes a while (the panel stays
   *  as it is), and a toast reports how it ended. */
  follow(task, { label = '', onDone = null } = {}) {
    if (label) task.label = label;
    if (!task.created_at) task.created_at = Date.now() / 1000;
    this.watch.set(task.id, { onDone });
    this.update(task);
    setTimeout(() => {
      const now = this.tasks.get(task.id);
      if (now && ACTIVE.has(now.status) && !this.isOpen) KibotoEventBus.emit('jobs:pulse');
    }, PULSE_AFTER_MS);
  }

  finished(task) {
    const w = this.watch.get(task.id);
    if (!w) return;
    this.watch.delete(task.id);
    const label = taskLabel(task);
    if (task.status === 'completed' && !task.error) {
      showToast(t('transfers.toast_done', '{label}: done', { label }), 'success');
    } else if (task.status === 'completed') {
      // the row stays in Files' tray with Details and Hide; no system path in the message
      showToast(
        t(
          'transfers.toast_some_failed',
          '{label}: finished, but {n, plural, one {# item} other {# items}} failed. Details are in the transfer list.',
          { label, n: failedCount(task) || 1 }
        ),
        'warning'
      );
    } else if (task.status === 'failed') {
      showToast(t('transfers.toast_failed', '{label} failed: {error}', { label, error: whyFailed(task) }), 'error');
    } else if (task.status === 'cancelled' && Number(task.processed_files) > 0) {
      showToast(t('transfers.toast_cancel_said', '{label}: {said}', { label, said: cancelledText(task) }), 'info');
    }
    // the windows showing the folders it touched reload; a browser-side job (an upload, a delete)
    // is announced by the window that ran it, once
    if (!String(task.id).startsWith('local-')) KibotoEventBus.emit('fm:refresh', { dirs: taskDirs(task) });
    if (typeof w.onDone === 'function') {
      try {
        w.onDone(task);
      } catch (_) {
        // a caller's follow-up must not break the panel
      }
    }
  }

  /** Starts a background copy, move, merge or duplicate and follows it. */
  async startTransfer({
    sources,
    destinationDir,
    action = 'copy',
    policy = 'merge',
    policies = null,
    targetNames = null,
    kind = '',
    label = '',
    onDone = null,
    leaveEncryptionOk = false,
  }) {
    this.connect();
    const body = { sources, destination_dir: destinationDir, action, collision_policy: policy };
    if (leaveEncryptionOk) body.leave_encryption_ok = true;
    if (policies && Object.keys(policies).length) body.policies = policies; // a choice per item, by name
    if (targetNames) body.target_names = targetNames;
    if (kind) body.kind = kind;
    try {
      const res = await api.post('/api/fs/transfer/async', body);
      this.follow(
        res.task || { id: res.task_id, status: 'pending', action, sources, destination: destinationDir, kind },
        { label, onDone }
      );
      return res.task_id;
    } catch (err) {
      // files leaving an encrypted folder for a cloud that doesn't encrypt: asked, then sent again
      const retry = () =>
        this.startTransfer({
          sources,
          destinationDir,
          action,
          policy,
          policies,
          targetNames,
          kind,
          label,
          onDone,
          leaveEncryptionOk: true,
        });
      if (askLeavingEncryption(err, retry)) return null;
      showToast(t('transfers.start_failed', 'Could not start: {error}', { error: err.message }), 'error');
      return null;
    }
  }

  /** Follows a server task started elsewhere (archive create/extract). */
  followServerTask(res, fallback, opts = {}) {
    this.connect();
    this.follow(res.task || { id: res.task_id, status: 'pending', ...fallback }, opts);
  }

  // ---------- browser-side operations (uploads, deletes) ----------

  /** Shows an operation that runs in the browser; returns a handle to report progress. */
  startLocal({ kind, label, totalFiles = 0, totalBytes = 0, cancel = null }) {
    const id = `local-${++this._seq}`;
    this.local.set(id, { cancel });
    const task = {
      id,
      kind,
      action: kind,
      label,
      status: 'running',
      created_at: Date.now() / 1000,
      total_files: totalFiles,
      processed_files: 0,
      total_bytes: totalBytes,
      processed_bytes: 0,
      percent: 0,
      current_file: '',
    };
    const started = Date.now();
    this.follow(task, { label });
    const self = this;
    return {
      id,
      /** @param {{ files?: number, bytes?: number, current?: string }} [p] */
      progress({ files, bytes, current } = {}) {
        const tk = self.tasks.get(id);
        if (!tk || !ACTIVE.has(tk.status)) return;
        if (files != null) tk.processed_files = files;
        if (bytes != null) tk.processed_bytes = bytes;
        if (current != null) tk.current_file = current;
        const elapsed = (Date.now() - started) / 1000;
        if (tk.total_bytes) {
          tk.percent = (tk.processed_bytes / tk.total_bytes) * 100;
          tk.speed_bps = elapsed > 0.5 ? tk.processed_bytes / elapsed : 0;
          tk.eta_seconds = tk.speed_bps > 1024 ? (tk.total_bytes - tk.processed_bytes) / tk.speed_bps : null;
        } else if (tk.total_files) {
          tk.percent = (tk.processed_files / tk.total_files) * 100;
        }
        self.queueRender();
      },
      finish(status = 'completed', error = null) {
        const tk = self.tasks.get(id);
        if (!tk) return;
        self.update({
          ...tk,
          status,
          error,
          percent: status === 'completed' ? 100 : tk.percent,
          speed_bps: 0,
          eta_seconds: null,
          completed_at: Date.now() / 1000, // where it goes in the ⇅ panel's Finished list
        });
        self.local.set(id, {});
      },
    };
  }
}

export const transferCenter = new TransferCenter();
transferCenter.wirePanel(); // File Explorer's button follows the panel however it was opened or closed

if (typeof window !== 'undefined') window.transferCenter = transferCenter;
