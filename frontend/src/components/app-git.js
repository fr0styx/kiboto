/**
 * An app whose Compose file follows a Git repository (ADR 0011). Connect: the file is fetched once
 * and shown with what applying it would do; nothing runs until Apply. Following: look for changes,
 * apply the commit you saw, and choose how it is looked after (on a timer, tell or apply by itself
 * when healthy, a webhook from the home network). All of it is off until chosen.
 * The server decides (/api/docker/apps/{name}/git); this dialog only words it.
 */
import '../styles/app-git-lazy.css';
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast } from '../toast.js';
import { serverSaid } from '../server-text.js';
import { copyText } from '../utils.js';
import { formatDate } from '../format.js';
import { applyQuestion, followJob, stepLines } from './stack-apply.js';
import { withElevationPassword } from './elevation-password.js';
import { sheetHeadHtml, wireSheetX, SHEET_ICONS } from './sheet-head.js';
import { iconSvg } from './apps-icons.js';

/** The sheet's head: Follow a Git repository, for this app. */
const gitHead = (name) =>
  sheetHeadHtml({
    icon: 'git',
    id: 'ag-title',
    title: t('appgit.menu', 'Follow a Git repository'),
    sub: t('appgit.sub', '{name} takes its Compose file from it', { name }),
  });

export const gitUrl = (name, tail = '') => `/api/docker/apps/${encodeURIComponent(name)}/git${tail}`;
export const POLLS = [0, 15, 60, 360, 1440];
const short = (commit) => String(commit || '').slice(0, 7);
const errText = (err) => serverSaid(err?.body, err instanceof Error ? err.message : String(err));

/** How often Kiboto looks for a change, in words. */
export function pollWord(minutes) {
  if (!minutes) return t('appgit.poll_off', 'Only when I press “Look for changes”');
  if (minutes < 60) return t('appgit.poll_min', 'Every {n, plural, one {# minute} other {# minutes}}', { n: minutes });
  if (minutes === 60) return t('appgit.poll_hour', 'Every hour');
  if (minutes === 1440) return t('appgit.poll_day', 'Once a day');
  return t('appgit.poll_hours', 'Every {n, plural, one {# hour} other {# hours}}', { n: Math.round(minutes / 60) });
}

/** What a look found, as HTML: the commit, what happens to each part, the difference. */
export function changeHtml(found) {
  if (!found?.changed)
    return html`<p class="ag-help">${t('appgit.same', 'Nothing new: the app runs commit {commit}.', { commit: short(found?.commit) })}</p>`;
  const elevated = (found.plan?.elevated || []).length > 0;
  return html`<div class="ag-change">
    <p class="ag-commit"><strong>${t('appgit.commit', 'Commit {commit}', { commit: short(found.commit) })}</strong> ${found.message || ''}</p>
    <ul class="ag-steps">${stepLines(found.plan?.steps).map((line) => html`<li>${line}</li>`)}</ul>
    ${elevated ? html`<p class="ag-warn" role="note">${t('appgit.elevated', 'This version asks for access to the machine itself. Look at it closely before you apply it.')}</p>` : ''}
    ${found.diff ? html`<details class="ag-diff"><summary>${t('appgit.diff', 'What changed in the file')}</summary><pre>${found.diff}</pre></details>` : ''}
    ${
      found.env_example
        ? html`<details class="ag-diff"><summary>${t('appgit.env_example', 'Settings the repository suggests (.env.example)')}</summary>
            <p class="ag-help">${t('appgit.env_note', 'Your .env stays on this Kiboto and is never taken from the repository. Copy what you need into the app’s Environment tab.')}</p>
            <pre>${found.env_example}</pre></details>`
        : ''
    }
  </div>`;
}

/** The connect form; `view` (Change, while it follows): its repository filled in, and Back. */
export function connectHtml(name, view = null) {
  const v = view || { url: '', ref: '', path: 'compose.yaml', also: [] };
  return html`${gitHead(name)}
    <p class="ag-help">${t('appgit.intro', 'Kiboto reads the Compose file from the repository, shows what would change, and applies it only when you press Apply. Your .env stays on this Kiboto.')}</p>
    <label class="ag-field"><span>${t('appgit.url', 'Repository address (https)')}</span>
      <input id="ag-url" type="url" required placeholder="https://github.com/you/apps" autocomplete="off" value="${v.url}" /></label>
    <div class="ag-two">
      <label class="ag-field"><span>${t('appgit.ref', 'Branch or tag (empty: the main branch)')}</span>
        <input id="ag-ref" type="text" autocomplete="off" value="${v.ref || ''}" /></label>
      <label class="ag-field"><span>${t('appgit.path', 'Compose file in the repository')}</span>
        <input id="ag-path" type="text" value="${v.path || 'compose.yaml'}" autocomplete="off" /></label>
    </div>
    <label class="ag-field"><span>${t('appgit.also', 'Files or folders next to it to copy too (optional, comma between)')}</span>
      <input id="ag-also" type="text" placeholder="config/" autocomplete="off" value="${(v.also || []).join(', ')}" /></label>
    <details class="ag-diff"><summary>${t('appgit.private_repo', 'A private repository')}</summary>
      <p class="ag-help">${t('appgit.token_help', 'Make a token that can only read this repository. Kiboto keeps it sealed and never shows it again.')}</p>
      <div class="ag-two">
        <label class="ag-field"><span>${t('appgit.user', 'User name (if the service asks for one)')}</span>
          <input id="ag-user" type="text" autocomplete="off" /></label>
        <label class="ag-field"><span>${t('appgit.token', 'Read-only token')}</span>
          <input id="ag-token" type="password" autocomplete="new-password" /></label>
      </div>
    </details>
    <p class="ag-msg" id="ag-msg" role="status"></p>
    <div class="ag-actions kb-sheet-acts">
      ${
        view
          ? html`<button type="button" class="btn-pill-toggle" id="ag-back">${t('appgit.back', 'Back')}</button>`
          : html`<button type="button" class="btn-pill-toggle" id="ag-close">${t('common.close', 'Close')}</button>`
      }
      <button type="submit" class="btn-pill-toggle is-primary" id="ag-go">${t('appgit.connect', 'Read the file')}</button>
    </div>`;
}

/** A sentence with a commit in it, the commit in a code face. */
const withCommit = (words, commit) => {
  const [before, after = ''] = words.split('\u0000');
  return html`${before}<code class="ag-sha">${short(commit)}</code>${after}`;
};

/** The day a commit was applied, short ("Wed 2 Dec"), in the app's language. */
const day = (secs) => formatDate(secs, { weekday: 'short', day: 'numeric', month: 'short' });

/** The lines a difference changes: a line changed in place counts once (taken away and added). */
export function changedLines(diff) {
  const lines = String(diff || '')
    .split('\n')
    .filter((l) => !/^(\+\+\+|---)( |$)/.test(l));
  const added = lines.filter((l) => l.startsWith('+')).length;
  return Math.max(added, lines.filter((l) => l.startsWith('-')).length);
}

/** The commit card: the one that runs, a new one that waits with what it changes, Apply it and Look. */
function commitCardHtml(view, diff) {
  const at = String.fromCharCode(0);
  const runs = !view.last_commit
    ? t('appgit.not_yet', 'Not applied yet.')
    : view.applied_at
      ? withCommit(
          t('appgit.runs_at', 'Runs {commit}, applied {date}', { commit: at, date: day(view.applied_at) }),
          view.last_commit
        )
      : withCommit(t('appgit.runs', 'Runs commit {commit}.', { commit: at }), view.last_commit);
  const p = view.pending;
  return html`<div class="ag-card${p ? ' is-new' : ''}">
    <p class="ag-line"><span class="ag-dot is-ok" aria-hidden="true"></span><span>${runs}</span></p>
    ${view.last_error ? html`<p class="ag-help ag-why">${t('appgit.last_error', 'Last problem: {error}', { error: view.last_error })}</p>` : ''}
    ${
      p
        ? html`<p class="ag-line ag-new"><span class="ag-dot is-new" aria-hidden="true"></span><span>${withCommit(t('appgit.new', 'New: {commit} “{message}”', { commit: at, message: p.message || '' }), p.commit)}</span></p>
          ${diff ? html`<details class="ag-diff ag-diff-new"><summary>${t('appgit.diff_n', 'What changed in the file · Lines: {count}', { count: changedLines(diff) })}</summary><pre>${diff}</pre></details>` : ''}`
        : ''
    }
    <div class="ag-card-acts">
      ${p ? html`<button type="button" class="btn-pill-toggle is-primary" id="ag-apply">${t('appgit.apply_it', 'Apply it')}</button>` : ''}
      <button type="submit" class="btn-pill-toggle" id="ag-go">${t('appgit.look', 'Look for changes')}</button>
    </div>
  </div>`;
}

/** Which of the three is chosen: a push (the webhook), apply by itself, or tell. */
export const policyPick = (view) => (view?.webhook ? 'push' : view?.policy === 'apply_safe' ? 'apply_safe' : 'tell');

const POLICY_ROWS = () => [
  ['tell', t('appgit.tell', 'Tell me; I apply it'), t('appgit.tell_d', 'A notification, then you press Apply')],
  [
    'apply_safe',
    t('appgit.apply_safe', 'Apply it by itself when safe'),
    t('appgit.apply_safe_d', 'Kept only if the app stays healthy'),
    t(
      'appgit.safe_help',
      'Safe means: no access to the machine itself, no part or volume removed, no folder changed. The app’s folders are kept first; when it does not stay healthy, the version before comes back. Anything else waits for you.'
    ),
  ],
  ['push', t('appgit.push', 'Let a push tell Kiboto'), t('appgit.push_d', 'A webhook, from your home network only')],
];

/** The settings of an app that follows a repository (board AppsAddOwn): the repository with
 *  Change, the commit card, what happens on a change, how often to look. */
export function followHtml(name, view, diff = '') {
  const picked = policyPick(view);
  const polls = POLLS.map(
    (m) => html`<option value="${m}" ${m === view.poll ? 'selected' : ''}>${pollWord(m)}</option>`
  );
  return html`${gitHead(name)}
    <div class="ag-repo">
      ${iconSvg(SHEET_ICONS.git, 'kb-sheet-ic ag-repo-ic')}
      <span class="ag-repo-words"><span class="ag-mono ag-repo-url">${String(view.url || '').replace(/^https?:\/\//, '')}</span>
        <span class="ag-help">${view.ref || t('appgit.main', 'main branch')} · ${view.path}</span></span>
      <button type="button" class="kb-sheet-link" id="ag-change">${t('appgit.change', 'Change')}</button>
    </div>
    ${commitCardHtml(view, diff)}
    <fieldset class="ag-choices"><legend>${t('appgit.policy', 'When there is a change')}</legend>
      ${POLICY_ROWS().map(
        ([value, label, line, title]) =>
          html`<label title="${title || ''}"><input type="radio" name="ag-policy" value="${value}" ${picked === value ? 'checked' : ''} />
            <span class="ag-opt"><strong>${label}</strong><span class="ag-help">${line}</span></span></label>`
      )}
    </fieldset>
    <label class="ag-poll"><span>${t('appgit.poll', 'Look for changes')}</span><select id="ag-poll">${polls}</select></label>
    <p class="ag-help">${t('appgit.env_stays', 'Your .env stays on this Kiboto and is never taken from the repository.')}</p>
    <div class="ag-hook-url" id="ag-hook-url" hidden></div>
    <p class="ag-msg" id="ag-msg" role="status"></p>
    <div class="ag-actions kb-sheet-acts">
      <button type="button" class="btn-pill-toggle is-danger" id="ag-stop">${t('appgit.stop', 'Stop following')}</button>
      <span class="ag-gap"></span>
      <button type="button" class="btn-pill-toggle is-primary" id="ag-save">${t('appgit.save', 'Save')}</button>
    </div>`;
}

const ask = (title, msg, opts) =>
  new Promise((resolve) =>
    showConfirmToast(
      title,
      msg,
      () => resolve(true),
      () => resolve(false),
      opts
    )
  );

/** The fields of the connect form, for the server. */
export function connectBody(form) {
  const v = (id) => /** @type {HTMLInputElement} */ (form.querySelector(id))?.value?.trim() || '';
  return {
    url: v('#ag-url'),
    ref: v('#ag-ref'),
    path: v('#ag-path') || 'compose.yaml',
    also: v('#ag-also')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean),
    username: v('#ag-user'),
    token: v('#ag-token'),
  };
}

/** Connects; a repository on the home network is asked about once. */
export async function connect(name, body) {
  try {
    return await api.post(gitUrl(name), body);
  } catch (err) {
    if (/** @type {any} */ (err)?.status !== 409 || /** @type {any} */ (err)?.error !== 'git_url_private') throw err;
    const yes = await ask(t('appgit.private_q', 'Read from your home network?'), errText(err), {
      okText: t('appgit.private_ok', 'Yes, read from it'),
    });
    if (!yes) return null;
    return api.post(gitUrl(name), { ...body, private_ok: true });
  }
}

/** Asks, applies the commit that was shown, follows the job. True when it was applied. */
export async function applyFound(name, found, say, wait) {
  const yes = await ask(
    t('appgit.apply_q', 'Apply commit {commit} to {name}?', { name, commit: short(found.commit) }),
    applyQuestion(found.plan || {}),
    {
      okText: t('stap.ok', 'Apply'),
      isDanger: (found.plan?.elevated || []).length > 0,
    }
  );
  if (!yes) return false;
  let started;
  try {
    started = await withElevationPassword((extra) =>
      api.post(gitUrl(name, '/apply'), { commit: found.commit, ...extra }, { confirmed: true })
    );
  } catch (err) {
    if (/** @type {any} */ (err)?.error !== 'cancelled') say(errText(err));
    return false;
  }
  say(t('stap.running', 'Applying {name}; it shows in Tasks.', { name }));
  const end = await followJob(started.job, wait);
  if (end.status === 'done') {
    say(t('stap.done', '{name} is applied.', { name }));
    showToast(t('stap.done', '{name} is applied.', { name }), 'success');
    return true;
  }
  say(
    t('stap.failed', '{name} was not applied: {error}', {
      name,
      error: end.error || t('stap.unknown', 'Kiboto could not tell how it ended; look in Tasks.'),
    })
  );
  return false;
}

/**
 * The settings form's values, for the server. A push is the webhook with "tell" (nothing applies by
 * itself); the choice as it was (`view`) is left as it is, so a webhook kept beside "apply by
 * itself" stays.
 */
export function settingsBody(form, view = null) {
  const q = (sel) => /** @type {any} */ (form.querySelector(sel));
  const pick = q('input[name="ag-policy"]:checked')?.value || 'tell';
  const body = { poll: Number(q('#ag-poll')?.value || 0) };
  if (view && pick === policyPick(view)) return body;
  return { ...body, policy: pick === 'push' ? 'tell' : pick, webhook: pick === 'push' };
}

function showHook(form, path) {
  const box = /** @type {HTMLElement} */ (form.querySelector('#ag-hook-url'));
  const url = `${window.location.origin}${path}`;
  box.hidden = false;
  box.innerHTML = html`<p class="ag-help">${t('appgit.hook_once', 'The webhook address, shown this once. Paste it into the repository’s webhook settings; it answers only your home network.')}</p>
    <div class="ag-row"><input id="ag-hook-text" readonly value="${url}" /><button type="button" class="btn-pill-toggle" id="ag-hook-copy">${t('appaccess.copy', 'Copy')}</button></div>`;
  box.querySelector('#ag-hook-copy')?.addEventListener('click', () =>
    copyText(url).then(
      () => showToast(t('appaccess.copied', 'Copied'), 'success'),
      () => showToast(t('appaccess.copy_failed', 'Copying did not work. Select the address and copy it.'), 'error')
    )
  );
}

/**
 * Opens the dialog for one app (its Compose project name).
 * @param {string} name
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openAppGit(name) {
  document.getElementById('app-git-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'app-git-dialog';
  dlg.className = 'ag-dialog kb-sheet';
  dlg.setAttribute('aria-labelledby', 'ag-title');
  dlg.innerHTML = html`<form method="dialog" class="ag-form"><p class="ag-help">${t('appaccess.loading', 'Reading…')}</p></form>`;
  document.body.appendChild(dlg);
  const form = /** @type {HTMLFormElement} */ (dlg.querySelector('form'));
  const shut = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  dlg.addEventListener('close', () => dlg.remove());
  wireSheetX(dlg, shut);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  const q = (sel) => /** @type {any} */ (form.querySelector(sel));
  const say = (text) => {
    if (q('#ag-msg')) q('#ag-msg').textContent = text;
  };

  const drawFound = (found) => {
    form.innerHTML = html`${gitHead(name)}
      ${changeHtml(found)}
      <p class="ag-msg" id="ag-msg" role="status"></p>
      <div class="ag-actions kb-sheet-acts">
        <button type="button" class="btn-pill-toggle" id="ag-back">${t('appgit.back', 'Back')}</button>
        ${found.changed ? html`<button type="submit" class="btn-pill-toggle is-primary" id="ag-go">${t('stap.ok', 'Apply')}</button>` : ''}
      </div>`;
    q('#ag-back').addEventListener('click', () => load());
    form.onsubmit = async (e) => {
      e.preventDefault();
      q('#ag-go').disabled = true;
      if (await applyFound(name, found, say)) return load();
      if (q('#ag-go')) q('#ag-go').disabled = false;
    };
  };

  const drawConnect = (view = null) => {
    form.innerHTML = connectHtml(name, view);
    q('#ag-close')?.addEventListener('click', shut);
    q('#ag-back')?.addEventListener('click', () => load());
    form.onsubmit = async (e) => {
      e.preventDefault();
      q('#ag-go').disabled = true;
      say(t('appgit.reading', 'Reading the repository…'));
      try {
        // another repository keeps how often Kiboto looks and what a change does; its webhook starts off
        const keep = view ? { poll: view.poll, policy: view.policy } : {};
        const found = await connect(name, { ...connectBody(form), ...keep });
        if (found) return drawFound(found);
        say('');
      } catch (err) {
        say(errText(err));
      }
      q('#ag-go').disabled = false;
    };
    q('#ag-url').focus();
  };

  /** Looks; a new commit shows in the card. `apply`: then applies it after the question. */
  const look = async (button, apply) => {
    button.disabled = true;
    say(t('appgit.looking', 'Looking…'));
    try {
      const found = await api.post(gitUrl(name, '/check'), {});
      if (!found.changed) {
        say(t('appgit.same', 'Nothing new: the app runs commit {commit}.', { commit: short(found.commit) }));
      } else if (!apply || (await applyFound(name, found, say))) return load();
    } catch (err) {
      say(errText(err));
    }
    button.disabled = false;
  };

  const drawFollow = (view, diff) => {
    form.innerHTML = followHtml(name, view, diff);
    q('#ag-change').addEventListener('click', () => drawConnect(view));
    q('#ag-apply')?.addEventListener('click', () => look(q('#ag-apply'), true));
    q('#ag-save').addEventListener('click', async () => {
      try {
        const out = await api.put(gitUrl(name), settingsBody(form, view));
        say(t('appaccess.saved', 'Saved'));
        if (out.git) view = out.git;
        if (out.hook_path) showHook(form, out.hook_path);
      } catch (err) {
        say(errText(err));
      }
    });
    q('#ag-stop').addEventListener('click', async () => {
      const yes = await ask(
        t('appgit.stop_q', 'Stop following the repository?'),
        t('appgit.stop_msg', 'The app keeps running with its current file, and you can edit the file here again.'),
        { okText: t('appgit.stop', 'Stop following'), isDanger: true }
      );
      if (!yes) return;
      try {
        await api.delete(gitUrl(name));
        shut();
        showToast(t('appgit.stopped', '{name} no longer follows a repository.', { name }), 'success');
      } catch (err) {
        say(errText(err));
      }
    });
    form.onsubmit = (e) => {
      e.preventDefault();
      return look(q('#ag-go'), false);
    };
  };

  async function load() {
    try {
      const got = await api.get(gitUrl(name));
      if (got.git) drawFollow(got.git, got.diff || '');
      else drawConnect();
    } catch (err) {
      form.innerHTML = html`<p class="ag-msg" role="alert">${errText(err)}</p>
        <div class="ag-actions kb-sheet-acts"><button type="button" class="btn-pill-toggle" id="ag-close">${t('common.close', 'Close')}</button></div>`;
      q('#ag-close')?.addEventListener('click', shut);
    }
  }

  await load();
  return dlg;
}
