/**
 * The details window of an app, under its title: why it stopped (or why it needs a look) in words,
 * with the facts behind it (exit code, out of memory, restarts, when, whether it starts again by
 * itself) and the last health checks; "Show the log", and Dismiss for a stop that is fine. It said
 * EXITED and nothing else. A start Docker refused names its cause (a taken port and who holds it, a
 * folder that is not there) with the fix beside it (P1-2). Below the overview: what new versions do, the way back, restore and access.
 */
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { formatDateTime } from '../format.js';
import { conditionOf, conditionView, condInfo, isDismissed, startErrorWords } from './app-condition.js';
import { asApp, choiceOf, mayChangeAccess, openAppRestore, setDismissed } from './app-more.js';
import { chooseUpdates, askGoBack, updateChoiceWord } from './app-rows.js';

const STOPPED = ['crashed', 'dead', 'stopped', 'finished', 'created'];
const LOOK = ['unhealthy', 'restarting'];

/** Whether it starts again by itself, in words; the server's will_restart wins over the policy's name. */
export function restartWords(policy, willRestart = null) {
  const p = String(policy || 'no');
  if (willRestart === false || p === 'no' || p === '') return t('apv.why_policy_no', "It won't restart by itself.");
  if (p === 'on-failure') return t('apv.why_policy_failure', 'It starts again by itself after an error.');
  if (p === 'unless-stopped') return t('apv.why_policy_unless', 'It starts again by itself, unless you stopped it.');
  return t('apv.why_policy_always', 'It always starts again by itself.');
}

/** What an exit code usually means, in a few words ('' when it says nothing in particular). */
export function exitCodeWords(code, oom = false) {
  if (oom || code === 137) return t('apv.code_137', 'ended from outside, often for using too much memory');
  if (code === 0) return t('apv.code_0', 'it ended normally');
  if (code === 143) return t('apv.code_143', 'asked to stop');
  if (code === 126 || code === 127) return t('apv.code_127', 'its start command could not run');
  if (code === 1) return t('apv.code_1', 'the app reported an error');
  return '';
}

/**
 * The block's facts for a container: null when there is nothing to explain (it simply runs).
 * @param {any} c a container as the list or the details window has it (condition, state, restart policy)
 */
export function whyFacts(c) {
  const condition = conditionOf(c);
  if (!STOPPED.includes(condition) && !LOOK.includes(condition)) return null;
  const info = condInfo(c);
  if (condition === 'stopped' && !info.kind && info.exit_code == null) return null; // an old server, stopped by someone
  const startError = info.start_error && typeof info.start_error === 'object' ? info.start_error : null;
  // nothing to explain, unless Docker refused to start it
  if (!startError && (info.kind === 'stopped_by_you' || info.kind === 'never_started')) return null;
  const view = conditionView(c);
  const start = startErrorWords(startError);
  const facts = [];
  if (startError && !start && startError.text) facts.push([t('apv.why_docker_said', 'Docker said'), startError.text]);
  if (info.exit_code != null) {
    const why = exitCodeWords(info.exit_code, info.oom || info.kind === 'oom');
    facts.push([t('apv.why_code', 'Exit code'), why ? `${info.exit_code} (${why})` : String(info.exit_code)]);
  }
  if (info.oom || info.kind === 'oom')
    facts.push([t('apv.why_oom', 'Out of memory'), t('apv.why_oom_yes', 'Yes: it used more memory than it may.')]);
  if (info.restart_count)
    facts.push([
      t('apv.why_restarts', 'Restarts'),
      t('apv.why_restarts_n', '{count, plural, one {# time} other {# times}}', { count: info.restart_count }),
    ]);
  if (info.finished_at) facts.push([t('apv.why_when', 'When'), formatDateTime(info.finished_at, undefined, '')]);
  const policy = info.restart_policy ?? c.restart_policy;
  if (policy !== undefined || info.will_restart !== undefined)
    facts.push([t('apv.why_policy', 'Starts again'), restartWords(policy, info.will_restart ?? null)]);
  const health = info.health && Array.isArray(info.health.log) ? info.health : null;
  const isOom = Boolean(info.oom || info.kind === 'oom' || Number(info.exit_code) === 137);
  const oomHint = isOom
    ? t(
        'apv.oom_hint',
        'Memory limit reached (Exit 137 / OOM). Try raising this app’s memory limit in Edit, or check the logs for a memory spike.'
      )
    : '';
  return {
    title: startError
      ? t('apv.why_title_start', 'Why it did not start')
      : LOOK.includes(condition)
        ? t('apv.why_title_look', 'Why it needs a look')
        : condition === 'finished'
          ? t('apv.why_title_done', 'Why it is not running')
          : t('apv.why_title', 'Why it stopped'),
    look: start ? 'crit' : view.look,
    lead: start ? start.lead : view.why || view.word,
    fix: start ? { text: start.fix, kind: startError.kind, path: String(startError.path || '') } : null,
    facts,
    oomHint,
    health,
    canDismiss: ['crashed', 'dead', 'restarting', 'unhealthy'].includes(condition) && Boolean(info.kind),
    dismissed: isDismissed(c),
  };
}

/** The block as HTML (every value escaped). */
export function whyStoppedHtml(f) {
  if (!f) return '';
  const checks = f.health ? f.health.log.slice(-5).reverse() : [];
  return String(html`<div class="ci-why-head">
      <h3 class="ci-why-title" id="ci-why-title">${f.title}</h3>
      ${f.dismissed ? html`<span class="cw-seen-tag">${t('apv.seen', 'Seen')}</span>` : ''}
    </div>
    <p class="ci-why-lead">${f.lead}</p>
    ${f.fix ? html`<p class="ci-why-lead" data-why-fix="${f.fix.kind}">${f.fix.text}</p>` : ''}
    ${f.oomHint ? html`<p class="ci-why-oom-hint" data-why-oom-hint>${f.oomHint}</p>` : ''}
    ${f.facts.length ? html`<dl class="ci-why-facts">${f.facts.map(([k, v]) => html`<div class="ci-why-fact"><dt>${k}</dt><dd>${v}</dd></div>`)}</dl>` : ''}
    ${
      checks.length
        ? html`<details class="ci-why-health"><summary>${t('apv.why_health', 'Last health checks ({status})', { status: f.health.status || '?' })}</summary>
          <ol class="ci-why-checks">${checks.map(
            (h) =>
              html`<li><span class="ci-why-check-meta">${formatDateTime(h.at, undefined, '')} · ${t('apv.why_code', 'Exit code')} ${h.exit_code ?? '?'}</span><pre class="ci-why-out">${String(h.output || '').trim() || t('apv.why_no_output', '(no output)')}</pre></li>`
          )}</ol></details>`
        : ''
    }
    <div class="ci-why-actions">
      ${fixButtons(f.fix)}
      ${f.oomHint ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-why="memory">${t('apv.raise_memory', 'Raise memory limit')}</button>` : ''}
      <button type="button" class="btn-pill-toggle is-small" data-why="log">${t('appmenu.log', 'Show the log')}</button>
      ${
        f.canDismiss
          ? f.dismissed
            ? html`<button type="button" class="btn-pill-toggle is-small" data-why="undismiss">${t('apv.undismiss', 'Count this stop again')}</button>`
            : html`<button type="button" class="btn-pill-toggle is-small" data-why="dismiss">${t('apv.dismiss', 'Dismiss: this stop is fine')}</button>`
          : ''
      }
    </div>`);
}

/** The fix beside a refused start: change the port, or make the folder or pick another. */
function fixButtons(fix) {
  if (fix?.kind === 'port_in_use')
    return html`<button type="button" class="btn-pill-toggle is-small is-primary" data-why="ports">${t('apv.fix_port', 'Change the port')}</button>`;
  if (fix?.kind === 'folder_missing')
    return html`<button type="button" class="btn-pill-toggle is-small is-primary" data-why="mkdir">${t('apv.fix_mkdir', 'Make the folder')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-why="folders">${t('apv.fix_folder', 'Pick another folder')}</button>`;
  return '';
}

/** Makes the missing folder through the Files rules (who may write where); true when it is there. */
export async function makeMissingFolder(path) {
  try {
    await api.post('/api/mkdir', { path });
  } catch (err) {
    showToast(
      t('apv.fix_mkdir_failed', 'The folder {path} could not be made: {error}', {
        path,
        error: /** @type {Error} */ (err).message,
      }),
      'error'
    );
    return false;
  }
  showToast(t('apv.fix_mkdir_done', 'The folder {path} is there now. Start the app again.', { path }), 'success');
  return true;
}

/**
 * Draws the block into `el` (hidden when there is nothing to explain).
 * @param {HTMLElement | null} el
 * @param {any} c
 * @param {{ showLog: () => unknown, reload?: () => unknown, showTab?: (tab: string) => unknown }} ctx
 */
export function renderWhyStopped(el, c, ctx) {
  if (!el) return;
  const f = c ? whyFacts(c) : null;
  el.hidden = !f;
  el.innerHTML = whyStoppedHtml(f);
  if (!f) return;
  el.dataset.look = f.look;
  el.setAttribute('aria-labelledby', 'ci-why-title');
  el.onclick = async (e) => {
    const btn = /** @type {HTMLElement} */ (e.target).closest('[data-why]');
    if (!btn) return;
    const what = /** @type {HTMLElement} */ (btn).dataset.why;
    if (what === 'log') ctx.showLog();
    else if (what === 'ports') ctx.showTab?.('ports');
    else if (what === 'folders' || what === 'memory') ctx.showTab?.('edit');
    else if (what === 'mkdir') {
      if (f.fix?.path && (await makeMissingFolder(f.fix.path))) await ctx.reload?.();
    } else if (await setDismissed(c.id, what === 'dismiss', c.name)) await ctx.reload?.();
  };
}

/** The container as the details window knows it, in the list's shape (condition, state, restart policy). */
export function detailsAsContainer(details, cid, name) {
  const ov = details?.overview || {};
  return {
    id: cid,
    name: ov.name || name,
    state: ov.state || (ov.running ? 'running' : 'exited'),
    status: ov.status || '',
    restart_policy: ov.restart_policy || '',
    condition: details?.condition || ov.condition || ov.condition_kind || '',
    reason: ov.reason || '',
    exit_code: ov.exit_code ?? null,
    restart_count: ov.restart_count || 0,
    stack: details?.stack || '',
  };
}

/**
 * "New versions", the way back, restore and access, in the details window's overview.
 * @param {HTMLElement | null} el
 * @param {any} c detailsAsContainer(...)
 */
export async function renderInspectorExtras(el, c, opts = { heading: true }) {
  if (!el) return;
  // each read stands alone: without one, the choice says "Tell me about them" and no way back shows
  const [cache, wayBack] = await Promise.all([
    api.get('/api/docker/updates/status', { ttlMs: 10000 }).catch(() => null),
    api
      .get('/api/docker/apps/way-back')
      .then((r) => r?.apps || {})
      .catch(() => ({})),
  ]);
  const key = c.stack || c.name;
  const app = c.__app ? c : c.stack ? { name: c.stack, stack: c.stack, parts: [c] } : asApp(c);
  const access = typeof (/** @type {any} */ (window).openAppAccess) === 'function' && mayChangeAccess();
  el.innerHTML = html`${opts.heading ? html`<div class="ci-xs-bold-strong">${t('apv.ci_more', 'Versions, backups and access')}</div>` : ''}
    <div class="ci-more-row">
      <button type="button" class="btn-pill-toggle is-small" data-more="updates">🔔 ${t('appmenu.updates', 'New versions: {choice}', { choice: updateChoiceWord(choiceOf(c, cache)) })}</button>
      ${wayBack[key] ? html`<button type="button" class="btn-pill-toggle is-small" data-more="back">↩️ ${t('appmenu.go_back', 'Go back to the version before')}</button>` : ''}
      <button type="button" class="btn-pill-toggle is-small" data-more="restore">↩ ${t('apv.restore_from', 'Restore from a backup')}</button>
      ${access ? html`<button type="button" class="btn-pill-toggle is-small" data-more="access">🔐 ${t('apv.access', 'Who can open it')}</button>` : ''}
    </div>`;
  el.hidden = false;
  const reload = () => renderInspectorExtras(el, c, opts);
  el.onclick = (e) => {
    const what = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-more]'))
      ?.dataset.more;
    if (what === 'updates') chooseUpdates(app, reload);
    else if (what === 'back') askGoBack(app, reload);
    else if (what === 'restore') openAppRestore(key);
    else if (what === 'access') /** @type {any} */ (window).openAppAccess?.(key);
  };
}
