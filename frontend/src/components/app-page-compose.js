/**
 * The Compose tab of an app's page (appcv-e; board AppsInspector), for administrators and app
 * managers only (the server refuses everyone else). Three file tabs: the Compose file, its .env and
 * its parts. The editor numbers its lines and marks the ones changed; "Not saved" says how many.
 * Beside it: what Apply will do (the server's preview of the file as it is now), Apply changes, Save
 * the file only and Undo changes; "Passwords are hidden", whose "Show passwords…" asks an
 * administrator's password first and shows them on this page only (never cached, gone when the tab
 * or the page closes); and "Follow a Git repository". A file that follows a repository is read-only
 * here, as before (ADR 0011). On a phone the whole tab is read-only ("Edit on a computer").
 *
 * An app that is one container without a Compose file of its own shows the file Kiboto makes from
 * it, read-only; its settings change in "Ports and folders".
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { copyText } from '../utils.js';
import { iconSvg } from './apps-icons.js';
import { stepLines } from './stack-apply.js';
import { composeProblem } from './stack-modal.js';
import { wireTablists } from './tab-a11y.js';
import { bindVisualEditor, visualEditorHtml } from './compose-visual.js';

const MASK = '••••••••';

/** How many lines differ between two texts, line by line. */
export function changedLines(now, before) {
  const a = String(now).split('\n');
  const b = String(before).split('\n');
  let n = 0;
  for (let i = 0; i < Math.max(a.length, b.length); i += 1) if (a[i] !== b[i]) n += 1;
  return n;
}

/** The gutter: a number per line, the changed ones marked. */
export function gutterHtml(now, before) {
  const a = String(now).split('\n');
  const b = String(before).split('\n');
  return html`${a.map((line, i) => html`<span class="apc-ln${line !== b[i] ? ' is-changed' : ''}">${i + 1}</span>`)}`;
}

/** What Apply will do, from the server's preview: a line per part that changes, the rest kept. */
export function applyLines(preview) {
  if (!preview) return [];
  const steps = preview.steps || [];
  const lines = stepLines(steps.filter((s) => s.action !== 'keep'));
  const kept = steps.filter((s) => s.action === 'keep');
  if (kept.length) lines.push(...stepLines(kept));
  for (const e of preview.elevated || [])
    lines.push(
      t('stap.access', '{service} gets access to the host: {reasons}', {
        service: e.service,
        reasons: (e.reasons || []).join(', '),
      })
    );
  return lines;
}

/** The words under the editor: the file reads well (or what is wrong), and where it came from. */
function checkWords(text, data, problem) {
  if (problem) return problem;
  const from = data.has_real_file
    ? t('stk.from_disk', 'Loaded from the Compose file on disk')
    : t('stk.synth', 'Rebuilt from the running containers');
  return `${t('apcv.reads_well', 'The file reads well.')} ${from}.`;
}

function filesHtml(parts) {
  const tab = (id, words, extra) =>
    html`<button type="button" role="tab" class="apc-file" data-apc-file="${id}" aria-selected="${id === 'compose' ? 'true' : 'false'}">${words}${extra ? html` <span class="apc-file-x">${extra}</span>` : ''}</button>`;
  return html`<div class="apc-files" role="tablist" aria-label="${t('mgmt.sidebar_files', 'Files')}" data-i18n-aria-label="mgmt.sidebar_files">
    ${tab('compose', t('own.compose', 'Compose file'))}${tab('env', t('aps.tab_settings', 'Settings'), '.env')}${tab('parts', t('aps.x_parts', 'Parts'), String(parts))}
  </div>`;
}

function sideHtml(ro, phone) {
  const acts = ro
    ? ''
    : html`<button type="button" class="aps-pill is-big apc-apply" data-apc-apply>${t('apv.stk_apply', 'Apply changes')}</button>
      <div class="apc-two"><button type="button" class="aps-pill" data-apc-save>${t('apv.stk_save_only', 'Save the file only')}</button>
      <button type="button" class="aps-pill apc-undo" data-apc-undo>${t('vmpd.undo', 'Undo changes')}</button></div>`;
  return html`<aside class="apc-side">
    <section class="apc-card" aria-labelledby="apc-will-h"><h3 class="apc-card-h" id="apc-will-h">${t('apcv.will', 'What Apply will do')}</h3>
      <ul class="apc-will" data-apc-will></ul>
      <p class="apc-note">${t('stap.tail', 'Containers that change are set aside first; if anything does not start, everything goes back as it was.')}</p>
      ${phone ? html`<p class="apc-note apc-ro">${t('apcv.phone_ro', 'Edit on a computer: on a phone the file is read-only.')}</p>` : acts}
    </section>
    <section class="apc-card" data-apc-secrets hidden></section>
    <section class="apc-card" data-apc-git hidden></section>
  </aside>`;
}

/** The "Passwords are hidden" card, or "shown" once an administrator's password was given. */
function secretsHtml(shown) {
  return shown
    ? html`<h3 class="apc-card-h">${iconSvg('M7 11V8a5 5 0 0 1 9.6-2 M5 11h14v10H5z', 'apc-ic')}${t('apcv.dots_shown', 'Passwords are shown')}</h3>
      <p class="apc-note">${t('apcv.dots_shown_note', 'On this page only, until you leave it.')}</p>
      <button type="button" class="aps-pill" data-apc-hide>${t('apcv.dots_hide', 'Hide passwords')}</button>`
    : html`<h3 class="apc-card-h">${iconSvg('M7 11V8a5 5 0 0 1 10 0v3 M5 11h14v10H5z', 'apc-ic')}${t('apcv.dots_hidden', 'Passwords are hidden')}</h3>
      <p class="apc-note">${t('apcv.dots_hidden_note', 'Lines with •••••••• keep their value. Leave them as they are, or show them to change one.')}</p>
      <button type="button" class="aps-pill" data-apc-show>${t('apcv.dots_show', 'Show passwords…')}</button>`;
}

/** The Git card: following a repository (the file is read-only here), or how to start. */
function gitHtml(git) {
  return git
    ? html`<h3 class="apc-card-h">${t('appgit.menu', 'Follow a Git repository')}</h3>
      <p class="apc-note">${t('appgit.read_only', 'This file follows {url} ({ref}). Change it in the repository, or stop following it to edit it here.', { url: git.url, ref: git.ref || t('appgit.main', 'main branch') })}</p>
      <button type="button" class="apc-link" data-apc-git-open>${t('dhs.change', 'Change')} ›</button>`
    : html`<h3 class="apc-card-h">${t('appgit.menu', 'Follow a Git repository')}</h3>
      <p class="apc-note">${t('apcv.git_off', 'Take this file from a repository and hear when it changes. Off.')}</p>
      <button type="button" class="apc-link" data-apc-git-open>${t('usb.setup_ok', 'Set it up')} ›</button>`;
}

function partsHtml(parts) {
  return html`<ul class="apc-parts">${parts.map(
    (p) =>
      html`<li class="apc-part"><span class="apc-part-w"><strong>${p.service || p.name}</strong><span class="apc-note">${[p.state, p.image].filter(Boolean).join(' · ')}</span></span>
        <button type="button" class="aps-pill" data-apc-part="${p.id}">${t('docker.inspect', 'Details')}</button></li>`
  )}</ul>`;
}

/**
 * Fills the Compose tab.
 * @param {HTMLElement} panel
 * @param {any} row the app
 * @param {{ phone?: boolean, part?: any, openPart?: (id: string) => unknown, openPorts?: () => unknown, openGit?: (name: string) => unknown, done?: () => unknown, wait?: (ms: number) => Promise<unknown> }} opts
 */
export async function mountCompose(panel, row, opts = {}) {
  const stack = row.stack || '';
  if (!stack) return mountSynthesized(panel, opts.part || row, opts);
  panel.innerHTML = html`<p class="apc-note" role="status">${t('state.loading', 'Loading…')}</p>`;
  let data;
  try {
    data = await api.get(`/api/docker/stacks/${encodeURIComponent(stack)}`);
  } catch (err) {
    panel.innerHTML = html`<p class="apc-note" role="alert">${/** @type {Error} */ (err).message}</p>`;
    return null;
  }
  return stackEditor(panel, stack, data, opts);
}

/** The editor of a stack's files: its state lives here and is dropped when the tab closes. */
function stackEditor(panel, name, data, opts) {
  const ro = Boolean(opts.phone);
  const parts = data.containers || [];
  const view = {
    file: 'compose',
    mode: 'yaml',
    texts: { compose: data.compose_yaml || '', env: data.env_content || '' },
    shown: false,
  };
  let base = { ...view.texts };
  let timer = 0;
  let asked = 0;
  panel.innerHTML = html`<div class="apc">
    <div class="apc-main">
      <div class="apc-bar">${filesHtml(parts.length)}
        <div class="apc-mode-switch" role="group" aria-label="${t('apcv.mode_switch', 'Editor mode')}" data-apc-mode-wrap>
          <button type="button" class="aps-pill" data-apc-mode="visual" aria-pressed="false">${t('apcv.mode_visual', 'Visual')}</button>
          <button type="button" class="aps-pill is-active" data-apc-mode="yaml" aria-pressed="true">${t('apcv.mode_yaml', 'YAML')}</button>
        </div>
        <span class="apc-dirty" data-apc-dirty hidden></span>
        <span class="apc-bar-acts"><button type="button" class="aps-pill" data-apc-copy>${t('appaccess.copy', 'Copy')}</button>
        <button type="button" class="aps-pill" data-apc-download>${t('preview.download', 'Download')}</button></span>
      </div>
      <div class="apc-editor" data-apc-editor><pre class="apc-gutter" aria-hidden="true" data-apc-gutter></pre>
        <textarea class="apc-text" data-apc-text spellcheck="false" aria-label="${t('own.compose', 'Compose file')}" data-i18n-aria-label="own.compose"></textarea></div>
      <div class="apc-visual" data-apc-visual hidden></div>
      <div class="apc-parts-box" data-apc-parts hidden>${partsHtml(parts)}</div>
      <p class="apc-check" data-apc-check role="status"></p>
    </div>
    ${sideHtml(ro, opts.phone)}
  </div>`;
  wireTablists(panel); // the files by the arrow keys too (A11-UX-24)
  const $ = (sel) => /** @type {any} */ (panel.querySelector(sel));
  const text = /** @type {HTMLTextAreaElement} */ ($('[data-apc-text]'));
  const dirty = () => view.texts.compose !== base.compose || view.texts.env !== base.env;
  const fileRo = () => ro || (view.file === 'compose' && Boolean(data.git));
  const draw = () => {
    const now = view.texts[view.file] ?? '';
    if (text.value !== now) text.value = now;
    text.readOnly = fileRo();
    text.setAttribute('aria-label', view.file === 'env' ? '.env' : t('own.compose', 'Compose file'));
    $('[data-apc-gutter]').innerHTML = String(gutterHtml(now, base[view.file] ?? ''));
    const showVisual = view.file === 'compose' && view.mode === 'visual';
    const modeWrap = $('[data-apc-mode-wrap]');
    if (modeWrap) modeWrap.hidden = view.file !== 'compose';
    for (const b of panel.querySelectorAll('[data-apc-mode]')) {
      const on = /** @type {HTMLElement} */ (b).dataset.apcMode === view.mode;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    $('[data-apc-editor]').hidden = view.file === 'parts' || showVisual;
    const visualEl = $('[data-apc-visual]');
    if (visualEl) {
      visualEl.hidden = !showVisual;
      if (showVisual && !visualEl.contains(document.activeElement)) {
        visualEl.innerHTML = String(visualEditorHtml(view.texts.compose, { readOnly: fileRo() }));
      }
    }
    $('[data-apc-parts]').hidden = view.file !== 'parts';
    const n = changedLines(view.texts.compose, base.compose) + changedLines(view.texts.env, base.env);
    const pill = $('[data-apc-dirty]');
    pill.hidden = !n;
    pill.textContent = t('apcv.unsaved', 'Not saved · Lines changed: {count}', { count: n });
    $('[data-apc-check]').textContent = checkWords(view.texts.compose, data, composeProblem(view.texts.compose));
    for (const b of panel.querySelectorAll('[data-apc-file]'))
      b.setAttribute('aria-selected', /** @type {HTMLElement} */ (b).dataset.apcFile === view.file ? 'true' : 'false');
    const secrets = $('[data-apc-secrets]');
    const masked = `${view.texts.compose}\n${view.texts.env}`.includes(MASK);
    secrets.hidden = !masked && !view.shown;
    if (!secrets.hidden) secrets.innerHTML = String(secretsHtml(view.shown));
    const git = $('[data-apc-git]');
    git.hidden = false;
    git.innerHTML = String(gitHtml(data.git));
    for (const b of panel.querySelectorAll('[data-apc-apply], [data-apc-save], [data-apc-undo]'))
      /** @type {HTMLButtonElement} */ (b).disabled = !dirty();
  };
  const will = async () => {
    const box = $('[data-apc-will]');
    if (!dirty()) {
      box.innerHTML = String(
        html`<li>${t('stap.nothing', 'Nothing to change: the containers already match the file.')}</li>`
      );
      return;
    }
    const mine = ++asked;
    try {
      const preview = await api.post(`/api/docker/stacks/${encodeURIComponent(name)}/preview`, {
        compose_yaml: view.texts.compose,
        env_content: view.texts.env,
      });
      if (mine !== asked) return;
      box.innerHTML = String(html`${applyLines(preview).map((l) => html`<li>${l}</li>`)}`);
    } catch (err) {
      if (mine === asked) box.innerHTML = String(html`<li class="is-crit">${/** @type {Error} */ (err).message}</li>`);
    }
  };
  const changed = () => {
    draw();
    clearTimeout(timer);
    timer = /** @type {any} */ (setTimeout(will, 700));
  };
  const reload = async (shown = null) => {
    const fresh = await api.get(`/api/docker/stacks/${encodeURIComponent(name)}`).catch(() => null);
    if (!fresh) return;
    data = shown ? { ...fresh, ...shown } : fresh;
    view.texts = { compose: data.compose_yaml || '', env: data.env_content || '' };
    view.shown = Boolean(shown);
    base = { ...view.texts };
    draw();
    will();
  };
  text.addEventListener('input', () => {
    if (view.file === 'parts') return;
    view.texts[view.file] = text.value;
    changed();
  });
  const gutterEl = $('[data-apc-gutter]');
  text.addEventListener(
    'scroll',
    () => {
      const g = gutterEl?.isConnected ? gutterEl : $('[data-apc-gutter]');
      if (g) g.scrollTop = text.scrollTop;
    },
    { passive: true }
  );
  const undo = () => {
    view.texts = { ...base };
    draw();
    will();
  };
  const visualEl = $('[data-apc-visual]');
  if (visualEl) {
    bindVisualEditor(visualEl, {
      getYaml: () => view.texts.compose,
      onYamlChange: (next) => {
        view.texts.compose = next;
        changed();
      },
    });
  }
  panel.addEventListener('click', (e) => onClick(e, { name, view, dirty, draw, reload, undo, opts }));
  draw();
  will();
  return {
    dirty,
    dispose: () => {
      clearTimeout(timer);
      view.texts = { compose: '', env: '' }; // the values shown go with the tab
    },
  };
}

/** The tab's buttons. */
async function onClick(e, ctx) {
  const el = e.target instanceof Element ? e.target : null;
  if (!el) return;
  const { view, name, opts } = ctx;
  const file = /** @type {HTMLElement | null} */ (el.closest('[data-apc-file]'));
  if (file) {
    view.file = file.dataset.apcFile || 'compose';
    return ctx.draw();
  }
  const modeBtn = /** @type {HTMLElement | null} */ (el.closest('[data-apc-mode]'));
  if (modeBtn) {
    view.mode = modeBtn.dataset.apcMode === 'visual' ? 'visual' : 'yaml';
    return ctx.draw();
  }
  const part = /** @type {HTMLElement | null} */ (el.closest('[data-apc-part]'));
  if (part) return opts.openPart?.(part.dataset.apcPart || '');
  if (el.closest('[data-apc-copy]'))
    return copyText(view.texts[view.file] ?? '').then(() =>
      showToast(t('toast.compose_yaml_copied_to_clipboard', 'Compose YAML copied to clipboard'), 'info')
    );
  if (el.closest('[data-apc-download]'))
    return saveText(view.texts[view.file] ?? '', view.file === 'env' ? '.env' : `${name}-compose.yaml`);
  if (el.closest('[data-apc-git-open]')) return opts.openGit?.(name);
  if (el.closest('[data-apc-undo]')) return ctx.undo();
  if (el.closest('[data-apc-hide]')) return ctx.reload(null);
  if (el.closest('[data-apc-show]')) return showPasswords(ctx);
  if (el.closest('[data-apc-save]')) return save(ctx);
  if (el.closest('[data-apc-apply]')) return apply(ctx);
}

/** "Show passwords…": an administrator's password first (owner 14 Dec), then the files with them. */
async function showPasswords(ctx) {
  if (ctx.dirty()) {
    showToast(
      t('stk.secrets_save_first', 'Save or undo your changes first: showing or hiding secrets loads the file again.'),
      'warn'
    );
    return;
  }
  const { shownSecrets } = await import('./container-modal.js');
  const shown = await shownSecrets(`/api/docker/stacks/${encodeURIComponent(ctx.name)}/shown`);
  if (shown) await ctx.reload(shown);
}

/** "Save the file only": checked here and by the server first, then saved; the apps keep running. */
async function save(ctx) {
  const { view, name } = ctx;
  const problem = composeProblem(view.texts.compose);
  if (problem) return showToast(problem, 'error');
  try {
    const res = await api.post(`/api/docker/stacks/${encodeURIComponent(name)}/save`, {
      compose_yaml: view.texts.compose,
      env_content: view.texts.env,
    });
    if (!res?.success) return showToast(res?.error || t('stk.save_failed', 'Could not save the stack'), 'error');
    showToast(t('toast.stack_configuration_saved_successfully', 'Stack configuration saved successfully!'), 'success');
    await ctx.reload(null);
  } catch (err) {
    showToast(t('toast.save_failed', 'Save failed: {error}', { error: /** @type {Error} */ (err).message }), 'error');
  }
}

/** "Apply changes": the same safe apply as before (it asks, then goes back if a part fails). */
async function apply(ctx) {
  const { view, name, opts } = ctx;
  const problem = composeProblem(view.texts.compose);
  if (problem) return showToast(problem, 'error');
  const { applyStack } = await import('./stack-apply.js');
  const ok = await applyStack(name, view.texts.compose, view.texts.env, { wait: opts.wait });
  if (ok) {
    await ctx.reload(null);
    opts.done?.();
  }
}

/** One container without a Compose file of its own: the file Kiboto makes from it, read-only. */
async function mountSynthesized(panel, part, opts) {
  const url = `/api/docker/containers/${encodeURIComponent(part.id)}/compose`;
  let data;
  try {
    data = await api.get(url);
  } catch (err) {
    panel.innerHTML = html`<p class="apc-note" role="alert">${/** @type {Error} */ (err).message}</p>`;
    return null;
  }
  const draw = (shown) => {
    panel.innerHTML = html`<div class="apc">
      <div class="apc-main">
        <div class="apc-bar"><span class="apc-file" aria-current="true">${t('own.compose', 'Compose file')}</span>
          <span class="apc-bar-acts"><button type="button" class="aps-pill" data-apc-copy>${t('appaccess.copy', 'Copy')}</button>
          <button type="button" class="aps-pill" data-apc-download>${t('preview.download', 'Download')}</button></span></div>
        <div class="apc-editor"><pre class="apc-gutter" aria-hidden="true">${gutterHtml(data.compose_yaml || '', data.compose_yaml || '')}</pre>
          <textarea class="apc-text" readonly spellcheck="false" aria-label="${t('own.compose', 'Compose file')}" data-i18n-aria-label="own.compose">${data.compose_yaml || ''}</textarea></div>
        <p class="apc-check">${t('ci.compose_rebuilt', 'Rebuilt from the running app')}</p>
      </div>
      <aside class="apc-side">
        <section class="apc-card"><h3 class="apc-card-h">${t('apcv.no_file_h', 'No Compose file of its own')}</h3>
          <p class="apc-note">${t('apcv.no_file', 'Kiboto made this file from the running app. Change its settings in Ports and folders.')}</p>
          <button type="button" class="apc-link" data-apc-ports>${t('apcv.tab_ports', 'Ports and folders')} ›</button></section>
        <section class="apc-card">${secretsHtml(shown)}</section>
      </aside>
    </div>`;
  };
  draw(false);
  panel.addEventListener('click', async (e) => {
    const el = e.target instanceof Element ? e.target : null;
    if (!el) return;
    if (el.closest('[data-apc-ports]')) return opts.openPorts?.();
    if (el.closest('[data-apc-copy]')) return copyText(data.compose_yaml || '');
    if (el.closest('[data-apc-download]')) return saveText(data.compose_yaml || '', `${part.name}-compose.yaml`);
    if (el.closest('[data-apc-hide]')) {
      data = await api.get(url);
      return draw(false);
    }
    if (el.closest('[data-apc-show]')) {
      const { shownSecrets } = await import('./container-modal.js');
      const shown = await shownSecrets(`${url}/shown`);
      if (shown) {
        data = shown;
        draw(true);
      }
    }
  });
  return { dispose: () => (data = null) };
}

/** Saves text as a file. */
function saveText(text, filename) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
