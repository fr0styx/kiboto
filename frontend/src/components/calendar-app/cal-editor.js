/**
 * Calendar's event editor (calcv-a): a drawer over the week with the title, when (all day or from
 * and to), where, the repeat (every day, week on chosen days, month or year, until a day or a
 * number of times), the reminders (minutes before, or some days before at a time) and "Also notify
 * me from Kiboto", the people at home invited (their answers) and the people invited by e-mail (caldav4: the organizer, an adult,
 * while outgoing mail is set up; Kiboto tracks no answer from them), which calendar it is in, notes and the files attached
 * from Kiboto (cal-files.js, calcv-c). Saving a change to a repeating event asks
 * "This one / This and later ones / All of them"; deleting goes to Recently deleted for 30 days.
 * Someone who may only look (a kid on Family, an invited person) sees it read only and answers.
 * Friends' calendars (fed-10) add their rows through `ext.x` (cal-fedx.js, loaded only when they are here).
 */
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { currentLocale } from '../../format.js';
import { api } from '../../api.js';
import { showToast } from '../../toast.js';
import { icon } from './cal-icons.js';
import { changeable, calSub, friendSub } from './cal-views.js';
import { fileRefusal, filesHtml, pickerHtml } from './cal-files.js';
import {
  REMIND_CHOICES,
  WEEKDAYS,
  addDays,
  answerLine,
  calName,
  colourClass,
  dateOf,
  dayFull,
  dayShort,
  faceClass,
  initials,
  daysBefore,
  keyOf,
  minutesOf,
  remindAt,
  remindOrder,
  remindText,
  repeatSentence,
} from './cal-model.js';

/** What the drawer is editing: the event as the server gave it, and what the form holds now. */
export const draft = {
  /** @type {any} */ ev: null,
  /** @type {any} */ form: null,
  /** what the server was sent for the event as it was opened: a save sends only what changed (A11-REL-3) */
  /** @type {any} */ sent: null,
  scope: 'one',
  occ: '',
  /** @type {any[]} */ people: [],
  /** inviting by e-mail: ok, kid, no_mail or no_reply_to (GET /api/calendar/people) */
  mail: 'ok',
  /** @type {HTMLElement | null} */ back: null,
  /** the "N days before, at HH:MM" reminder whose days and time show below the chips ("1d@09:00") */
  atEdit: '',
  /** @type {any} the calendar the form is in, as last drawn */ cal: null,
  /** @type {any[]} the person's calendars, as last drawn */ cals: [],
};

/** Friends' calendars in the drawer (cal-fedx.js), set once it is loaded. */
export const ext = { /** @type {any} */ x: null };

const ANSWERS = /** @type {const} */ ([
  ['yes', 'calx.going', 'Going'],
  ['maybe', 'calx.maybe', 'Maybe'],
  ['no', 'calx.cant', 'Can’t come'],
]);

function pad(n) {
  return String(n).padStart(2, '0');
}

/** An hour after a time ("18:30" → "19:30"), never past 23:59. */
export function hourAfter(hhmm) {
  const m = Math.min(minutesOf(hhmm) + 60, 23 * 60 + 59);
  return `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
}

/** A new event's form: the day (and time) clicked, My calendar, the person's usual reminder. */
export function newForm(state, day, time = '') {
  const prefs = state.data?.prefs || {};
  const start = time || '09:00';
  const main = changeable(state)[0];
  return {
    title: '',
    date: day,
    time: start,
    end_date: day,
    end_time: hourAfter(start),
    all_day: false,
    location: '',
    notes: '',
    repeat: { freq: '', every: 1, days: [], until: '', count: 0 },
    ends: 'never',
    reminders: prefs.remind_default >= 0 ? [prefs.remind_default] : [],
    notify_me: Boolean(prefs.notify_kiboto),
    invitees: [],
    outside: [],
    calendar: main?.id || '',
    files: [],
    boxes: [],
  };
}

/** The form for an event the server sent (the date that was opened, with its own times). */
export function formOf(ev, shown) {
  const when = shown || ev;
  const rep = ev.repeat || { freq: '', every: 1, days: [], until: '', count: 0 };
  return {
    title: ev.busy ? t('calx.busy', 'Busy') : (when.title ?? ev.title),
    date: when.date,
    time: when.time || '',
    end_date: when.end_date || when.date,
    end_time: when.end_time || '',
    all_day: !when.time,
    location: when.location ?? ev.location ?? '',
    notes: when.notes ?? ev.notes ?? '',
    repeat: {
      freq: rep.freq || '',
      every: rep.every || 1,
      days: [...(rep.days || [])],
      until: rep.until || '',
      count: rep.count || 0,
      custom: rep.custom,
    },
    ends: rep.until ? 'until' : rep.count ? 'count' : 'never',
    reminders: [...(ev.reminders || [])],
    notify_me: Boolean(ev.notify_me),
    invitees: (ev.invitees || []).map((i) => ({ ...i })),
    outside: (ev.outside || []).map((o) => ({ ...o })),
    calendar: ev.calendar,
    files: (ev.files || []).map((x) => ({ ...x })),
    boxes: (ev.boxes || []).map((b) => ({ ...b })),
    boxed: Boolean(ev.boxes?.length),
  };
}

/** What the server is sent. */
export function bodyOf(form) {
  const allDay = Boolean(form.all_day);
  let endDate = form.end_date || form.date;
  if (!allDay && form.end_time && form.end_time < form.time && endDate === form.date) endDate = addDays(form.date, 1);
  if (endDate < form.date) endDate = form.date;
  const rep = form.repeat || {};
  const repeat = rep.freq
    ? {
        freq: rep.freq,
        every: rep.every || 1,
        days: rep.freq === 'weekly' ? rep.days || [] : [],
        until: form.ends === 'until' ? rep.until || '' : '',
        count: form.ends === 'count' ? Number(rep.count) || 0 : 0,
      }
    : { freq: '' };
  return {
    calendar: form.calendar,
    title: String(form.title || '').trim(),
    date: form.date,
    time: allDay ? '' : form.time,
    end_date: endDate,
    end_time: allDay ? '' : form.end_time || hourAfter(form.time),
    all_day: allDay,
    location: String(form.location || '').trim(),
    notes: String(form.notes || '').trim(),
    repeat,
    reminders: [...form.reminders],
    notify_me: Boolean(form.notify_me),
    invitees: form.invitees.map((i) => i.user),
    outside: (form.outside || []).map((o) => o.email),
    // the files it had, by id (one the person can't open stays), and the new ones by where they are
    files: (form.files || []).map((x) => (x.id ? { id: x.id } : { path: x.path })),
    // friends' boxes invited (fed-10): sent only while there are, or were, any
    ...(form.boxes?.length || form.boxed ? { boxes: form.boxes.map((b) => b.id) } : {}),
  };
}

// the day and times go together: the server works out the end from what it is sent
const WHEN = ['date', 'time', 'end_date', 'end_time', 'all_day'];

/**
 * A change's body: only the fields that differ from what the editor opened (`sent`, a bodyOf),
 * so a field changed elsewhere meanwhile, a phone-made repeat or the people invited, is never
 * sent back as it was (A11-REL-1, A11-REL-3).
 */
export function changedBody(sent, now) {
  /** @type {Record<string, any>} */
  const out = {};
  const same = (k) => JSON.stringify(sent?.[k]) === JSON.stringify(now[k]);
  for (const k of Object.keys(now)) if (!WHEN.includes(k) && !same(k)) out[k] = now[k];
  if (WHEN.some((k) => !same(k))) for (const k of WHEN) out[k] = now[k];
  return out;
}

/** Whether it looks like an e-mail address (the server checks it properly). */
export const MAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/* ---------- markup ---------- */

function sw(name, on, label, disabled = false) {
  return html`<button type="button" class="calx-switch${on ? ' is-on' : ''}" role="switch" aria-checked="${on ? 'true' : 'false'}" data-calx-switch="${name}" aria-label="${label}"${disabled ? html` disabled title="${t('calx.look_only_why', 'You can look at this event but not change it.')}" data-i18n-title="calx.look_only_why"` : ''}><span aria-hidden="true"></span></button>`;
}

/** A day as the board writes it ("Wed 9 Dec 2026") over the browser's own date picker. */
function dateField(name, value, label, ro, min = '', words = dayFull) {
  return html`<label class="calx-datef${ro ? ' is-ro' : ''}"><span aria-hidden="true">${value ? words(value) : ''}</span><input type="date" data-calx-field="${name}" value="${value}"${min ? html` min="${min}"` : ''} aria-label="${label}"${ro ? html` disabled` : ''} /></label>`;
}

function repeatHtml(f, ro) {
  const rep = f.repeat;
  const opt = (v, key, words) =>
    html`<option value="${v}"${rep.freq === v ? ' selected' : ''}>${t(key, words)}</option>`;
  const select = html`<select class="calx-sel" data-calx-field="freq" aria-label="${t('calx.repeat', 'Repeat')}" data-i18n-aria-label="calx.repeat"${ro ? ' disabled' : ''}>
    ${opt('', 'calx.rep_never', 'Does not repeat')}${opt('daily', 'calx.daily', 'Daily')}${opt('weekly', 'calx.weekly', 'Weekly')}${opt('monthly', 'calx.monthly', 'Monthly')}${opt('yearly', 'calx.yearly', 'Yearly')}</select>`;
  if (!rep.freq)
    return html`<div class="calx-erow"><span class="calx-eic">${icon('repeat')}</span><div class="calx-efill calx-line"><span class="calx-rs">${t('calx.rep_none', 'Does not repeat')}</span>${select}</div></div>`;
  const base = dateOf('2026-12-07');
  const letter = new Intl.DateTimeFormat(currentLocale(), { weekday: 'narrow' });
  const days =
    rep.freq === 'weekly'
      ? html`<div class="calx-line"><span class="calx-lab">${t('calx.on', 'On')}</span><div class="calx-wdays" role="group" aria-label="${t('calx.on_days', 'On these days')}" data-i18n-aria-label="calx.on_days">${WEEKDAYS.map(
          (d, i) => {
            const on = rep.days.includes(d);
            const long = new Intl.DateTimeFormat(currentLocale(), { weekday: 'long' }).format(
              new Date(base.getFullYear(), base.getMonth(), base.getDate() + i, 12)
            );
            return html`<button type="button" class="calx-wd${on ? ' is-on' : ''}" data-calx-wd="${d}" aria-pressed="${on ? 'true' : 'false'}" aria-label="${long}"${ro ? ' disabled' : ''}>${letter.format(new Date(base.getFullYear(), base.getMonth(), base.getDate() + i, 12))}</button>`;
          }
        )}</div></div>`
      : '';
  const seg = (v, key, words) =>
    html`<button type="button" class="calx-seg-b${f.ends === v ? ' is-on' : ''}" data-calx-ends="${v}" aria-pressed="${f.ends === v ? 'true' : 'false'}"${ro ? ' disabled' : ''}>${t(key, words)}</button>`;
  const endIn =
    f.ends === 'until'
      ? dateField('until', rep.until || addDays(f.date, 90), t('calx.ends_on', 'Ends on'), ro, f.date, dayShort)
      : f.ends === 'count'
        ? html`<input class="calx-in is-num" type="number" min="1" max="999" data-calx-field="count" value="${rep.count || 10}" aria-label="${t('calx.times', 'Times')}" data-i18n-aria-label="calx.times"${ro ? ' disabled' : ''} />`
        : '';
  return html`<div class="calx-erow"><span class="calx-eic">${icon('repeat')}</span><div class="calx-efill">
    <div class="calx-line"><strong class="calx-rs">${repeatSentence({ ...rep, until: f.ends === 'until' ? rep.until : '', count: f.ends === 'count' ? rep.count : 0 })}</strong>${select}</div>
    ${days}
    <div class="calx-line"><span class="calx-lab">${t('calx.ends', 'Ends')}</span><div class="calx-seg" role="group" aria-label="${t('calx.ends', 'Ends')}" data-i18n-aria-label="calx.ends">${seg('never', 'calx.never', 'Never')}${seg('until', 'calx.on_date', 'On a date')}${seg('count', 'calx.after_n', 'After a number of times')}</div>${endIn}</div>
    <p class="calx-hint">${t('calx.skip_hint', 'Skips school holidays? Take those dates out: right-click a date in the week.')}</p>
  </div></div>`;
}

function remindersHtml(f, ro) {
  const chips = f.reminders.map((m) => {
    const words = remindText(m, f.all_day);
    // a day-and-time reminder opens its days and time below the chips to change them
    const label =
      remindAt(m) && !ro
        ? html`<button type="button" class="calx-rchip-b" data-calx-atedit="${m}" aria-expanded="${draft.atEdit === m ? 'true' : 'false'}">${words}</button>`
        : words;
    return html`<span class="calx-rchip">${label}${ro ? '' : html`<button type="button" class="calx-ib is-tiny" data-calx-unremind="${m}" aria-label="${t('calx.remove_reminder', 'Remove this reminder')}" data-i18n-aria-label="calx.remove_reminder">${icon('x')}</button>`}</span>`;
  });
  const left = REMIND_CHOICES.filter((m) => !f.reminders.includes(m));
  const add =
    ro || f.reminders.length >= 5
      ? ''
      : html`<select class="calx-addrem" data-calx-field="remind" aria-label="${t('calx.add_reminder', 'Add a reminder')}" data-i18n-aria-label="calx.add_reminder"><option value="">${t('calx.add_reminder', 'Add a reminder')}</option>${left.map((m) => html`<option value="${m}">${remindText(m, f.all_day)}</option>`)}<option value="at">${t('calx.rm_pick', 'Days before, at a time')}</option></select>`;
  const at = !ro && f.reminders.includes(draft.atEdit) ? remindAt(draft.atEdit) : null;
  const atRow = at
    ? html`<div class="calx-line calx-atrow"><select class="calx-sel" data-calx-field="at_days" aria-label="${t('calx.rm_pick', 'Days before, at a time')}" data-i18n-aria-label="calx.rm_pick">${[1, 2, 3, 4, 5, 6, 7].map((n) => html`<option value="${n}"${n === at.days ? ' selected' : ''}>${daysBefore(n)}</option>`)}</select><input class="calx-in is-time" type="time" data-calx-field="at_time" value="${at.time}" aria-label="${t('calx.rm_time', 'Reminder time')}" data-i18n-aria-label="calx.rm_time" /></div>`
    : '';
  return html`<div class="calx-erow"><span class="calx-eic">${icon('bell')}</span><div class="calx-efill">
    <div class="calx-chips">${chips}${add}</div>${atRow}
    <div class="calx-line is-split"><span class="calx-swl"><strong>${t('calx.notify_me', 'Also notify me from Kiboto')}</strong><span class="calx-hint">${t('calx.notify_me_hint', 'Your phones alert you on their own. This adds a Kiboto notification for you only.')}</span></span>${sw('notify', f.notify_me, t('calx.notify_me', 'Also notify me from Kiboto'))}</div>
  </div></div>`;
}

export function pill(answer) {
  const found = ANSWERS.find(([a]) => a === answer);
  if (!found) return html`<span class="calx-pill is-open">${t('calx.not_answered', 'Not answered')}</span>`;
  return html`<span class="calx-pill is-${found[0]}">${t(found[1], found[2])}</span>`;
}

/** Someone invited by e-mail: the address, whether the invitation went, and no answer (Kiboto tracks none). */
function mailRow(o, ro) {
  const sub = o.failed
    ? t('calx.mail_failed', 'The invitation could not be sent')
    : o.sent_at
      ? t('calx.mail_sent', 'Invitation sent {day}', { day: dayShort(keyOf(new Date(o.sent_at * 1000))) })
      : t('calx.mail_new', 'The invitation goes when you save');
  const off = ro
    ? ''
    : html`<button type="button" class="calx-ib is-tiny" data-calx-unmail="${o.email}" aria-label="${t('calx.uninvite', 'Take {name} off the list', { name: o.email })}">${icon('x')}</button>`;
  return html`<li class="calx-person"><span class="calx-face is-mail" aria-hidden="true">@</span><span class="calx-pn"><strong>${o.email}</strong><span class="calx-hint">${sub}</span></span><span class="calx-pill is-mail">${t('calx.by_mail', 'Invited by e-mail')}</span>${off}</li>`;
}

/** The field to invite by e-mail, or why one cannot (only the organizer, an adult, with outgoing mail set up). */
function mailAdd(f, ro, organizer) {
  if (ro || !organizer || draft.mail === 'kid' || (f.outside || []).length >= 50) return '';
  if (draft.mail === 'no_mail')
    return html`<p class="calx-hint">${t('calx.mail_off', 'To invite people by e-mail, an administrator sets up outgoing mail in Settings › Notifications.')}</p>`;
  if (draft.mail === 'no_reply_to')
    return html`<p class="calx-hint">${t('calx.mail_no_reply', 'To invite people by e-mail, add your e-mail address in My account: their answers go there.')}</p>`;
  return html`<input class="calx-in calx-mailin" type="email" data-calx-field="invite_mail" maxlength="254" placeholder="${t('calx.invite_mail_ph', 'Or type an e-mail address')}" aria-label="${t('calx.invite_mail', 'Invite by e-mail')}" data-i18n-aria-label="calx.invite_mail" />`;
}

/** "Your answer": going, maybe or can't come (`mine` the one given). */
export function answerSeg(mine) {
  return html`<div class="calx-line"><span class="calx-lab">${t('calx.your_answer', 'Your answer')}</span><div class="calx-seg" role="group" aria-label="${t('calx.your_answer', 'Your answer')}" data-i18n-aria-label="calx.your_answer">${ANSWERS.map(([a, key, words]) => html`<button type="button" class="calx-seg-b${mine === a ? ' is-on' : ''}" data-calx-answer="${a}" aria-pressed="${mine === a ? 'true' : 'false'}">${t(key, words)}</button>`)}</div></div>`;
}

/** Words the drawer's other modules show too (cal-fedx.js): they stay with Calendar's. */
export const words = {
  invited: () => t('calx.invited', 'Invited'),
  you: (name) => t('calx.you_named', '{name} (you)', { name }),
  uninvite: (name) => t('calx.uninvite', 'Take {name} off the list', { name }),
};

/** What cal-fedx.js borrows (passed to its init, so its imports never reach Calendar's modules). */
export const kit = { answerLine, answerSeg, faceClass, icon, initials, pill, words };

function peopleHtml(f, ro, me, maker, organizer, cal) {
  const X = ext.x;
  const known = new Map(draft.people.map((p) => [p.id, p]));
  const makerName = maker ? maker : me.name;
  const outside = f.outside || [];
  const rows = [
    html`<li class="calx-person"><span class="calx-face ${faceClass(makerName)}" aria-hidden="true">${initials(makerName)}</span><span class="calx-pn"><strong>${maker && maker !== me.name ? makerName : t('calx.you_named', '{name} (you)', { name: me.name })}</strong><span class="calx-hint">${t('calx.made_it', 'Made this event')}</span></span>${pill('yes')}</li>`,
    ...f.invitees.map((i) => {
      const name = i.name || known.get(i.user)?.name || '';
      const mine = i.user === me.id;
      return html`<li class="calx-person"><span class="calx-face ${faceClass(i.user)}" aria-hidden="true">${initials(name)}</span><span class="calx-pn"><strong>${mine ? t('calx.you_named', '{name} (you)', { name }) : name}</strong><span class="calx-hint">${t('calx.at_home', 'At home')}</span></span>${pill(i.answer || '')}${ro ? '' : html`<button type="button" class="calx-ib is-tiny" data-calx-uninvite="${i.user}" aria-label="${t('calx.uninvite', 'Take {name} off the list', { name })}">${icon('x')}</button>`}</li>`;
    }),
    ...outside.map((o) => mailRow(o, ro || !organizer)),
    ...(X ? X.boxRows(f, ro) : []),
  ];
  const kid = draft.mail === 'kid';
  const left = draft.people.filter((p) => p.id !== me.id && !f.invitees.some((i) => i.user === p.id));
  const boxes = X && !ro && !kid ? X.boxOptions(f, cal) : '';
  const pick =
    ro || kid || !(left.length || boxes)
      ? ''
      : html`<select class="calx-invite" data-calx-field="invite" aria-label="${t('calx.invite', 'Invite someone at home')}" data-i18n-aria-label="calx.invite"><option value="">${t('calx.invite', 'Invite someone at home')}</option>${left.map((p) => html`<option value="${p.id}">${p.name}</option>`)}${boxes}</select>`;
  const byMail = kid ? '' : mailAdd(f, ro, organizer);
  const add = pick || byMail ? html`<div class="calx-addrow">${pick}${byMail}</div>` : '';
  const mine = f.invitees.find((i) => i.user === me.id);
  const answer = mine ? answerSeg(mine.answer) : '';
  const fromBoxes = (f.boxes || []).flatMap((b) => b.answers || []);
  const any = f.invitees.length || outside.length || (f.boxes || []).length;
  if (!any && (ro || kid)) return '';
  const said = [...f.invitees, ...fromBoxes];
  return html`<div class="calx-erow"><span class="calx-eic">${icon('users')}</span><div class="calx-efill">
    <div class="calx-line"><strong>${t('calx.invited', 'Invited')}</strong><span class="calx-hint">${answerLine(said.length ? [{ answer: 'yes' }, ...said] : [])}</span></div>
    ${any ? html`<ul class="calx-people">${rows}</ul>` : ''}${answer}${add}
    ${ro || kid ? '' : html`<p class="calx-hint">${t('calx.invite_note', 'People at home get a notification and answer here. People invited by e-mail get an e-mail and answer you by e-mail.')}</p>`}${X && !ro && !kid && cal?.boxes?.length ? X.boxHint() : ''}
  </div></div>`;
}

function calendarRowHtml(state, f, ro) {
  const cals = ro ? (state.data?.calendars || []).filter((c) => c.id === f.calendar) : changeable(state);
  const cal = (state.data?.calendars || []).find((c) => c.id === f.calendar);
  if (ro && !cal) return ''; // invited from a calendar one does not see: nothing to pick or name
  let who = '';
  if (cal?.kind === 'personal') who = t('calx.who_personal', 'Only you see it.');
  else if (cal?.kind === 'friend') who = friendSub(cal);
  else if (cal?.family) who = t('calx.who_family', 'Everyone at home sees it; kids only look.');
  else if (cal) who = t('calx.who_shared', '{who} see and change it.', { who: calSub(cal, state) });
  // an event there already, with friends' calendars here: the list moves it (to or from a friend's box too)
  const X = draft.ev && !ro ? ext.x : null;
  const from = X ? (state.data?.calendars || []).find((c) => c.id === draft.ev.calendar) : null;
  const pick = html`<select class="calx-sel${X ? '' : ' is-wide'}" data-calx-field="calendar" aria-label="${X ? X.moveWords() : t('calx.which_cal', 'Which calendar')}"${X ? '' : html` data-i18n-aria-label="calx.which_cal"`}${ro ? ' disabled' : ''}>${cals.map((c) => html`<option value="${c.id}"${c.id === f.calendar ? ' selected' : ''}>${calName(c)}</option>`)}</select>`;
  // with Move to calendar (fed-10): a calendar icon at the side and the calendar's colour inside the list, as the board
  const side = X
    ? icon('calendar')
    : html`<span class="calx-dot is-big ${colourClass(cal?.colour)}" aria-hidden="true"></span>`;
  return html`<div class="calx-erow"><span class="calx-eic">${side}</span><div class="calx-efill">
    ${X ? html`<div class="calx-line">${X.moveLabel()}<span class="calx-movesel"><span class="calx-dot ${colourClass(cal?.colour)}" aria-hidden="true"></span>${pick}</span></div>` : pick}
    <p class="calx-hint">${who}</p>${X ? X.moveHint(from, cal) : ''}</div></div>`;
}

/** Markup for the Invited people block alone (patched in place when people load async). */
export function peopleHostHtml(state) {
  const f = draft.form;
  if (!f) return '';
  const ev = draft.ev;
  const me = state.data?.me || {};
  const ro = Boolean(ev && !ev.can_change);
  const cal = (state.data?.calendars || []).find((c) => c.id === f.calendar);
  draft.cal = cal;
  draft.cals = state.data?.calendars || [];
  // a friend's calendar has no people from here; an event of it may invite this box (fed-10)
  if (cal?.kind === 'friend') return ev?.invited && ext.x ? ext.x.askedHtml(ev, cal, ro, me) : '';
  return peopleHtml(f, ro, me, ev?.by, !ev || Boolean(ev.organizer), cal);
}

/** The drawer's markup for the draft. */
export function drawerHtml(state) {
  const f = draft.form;
  const ev = draft.ev;
  const ro = Boolean(ev && !ev.can_change);
  const cal = (state.data?.calendars || []).find((c) => c.id === f.calendar);
  // invited to an event in a calendar one does not see: say who invited, not whose calendar
  const kind =
    !cal && ev?.invited
      ? t('calx.invited_by', 'Invited by {name}', { name: ev.invited.by || ev.by || '' })
      : cal?.kind === 'shared'
        ? t('calx.shared', 'Shared')
        : cal?.kind === 'friend'
          ? t('calx.from_box', 'From {box}', { box: cal.box || '' })
          : t('calx.own', 'Only you');
  const dis = ro ? html` disabled` : '';
  const head = html`<div class="calx-dhd">
      <p class="calx-kicker ${colourClass(cal?.colour)}"><span class="calx-dot ${colourClass(cal?.colour)}" aria-hidden="true"></span>${cal ? html`${calName(cal)} · ` : ''}${kind}</p>
      <input class="calx-title-in" data-calx-field="title" maxlength="256" value="${f.title}" placeholder="${t('calx.title_ph', 'What is it?')}" aria-label="${t('calx.title', 'Title')}" data-i18n-aria-label="calx.title"${dis} />
      <button type="button" class="calx-ib calx-dclose" data-calx="close-editor" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn">${icon('x')}</button></div>`;
  const when = html`<div class="calx-erow"><span class="calx-eic">${icon('clock')}</span><div class="calx-efill">
      <div class="calx-line">${dateField('date', f.date, t('calx.day', 'Day'), ro)}
        ${
          f.all_day
            ? html`<span class="calx-lab">${t('calx.to', 'to')}</span>${dateField('end_date', f.end_date, t('calx.last_day', 'Last day'), ro, f.date)}`
            : html`<input class="calx-in is-time" type="time" data-calx-field="time" value="${f.time}" aria-label="${t('calx.from', 'From')}" data-i18n-aria-label="calx.from"${dis} /><span class="calx-lab">${t('calx.to', 'to')}</span><input class="calx-in is-time" type="time" data-calx-field="end_time" value="${f.end_time}" aria-label="${t('calx.until_time', 'Until')}" data-i18n-aria-label="calx.until_time"${dis} />`
        }
        <span class="calx-swl is-end"><strong>${t('calx.all_day', 'All day')}</strong></span>${sw('all_day', f.all_day, t('calx.all_day', 'All day'), ro)}</div>
      <label class="calx-where">${icon('pin')}<input data-calx-field="location" maxlength="256" value="${f.location}" placeholder="${t('calx.where', 'Where')}" aria-label="${t('calx.where', 'Where')}" data-i18n-aria-label="calx.where"${dis} /></label>
    </div></div>`;
  const notes = html`<div class="calx-erow"><span class="calx-eic">${icon('note')}</span><div class="calx-efill"><textarea class="calx-in is-notes" data-calx-field="notes" rows="2" maxlength="4096" placeholder="${t('calx.notes_ph', 'Notes')}" aria-label="${t('calx.notes_ph', 'Notes')}" data-i18n-aria-label="calx.notes_ph"${dis}>${f.notes}</textarea>${filesHtml(f, ro, cal?.kind === 'shared')}</div></div>`;
  const repeats = Boolean(ev?.repeats);
  const scope = (v, key, words) =>
    html`<button type="button" class="calx-seg-b${draft.scope === v ? ' is-on' : ''}" data-calx-scope="${v}" aria-pressed="${draft.scope === v ? 'true' : 'false'}">${t(key, words)}</button>`;
  const foot = ro
    ? html`<div class="calx-dft"><span class="calx-hint">${t('calx.look_only_why', 'You can look at this event but not change it.')}</span><button type="button" class="calx-btn is-primary" data-calx="save">${t('calx.done_b', 'Done')}</button></div>`
    : html`${repeats ? html`<div class="calx-dft is-scope"><span class="calx-lab">${t('calx.save_for', 'Save the change for')}</span><div class="calx-seg" role="group" aria-label="${t('calx.save_for', 'Save the change for')}" data-i18n-aria-label="calx.save_for">${scope('one', 'calx.this_one', 'This one')}${scope('later', 'calx.this_later', 'This and later ones')}${scope('all', 'calx.all_of_them', 'All of them')}</div></div>` : ''}
      <div class="calx-dft">${ev ? html`<button type="button" class="calx-btn is-danger" data-calx="delete">${t('calx.delete', 'Delete')}</button><span class="calx-hint calx-grow">${t('calx.delete_note_30', 'Deleted events stay in Recently deleted for 30 days (up to 5,000 per person).')}</span>` : html`<span class="calx-grow"></span>`}
        <button type="button" class="calx-btn" data-calx="close-editor">${t('mw.cancel', 'Cancel')}</button>
        <button type="button" class="calx-btn is-primary" data-calx="save">${f.invitees.length || (f.outside || []).length ? t('calx.save_tell', 'Save and tell people') : t('calx.save', 'Save')}</button></div>`;
  return html`<div class="calx-scrim" data-calx="close-editor"></div>
    <aside class="calx-drawer" role="dialog" aria-modal="true" aria-label="${f.title || t('calx.new_event', 'New event')}" data-calx-drawer>
      ${head}<div class="calx-dbody">${when}${repeatHtml(f, ro)}${remindersHtml(f, ro)}<div data-calx-people-host>${peopleHostHtml(state)}</div>${calendarRowHtml(state, f, ro)}${notes}</div>
      <div class="calx-dfoot">${foot}</div>${pickerHtml()}
    </aside>`;
}

/* ---------- what the drawer does ---------- */

/** The reminders, each once, earliest first (as the server keeps them). */
function setReminders(f, list) {
  f.reminders = [...new Set(list)].sort((a, b) => remindOrder(a) - remindOrder(b));
}

/** Reads a changed field into the draft; true when the drawer must be drawn again. */
export function readField(el) {
  const f = draft.form;
  const name = el.dataset.calxField;
  const v = el.value;
  if (name === 'freq') {
    f.repeat.freq = v;
    f.repeat.custom = false; // another repeat chosen: the editor's own from now on
    if (v === 'weekly' && !f.repeat.days.length) f.repeat.days = [WEEKDAYS[(dateOf(f.date).getDay() + 6) % 7]];
    return true;
  }
  if (name === 'until') f.repeat.until = v;
  else if (name === 'count') f.repeat.count = Number(v) || 0;
  else if (name === 'remind') {
    if (v === 'at') {
      draft.atEdit = [1, 2, 3, 4, 5, 6, 7].map((n) => `${n}d@09:00`).find((r) => !f.reminders.includes(r)) || '';
      if (draft.atEdit) setReminders(f, [...f.reminders, draft.atEdit]);
    } else if (v !== '') setReminders(f, [...f.reminders, Number(v)]);
    return true;
  } else if (name === 'at_days' || name === 'at_time') {
    const at = remindAt(draft.atEdit);
    const next = name === 'at_days' ? `${v}d@${at?.time}` : `${at?.days}d@${v}`;
    if (!at || !remindAt(next)) return false;
    setReminders(
      f,
      f.reminders.map((r) => (r === draft.atEdit ? next : r))
    );
    draft.atEdit = next;
    return true;
  } else if (name === 'invite') {
    const box = v.startsWith('box:') ? (draft.cal?.boxes || []).find((b) => `box:${b.id}` === v) : null;
    if (box) f.boxes = [...(f.boxes || []), { id: box.id, name: box.name, answers: [] }];
    const p = draft.people.find((x) => x.id === v);
    if (p) f.invitees.push({ user: p.id, name: p.name, answer: '' });
    return true;
  } else if (name === 'invite_mail') {
    const mail = String(v || '')
      .trim()
      .toLowerCase();
    if (!mail) return false;
    if (!MAIL_RE.test(mail)) {
      showToast(t('calx.bad_mail', 'That is not an e-mail address.'), 'error');
      return false;
    }
    f.outside = f.outside || [];
    if (!f.outside.some((o) => o.email === mail)) f.outside.push({ email: mail, sent_at: 0, failed: false });
    return true;
  } else if (name === 'calendar') {
    f.calendar = v;
    return true;
  } else if (name === 'date') {
    const days = Math.round((dateOf(f.end_date || f.date).getTime() - dateOf(f.date).getTime()) / 86400000);
    f.date = v;
    f.end_date = addDays(v, Math.max(days, 0));
    return true;
  } else if (name === 'time') {
    const len = minutesOf(f.end_time) - minutesOf(f.time);
    f.time = v;
    if (len > 0) {
      const m = Math.min(minutesOf(v) + len, 23 * 60 + 59);
      f.end_time = `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
      const end = el.closest('[data-calx-drawer]')?.querySelector('[data-calx-field="end_time"]');
      if (end) /** @type {HTMLInputElement} */ (end).value = f.end_time;
    }
  } else f[name] = v;
  return name === 'until' || name === 'count' || name === 'end_date';
}

/** A click inside the drawer that changes the form; true when the drawer must be drawn again. */
export function clickInDrawer(el) {
  const f = draft.form;
  const b = /** @type {HTMLElement | null} */ (
    el.closest(
      '[data-calx-switch],[data-calx-wd],[data-calx-ends],[data-calx-unremind],[data-calx-atedit],[data-calx-uninvite],[data-calx-unmail],[data-calx-unbox],[data-calx-scope]'
    )
  );
  if (!b || /** @type {HTMLButtonElement} */ (b).disabled) return false;
  const d = b.dataset;
  if (d.calxSwitch === 'all_day') {
    f.all_day = !f.all_day;
    if (!f.all_day && !f.time) {
      f.time = '09:00';
      f.end_time = '10:00';
    }
  } else if (d.calxSwitch === 'notify') f.notify_me = !f.notify_me;
  else if (d.calxWd) {
    const on = f.repeat.days.includes(d.calxWd);
    if (on && f.repeat.days.length === 1) return false;
    f.repeat.custom = false;
    f.repeat.days = on
      ? f.repeat.days.filter((x) => x !== d.calxWd)
      : WEEKDAYS.filter((x) => x === d.calxWd || f.repeat.days.includes(x));
  } else if (d.calxEnds) {
    f.ends = d.calxEnds;
    if (f.ends === 'until' && !f.repeat.until) f.repeat.until = addDays(f.date, 90);
    if (f.ends === 'count' && !f.repeat.count) f.repeat.count = 10;
  } else if (d.calxUnremind) f.reminders = f.reminders.filter((m) => String(m) !== d.calxUnremind);
  else if (d.calxAtedit) draft.atEdit = draft.atEdit === d.calxAtedit ? '' : d.calxAtedit;
  else if (d.calxUninvite) f.invitees = f.invitees.filter((i) => i.user !== d.calxUninvite);
  else if (d.calxUnmail) f.outside = (f.outside || []).filter((o) => o.email !== d.calxUnmail);
  else if (d.calxUnbox) f.boxes = (f.boxes || []).filter((b) => b.id !== d.calxUnbox);
  else if (d.calxScope) draft.scope = d.calxScope;
  return true;
}

// what the server refuses about inviting, in the reader's language (calendar_invites.check)
const REFUSED = {
  calendar_kid_invite: () => t('calx.err_kid_invite', 'Kids can’t invite people.'),
  calendar_mail_organizer: () =>
    t('calx.err_mail_organizer', 'Only the person who made this event invites people by e-mail.'),
  calendar_no_mail: () =>
    t(
      'calx.mail_off',
      'To invite people by e-mail, an administrator sets up outgoing mail in Settings › Notifications.'
    ),
  calendar_no_reply_to: () =>
    t(
      'calx.mail_no_reply',
      'To invite people by e-mail, add your e-mail address in My account: their answers go there.'
    ),
  calendar_too_many_outside: () => t('calx.err_too_many', 'At most 50 people by e-mail for one event.'),
  calendar_bad_email: () => t('calx.bad_mail', 'That is not an e-mail address.'),
  calendar_changed: () =>
    t(
      'calx.err_changed',
      'This event was changed somewhere else since you opened it. Close it and open it again to see the change.'
    ),
};

function said(err) {
  const theirs = ext.x?.refusal(err);
  if (theirs) return theirs;
  const known = REFUSED[err?.error || err?.body?.error];
  if (known) return known();
  const file = fileRefusal(err);
  if (file) return file;
  return err?.message || err?.detail || t('calx.not_saved', 'That could not be saved.');
}

/** Saves the draft: a new event, a change (for the scope chosen), or only "notify me" when read only. */
export async function saveDraft() {
  const ev = draft.ev;
  const f = draft.form;
  if (ev && !ev.can_change) {
    if (Boolean(ev.notify_me) === Boolean(f.notify_me)) return true;
    await api.patch(`/api/calendar/events/${encodeURIComponent(ev.id)}`, { notify_me: f.notify_me });
    return true;
  }
  // an address typed but not yet taken (the Save click came before its change)
  const pending = /** @type {HTMLInputElement | null} */ (
    document.querySelector('[data-calx-drawer] [data-calx-field="invite_mail"]')
  );
  if (pending?.value.trim() && !(f.outside || []).some((o) => o.email === pending.value.trim().toLowerCase())) {
    if (!readField(pending)) return false;
  }
  const body = bodyOf(f);
  if (!body.title) {
    showToast(t('calx.need_title', 'Give the event a title.'), 'error');
    return false;
  }
  try {
    if (!ev) await api.post('/api/calendar/events', body);
    else {
      // to or from a friend's box: the other changes first, then the whole event moves (fed-10)
      const cal = (id) => draft.cals.find((c) => c.id === id);
      const move = ext.x?.across(cal(draft.sent?.calendar), cal(body.calendar)) ? body.calendar : '';
      if (move) body.calendar = draft.sent.calendar;
      const change = changedBody(draft.sent, body);
      let version = ev.version;
      if (Object.keys(change).length) {
        const q = ev.repeats && draft.occ ? `?scope=${draft.scope}&occ=${draft.occ}` : '';
        const res = await api.patch(`/api/calendar/events/${encodeURIComponent(ev.id)}${q}`, { ...change, version });
        version = res?.event?.version ?? version;
      }
      if (move) await api.post(`/api/calendar/events/${encodeURIComponent(ev.id)}/move`, { calendar: move, version });
    }
    return true;
  } catch (err) {
    showToast(said(err), 'error');
    return false;
  }
}

/** Deletes this date, this and later ones, or the whole event. */
export async function deleteDraft() {
  const ev = draft.ev;
  if (!ev) return false;
  const q = ev.repeats && draft.occ ? `?scope=${draft.scope}&occ=${draft.occ}` : '';
  try {
    await api.delete(`/api/calendar/events/${encodeURIComponent(ev.id)}${q}`);
    showToast(t('calx.deleted_toast', 'Deleted. It stays in Recently deleted for 30 days.'), 'info');
    return true;
  } catch (err) {
    showToast(said(err), 'error');
    return false;
  }
}

/** An invited person's answer. */
export async function answer(value) {
  const ev = draft.ev;
  const res = await api.post(`/api/calendar/events/${encodeURIComponent(ev.id)}/answer`, { answer: value });
  draft.form.invitees = (res?.event?.invitees || draft.form.invitees).map((i) => ({ ...i }));
  // a friend's event that invites this box: its answers as the friend's box keeps them (fed-10)
  if (res?.event?.invited) draft.ev = { ...ev, invited: res.event.invited, box_answers: res.event.box_answers || [] };
}

/** Loads one event into the draft (the date opened, with its own fields). */
export async function loadDraft(state, id, occ) {
  const res = await api.get(`/api/calendar/events/${encodeURIComponent(id)}`);
  const ev = res.event;
  const shown = (state.data?.events || []).find((e) => e.id === id && (e.occ || '') === (occ || ''));
  draft.ev = ev;
  draft.occ = ev.repeats ? occ || shown?.occ || '' : '';
  draft.scope = 'one';
  draft.atEdit = '';
  draft.form = formOf(ev, shown);
  draft.sent = bodyOf(draft.form);
  return draft;
}

export function newDraft(state, day, time = '') {
  draft.ev = null;
  draft.sent = null;
  draft.occ = '';
  draft.scope = 'one';
  draft.atEdit = '';
  draft.form = newForm(state, day, time);
  return draft;
}
