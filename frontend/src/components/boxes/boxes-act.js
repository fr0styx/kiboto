/**
 * Boxes (ADR 0030, multi-3): acting on another box of the household. A person links their own
 * account to their account on that box once (that box's own page asks their password there); then the
 * box's page here offers start, stop, restart and update on its apps, power on its machines, a fresh
 * update check and "I know about this one" on a drive's findings. That box does each with the linked
 * account's own rights there, checked at every action, and answers with a job that is asked about here
 * until it ends. Nothing shows while that box has not allowed managing, while it is paused, or before
 * the person is linked.
 *
 * Also the managed box's side: the link request page (#/boxes/link.<request>) and, on Away from home,
 * the people linked from each box and the last actions done here from there.
 *
 * Its words are a locale part of their own ("boxa"): the Boxes window and the Away from home card both
 * import it.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { postWithOwnPassword } from '../admin-password.js';

await loadTexts('boxa');

const POLL_MS = 2000;
const POLL_MAX = 450; // 15 minutes: the managed box keeps a job that long
const OPS_OF = {
  app: ['manage.app.start', 'manage.app.stop', 'manage.app.restart', 'manage.app.update'],
  vm: ['manage.vm.start', 'manage.vm.shutdown', 'manage.vm.restart', 'manage.vm.force_off'],
};

/** What each action is called; boxes-power.js adds the M5 ones. */
export const OP_WORDS = {
  'manage.app.start': () => t('boxa.start', 'Start'),
  'manage.app.stop': () => t('boxa.stop', 'Stop'),
  'manage.app.restart': () => t('boxa.restart', 'Restart'),
  'manage.app.update': () => t('boxa.update', 'Update'),
  'manage.apps.check': () => t('boxa.check', 'Check for updates'),
  'manage.vm.start': () => t('boxa.start', 'Start'),
  'manage.vm.shutdown': () => t('boxa.shutdown', 'Shut down'),
  'manage.vm.restart': () => t('boxa.restart', 'Restart'),
  'manage.vm.force_off': () => t('boxa.force_off', 'Turn off now'),
  'manage.alert.ack': () => t('boxa.ack', 'I know about this one'),
};

/** What an action is called. */
export function opWord(op) {
  return (OP_WORDS[op] || (() => String(op || '')))();
}

/** Whether this person may act on that box from here now: it allows managing, is not paused, and the
 * person is linked there. That box checks again, with its own rights, at every action. */
export function canAct(card) {
  return Boolean(card?.me?.linked_as && card?.there?.manage && !card?.there?.paused);
}

/** Whether that box knows the action (an older box does not). */
export function knows(card, op) {
  return Array.isArray(card?.ops) && card.ops.includes(op);
}

const RUNNING = ['running', 'restarting', 'paused'];

/** The actions an app or a machine has in its state. */
export function opsFor(kind, item) {
  const [start, stop, restart, last] = OPS_OF[kind] || [];
  if (!start) return [];
  const on = RUNNING.includes(String(item?.state || ''));
  const ops = on ? [stop, restart] : [start];
  if (kind === 'app' && item?.update) ops.push(last);
  if (kind === 'vm' && on) ops.push(last);
  return ops;
}

function button(op, target, label = opWord(op)) {
  return html`<button type="button" class="btn-pill-toggle is-ghost bxa-op" data-bxa-op="${op}" data-bxa-target="${target}">${label}</button>`;
}

/** An app's or machine's buttons, or nothing when this person can't act there. */
export function itemOps(card, kind, item) {
  const target = kind === 'vm' ? item?.id : item?.name;
  if (!canAct(card) || !target) return '';
  const ops = opsFor(kind, item).filter((op) => knows(card, op));
  return ops.length ? html`<span class="bxa-ops">${ops.map((op) => button(op, target))}</span>` : '';
}

/** "Check for updates" on the Updates tab. */
export function checkOp(card) {
  return canAct(card) && knows(card, 'manage.apps.check')
    ? html`<div class="drive-guide-actions">${button('manage.apps.check', '')}</div>`
    : '';
}

/** "I know about this one" on a drive's alert. */
export function alertOps(card, item) {
  const id = String(item?.id || '');
  return canAct(card) && id.startsWith('drive:') && knows(card, 'manage.alert.ack')
    ? button('manage.alert.ack', id)
    : '';
}

/** The person's link with that box, on its page: linked as whom, or a button to link. */
export function meHtml(card) {
  const me = card?.me;
  if (!me || !card?.there?.manage) return '';
  if (me.linked_as)
    return html`<p class="bxa-me"><span class="kb-sub">${t('boxa.linked_as', 'You act there as {name}.', { name: me.linked_as })}</span>
      ${mayOpen(card) ? html`<button type="button" class="btn-pill-toggle is-primary" data-bxa-open-box>${t('boxa.open_box', 'Open {name}', { name: card.name || '' })}</button>` : ''}
      <button type="button" class="btn-pill-toggle is-ghost" data-bxa-unlink>${t('boxa.unlink', 'Unlink')}</button></p>`;
  if (!me.can_link) return '';
  return html`<p class="bxa-me"><span class="kb-sub">${t('boxa.link_why', 'To act on {name} from here, link your account to yours there once.', { name: card.name || '' })}</span>
    <button type="button" class="btn-pill-toggle" data-bxa-link>${t('boxa.link', 'Link my account')}</button></p>`;
}

/** Why a job did not go through; boxes-power.js adds its own. */
export const JOB_WORDS = {
  on_the_box: () => t('boxa.e_on_the_box', 'That box asks for this to be done on it itself.'),
  busy: () => t('boxa.e_busy', 'Something else is running there: try again later.'),
  rolled_back: () => t('boxa.e_rolled_back', 'The new version did not hold up: the app went back to the one before.'),
  failed: () => t('boxa.e_failed', 'That box could not do it.'),
};

/** How a job ended, in words. */
export function jobWord(op, job) {
  if (job?.state === 'done') return t('boxa.done', 'Done: {what}.', { what: opWord(op) });
  if (job?.state === 'running') return t('boxa.running', 'Working on it: {what}…', { what: opWord(op) });
  const why = (JOB_WORDS[job?.error] || JOB_WORDS.failed)();
  return job?.text ? `${why} ${job.text}` : why;
}

const wait = (ms) => new Promise((r) => window.setTimeout(r, ms));

/** A fresh `req` id: sent again unchanged after a timeout, so that box never does it twice. */
export function newReq() {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

/**
 * Asks that box to do one action and waits for it. `say(text)` is told how it goes; `alive()` false stops
 * the waiting (the window closed). Resolves with the job's last answer; refusals are thrown as api throws.
 * `more`: {body} sent with the action (a shut down's typed name), {options} for the request.
 */
export async function runAction(boxId, op, target, say, alive = () => true, more = {}) {
  const box = encodeURIComponent(boxId);
  const body = { ...more.body, op, target, req: newReq() };
  const options = more.options || {};
  let out;
  try {
    out = await api.post(`/api/boxes/${box}/actions`, body, options);
  } catch (e) {
    if (/** @type {any} */ (e)?.error !== 'boxes_not_sure') throw e;
    say(t('boxa.again', 'No answer yet: asking once more…'));
    out = await api.post(`/api/boxes/${box}/actions`, body, options); // the same req: never done twice there
  }
  let job = out;
  for (let i = 0; i < POLL_MAX && job?.state === 'running' && alive(); i++) {
    say(jobWord(op, job));
    await wait(POLL_MS);
    job = await api.get(`/api/boxes/${box}/jobs/${encodeURIComponent(out.job)}`).catch(() => job);
  }
  say(jobWord(op, job));
  return job;
}

/** Starts linking: opens that box's own page, where the person signs in and confirms with the
 * password there. Resolves with the server's answer. */
export async function startLink(boxId) {
  const out = await api.post(`/api/boxes/${encodeURIComponent(boxId)}/link`, {});
  if (out?.url) window.open(out.url, '_blank', 'noopener');
  return out;
}

/** Whether that box's own page can be opened from here signed in as the person's linked account
 * there (M4): linked, that box allows managing and is not paused, it knows how, and it answers now
 * (an away box offers Wake it instead, M5). */
export function mayOpen(card) {
  return canAct(card) && knows(card, 'manage.pass') && card.state === 'ok';
}

/**
 * Opens that box's own page in a new tab, signed in there as the person's linked account (ADR 0030, M4):
 * the tab opens at once (a tab opened after waiting is blocked) and goes to that box's page with a
 * single-use pass in the fragment. Refusals are thrown as api throws them; the empty tab closes.
 */
export async function openThere(boxId, open = () => window.open('', '_blank')) {
  const tab = open();
  if (tab) tab.opener = null;
  try {
    const out = await api.post(`/api/boxes/${encodeURIComponent(boxId)}/open`, {});
    if (!out?.url) throw new Error(t('boxa.open_failed', 'That box could not be opened.'));
    if (tab) tab.location.replace(out.url);
    else window.location.assign(out.url); // no new tab allowed: this one goes there
    return out;
  } catch (e) {
    tab?.close();
    throw e;
  }
}

/** Unlinks the person's account on that box. */
export function unlink(boxId) {
  return api.delete(`/api/boxes/${encodeURIComponent(boxId)}/link`);
}

/** The fingerprint inside its sentence, in the box-key type the board shows. */
function fingerprintLine(fingerprint) {
  const parts = t('boxa.accept_fp', 'That box’s fingerprint: {fingerprint}. Check it is the one shown on that box.', {
    fingerprint: '\u0001',
  }).split('\u0001');
  return html`${parts[0]}<span class="bxa-fp" translate="no">${fingerprint}</span>${parts.slice(1).join('')}`;
}

/** The managed box's question: who asks to act here as the signed-in person. Its buttons are the window's
 * last row: Close, and Link while the question stands. */
export function acceptHtml(info, ui = { error: '', done: '' }) {
  let main;
  const asks = Boolean(info?.can_link) && !ui.done;
  if (ui.done) main = html`<p class="bxa-q" role="status">${ui.done}</p>`;
  else if (!info) main = html`<p class="bxa-note">${t('boxa.loading', 'Loading…')}</p>`;
  else if (!info.can_link)
    main = html`<p class="bxa-q">${t('boxa.not_linkable', 'Kids, guests and helpers can’t be linked to another box.')}</p>`;
  else
    main = html`<p class="bxa-q">${t('boxa.accept_q', 'Let {person} on {box} act here as {as}, with your rights here?', { person: info.person || '', box: info.box || '', as: info.as || '' })}</p>
      <p class="bxa-note">${fingerprintLine(info.fingerprint || '')}</p>
      <p class="bxa-note">${t('boxa.accept_help', 'Passwords, people, encryption keys and anything that erases storage are only ever done on this box itself. You can unlink it any time in Settings › Away from home.')}</p>`;
  return html`<h3 class="bxv-page-name">${t('boxa.accept_title', 'Link an account from another box')}</h3>
    ${main}
    <p class="bxv-bad" role="alert" ${ui.error ? '' : 'hidden'}>${ui.error || ''}</p>
    <div class="drive-guide-actions"><button type="button" class="btn-pill-toggle" data-bxv-close>${t('dg.close', 'Close')}</button>${
      asks
        ? html`<button type="button" class="btn-pill-toggle is-primary" data-bxa-accept>${t('boxa.accept', 'Link')}</button>`
        : ''
    }</div>`;
}

/** The link request page inside `mount`: reads who asks, then links with this person's own password. */
export async function showAccept(mount, request) {
  const ui = { error: '', done: '' };
  let info = null;
  const draw = () => {
    mount.innerHTML = acceptHtml(info, ui);
  };
  draw();
  try {
    info = await api.post('/api/boxes/link-info', { request });
  } catch (e) {
    ui.error = /** @type {any} */ (e)?.message || String(e);
  }
  draw();
  mount.addEventListener('click', async (ev) => {
    if (!(/** @type {HTMLElement} */ (ev.target).closest('[data-bxa-accept]'))) return;
    try {
      const out = await postWithOwnPassword('/api/boxes/link-accept', { request });
      if (!out) return; // the password was not given
      ui.done = t('boxa.accepted', 'Linked: {person} on {box} now acts here as {as}.', {
        person: out.person || '',
        box: out.box || '',
        as: out.as || '',
      });
      ui.error = '';
    } catch (e) {
      ui.error = /** @type {any} */ (e)?.message || String(e);
    }
    draw();
  });
}

/** On Away from home: the people of that box linked to accounts here, and the last actions done. */
export function managedHtml(box) {
  const accounts = Array.isArray(box?.accounts) ? box.accounts : [];
  const done = Array.isArray(box?.done) ? box.done : [];
  if (!accounts.length && !done.length) return '';
  return html`<div class="bxa-managed">
    ${
      accounts.length
        ? html`<div class="nsv-xs-muted">${t('boxa.accounts', 'People linked from there')}</div>
          <ul class="bxa-list">${accounts.map(
            (
              a
            ) => html`<li><span>${t('boxa.account', '{their} there acts here as {local}', { their: a.their_name || '', local: a.local_name || '' })}</span>
              <button type="button" class="btn-pill-toggle is-ghost" data-bxa-drop="${a.uid}" data-box="${box.id}">${t('boxa.unlink', 'Unlink')}</button></li>`
          )}</ul>`
        : ''
    }
    ${
      done.length
        ? html`<details><summary class="nsv-xs-muted">${t('boxa.done_title', 'Done here from there')}</summary>
          <ul class="bxa-list">${done.map(
            (d) =>
              html`<li class="nsv-xs-muted">${formatDate(d.at, { dateStyle: 'short', timeStyle: 'short' })} · ${opWord(d.op)} <span translate="no">${d.target || ''}</span> · ${t('boxa.done_by', '{person} as {as}', { person: d.from_person || '', as: d.as || '' })} · ${d.result === 'done' ? t('boxa.ok', 'done') : t('boxa.not_done', 'not done')}</li>`
          )}</ul></details>`
        : ''
    }
  </div>`;
}

/** Unlinks a person of that box from their account here (an administrator any, a person their own). */
export function dropAccount(boxId, uid) {
  return api.delete(`/api/boxes/managers/${encodeURIComponent(boxId)}/accounts/${encodeURIComponent(uid)}`);
}
