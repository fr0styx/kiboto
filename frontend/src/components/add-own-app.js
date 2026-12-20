/**
 * "Add your own app" (Apps decision 3, designed with the Compose apply of decision 4b; one sheet
 * since appcv-e, board AppsAddOwn): a Compose file, a link or a docker run command (turned into a
 * Compose file to review). Check asks the server what it would start (the parts, ports, folders and
 * any access to the machine); Add and start then creates it through the same safe apply as the
 * Compose tab, which removes what it started if a part does not come up. A part with full control of
 * the machine still needs an administrator's password.
 */
import { t } from '../i18n.js';
import { html } from '../html.js';
import { sheetHeadHtml, wireSheetX } from './sheet-head.js';
import { applyStack } from './stack-apply.js';
import { api } from '../api.js';
import { serverSaid } from '../server-text.js';

/**
 * From a link (appcv-f): the server fetches the link's Compose file (an Unraid template or a CasaOS or
 * Umbrel app comes back as one) with the catalog's host checks, and it goes into the Compose tab to be
 * read and checked like a pasted file; nothing is saved or started. {compose, name, why}.
 */
export async function fetchLink(url) {
  const link = String(url || '').trim();
  if (!/^https?:\/\//i.test(link))
    return { compose: '', name: '', why: t('own.link_bad', 'Paste an address that starts with https://.') };
  try {
    const res = await api.post('/api/docker/convert/link', { url: link });
    return composeGot(res, NAME_RE.test(String(res?.name || '')) ? String(res.name) : '');
  } catch (err) {
    return { compose: '', name: '', why: serverSaid(err?.body, err instanceof Error ? err.message : String(err)) };
  }
}

/** A name for the app from a docker run command: its --name, else its image's name ('' when neither fits). */
export function nameFromRun(command) {
  const s = String(command || '');
  const named = s.match(/--name[= ]+["']?([a-z0-9][a-z0-9_.-]*)/i);
  const image =
    s
      .trim()
      .split(/\s+/)
      .filter((w) => !w.startsWith('-'))
      .pop() || '';
  const name = (
    named
      ? named[1]
      : image
          .replace(/[:@].*$/, '')
          .split('/')
          .pop() || ''
  )
    .toLowerCase()
    .replace(/\./g, '-');
  return NAME_RE.test(name) ? name : '';
}

const RUN_WARNINGS = {
  privileged: ['apv.cnv_privileged', 'It asks for full control of the machine ({option}).'],
  docker_socket: ['apv.cnv_docker', 'It gets control of Docker ({option}).'],
  host_network: ['apv.cnv_network', 'It uses the machine’s own network ({option}).'],
  capabilities: ['apv.cnv_caps', 'It asks for extra powers ({option}).'],
  rm_ignored: ['apv.cnv_rm', '{option} was left out: an app from a Compose file stays.'],
};

/** One thing the conversion could not carry over, or that gives the app power over the machine. */
export function runWarningText(w) {
  const params = { option: '', ...(w?.params || {}) };
  const [key, english] = RUN_WARNINGS[w?.key] || ['apv.cnv_other', '{option} was left out.'];
  const fallback = t(key, english, params);
  return w?.text_key ? t(w.text_key, fallback, params) : fallback;
}

/**
 * A Compose file the server made or fetched, for review: {compose, name, why}; `why` lists what it
 * could not carry over. Each warning of a docker run comes as {key, text_key, params: {option}}, said
 * in the reader's language here; a template's are the server's words.
 */
function composeGot(res, name) {
  const warnings = (Array.isArray(res?.warnings) ? res.warnings : []).map((w) =>
    typeof w === 'string' ? w : runWarningText(w)
  );
  return {
    compose: String(res?.compose || ''),
    name,
    why: warnings.length
      ? t('apv.run_warnings', 'Check these before adding it: {list}', { list: warnings.join('; ') })
      : t('apv.run_done', 'Done. Check the Compose file, then add the app.'),
  };
}

/**
 * A docker run command as a Compose file, from the server (POST /api/docker/convert/run): {compose,
 * name, why}; `why` lists what it could not carry over, or says why nothing came back.
 */
export async function convertRun(command) {
  const cmd = String(command || '').trim();
  if (!/^(sudo\s+)?docker\s+(container\s+)?run\b/.test(cmd))
    return { compose: '', name: '', why: t('apv.run_bad', 'Paste a command that starts with "docker run".') };
  try {
    return composeGot(await api.post('/api/docker/convert/run', { command: cmd }), nameFromRun(cmd));
  } catch (err) {
    return { compose: '', name: '', why: serverSaid(err?.body, err instanceof Error ? err.message : String(err)) };
  }
}

export const NAME_RE = /^[a-z0-9][a-z0-9_-]{0,62}$/;

/** Why a name cannot be used, or ''. */
export function nameProblem(name) {
  if (!name) return t('own.name_needed', 'Give the app a name.');
  if (!NAME_RE.test(name))
    return t('own.name_bad', 'Use small letters, digits, hyphens and underscores, starting with a letter or digit.');
  return '';
}

// examples in the fields: a name and file lines are the same in every language
const NAME_EXAMPLE = 'my-app';
const ENV_EXAMPLE = 'TZ=Europe/Berlin';
const RUN_EXAMPLE = 'docker run -d --name web -p 8088:80 nginx:1.27';
const EXAMPLE =
  'services:\n  web:\n    image: nginx:1.27\n    ports:\n      - "8088:80"\n    restart: unless-stopped\n';

/**
 * "Checked. It will:": the server's check of the file in a few lines: the parts it starts, the
 * ports it opens, the folders it keeps its data in, and any access to the machine itself.
 * @param {{ steps?: Array<any>, elevated?: Array<any> }} preview
 * @returns {{ lines: Array<{ text: string, crit?: boolean }>, host: boolean }}
 */
export function checkedLines(preview) {
  const steps = (preview?.steps || []).filter((s) => s.action !== 'remove');
  const lines = [
    { text: t('apcv.will_start', 'Start parts: {names}', { names: steps.map((s) => s.service).join(', ') }) },
  ];
  const ports = [...new Set(steps.flatMap((s) => s.ports || []))];
  if (ports.length) lines.push({ text: t('apcv.will_ports', 'Open ports: {ports}', { ports: ports.join(', ') }) });
  for (const f of new Set(steps.flatMap((s) => s.folders || [])))
    lines.push({ text: t('apcv.will_data', 'Keep its data in {folder}', { folder: f }) });
  const elevated = preview?.elevated || [];
  for (const e of elevated)
    lines.push({
      text: t('stap.access', '{service} gets access to the host: {reasons}', {
        service: e.service,
        reasons: (e.reasons || []).join(', '),
      }),
      crit: true,
    });
  if (!elevated.length) lines.push({ text: t('apcv.will_no_host', 'Ask for nothing on the machine itself') });
  return { lines, host: elevated.length > 0 };
}

const WAYS = [
  ['compose', 'own.compose', 'Compose file'],
  ['link', 'apcv.from_link', 'From a link'],
  ['run', '', 'docker run'],
];

function sheetHtml() {
  const way = ([id, key, words], i) =>
    html`<button type="button" role="tab" class="oa-way" id="oa-way-${id}" data-oa-way="${id}" aria-controls="oa-pane-${id}" aria-selected="${i ? 'false' : 'true'}" tabindex="${i ? '-1' : '0'}">${key ? t(key, words) : words}</button>`;
  return html`<form method="dialog" class="own-app-form kb-sheet-form" id="own-app-form">
    ${sheetHeadHtml({ icon: 'add', id: 'own-app-title', title: t('own.title', 'Add your own app'), sub: t('apcv.own_sub', 'Kiboto shows what it will start and asks first') })}
    <div class="oa-ways" role="tablist" aria-labelledby="own-app-title">${WAYS.map(way)}</div>
    <div class="oa-pane" id="oa-pane-link" role="tabpanel" aria-labelledby="oa-way-link" hidden>
      <p class="own-app-help">${t('own.link_help', 'A Compose file, an Unraid template, or a CasaOS or Umbrel app. Kiboto fetches its Compose file, which you can check and change before adding the app.')}</p>
      <div class="oa-row"><input id="own-app-url" class="oa-input" type="url" inputmode="url" autocomplete="off" spellcheck="false" placeholder="https://" aria-label="${t('own.link_label', 'Link to the app')}" data-i18n-aria-label="own.link_label">
        <button type="button" class="btn-pill-toggle" id="own-app-fetch">${t('own.link_go', 'Fetch the Compose file')}</button></div>
    </div>
    <div class="oa-pane" id="oa-pane-run" role="tabpanel" aria-labelledby="oa-way-run" hidden>
      <p class="own-app-help">${t('apv.run_help', 'Kiboto turns it into a Compose file below, which you can check and change before adding the app.')}</p>
      <textarea id="own-app-run" class="oa-input" rows="4" spellcheck="false" placeholder="${RUN_EXAMPLE}" aria-label="${t('apv.run_label', 'docker run command')}" data-i18n-aria-label="apv.run_label"></textarea>
      <div class="oa-row"><button type="button" class="btn-pill-toggle" id="own-app-convert">${t('apv.run_go', 'Turn it into a Compose file')}</button></div>
    </div>
    <div class="oa-pane" id="oa-pane-compose" role="tabpanel" aria-labelledby="oa-way-compose">
      <label class="oa-field"><span>${t('own.name', 'Name')}</span>
        <input id="own-app-name" class="oa-input" type="text" autocomplete="off" spellcheck="false" maxlength="63" placeholder="${NAME_EXAMPLE}" required></label>
      <label class="oa-field"><span>${t('own.compose', 'Compose file')}</span>
        <textarea id="own-app-compose" class="oa-input oa-code" rows="10" spellcheck="false" placeholder="${EXAMPLE}" required></textarea></label>
      <details class="oa-env"><summary>${t('own.env', 'Settings file (.env, optional)')}</summary>
        <textarea id="own-app-envtext" class="oa-input oa-code" rows="4" spellcheck="false" placeholder="${ENV_EXAMPLE}" aria-label=".env"></textarea></details>
      <section class="oa-checked" id="own-app-checked" hidden aria-labelledby="oa-checked-h">
        <h3 class="oa-checked-h" id="oa-checked-h">${t('apcv.checked', 'Checked. It will:')}</h3>
        <ul class="oa-checked-list" id="own-app-will"></ul>
        <p class="own-app-help">${t('own.move_hint', 'Moving an app? This file does not copy data. Back up the old app, check the folders here and verify your files before removing the original.')}</p>
      </section>
      <p class="own-app-help">${t('apcv.own_note', 'Apps you add yourself are not checked by Kiboto. If a part does not come up, everything it started is removed again.')}</p>
    </div>
    <p class="own-app-msg" id="own-app-msg" role="status" aria-live="polite"></p>
    <div class="kb-sheet-acts">
      <button type="button" class="btn-pill-toggle" id="own-app-cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="submit" class="btn-pill-toggle is-primary" id="own-app-go">${t('vmpci.t_check', 'Check')}</button>
    </div>
  </form>`;
}

/** The three ways in: one shown, the arrows move between them. */
function wireWays(dlg, $) {
  const pick = (id, focus = false) => {
    for (const b of dlg.querySelectorAll('[data-oa-way]')) {
      const on = /** @type {HTMLElement} */ (b).dataset.oaWay === id;
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.setAttribute('tabindex', on ? '0' : '-1');
      if (on && focus) /** @type {HTMLElement} */ (b).focus();
      $(`oa-pane-${/** @type {HTMLElement} */ (b).dataset.oaWay}`).hidden = !on;
    }
    $('own-app-go').hidden = id !== 'compose';
  };
  dlg.addEventListener('click', (e) => {
    const b = e.target instanceof Element ? e.target.closest('[data-oa-way]') : null;
    if (b) pick(/** @type {HTMLElement} */ (b).dataset.oaWay || 'compose');
  });
  $('own-app-form')
    .querySelector('.oa-ways')
    .addEventListener('keydown', (e) => {
      const ids = WAYS.map((w) => w[0]);
      const at = ids.indexOf(/** @type {HTMLElement} */ (e.target).dataset.oaWay || '');
      const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: ids.length - 1 }[e.key];
      if (to === undefined || at < 0) return;
      e.preventDefault();
      pick(ids[(to + ids.length) % ids.length], true);
    });
  return pick;
}

/**
 * Opens the sheet; `done` runs after the app was created. Check asks the server what the file
 * would start (nothing runs); "Add and start" then creates it through the same safe apply as the
 * Compose tab. Changing the file after the check asks for a new check.
 * @param {{ done?: () => unknown, wait?: (ms: number) => Promise<unknown> }} [opts]
 */
export function openAddOwnApp(opts = {}) {
  document.getElementById('own-app-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'own-app-dialog';
  dlg.className = 'own-app-dialog kb-sheet';
  dlg.setAttribute('aria-labelledby', 'own-app-title');
  dlg.innerHTML = sheetHtml();
  document.body.appendChild(dlg);
  const $ = (id) => /** @type {any} */ (dlg.querySelector(`#${id}`));
  const msg = $('own-app-msg');
  const shut = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  const pick = wireWays(dlg, $);
  wireSheetX(dlg, shut);
  let checked = ''; // the name, file and .env that were checked; "Add and start" only for those
  const fields = () =>
    `${$('own-app-name').value.trim()}\n${$('own-app-compose').value}\n${$('own-app-envtext').value}`;
  const unCheck = () => {
    if (!checked) return;
    checked = '';
    $('own-app-checked').hidden = true;
    $('own-app-go').textContent = t('vmpci.t_check', 'Check');
    $('own-app-go').classList.remove('is-danger');
  };
  for (const id of ['own-app-name', 'own-app-compose', 'own-app-envtext']) $(id).addEventListener('input', unCheck);
  $('own-app-cancel').addEventListener('click', shut);
  /** A Compose file from the link or the command goes to the Compose tab, for review: nothing runs before Check and Add. */
  const review = async (button, working, get) => {
    $(button).disabled = true;
    msg.textContent = working;
    const got = await get();
    $(button).disabled = false;
    msg.textContent = got.why;
    if (!got.compose) return;
    $('own-app-compose').value = got.compose;
    if (!$('own-app-name').value.trim() && got.name) $('own-app-name').value = got.name;
    unCheck();
    pick('compose');
    $('own-app-compose').focus();
  };
  $('own-app-fetch').addEventListener('click', () =>
    review('own-app-fetch', t('own.link_fetching', 'Fetching the app…'), () => fetchLink($('own-app-url').value))
  );
  $('own-app-convert').addEventListener('click', () =>
    review('own-app-convert', t('apv.run_working', 'Turning the command into a Compose file…'), () =>
      convertRun($('own-app-run').value)
    )
  );
  dlg.addEventListener('close', () => dlg.remove()); // Escape
  $('own-app-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const name = $('own-app-name').value.trim();
    const compose = $('own-app-compose').value;
    const problem = nameProblem(name) || (compose.trim() ? '' : t('own.compose_needed', 'Paste the Compose file.'));
    msg.textContent = problem;
    if (problem) return;
    $('own-app-go').disabled = true;
    if (checked !== fields()) {
      const submitted = fields();
      await check(name, compose, $('own-app-envtext').value, { $, msg });
      if (!$('own-app-checked').hidden) {
        checked = submitted;
        if (checked !== fields()) {
          unCheck();
          msg.textContent = t('own.changed', 'The settings changed during the check. Check again.');
        }
      }
      $('own-app-go').disabled = false;
      return;
    }
    const ok = await applyStack(name, compose, $('own-app-envtext').value, {
      msg,
      create: true,
      asked: true, // the list above was the question
      wait: opts.wait,
      done: opts.done,
    });
    $('own-app-go').disabled = false;
    if (ok) shut();
  });
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  $('own-app-name').focus();
  return dlg;
}

/** Check: the server reads the file and says what it would start; nothing runs. */
async function check(name, compose, env, { $, msg }) {
  msg.textContent = t('ui.checking', 'Checking…');
  try {
    const preview = await api.post(`/api/docker/stacks/${encodeURIComponent(name)}/preview`, {
      compose_yaml: compose,
      env_content: env,
    });
    const { lines, host } = checkedLines(preview);
    $('own-app-will').innerHTML = String(
      html`${lines.map((l) => html`<li class="${l.crit ? 'is-crit' : ''}">${l.text}</li>`)}`
    );
    $('own-app-checked').hidden = false;
    $('own-app-checked').classList.toggle('is-host', host);
    $('own-app-go').textContent = t('apcv.add_start', 'Add and start');
    $('own-app-go').classList.toggle('is-danger', host);
    msg.textContent = '';
  } catch (err) {
    $('own-app-checked').hidden = true;
    msg.textContent = serverSaid(/** @type {any} */ (err)?.body, err instanceof Error ? err.message : String(err));
  }
}
