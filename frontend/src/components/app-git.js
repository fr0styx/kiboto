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
import { applyQuestion, followJob, stepLines } from './stack-apply.js';
import { withElevationPassword } from './elevation-password.js';
import { sheetHeadHtml, wireSheetX } from './sheet-head.js';

/** The sheet's head: Follow a Git repository, for this app. */
const gitHead = (name) =>
  sheetHeadHtml({ icon: 'git', id: 'ag-title', title: t('appgit.menu', 'Follow a Git repository'), sub: name });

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
            <p class="ag-help">${t('appgit.env_note', 'Your .env stays on the NAS and is never taken from the repository. Copy what you need into the app’s Environment tab.')}</p>
            <pre>${found.env_example}</pre></details>`
        : ''
    }
  </div>`;
}

/** The connect form. */
export function connectHtml(name) {
  return html`${gitHead(name)}
    <p class="ag-help">${t('appgit.intro', 'Kiboto reads the Compose file from the repository, shows what would change, and applies it only when you press Apply. Your .env stays on the NAS.')}</p>
    <label class="ag-field"><span>${t('appgit.url', 'Repository address (https)')}</span>
      <input id="ag-url" type="url" required placeholder="https://github.com/you/apps" autocomplete="off" /></label>
    <div class="ag-two">
      <label class="ag-field"><span>${t('appgit.ref', 'Branch or tag (empty: the main branch)')}</span>
        <input id="ag-ref" type="text" autocomplete="off" /></label>
      <label class="ag-field"><span>${t('appgit.path', 'Compose file in the repository')}</span>
        <input id="ag-path" type="text" value="compose.yaml" autocomplete="off" /></label>
    </div>
    <label class="ag-field"><span>${t('appgit.also', 'Files or folders next to it to copy too (optional, comma between)')}</span>
      <input id="ag-also" type="text" placeholder="config/" autocomplete="off" /></label>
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
      <button type="button" class="btn-pill-toggle" id="ag-close">${t('common.close', 'Close')}</button>
      <button type="submit" class="btn-pill-toggle is-primary" id="ag-go">${t('appgit.connect', 'Read the file')}</button>
    </div>`;
}

/** The settings of an app that follows a repository. */
export function followHtml(name, view) {
  const pending = view.pending
    ? html`<p class="ag-warn" role="note">${t('appgit.waiting', 'Commit {commit} waits to be applied: {message}', { commit: short(view.pending.commit), message: view.pending.message || '' })}</p>`
    : '';
  const polls = POLLS.map(
    (m) => html`<option value="${m}" ${m === view.poll ? 'selected' : ''}>${pollWord(m)}</option>`
  );
  return html`${gitHead(name)}
    <p class="ag-help ag-mono">${view.url} · ${view.ref || t('appgit.main', 'main branch')} · ${view.path}</p>
    <p class="ag-help">${view.last_commit ? t('appgit.runs', 'Runs commit {commit}.', { commit: short(view.last_commit) }) : t('appgit.not_yet', 'Not applied yet.')}
      ${view.last_error ? html`<span class="ag-why">${t('appgit.last_error', 'Last problem: {error}', { error: view.last_error })}</span>` : ''}</p>
    ${pending}
    <label class="ag-field"><span>${t('appgit.poll', 'Look for changes')}</span><select id="ag-poll">${polls}</select></label>
    <fieldset class="ag-choices kb-sheet-cards"><legend>${t('appgit.policy', 'When there is a change')}</legend>
      <label><input type="radio" name="ag-policy" value="tell" ${view.policy !== 'apply_safe' ? 'checked' : ''} /> ${t('appgit.tell', 'Tell me; I apply it')}</label>
      <label><input type="radio" name="ag-policy" value="apply_safe" ${view.policy === 'apply_safe' ? 'checked' : ''} /> ${t('appgit.apply_safe', 'Apply it by itself when it is safe, and keep it only if the app stays healthy')}</label>
      <p class="ag-help">${t('appgit.safe_help', 'Safe means: no access to the machine itself, no part or volume removed, no folder changed. The app’s folders are kept first; when it does not stay healthy, the version before comes back. Anything else waits for you.')}</p>
    </fieldset>
    <label class="ag-check"><input type="checkbox" id="ag-hook" ${view.webhook ? 'checked' : ''} />
      <span>${t('appgit.hook', 'Let a push tell Kiboto (webhook; your home network only)')}</span></label>
    <div class="ag-hook-url" id="ag-hook-url" hidden></div>
    <p class="ag-msg" id="ag-msg" role="status"></p>
    <div class="ag-actions kb-sheet-acts">
      <button type="button" class="btn-pill-toggle is-danger" id="ag-stop">${t('appgit.stop', 'Stop following')}</button>
      <button type="button" class="btn-pill-toggle" id="ag-close">${t('common.close', 'Close')}</button>
      <button type="button" class="btn-pill-toggle" id="ag-save">${t('appgit.save', 'Save')}</button>
      <button type="submit" class="btn-pill-toggle is-primary" id="ag-go">${t('appgit.look', 'Look for changes')}</button>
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
  say(t('stap.running', 'Applying {name}; it shows in Jobs.', { name }));
  const end = await followJob(started.job, wait);
  if (end.status === 'done') {
    say(t('stap.done', '{name} is applied.', { name }));
    showToast(t('stap.done', '{name} is applied.', { name }), 'success');
    return true;
  }
  say(
    t('stap.failed', '{name} was not applied: {error}', {
      name,
      error: end.error || t('stap.unknown', 'Kiboto could not tell how it ended; look in Jobs.'),
    })
  );
  return false;
}

/** The settings form's values, for the server. */
export function settingsBody(form) {
  const q = (sel) => /** @type {any} */ (form.querySelector(sel));
  return {
    poll: Number(q('#ag-poll')?.value || 0),
    policy: q('input[name="ag-policy"]:checked')?.value || 'tell',
    webhook: Boolean(q('#ag-hook')?.checked),
  };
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

  const drawConnect = () => {
    form.innerHTML = connectHtml(name);
    q('#ag-close').addEventListener('click', shut);
    form.onsubmit = async (e) => {
      e.preventDefault();
      q('#ag-go').disabled = true;
      say(t('appgit.reading', 'Reading the repository…'));
      try {
        const found = await connect(name, connectBody(form));
        if (found) return drawFound(found);
        say('');
      } catch (err) {
        say(errText(err));
      }
      q('#ag-go').disabled = false;
    };
    q('#ag-url').focus();
  };

  const drawFollow = (view) => {
    form.innerHTML = followHtml(name, view);
    q('#ag-close').addEventListener('click', shut);
    q('#ag-save').addEventListener('click', async () => {
      try {
        const out = await api.put(gitUrl(name), settingsBody(form));
        say(t('appaccess.saved', 'Saved'));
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
    form.onsubmit = async (e) => {
      e.preventDefault();
      q('#ag-go').disabled = true;
      say(t('appgit.looking', 'Looking…'));
      try {
        drawFound(await api.post(gitUrl(name, '/check'), {}));
      } catch (err) {
        say(errText(err));
        q('#ag-go').disabled = false;
      }
    };
  };

  async function load() {
    try {
      const got = await api.get(gitUrl(name));
      if (got.git) drawFollow(got.git);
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
