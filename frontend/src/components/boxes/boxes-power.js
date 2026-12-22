/**
 * Boxes (ADR 0030, M5): the box itself, from another box of the household. On a box's page, once the
 * person is linked there and that box allows managing: restart and shut down (shut down only after
 * typing that box's name), Kiboto's own update on Updates, a pool's error check, a drive's short
 * self-test and an off-site backup now on Health; Wake it when the box is away and told this one how
 * to wake it. On All updates: Update all boxes, one box at a time, each next one only after the one
 * before is back on its new version and passed its checks; the run stops at the first that does not
 * and says why.
 *
 * That box checks every action with its own rights and the linked account's, as for the multi-3
 * actions (boxes-act.js runs them); wake is sent from this box, on the home network both share.
 * Its words are a locale part of their own ("boxp"): the Boxes window and Away from home import it.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showDangerConfirm } from '../../toast.js';
import { JOB_WORDS, OP_WORDS, canAct, knows } from './boxes-act.js';

await loadTexts('boxp');

Object.assign(OP_WORDS, {
  'manage.power.restart': () => t('boxp.restart', 'Restart'),
  'manage.power.shutdown': () => t('boxp.shutdown', 'Shut down'),
  'manage.update.apply': () => t('boxp.update', 'Update Kiboto'),
  'manage.backup.run': () => t('boxp.backup', 'Back up now'),
  'manage.drive.smart_short': () => t('boxp.smart_short', 'Short self-test'),
  'manage.pool.scrub': () => t('boxp.scrub', 'Check for errors'),
});
Object.assign(JOB_WORDS, {
  current: () => t('boxp.e_current', 'Kiboto is already up to date there.'),
});

const ALL_URL = '/api/boxes/all/update';

function button(op, target) {
  return html`<button type="button" class="btn-pill-toggle is-ghost bxa-op" data-bxa-op="${op}" data-bxa-target="${target}">${OP_WORDS[op]()}</button>`;
}

/** Whether an action on the box itself can be asked now: it answers, the person may act, it knows it. */
function may(card, op) {
  return card?.state === 'ok' && canAct(card) && knows(card, op);
}

const HELD = {
  updating: () => t('boxp.held_updating', 'Updating Kiboto'),
  restarting: () => t('boxp.held_restarting', 'Restarting'),
  shut_down: () => t('boxp.held_shut_down', 'Shut down from here'),
};

/** What a box away after an update, restart or shut down asked from here is doing, or "". */
export function heldWord(card) {
  const fn = HELD[String(card?.held || '')];
  return fn && card?.state !== 'ok' ? fn() : '';
}

/** The box's own line on its page: restart and shut down while it answers; wake it while it is away. */
export function powerHtml(card) {
  if (!canAct(card)) return '';
  if (card.state === 'ok') {
    const ops = [];
    if (knows(card, 'manage.power.restart')) ops.push(button('manage.power.restart', ''));
    if (knows(card, 'manage.power.shutdown'))
      ops.push(
        html`<button type="button" class="btn-pill-toggle is-ghost bxa-op" data-bxp-shutdown>${OP_WORDS['manage.power.shutdown']()}</button>`
      );
    if (!ops.length) return '';
    return html`<p class="bxa-me"><span class="kb-sub">${t('boxp.itself', 'The box itself:')}</span>${ops}</p>`;
  }
  if (!card.wakeable || card.state !== 'away') return '';
  return html`<p class="bxa-me"><span class="kb-sub">${t('boxp.maybe_off', 'It may be off or asleep.')}</span>
    <button type="button" class="btn-pill-toggle is-ghost bxa-op" data-bxp-wake>${t('boxp.wake', 'Wake it')}</button></p>`;
}

/** "Check for errors" on a pool's row. */
export function poolOps(card, pool) {
  return pool?.name && may(card, 'manage.pool.scrub')
    ? html`<span class="bxa-ops">${button('manage.pool.scrub', pool.name)}</span>`
    : '';
}

/** "Short self-test" on a drive's row. */
export function driveOps(card, drive) {
  return drive?.dev && may(card, 'manage.drive.smart_short')
    ? html`<span class="bxa-ops">${button('manage.drive.smart_short', drive.dev)}</span>`
    : '';
}

/** "Back up now" on an off-site backup's row. */
export function backupOps(card, backup) {
  return backup?.id && may(card, 'manage.backup.run')
    ? html`<span class="bxa-ops">${button('manage.backup.run', backup.id)}</span>`
    : '';
}

/** "Update Kiboto" on the Updates tab, while an update waits there. */
export function updateOp(card) {
  return card?.overview?.kiboto_update?.waiting && may(card, 'manage.update.apply')
    ? button('manage.update.apply', '')
    : '';
}

/**
 * Asks for that box's name before shutting it down. Resolves with what was typed, or "" when cancelled.
 * The server asks its own confirmation too: the caller sends `confirmed` so it is not asked twice.
 */
export function askShutdown(card, confirm = showDangerConfirm) {
  const name = String(card?.name || '');
  return new Promise((resolve) => {
    confirm(
      t('boxp.shutdown_title', 'Shut down {name}', { name }),
      t(
        'boxp.shutdown_msg',
        '{name} turns off: its apps, machines and files are away until its power button is pressed or it is woken from here. Its administrators are told who shut it down.',
        { name }
      ),
      () => resolve(name),
      () => resolve(''),
      { typeToConfirm: name, okText: OP_WORDS['manage.power.shutdown']() }
    );
  });
}

/** Sends the wake-up. Resolves with the words to show; refusals are thrown as api throws them. */
export async function wake(card) {
  await api.post(`/api/boxes/${encodeURIComponent(card.id)}/wake`, {});
  return t(
    'boxp.woken',
    'Wake-up sent to {name}. It shows here again once it has started, usually within a few minutes.',
    {
      name: card.name || '',
    }
  );
}

const STEP = {
  waiting: ['plain', () => t('boxp.s_waiting', 'Waiting'), () => ''],
  updating: ['info', () => t('boxp.s_updating', 'Updating'), () => t('boxp.w_installing', 'Installing…')],
  restarting: ['info', () => t('boxp.s_updating', 'Updating'), () => t('boxp.w_restarting', 'Restarting…')],
  checking: ['info', () => t('boxp.s_updating', 'Updating'), () => t('boxp.w_checking', 'Checking…')],
  done: ['ok', () => t('boxp.s_done', 'Done'), () => t('boxp.w_done', 'Back and checked')],
  failed: ['crit', () => t('boxp.s_stopped', 'Stopped'), () => ''],
  skipped: ['plain', () => t('boxp.s_skipped', 'Not started'), () => ''],
};

const WHY = {
  kept_old: () => t('boxp.y_kept_old', 'It came back on its old version.'),
  not_back: () => t('boxp.y_not_back', 'It did not answer again within 30 minutes.'),
  urgent: () => t('boxp.y_urgent', 'It came back with a new urgent alert.'),
  too_long: () => t('boxp.y_too_long', 'Its update did not start within 20 minutes.'),
  busy: () => t('boxp.y_busy', 'Something else was running there.'),
  current: () => t('boxp.y_current', 'It was up to date already.'),
  on_the_box: () => t('boxp.y_on_the_box', 'It asks for this to be done on it itself.'),
  no_right: () => t('boxp.y_no_right', 'Your account there may not update it.'),
  not_allowed: () => t('boxp.y_not_allowed', 'It no longer allows managing from here.'),
};

/** Why a box of the run stopped it, in words. */
export function whyWord(why) {
  return (WHY[String(why || '')] || (() => t('boxp.y_failed', 'Its update did not go through.')))();
}

/** Update all boxes on All updates: the last run's steps, why it stopped, and the button to start one. */
export function updateAllHtml(info) {
  const steps = Array.isArray(info?.steps) ? info.steps : [];
  const ready = Array.isArray(info?.ready) ? info.ready : [];
  if (!steps.length && !(ready.length && info?.can)) return '';
  const stopped = steps.find((s) => s.state === 'failed');
  return html`<h3 class="bxv-h">${t('boxp.all_title', 'Update all boxes')}</h3>
    <p class="kb-sub bxp-lead">${t('boxp.all_lead', 'One box at a time: the next starts only after the one before is back on its new version, answers as before and shows no new urgent alert.')}</p>
    ${
      steps.length
        ? html`<ul class="bxv-rows">${steps.map((s) => {
            const [tone, word, how] = STEP[s.state] || STEP.waiting;
            const said = s.state === 'failed' ? whyWord(s.why) : how();
            return html`<li class="bxv-row"><span class="kb-tag kb-tag--${tone}">${word()}</span>
              <span class="bxv-what"><span translate="no">${s.name}</span> · <span translate="no">Kiboto ${s.from || ''} → ${s.to || ''}</span></span>
              ${said ? html`<span class="kb-sub">${said}</span>` : ''}</li>`;
          })}</ul>`
        : ''
    }
    ${
      stopped && !info.running
        ? html`<p class="bxv-bad" role="alert">${t('boxp.all_stopped', 'Stopped at {name}: {why} The boxes after it were not updated; look at {name} first.', { name: stopped.name, why: whyWord(stopped.why) })}</p>`
        : ''
    }
    ${
      !info.running && ready.length && info.can
        ? html`<div class="drive-guide-actions"><button type="button" class="btn-pill-toggle is-primary" data-bxp-update-all>${t('boxp.all_start', 'Update all boxes')}</button></div>`
        : ''
    }`;
}

/** The last Update all boxes run and what one would take now, or null when it can't be read. */
export function readAll() {
  return api.get(ALL_URL).catch(() => null);
}

/** Starts Update all boxes (the server asks its confirmation with the boxes' names). */
export function startAll() {
  return api.post(ALL_URL, {});
}
