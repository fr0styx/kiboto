/**
 * Ask to install, the side that asks (appui-b): in My apps, an adult who may not install apps asks
 * for one from the catalog, with a note if they like, and sees what became of their requests.
 * Kids and guests get no button: the server refuses them (403), and nothing is drawn.
 * appcv-c: while the household lets adults install (App Center → Settings → Who may install), an
 * adult installs the plain apps of Kiboto's catalog here themself (POST /api/apps/install, as a job
 * of theirs) and still asks for the others.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

let _catalog = null;

/** What became of a request, in words. */
export function askState(r) {
  if (r.status === 'approved')
    return t('aask.st_yes', '{app}: approved by {by}', { app: r.app_name, by: r.decided_by });
  if (r.status === 'declined') return t('aask.st_no', '{app}: declined by {by}', { app: r.app_name, by: r.decided_by });
  return t('aask.st_open', '{app}: asked, waiting for an answer', { app: r.app_name });
}

/** A request as a row (the MyApps board): the app's name, a dot in the colour of the answer and
 *  the answer in words. */
export function askRowHtml(r) {
  const words =
    r.status === 'approved'
      ? t('aask.row_yes', 'Approved by {by}', { by: r.decided_by })
      : r.status === 'declined'
        ? t('aask.row_no', 'Declined by {by}', { by: r.decided_by })
        : t('aask.row_open', 'Asked, waiting for an answer');
  return html`<li class="ma-ask-row" data-ask-status="${r.status}"><span class="ma-ask-name">${r.app_name}</span><span class="sr-only">: </span><span class="ma-ask-said">${words}</span></li>`;
}

/** The section under the person's apps: their requests and the button that opens the list. */
export function askSectionHtml(mine, canInstall = false) {
  return html`<section class="ma-ask" aria-labelledby="ma-ask-h">
    <h3 class="ma-ask-h" id="ma-ask-h">${t('aask.ask_title', 'Want another app?')}</h3>
    <p class="ma-help">${
      canInstall
        ? t(
            'aask.install_note',
            'Install one from Kiboto’s catalog. Apps that need more are asked for: the people who look after this Kiboto say yes or no.'
          )
        : t(
            'aask.ask_note',
            'Ask for one from the catalog. The people who look after this Kiboto are told and say yes or no.'
          )
    }</p>
    ${mine.length ? html`<ul class="ma-ask-mine">${mine.map(askRowHtml)}</ul>` : ''}
    <button type="button" class="btn-pill-toggle" data-ma-ask-open>${canInstall ? t('aask.search', 'Find an app') : t('aask.ask_open', 'Ask for an app')}</button>
    <div class="ma-ask-pick" data-ma-ask-pick hidden></div>
  </section>`;
}

/** What a person may do with an app of the list: install it, ask for it, or nothing. */
function actionHtml(a, waiting, may) {
  if (may.install && a.self_install)
    return html`<button type="button" class="btn-pill-toggle is-primary" data-ma-install="${a.id}" data-ma-name="${a.name}">${t('catalog.install', 'Install')}</button>`;
  if (!may.ask) return '';
  return waiting.has(a.id)
    ? html`<span class="ma-help">${t('aask.asked', 'Asked')}</span>`
    : html`<button type="button" class="btn-pill-toggle is-primary" data-ma-ask="${a.id}">${t('aask.ask_btn', 'Ask to install')}</button>`;
}

/** The catalog to ask from (or install from), narrowed by the search; apps asked for and still
 *  waiting say so; an app the person can neither install nor ask for is left out. */
export function pickListHtml(apps, query, mine, may = { ask: true, install: false }) {
  const q = query.trim().toLowerCase();
  const waiting = new Set(mine.filter((r) => r.status === 'open').map((r) => r.app_id));
  const shown = apps
    .filter((a) => may.ask || (may.install && a.self_install))
    .filter((a) => !q || `${a.name} ${a.description}`.toLowerCase().includes(q))
    .slice(0, 40);
  if (!shown.length) return html`<p class="ma-help">${t('aask.none', 'No app of that name.')}</p>`;
  return html`<ul class="ma-ask-list">${shown.map(
    (
      a
    ) => html`<li class="ma-ask-app"><span class="ma-ask-words"><strong>${a.name}</strong><span class="ma-help">${a.description}</span></span>
      ${actionHtml(a, waiting, may)}</li>`
  )}</ul>`;
}

/** Draws the section in My apps for someone who may ask; returns whether it was drawn. */
export async function renderAskSection(body) {
  const res = await api.get('/api/apps/requests/mine').catch(() => null); // kids, guests: 403
  if (!res?.can_ask && !res?.can_install) return false;
  const may = { ask: Boolean(res.can_ask), install: Boolean(res.can_install) };
  const holder = document.createElement('div');
  holder.innerHTML = String(askSectionHtml(res.requests || [], may.install));
  const section = /** @type {HTMLElement} */ (holder.firstElementChild);
  body.append(section);
  section.addEventListener('click', (e) => onAskSectionClick(section, e, res.requests || [], may));
  return true;
}

async function openPicker(section, mine, may) {
  const pick = /** @type {HTMLElement | null} */ (section.querySelector('[data-ma-ask-pick]'));
  if (!pick) return;
  if (!_catalog) _catalog = (await api.get('/api/apps/requests/catalog').catch(() => null))?.apps || [];
  pick.hidden = false;
  pick.innerHTML =
    String(html`<label class="ma-ask-field"><span class="ma-help">${t('aask.search', 'Find an app')}</span><input type="search" data-ma-ask-q class="tz-text-input"></label>
    <label class="ma-ask-field"><span class="ma-help">${t('aask.note', 'Why you would like it (optional)')}</span><input type="text" maxlength="300" data-ma-ask-note class="tz-text-input"></label>
    <div data-ma-ask-results>${pickListHtml(_catalog, '', mine, may)}</div>`);
  const q = /** @type {HTMLInputElement} */ (pick.querySelector('[data-ma-ask-q]'));
  q.addEventListener('input', () => {
    const out = pick.querySelector('[data-ma-ask-results]');
    if (out) out.innerHTML = String(pickListHtml(_catalog || [], q.value, mine, may));
  });
  q.focus();
}

async function ask(section, btn) {
  const note = /** @type {HTMLInputElement | null} */ (section.querySelector('[data-ma-ask-note]'))?.value || '';
  btn.disabled = true;
  try {
    const res = await api.post('/api/apps/requests', { app_id: btn.dataset.maAsk, note });
    showToast(t('aask.sent', 'Asked for {app}. You will hear back.', { app: res?.request?.app_name || '' }), 'success');
    btn.replaceWith(
      Object.assign(document.createElement('span'), { className: 'ma-help', textContent: t('aask.asked', 'Asked') })
    );
  } catch (err) {
    btn.disabled = false;
    const e = /** @type {any} */ (err);
    showToast(
      e?.error === 'app_request_open'
        ? t('aask.already', 'You asked for this app already.')
        : e instanceof Error
          ? e.message
          : String(e),
      'error'
    );
  }
}

/** Installs a plain catalog app as the person's own job; the button says it is under way. */
async function install(btn) {
  const name = btn.dataset.maName || '';
  btn.disabled = true;
  try {
    await api.post('/api/apps/install', { app_id: btn.dataset.maInstall });
    showToast(t('aask.installing', 'Installing {app}. It shows here when it is ready.', { app: name }), 'success');
    btn.replaceWith(
      Object.assign(document.createElement('span'), {
        className: 'ma-help',
        textContent: t('catalog.installing_name', 'Installing {name}…', { name }),
      })
    );
  } catch (err) {
    btn.disabled = false;
    const e = /** @type {any} */ (err);
    const said = {
      app_install_needs_admin: t('aask.needs_admin', 'An administrator installs this app. Ask for it instead.'),
      app_install_there: t('aask.there', 'This app is installed already.'),
    }[e?.error];
    showToast(said || (e instanceof Error ? e.message : String(e)), 'error');
  }
}

function onAskSectionClick(section, e, mine, may = { ask: true, install: false }) {
  if (!(e.target instanceof Element)) return;
  if (e.target.closest('[data-ma-ask-open]')) openPicker(section, mine, may);
  const btn = /** @type {HTMLButtonElement | null} */ (e.target.closest('[data-ma-ask]'));
  if (btn) ask(section, btn);
  const inst = /** @type {HTMLButtonElement | null} */ (e.target.closest('[data-ma-install]'));
  if (inst) install(inst);
}

export function _resetAskForTesting() {
  _catalog = null;
}
