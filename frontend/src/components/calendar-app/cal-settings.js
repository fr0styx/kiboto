/**
 * Calendar's own Settings (calcv-a). For me: the person's own calendars and links (iCal feeds),
 * how the week looks, the reminder new events get and "Also notify me from Kiboto", and how a
 * phone or computer gets the calendars (steps over the encrypted address only). Household, for
 * administrators: the shared calendars and their people (never their events), who may use
 * Calendar, and the office suite's family calendar. Every change saves at once.
 * Phone passwords, the iPhone set-up file and the household's switch for phones are cal-phones.js
 * (ADR 0026). The office suite card copies its family calendar into Family once, read from the
 * administrator's own link to it (the office suite's subscription link).
 */
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { formatDateTime } from '../../format.js';
import { api, auth, pageHeaders } from '../../api.js';
import { showToast } from '../../toast.js';
import { icon } from './cal-icons.js';
import { loadPhones, phonesCard, phonesSwitch } from './cal-phones.js';
import { calSub, feedColour } from './cal-views.js';
import { COLOURS, REMIND_CHOICES, calName, colourClass, faceClass, initials, keyOf, remindText } from './cal-model.js';

/** What Settings has open: a form (new calendar, a link, a calendar's edit, a shared one's people). */
export const ui = {
  form: '',
  /** @type {any} */ household: null,
  /** @type {any} */ office: null,
  find: '',
  /** @type {{events: number, tasks: number, already: number, skipped: number} | null} */ copied: null,
};

function seg(name, value, choices) {
  return html`<div class="calx-seg" role="group">${choices.map(
    ([v, key, words]) =>
      html`<button type="button" class="calx-seg-b${value === v ? ' is-on' : ''}" data-calx-pref="${name}" data-value="${v}" aria-pressed="${value === v ? 'true' : 'false'}">${t(key, words)}</button>`
  )}</div>`;
}

function prefSwitch(name, on, label) {
  return html`<button type="button" class="calx-switch${on ? ' is-on' : ''}" role="switch" aria-checked="${on ? 'true' : 'false'}" data-calx-pref="${name}" data-value="${on ? 'false' : 'true'}" aria-label="${label}"><span aria-hidden="true"></span></button>`;
}

function colourPick(current) {
  return html`<div class="calx-colours" role="radiogroup" aria-label="${t('calw.feed_colour', 'Colour')}" data-i18n-aria-label="calw.feed_colour">${COLOURS.map(
    (c) =>
      html`<label class="calx-cpick ${colourClass(c)}"><input type="radio" name="colour" value="${c}"${c === current ? ' checked' : ''} aria-label="${c}" /><span aria-hidden="true"></span></label>`
  )}</div>`;
}

function nameForm(kind, cal, words) {
  return html`<form class="calx-sform" data-calx-sform="${kind}" data-id="${cal?.id || ''}">
    ${cal?.main ? '' : html`<input class="calx-in" name="name" maxlength="64" required value="${cal ? calName(cal) : ''}" placeholder="${t('calx.cal_name', 'Name')}" aria-label="${t('calx.cal_name', 'Name')}" data-i18n-aria-label="calx.cal_name" />`}
    ${colourPick(cal?.colour || 'slate')}
    <div class="calx-formrow">${kind === 'edit' && cal && !cal.main ? html`<button type="button" class="calx-btn is-danger" data-calx-delown="${cal.id}" data-calx-calname="${calName(cal)}">${t('calx.delete', 'Delete')}</button><span class="calx-grow"></span>` : ''}<button type="button" class="calx-btn" data-calx="sform-cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${words}</button></div></form>`;
}

/** When a link was last read: its time today, else its day and time. */
export function linkTime(secs, now = new Date()) {
  const at = new Date(secs * 1000);
  const today = at.toDateString() === now.toDateString();
  const opts = /** @type {Intl.DateTimeFormatOptions} */ (
    today
      ? { hour: '2-digit', minute: '2-digit' }
      : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }
  );
  return formatDateTime(at, opts, '');
}

function myCalendarsCard(state) {
  const own = (state.data?.calendars || []).filter((c) => c.kind === 'personal');
  const hidden = state.hidden || new Set();
  const rows = own.map((c) => {
    const sub = [
      t('calx.only_you', 'Only you'),
      t('calx.n_events', '{n, plural, one {# event} other {# events}}', { n: c.events || 0 }),
      hidden.has(c.id) ? t('calx.hidden_week', 'hidden in the week') : '',
    ].filter(Boolean);
    const edit = ui.form === `edit:${c.id}` ? nameForm('edit', c, t('calx.save', 'Save')) : '';
    return html`<li class="calx-srow"><span class="calx-dot is-big ${colourClass(c.colour)}" aria-hidden="true"></span><span class="calx-sn"><strong>${calName(c)}</strong><span class="calx-hint">${sub.join(' · ')}</span></span>
      <button type="button" class="calx-ib is-small" data-calx-form="edit:${c.id}" aria-label="${t('calx.edit_cal', 'Change {name}', { name: calName(c) })}" title="${t('calx.edit_cal', 'Change {name}', { name: calName(c) })}">${icon('pencil')}</button></li>${edit}`;
  });
  const feeds = (state.feedList || []).map((f) => {
    const when = f.last_synced ? linkTime(f.last_synced) : '';
    // a link that can't be read keeps its last good events: say when that reading was
    const sub = f.error
      ? when
        ? t('calx.link_failed_at', 'Subscribed link · could not be read · last worked {time}', { time: when })
        : t('calx.link_failed', 'Subscribed link · could not be read')
      : when
        ? t('calx.link_updated', 'Subscribed link · updated {time}', { time: when })
        : t('calx.link_sub', 'Subscribed link');
    const fEdit =
      ui.form === `editfeed:${f.id}`
        ? html`<form class="calx-sform" data-calx-sform="editfeed" data-id="${f.id}">
            <input class="calx-in" name="name" maxlength="128" required value="${f.name}" placeholder="${t('calx.cal_name', 'Name')}" aria-label="${t('calx.cal_name', 'Name')}" data-i18n-aria-label="calx.cal_name" />
            ${colourPick(feedColour(f))}
            <div class="calx-formrow"><button type="button" class="calx-btn" data-calx="sform-cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${t('calx.save', 'Save')}</button></div></form>`
        : '';
    return html`<li class="calx-srow"><span class="calx-dot is-big ${colourClass(feedColour(f))}" aria-hidden="true"></span><span class="calx-sn"><strong>${f.name}</strong><span class="calx-hint">${sub}</span></span>
      <button type="button" class="calx-ib is-small" data-calx-form="editfeed:${f.id}" aria-label="${t('calx.edit_link', 'Edit {name}', { name: f.name })}" title="${t('calx.edit_link', 'Edit {name}', { name: f.name })}">${icon('pencil')}</button>
      <button type="button" class="calx-ib is-small" data-calx-delfeed="${f.id}" aria-label="${t('calx.remove_link', 'Remove {name}', { name: f.name })}" title="${t('calx.remove_link', 'Remove {name}', { name: f.name })}">${icon('trash')}</button></li>${fEdit}`;
  });
  const linkForm =
    ui.form === 'link'
      ? html`<form class="calx-sform" data-calx-sform="link"><input class="calx-in" name="name" maxlength="128" required placeholder="${t('calx.cal_name', 'Name')}" aria-label="${t('calx.cal_name', 'Name')}" data-i18n-aria-label="calx.cal_name" />
          <input class="calx-in" name="url" type="url" maxlength="1024" required placeholder="https://…/basic.ics" aria-label="${t('calw.feed_url', 'Calendar address (.ics)')}" data-i18n-aria-label="calw.feed_url" />${colourPick('green')}
          <div class="calx-formrow"><button type="button" class="calx-btn" data-calx="sform-cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${t('calx.add', 'Add')}</button></div></form>`
      : '';
  return html`<section class="calx-card" data-calx-card="calendars links deleted"><h3>${t('calx.my_calendars', 'My calendars')}</h3>
    <ul class="calx-slist">${rows}${feeds}</ul>
    ${ui.form === 'new' ? nameForm('new', null, t('calx.add', 'Add')) : ''}${linkForm}
    <div class="calx-formrow is-start"><button type="button" class="calx-btn" data-calx-form="new">${t('calx.new_calendar', 'New calendar')}</button><button type="button" class="calx-btn" data-calx-form="link">${t('calx.add_link', 'Add a link…')}</button></div>
    <p class="calx-hint">${t('calx.link_note', 'A link from Google or another service (iCal, .ics) shows here read only and updates every 6 hours.')}</p>
    <div class="calx-io-row">
      <select class="calx-sel" data-calx-export-cal aria-label="${t('calx.export_which', 'Calendar to export')}" data-i18n-aria-label="calx.export_which">
        <option value="personal">${t('calx.my_calendars', 'My calendars')}</option>
        <option value="all">${t('calx.all_calendars', 'All calendars')}</option>
        ${(state.data?.calendars || [])
          .filter((c) => c.kind === 'personal' || c.kind === 'shared')
          .map((c) => html`<option value="${c.id}">${calName(c)}</option>`)}
      </select>
      <button type="button" class="calx-link" data-calx="export">${icon('download')}<span>${t('calx.export', 'Save my calendars as a file (.ics)')}</span></button>
    </div>
    <div class="calx-io-row">
      <select class="calx-sel" data-calx-import-cal aria-label="${t('calx.import_into', 'Import into calendar')}" data-i18n-aria-label="calx.import_into">
        ${(state.data?.calendars || [])
          .filter((c) => c.can_change && (c.kind === 'personal' || c.kind === 'shared'))
          .map((c) => html`<option value="${c.id}">${calName(c)}</option>`)}
      </select>
      <button type="button" class="calx-link" data-calx="import-ics">${icon('plus')}<span>${t('calx.import_ics', 'Import calendar file (.ics)')}</span></button>
      <input type="file" accept=".ics,text/calendar" data-calx-import-file hidden aria-label="${t('calx.import_ics', 'Import calendar file (.ics)')}" />
    </div>
    <div class="calx-sep"></div>
    <button type="button" class="calx-link" data-calx="deleted">${icon('trash')}<span>${t('calx.deleted_n', 'Recently deleted: {n}', { n: state.data?.deleted || 0 })}</span>${icon('right', 'calx-svg-s')}</button>
    <p class="calx-hint">${t('calx.kept_30', 'Kept 30 days, up to 5,000 per person, then gone for good.')}</p>
  </section>`;
}

function lookCard(state) {
  const p = state.data?.prefs || {};
  const hours = Array.from({ length: 13 }, (_, h) => `${String(h).padStart(2, '0')}:00`);
  const row = (label, control, hint = '') =>
    html`<div class="calx-prow"><span class="calx-pl"><strong>${label}</strong>${hint ? html`<span class="calx-hint">${hint}</span>` : ''}</span>${control}</div>`;
  return html`<section class="calx-card" data-calx-card="week start day holidays numbers remind notify look"><h3>${t('calx.look', 'Look and reminders')}</h3>
    ${row(
      t('calx.week_starts', 'Week starts on'),
      seg('week_start', p.week_start, [
        ['mon', 'calx.monday', 'Monday'],
        ['sun', 'calx.sunday', 'Sunday'],
      ])
    )}
    ${row(t('calx.day_starts', 'Day starts at'), html`<select class="calx-sel" data-calx-prefsel="day_start" aria-label="${t('calx.day_starts', 'Day starts at')}" data-i18n-aria-label="calx.day_starts">${hours.map((h) => html`<option value="${h}"${p.day_start === h ? ' selected' : ''}>${h}</option>`)}</select>`)}
    ${row(t('calx.holidays', 'Public holidays'), html`<select class="calx-sel" data-calx-prefsel="holidays" aria-label="${t('calx.holidays', 'Public holidays')}" data-i18n-aria-label="calx.holidays"><option value="auto"${p.holidays !== 'off' ? ' selected' : ''}>${t('calx.hol_auto', 'From my time zone')}</option><option value="off"${p.holidays === 'off' ? ' selected' : ''}>${t('calx.hol_off', 'Not shown')}</option></select>`)}
    ${row(t('calx.week_numbers', 'Week numbers'), prefSwitch('week_numbers', p.week_numbers !== false, t('calx.week_numbers', 'Week numbers')))}
    ${row(t('calx.new_remind', 'New events remind'), html`<select class="calx-sel" data-calx-prefsel="remind_default" aria-label="${t('calx.new_remind', 'New events remind')}" data-i18n-aria-label="calx.new_remind"><option value="-1"${p.remind_default === -1 ? ' selected' : ''}>${t('calr.none', 'No reminder')}</option>${REMIND_CHOICES.map((m) => html`<option value="${m}"${p.remind_default === m ? ' selected' : ''}>${remindText(m)}</option>`)}</select>`)}
    ${row(t('calx.notify_me', 'Also notify me from Kiboto'), prefSwitch('notify_kiboto', Boolean(p.notify_kiboto), t('calx.notify_me', 'Also notify me from Kiboto')), t('calx.notify_pref_hint', 'Off: only your phones alert you. On: Kiboto’s bell and your own alert ways too.'))}
  </section>`;
}

function faces(members) {
  const shown = members.slice(0, 4);
  return html`<span class="calx-faces" aria-hidden="true">${shown.map((m) => html`<span class="calx-face is-small ${faceClass(m.id)}">${initials(m.name)}</span>`)}</span>`;
}

function sharedCard(state) {
  const house = ui.household || { calendars: [], people: [] };
  const rows = house.calendars
    .slice()
    .sort((a, b) => Number(b.family) - Number(a.family))
    .map((c) => {
      const sub = c.family
        ? t('calx.family_sub', 'Everyone at home · kids look only · guests never')
        : [
            calSub({ ...c, kind: 'shared', members: c.members }, { data: { me: {} } }),
            c.made_by ? t('calx.made_by', 'made by {name}', { name: c.made_by }) : '',
          ]
            .filter(Boolean)
            .join(' · ');
      const editing = ui.form === `people:${c.id}`;
      const form = editing
        ? html`<form class="calx-sform" data-calx-sform="people" data-id="${c.id}">
            ${c.family ? '' : html`<input class="calx-in" name="name" maxlength="64" required value="${c.name}" aria-label="${t('calx.cal_name', 'Name')}" data-i18n-aria-label="calx.cal_name" />`}${colourPick(c.colour)}
            ${c.family ? html`<p class="calx-hint">${t('calx.family_all', 'Everyone at home is in Family.')}</p>` : html`<fieldset class="calx-who"><legend>${t('calx.its_people', 'Its people')}</legend>${house.people.map((p) => html`<label class="calx-check"><input type="checkbox" name="member" value="${p.id}"${c.members.some((m) => m.id === p.id) ? ' checked' : ''} />${p.name}${p.kind === 'kid' ? html` <span class="calx-hint">${t('calx.kid_looks', '(looks only)')}</span>` : ''}</label>`)}</fieldset>`}
            <div class="calx-formrow">${c.family ? '' : html`<button type="button" class="calx-btn is-danger" data-calx-delshared="${c.id}">${t('calx.delete', 'Delete')}</button><span class="calx-grow"></span>`}<button type="button" class="calx-btn" data-calx="sform-cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${t('calx.save', 'Save')}</button></div></form>`
        : '';
      return html`<li class="calx-srow"><span class="calx-dot is-big ${colourClass(c.colour)}" aria-hidden="true"></span><span class="calx-sn"><strong>${c.family ? t('calx.family', 'Family') : c.name}</strong><span class="calx-hint">${sub}</span></span>${faces(c.members)}
        <button type="button" class="calx-btn" data-calx-form="people:${c.id}" aria-expanded="${editing ? 'true' : 'false'}">${t('calx.people_b', 'People…')}</button></li>${form}`;
    });
  const newForm =
    ui.form === 'shared'
      ? html`<form class="calx-sform" data-calx-sform="shared"><input class="calx-in" name="name" maxlength="64" required placeholder="${t('calx.cal_name', 'Name')}" aria-label="${t('calx.cal_name', 'Name')}" data-i18n-aria-label="calx.cal_name" />${colourPick('violet')}
          <fieldset class="calx-who"><legend>${t('calx.its_people', 'Its people')}</legend>${house.people.map((p) => html`<label class="calx-check"><input type="checkbox" name="member" value="${p.id}" />${p.name}</label>`)}</fieldset>
          <div class="calx-formrow"><button type="button" class="calx-btn" data-calx="sform-cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${t('calx.add', 'Add')}</button></div></form>`
      : '';
  return html`<section class="calx-card is-wide" data-calx-card="shared family people members"><div class="calx-ch"><h3>${t('calx.shared_cals', 'Shared calendars')}</h3><button type="button" class="calx-btn" data-calx-form="shared">${t('calx.new_shared', 'New shared calendar')}</button></div>
    ${newForm}<ul class="calx-slist">${rows}</ul>
    <p class="calx-hint">${t('calx.shared_note', 'Each shared calendar has its own people; they can all change it. Kids only look at shared calendars, on Kiboto and on their phones. Administrators set who is in one but see its events only if they are in it.')}</p>
  </section>`;
}

function whoCard() {
  const item = (key, words, k2, w2) =>
    html`<div class="calx-who-i"><strong>${t(key, words)}</strong><span class="calx-hint">${t(k2, w2)}</span></div>`;
  return html`<section class="calx-card" data-calx-card="who adults kids guests away"><h3>${t('calx.who_may', 'Who may use it')}</h3>
    ${item('calx.adults', 'Adults', 'calx.adults_may', 'Own calendars, shared ones they’re in, phones.')}
    ${item('calx.kids', 'Kids', 'calx.kids_may', 'Own calendar; shared ones to look at only. Sign-in hours don’t stop their phones.')}
    ${item('calx.guests', 'Guests', 'calx.guests_may', 'No calendar and no phone sync.')}
    ${phonesSwitch()}
    <button type="button" class="calx-link" data-calx="away">${t('calx.away_link', 'Phones away from home: Settings › Away from home')}${icon('right', 'calx-svg-s')}</button>
  </section>`;
}

function officeCard(state) {
  if (!ui.office?.installed) return '';
  const link = (state.feedList || []).find((f) => f.provider === 'family');
  const why = link
    ? ''
    : t(
        'calx.office_link',
        'First add its family calendar under My calendars › Add a link… (in the office suite: Calendar › Share › Copy subscription link).'
      );
  const c = ui.copied;
  const done = c
    ? t('calx.office_done', 'Came in: {n}. Already in Family: {same}. Not kept: {skipped}.', {
        n: c.events + c.tasks,
        same: c.already,
        skipped: c.skipped,
      })
    : '';
  return html`<section class="calx-card" data-calx-card="office suite copy family"><h3>${t('calx.office', 'From the office suite')}</h3>
    <p class="calx-hint">${t('calx.office_intro', 'Copy the office suite’s family calendar into Kiboto’s Family calendar once; the office suite keeps its own.')}</p>
    ${why ? html`<p class="calx-hint">${why}</p>` : ''}
    <button type="button" class="calx-btn" data-calx="office-copy" data-id="${link?.id || ''}"${link ? '' : html` disabled title="${why}"`}>${t('calx.office_copy', 'Copy its events')}</button>
    ${done ? html`<p class="calx-hint" role="status" data-calx-copied>${done}</p>` : ''}
    <p class="calx-hint">${t('calx.office_only', 'Shown only while the office suite app is installed.')}</p>
  </section>`;
}

/** Settings' markup. */
export function settingsHtml(state) {
  const admin = Boolean(state.data?.me?.admin);
  const tab = (id, key, words) =>
    html`<button type="button" class="calx-seg-b${state.settingsTab === id ? ' is-on' : ''}" data-calx-stab="${id}" aria-pressed="${state.settingsTab === id ? 'true' : 'false'}">${t(key, words)}</button>`;
  return html`<div class="calx-shead">
      <button type="button" class="calx-ib" data-calx="settings-back" aria-label="${t('actv.back', 'Back')}" data-i18n-aria-label="actv.back" title="${t('actv.back', 'Back')}" data-i18n-title="actv.back">${icon('left')}</button>
      <h2 class="calx-stitle">${t('actv.settings', 'Settings')}</h2>
      ${admin ? html`<div class="calx-seg" role="group" aria-label="${t('calx.whose', 'Whose settings')}" data-i18n-aria-label="calx.whose">${tab('me', 'calx.for_me', 'For me')}${tab('house', 'actv.household', 'Household')}</div>` : ''}
      <span class="calx-saved">${icon('check')}${t('calx.saves_at_once', 'Changes save at once')}</span>
      <label class="calx-search is-find">${icon('search')}<input type="search" data-calx-find value="${ui.find}" placeholder="${t('calx.find', 'Find a setting')}" aria-label="${t('calx.find', 'Find a setting')}" data-i18n-aria-label="calx.find" /></label>
    </div>
    <div class="calx-sbody" data-calx-sbody>
      <h3 class="calx-sec" id="calx-sec-me">${t('calx.for_me', 'For me')} <span class="calx-hint">${t('calx.for_me_line', 'Your own calendars and how they look. Nobody else sees your own calendars, administrators included.')}</span></h3>
      <div class="calx-cards">${myCalendarsCard(state)}${lookCard(state)}${phonesCard()}<div class="calx-cardmount" data-calx-card="friends boxes share busy" data-calx-fedcal hidden></div></div>
      ${
        admin
          ? html`<h3 class="calx-sec" id="calx-sec-house">${t('actv.household', 'Household')} <span class="calx-hint">${t('calx.house_line', 'Shared calendars and who may use Calendar. Only administrators can change these; others don’t see this part.')}</span></h3>
          <div class="calx-cards">${sharedCard(state)}${whoCard()}${officeCard(state)}</div>`
          : ''
      }
    </div>`;
}

/** Hides the cards the words do not find. */
export function applyFind(root) {
  const words = ui.find.trim().toLowerCase().split(/\s+/).filter(Boolean);
  root.querySelectorAll('[data-calx-card]').forEach((c) => {
    const el = /** @type {HTMLElement} */ (c);
    const text = `${el.dataset.calxCard} ${el.textContent || ''}`.toLowerCase();
    const empty = el.hasAttribute('data-calx-fedcal') && !el.childElementCount; // friends' card not drawn
    el.hidden = empty || (words.length > 0 && !words.every((w) => text.includes(w)));
  });
}

/** Reads the person's phone passwords, and what Household needs (administrators only) and whether
 * the office suite is installed. */
export async function loadHousehold(state) {
  if (!state.data?.me?.admin) return loadPhones();
  const [house, office] = await Promise.all([
    api.get('/api/calendar/household').catch(() => null),
    api.get('/api/docker/catalog/office-suite/family').catch(() => null),
    loadPhones(),
  ]);
  ui.household = house;
  ui.office = office;
}

/** Copies the office suite's family calendar into Family (administrators); true when it came in. */
export async function copyOffice(btn) {
  const feedId = btn?.dataset.id || '';
  if (!feedId) return false;
  btn.disabled = true; // one copy at a time
  try {
    ui.copied = await api.post('/api/calendar/office-copy', { feed_id: feedId });
    return true;
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    btn.disabled = false;
    return false;
  }
}

/** Saves one of the person's settings at once. */
export async function savePref(state, name, value) {
  try {
    const res = await api.patch('/api/calendar/prefs', { [name]: value });
    if (state.data) state.data.prefs = res.prefs;
    return true;
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    return false;
  }
}

function colourOf(form) {
  return /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="colour"]:checked'))?.value || 'slate';
}

/** A Settings form sent: a new calendar, a changed one, a link, a shared calendar and its people. */
export async function submitForm(form) {
  const kind = form.dataset.calxSform;
  const id = form.dataset.id || '';
  const name = /** @type {HTMLInputElement | null} */ (form.querySelector('[name="name"]'))?.value?.trim() || '';
  const colour = colourOf(form);
  const members = [...form.querySelectorAll('input[name="member"]:checked')].map(
    (i) => /** @type {HTMLInputElement} */ (i).value
  );
  try {
    if (kind === 'new') await api.post('/api/calendar/calendars', { name, colour });
    else if (kind === 'edit')
      await api.patch(`/api/calendar/calendars/${encodeURIComponent(id)}`, name ? { name, colour } : { colour });
    else if (kind === 'editfeed')
      await api.patch(`/api/calendar/feeds/${encodeURIComponent(id)}`, { name, color: colour });
    else if (kind === 'link') {
      const url = /** @type {HTMLInputElement} */ (form.querySelector('[name="url"]')).value.trim();
      await api.post('/api/calendar/feeds', { name, url, color: colour, enabled: true });
    } else if (kind === 'shared') await api.post('/api/calendar/shared', { name, colour, members });
    else if (kind === 'people') {
      const body = form.querySelector('input[name="member"]') ? { name, colour, members } : { colour };
      await api.patch(`/api/calendar/shared/${encodeURIComponent(id)}`, body);
    }
    ui.form = '';
    return true;
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    return false;
  }
}

/** Saves the chosen calendar(s) and tasks as one .ics file, with the sign-in. */
export async function exportIcs(calendarId = '') {
  try {
    const token = auth.getToken();
    const qs = calendarId && calendarId !== 'personal' ? `?calendar_id=${encodeURIComponent(calendarId)}` : '';
    const res = await fetch(`/api/calendar/export${qs}`, {
      headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...pageHeaders() },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const url = URL.createObjectURL(await res.blob());
    const a = Object.assign(document.createElement('a'), {
      href: url,
      download: `kiboto_calendar_${keyOf(new Date())}.ics`,
    });
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    return true;
  } catch (err) {
    showToast(err?.message || t('calx.not_read', 'Calendar could not be read just now.'), 'error');
    return false;
  }
}

/** Imports an `.ics` text payload into `calendarId` (or personal main calendar). */
export async function importIcsText(icsText, calendarId = '') {
  try {
    const res = await api.post('/api/calendar/import', { ics: String(icsText || ''), calendar_id: calendarId || '' });
    const evCount = Number(res?.events || 0);
    const taskCount = Number(res?.tasks || 0);
    const already = Number(res?.already || 0);
    if (evCount || taskCount) {
      showToast(
        t(
          'calx.import_done',
          'Imported {events, plural, one {# event} other {# events}} and {tasks, plural, one {# task} other {# tasks}}.',
          { events: evCount, tasks: taskCount }
        ),
        'success'
      );
    } else if (already) {
      showToast(t('calx.import_already', 'Those events are already in this calendar.'), 'info');
    } else {
      showToast(t('calx.import_none', 'No events or tasks were found in that .ics file.'), 'warning');
    }
    return true;
  } catch (err) {
    showToast(err?.message || t('calx.import_failed', 'Could not import .ics file.'), 'error');
    return false;
  }
}
