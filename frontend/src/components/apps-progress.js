/** Apps → Updates follows the same jobs as Tasks. Never turn the job's weighted
 * percent into download bytes or a time estimate. Byte counts come from the copy or Docker. */
import { api } from '../api.js';
import { formatBytes } from '../format.js';
import { t } from '../i18n.js';
import { skippedSaid } from './app-backup-said.js';
import { updateLineText } from './app-more.js';

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** A stack has one result, but each row has its own download and restart.
 * The server may still roll back a verified part until the whole app passes. */
function partStage(part) {
  switch (part?.state) {
    case 'waiting':
      return { phase: 2, text: t('uf.wait_pull', 'Waiting to download…'), fraction: 0 };
    case 'pulling':
      return {
        phase: 2,
        text: t('uf.download', 'Downloading the update…'),
        note: part.bytes > 0 ? t('uf.downloaded', '{size} downloaded', { size: formatBytes(part.bytes) }) : '',
      };
    case 'ready':
      return { phase: 2, text: t('uf.ready', 'Downloaded. Waiting to apply…'), fraction: 1 };
    case 'started':
      return { phase: 3, text: t('uf.started', 'Started. Waiting for checks…'), fraction: 1 };
    case 'checked':
      return { phase: 4, text: t('uf.other', 'Waiting for the rest of the app…'), fraction: 1 };
    default:
      return null; // the current restart or health check has the job's own detail
  }
}

export function updateStage(job, name = '', grouped = false) {
  const p = job.detail_params || {};
  const parts = grouped ? Object.values(p.update_parts || {}) : [];
  // A project can share its name with one of its containers. Its summary covers all of them.
  if (parts.length > 1 && job.detail_id === 'jobs.d.apply_getting') {
    return {
      phase: 2,
      text: t('uf.download', 'Downloading the update…'),
      note: t('uf.parts_ready', '{n} of {total} downloaded', {
        n: parts.filter((part) => part.state === 'ready').length,
        total: parts.length,
      }),
    };
  }
  const part = partStage(grouped ? (parts.length === 1 ? parts[0] : null) : p.update_parts?.[name]);
  if (part) return part;
  const slow = p.slow_id ? t(p.slow_id, p.slow || '') : '';
  switch (job.detail_id) {
    case 'jobs.d.app_copy_first':
      return { phase: 1, text: t('uf.prepare', 'Preparing the backup…'), note: slow };
    case 'jobs.d.app_copy_of':
    case 'jobs.d.app_copy_sofar':
    case 'jobs.d.app_copy_asleep': {
      const done = formatBytes(p.done_bytes);
      const measured = p.total_bytes > 0 && p.done_bytes >= 0 && p.done_bytes <= p.total_bytes;
      const bytes = measured
        ? t('uf.bytes', '{done} of {total} copied', { done, total: formatBytes(p.total_bytes) })
        : t('uf.copied', '{done} copied', { done });
      return {
        phase: 1,
        text: t('uf.copy', 'Backing up app data…'),
        note: [bytes, slow].filter(Boolean).join(' · '),
        fraction: measured ? p.done_bytes / p.total_bytes : null,
      };
    }
    case 'jobs.d.apply_getting':
      return { phase: 2, text: t('uf.download', 'Downloading the update…') };
    case 'appact.restart_doing':
      return {
        phase: 3,
        text: t('uf.apply', 'Applying the update…'),
        note: t('uf.brief', 'The app may be unavailable briefly.'),
      };
    case 'jobs.d.app_checking': {
      // A slow health probe and a timed restart watch may run side by side.
      const watch = !grouped && p.update_parts?.[name]?.duration ? p.update_parts[name] : p;
      return {
        phase: 4,
        text: t('uf.verify', 'Checking that the app stays running…'),
        note:
          watch.duration > 0
            ? t('uf.watch', 'Watching for restarts · {elapsed} of {duration} s', {
                elapsed: watch.elapsed,
                duration: watch.duration,
              })
            : t('uf.health', 'Waiting for the app’s health check.'),
      };
    }
    case 'jobs.d.app_going_back':
    case 'jobs.d.app_restoring':
      return { phase: 0, text: t('jobs.d.app_restoring', 'Restoring the previous version') };
    default:
      return { phase: 0, text: t('uf.start', 'Preparing the update…') };
  }
}

function result(status, text = '') {
  return { status, text, phase: 0 };
}

const done = () => result('updated', t('uf.done', 'Update complete.'));
const uncertain = () =>
  result('unknown', t('uf.unknown', 'Check Tasks before trying again. The update may still be running.'));

/** One in-memory run per Apps window. Save only the rows shown at confirmation,
 * since Docker assigns a new ID and may briefly remove an app during recreation. */
export class AppUpdateRun {
  /** @param {any[]} rows @param {() => void} redraw */
  constructor(rows, redraw) {
    this.rows = rows;
    this.order = rows.map((c) => c.name);
    this.grouped = new Set(rows.filter((c) => c.__app).map((c) => c.name));
    this.redraw = redraw;
    this.active = true;
    this.items = new Map(rows.map((c) => [c.name, result('waiting', t('uf.queued', 'Queued'))]));
    this.id = '';
    this.redrawPending = false;
  }

  visibleRows(live) {
    const byName = new Map(live.map((c) => [c.name, c]));
    for (const row of this.rows) if (this.items.has(row.name)) byName.set(row.name, row);
    return [...new Set([...this.order, ...byName.keys()])].map((name) => byName.get(name)).filter(Boolean);
  }

  fail(e) {
    for (const [name, item] of this.items) {
      if (['running', 'waiting'].includes(item.status))
        this.items.set(
          name,
          e.status === 0 || e instanceof TypeError
            ? uncertain()
            : result('failed', e.message || t('uf.failed', 'Update failed.'))
        );
    }
  }

  set(name, item) {
    if (!this.active) return;
    const old = this.items.get(name);
    if (
      old &&
      old.status === item.status &&
      old.phase === item.phase &&
      old.text === item.text &&
      old.note === item.note &&
      old.fraction === item.fraction
    )
      return;
    this.items.set(name, item);
    // One pass over the list per report, even when a batch finishes many rows at once.
    if (this.redrawPending) return;
    this.redrawPending = true;
    queueMicrotask(() => {
      this.redrawPending = false;
      if (this.active) this.redraw();
    });
  }

  /** A batch can name a Compose project even in the detailed container view. */
  names(app) {
    return this.rows.filter((c) => (c.stack || c.name) === app).map((c) => c.name);
  }

  /** Read only the signed-in user's visible jobs. A single synchronous update
   * registers its task by app name. Pin its ID once found, never match old history by name. */
  async sample(batch = false) {
    const data = await api.get('/api/jobs').catch(() => null);
    if (!this.active || !data) return null;
    const row = this.rows[0];
    const job = (data.active || []).find((j) =>
      this.id ? j.id === this.id : j.kind === 'app_update' && j.title_params?.name === row.name
    );
    if (!job) return this.id ? (data.history || []).find((j) => j.id === this.id) : null;
    this.id = job.id;
    const names = batch ? this.names(job.detail_params?.update_app) : [row.name];
    for (const name of names) {
      const state = this.items.get(name)?.status;
      if (state === 'waiting' || state === 'running')
        this.set(name, { status: 'running', ...updateStage(job, name, this.grouped.has(name)) });
    }
    return job;
  }

  /** Live status while the normal write handles password and database prompts.
   * A lost response never resubmits a write. Follow the known job to its end. */
  async single(send) {
    const name = this.rows[0].name;
    this.set(name, result('running', t('uf.start', 'Preparing the update…')));
    let timer;
    let observing = true;
    const tick = async () => {
      if (!document.hidden) await this.sample();
      if (observing && this.active) timer = setTimeout(tick, 1200);
    };
    timer = setTimeout(tick, 250);
    try {
      const response = await send();
      const skipped = skippedSaid(response);
      this.set(name, skipped ? result('updated', skipped) : done());
    } catch (err) {
      const e = /** @type {any} */ (err);
      if (e.error === 'cancelled' || e.body?.error === 'cancelled') this.items.clear();
      else if (e.error === 'update_rolled_back' || e.body?.error === 'update_rolled_back') {
        // With no persistent folders the server reports false and an empty copy location.
        const incomplete = e.body?.stuck?.length || (e.body?.data_back === false && e.body?.data_kept_in !== '');
        this.set(
          name,
          result(
            incomplete ? 'failed' : 'rolled_back',
            incomplete
              ? t('uf.incomplete', 'Restoration was incomplete. Check Tasks before continuing.')
              : t('uf.restored', 'The new version failed its check. The previous version was restored.')
          )
        );
      } else if (e.status === 0 || e instanceof TypeError) {
        observing = false;
        clearTimeout(timer);
        await this.follow();
      } else this.set(name, result('failed', e.message || t('uf.failed', 'Update failed.')));
    } finally {
      observing = false;
      clearTimeout(timer);
    }
  }

  /** A Compose job or a single update whose write timed out. */
  async follow() {
    const name = this.rows[0].name;
    let missing = 0;
    while (this.active) {
      const job = await this.sample();
      if (job) {
        missing = 0;
        if (job.status === 'done') return this.set(name, done());
        if (!['running', 'queued', 'pending'].includes(job.status))
          return this.set(
            name,
            result(
              'failed',
              job.error_id
                ? t(job.error_id, job.error, job.error_params || {})
                : job.error || t('uf.failed', 'Update failed.')
            )
          );
      } else if (++missing >= 3) return this.set(name, uncertain());
      await wait(1200);
    }
  }

  /** The report is authoritative for each result. The Jobs detail only describes
   * the current step, and may be a tick ahead of or behind the report. */
  async batch(started) {
    this.id = started.job_id || started.job;
    if (!this.id) {
      this.items.clear();
      return;
    }
    let missing = 0;
    while (this.active) {
      const [report] = await Promise.all([
        api.get('/api/docker/updates/jobs/' + encodeURIComponent(this.id)).catch(() => null),
        document.hidden ? null : this.sample(true),
      ]);
      if (report) {
        missing = 0;
        for (const line of report.apps || []) {
          if (['waiting', 'running'].includes(line.status)) continue;
          for (const name of this.names(line.app)) {
            if (['waiting', 'running'].includes(this.items.get(name)?.status))
              this.set(name, line.status === 'updated' ? done() : result(line.status, updateLineText(line)));
          }
        }
        if (report.finished) break;
      } else if (++missing >= 3) break;
      await wait(1500);
    }
    for (const [name, item] of this.items) {
      if (['waiting', 'running'].includes(item.status)) this.set(name, uncertain());
    }
  }
}
