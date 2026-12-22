/**
 * Friends' calendars in the event drawer (Friends' Kiboto, ADR 0028 fed-10): inviting a friend's box to
 * an event (its people answer from their box, the answers show here), answering an event of a friend's
 * calendar that invites this box, and Move to calendar between this box's calendars and a friend's.
 * Loaded only while a friend's calendar is here or a calendar here is shared with a friend's box to
 * change; its words are a part of their own (locale-parts.mjs "fedcalx").
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('fedcalx');

/**
 * What the drawer lends this module (cal-editor.js `kit`): its icons, faces, answer pills and words.
 * Passed in, not imported, so Calendar's modules and their words stay Calendar's alone.
 * @type {any}
 */
let K = null;

/** @param {any} kit */
export function init(kit) {
  K = kit;
}

function person(name, sub, answer) {
  return html`<li class="calx-person"><span class="calx-face ${K.faceClass(name)}" aria-hidden="true">${K.initials(name)}</span><span class="calx-pn"><strong>${name}</strong><span class="calx-hint">${sub}</span></span>${K.pill(answer)}</li>`;
}

/** The friends' boxes an event here invites, each with what its people answered. */
export function boxRows(f, ro) {
  return (f.boxes || []).flatMap((b) => [
    html`<li class="calx-person"><span class="calx-face is-mail" aria-hidden="true">${K.initials(b.name)}</span><span class="calx-pn"><strong>${t('fedcx.everyone_on', 'Everyone on {box}', { box: b.name })}</strong><span class="calx-hint">${t('fedcx.box_sub', 'Friend’s box · its people answer there')}</span></span><span class="calx-pill is-mail">${t('fedcx.box', 'Friend’s box')}</span>${ro ? '' : html`<button type="button" class="calx-ib is-tiny" data-calx-unbox="${b.id}" aria-label="${K.words.uninvite(b.name)}">${K.icon('x')}</button>`}</li>`,
    ...(b.answers || []).map((a) => person(a.person, t('fedcx.on_box', 'On {box}', { box: b.name }), a.answer)),
  ]);
}

/** The boxes the calendar may still invite, as a group of the invite list ("box:<id>"). */
export function boxOptions(f, cal) {
  const left = (cal?.boxes || []).filter((b) => !(f.boxes || []).some((x) => x.id === b.id));
  if (!left.length) return '';
  return html`<optgroup label="${t('fedcx.boxes', 'Friends’ boxes')}">${left.map((b) => html`<option value="box:${b.id}">${t('fedcx.everyone_on', 'Everyone on {box}', { box: b.name })}</option>`)}</optgroup>`;
}

/** Under the invite list when the calendar is shared with a friend's box to change. */
export function boxHint() {
  return html`<p class="calx-hint">${t('fedcx.box_hint', 'People on a friend’s box answer from their box. Their answers show up here.')}</p>`;
}

/**
 * An event of a friend's calendar that invites this box: what the people here answered and the
 * person's own answer, sent to the friend's box with their name.
 */
export function askedHtml(ev, cal, ro, me) {
  const said = ev.box_answers || [];
  const box = cal?.box || '';
  const mine = ev.invited?.answer || '';
  const rows = said.map((a) =>
    person(a.person === me.name ? K.words.you(a.person) : a.person, t('fedcx.this_box', 'On this box'), a.answer)
  );
  const seg = ro
    ? ''
    : html`${K.answerSeg(mine)}<p class="calx-hint">${t('fedcx.answer_goes', 'Your answer goes to {box} with your name.', { box })}</p>`;
  return html`<div class="calx-erow"><span class="calx-eic">${K.icon('users')}</span><div class="calx-efill">
    <div class="calx-line"><strong>${K.words.invited()}</strong><span class="calx-hint">${[t('fedcx.asks', '{box} asks people here to answer', { box }), K.answerLine(said)].filter(Boolean).join(' · ')}</span></div>
    ${rows.length ? html`<ul class="calx-people">${rows}</ul>` : ''}${seg}
  </div></div>`;
}

/** Whether a move from one calendar to the other goes to or from a friend's box. */
export function across(from, to) {
  return Boolean(
    from && to && from.id !== to.id && (from.kind === 'friend' || to.kind === 'friend') && from.box !== to.box
  );
}

/** The words over the calendar list of an event that is there already. */
export function moveWords() {
  return t('fedcx.move_to', 'Move to calendar');
}

export function moveLabel() {
  return html`<span class="calx-lab" aria-hidden="true">${moveWords()}</span>`;
}

/** What saving does when the calendar picked is on another box. */
export function moveHint(from, to) {
  if (!across(from, to)) return '';
  const line =
    to.kind === 'friend'
      ? t(
          'fedcx.move_there',
          'Moves to {box} when you save: made there, then deleted here and kept 30 days in Recently deleted.',
          { box: to.box || '' }
        )
      : t(
          'fedcx.move_here',
          'Moves here when you save: made in this calendar, then deleted on {box} and kept 30 days in its Recently deleted.',
          { box: from.box || '' }
        );
  const warn =
    to.kind === 'friend'
      ? html`<p class="calx-hint is-warn">${t('fedcx.move_warn', 'Its reminders stay behind: {box} keeps the words, times and repeat only.', { box: to.box || '' })}</p>`
      : '';
  return html`<p class="calx-hint">${line}</p>${warn}`;
}

// what the server refuses about friends' calendars, in the reader's language
const REFUSED = {
  fedcal_move_people: () =>
    t('fedcx.err_people', 'Take the people, friends’ boxes and files off the event before moving it to another box.'),
  fedcal_bad_box: () => t('fedcx.err_box', 'This calendar is not shared with that box to change.'),
  calendar_not_invited: () => t('fedcx.err_not_invited', 'This event does not invite this box.'),
};

/** A refusal about friends' calendars in words, or '' for any other. */
export function refusal(err) {
  const known = REFUSED[err?.error || err?.body?.error];
  return known ? known() : '';
}
