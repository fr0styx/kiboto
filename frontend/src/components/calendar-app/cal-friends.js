/**
 * Calendars shared with friends' boxes (Friends' Kiboto, ADR 0028 F8), a card in Calendar's Settings.
 * Shown only while Friends' Kiboto is on and a friend's box is paired (or a friend's calendar is here).
 * A person shares their own calendars, an administrator Family and the shared ones: busy only (the
 * times, nothing else) or full details, to look at or to change too. Administrators pick who here sees
 * each friend's calendar and whether they may change it (each gets the lower of both boxes' levels;
 * kids look only, guests never). Its words are a part of their own (locale-parts.mjs "fedcal").
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';

await loadTexts('fedcal');

const BASE = '/api/calendar/friends';
const FRESH_MS = 30_000;

/** What the card shows, kept between Settings' draws; read again when older than FRESH_MS. */
export const fc = {
  /** @type {any} */ data: null,
  /** @type {any[]} */ people: [],
  at: 0,
  form: '',
};

/** How a calendar is shared, in words. */
export function howShared(s) {
  if (s.detail === 'busy') return t('fedcal.busy_only', 'Busy only: the times, no titles or places');
  return s.level === 'write'
    ? t('fedcal.full_write', 'Full details · they can change events')
    : t('fedcal.full_read', 'Full details · to look at');
}

function calLabel(c) {
  if (c.main) return t('fedcal.my_calendar', 'My calendar');
  if (c.family) return t('fedcal.family', 'Family');
  return c.name || '';
}

function shareRow(s, cals) {
  const cal = cals.find((c) => c.id === s.calendar);
  const sub = [howShared(s), s.allowed ? '' : t('fedcal.not_allowed', 'Sharing with this box is off for now')];
  const label = t('fedcal.stop', 'Stop sharing {name} with {box}', { name: cal ? calLabel(cal) : s.name, box: s.box });
  return html`<li class="calx-srow"><span class="calx-sn"><strong>${cal ? calLabel(cal) : s.name} → ${s.box}</strong><span class="calx-hint">${sub.filter(Boolean).join(' · ')}</span></span>
    <button type="button" class="calx-btn" data-fc-stop="${s.id}" aria-label="${label}" title="${label}">${t('fedcal.stop_b', 'Stop')}</button></li>`;
}

function shareForm(d) {
  const boxes = d.friends.filter((f) => f.sharing);
  return html`<form class="calx-sform" data-fc-form="share">
    <label class="calx-pl">${t('fedcal.which_cal', 'Calendar')}<select class="calx-sel" name="calendar">${d.shareable.map((c) => html`<option value="${c.id}">${calLabel(c)}</option>`)}</select></label>
    <label class="calx-pl">${t('fedcal.which_box', 'Friend’s box')}<select class="calx-sel" name="peer">${boxes.map((f) => html`<option value="${f.id}">${f.name}</option>`)}</select></label>
    <input class="calx-in" name="name" maxlength="64" placeholder="${t('fedcal.name_there', 'Its name there')}" aria-label="${t('fedcal.name_there', 'Its name there')}" data-i18n-aria-label="fedcal.name_there" />
    <fieldset class="calx-who"><legend>${t('fedcal.what', 'What they see')}</legend>
      <label class="calx-check"><input type="radio" name="detail" value="busy" checked />${t('fedcal.busy_only', 'Busy only: the times, no titles or places')}</label>
      <label class="calx-check"><input type="radio" name="detail" value="full" />${t('fedcal.full', 'Full details')}</label>
      <label class="calx-check"><input type="checkbox" name="write" />${t('fedcal.may_change', 'They may add and change events (full details only)')}</label>
    </fieldset>
    <div class="calx-formrow"><button type="button" class="calx-btn" data-fc="cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${t('fedcal.share', 'Share')}</button></div></form>`;
}

function incomingRow(c) {
  const nobody = !c.everyone && !(c.members || []).length;
  const who = c.everyone ? t('fedcal.everyone', 'Everyone at home') : (c.members || []).map((m) => m.name).join(', ');
  const level = c.level === 'write' ? t('fedcal.can_change', 'can change it') : t('fedcal.look_only', 'look only');
  const sub = [
    howShared({ detail: c.detail, level: c.theirs }),
    nobody ? t('fedcal.nobody', 'Nobody here sees it yet') : `${who} · ${level}`,
  ];
  const editing = fc.form === `people:${c.id}`;
  const form = editing
    ? html`<form class="calx-sform" data-fc-form="people" data-id="${c.id}"><fieldset class="calx-who"><legend>${t('fedcal.its_people', 'Who sees it here')}</legend>
        <label class="calx-check"><input type="checkbox" name="everyone"${c.everyone ? ' checked' : ''} />${t('fedcal.everyone', 'Everyone at home')}</label>
        ${fc.people.map((p) => html`<label class="calx-check"><input type="checkbox" name="member" value="${p.id}"${(c.members || []).some((m) => m.id === p.id) ? ' checked' : ''} />${p.name}</label>`)}</fieldset>
        <label class="calx-check"><input type="checkbox" name="write"${c.ours === 'write' ? ' checked' : ''} />${t('fedcal.ours_write', 'They may change it too, where its box allows (kids look only)')}</label>
        <div class="calx-formrow"><button type="button" class="calx-btn" data-fc="cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${t('fedcal.save', 'Save')}</button></div></form>`
    : '';
  return html`<li class="calx-srow"><span class="calx-sn"><strong>${c.name} · ${c.box}</strong><span class="calx-hint">${sub.join(' · ')}</span></span>
    <button type="button" class="calx-btn" data-fc-people="${c.id}" aria-expanded="${editing ? 'true' : 'false'}">${t('fedcal.people_b', 'People…')}</button></li>${form}`;
}

/** The card's markup, or '' when there is nothing to show. */
export function friendsHtml(d, admin) {
  if (!d?.on) return '';
  const incoming = admin ? d.incoming || [] : [];
  if (!d.friends.length && !d.shares.length && !incoming.length) return '';
  const canShare = d.friends.some((f) => f.sharing) && d.shareable.length > 0;
  const why = canShare
    ? ''
    : t(
        'fedcal.allow_first',
        'First let a friend’s box see what is shared with it: Settings › Away from home › Friends’ Kiboto.'
      );
  const mine = html`<h4>${t('fedcal.shared_out', 'Shared with friends’ boxes')}</h4>
    <ul class="calx-slist">${d.shares.map((s) => shareRow(s, d.shareable))}</ul>
    ${fc.form === 'share' && canShare ? shareForm(d) : ''}
    <div class="calx-formrow is-start"><button type="button" class="calx-btn" data-fc="share"${canShare ? '' : html` disabled title="${why}"`}>${t('fedcal.share_b', 'Share a calendar…')}</button></div>
    ${why ? html`<p class="calx-hint">${why}</p>` : ''}`;
  const theirs = incoming.length
    ? html`<h4>${t('fedcal.shared_in', 'From friends’ boxes')}</h4><ul class="calx-slist">${incoming.map(incomingRow)}</ul>
      <button type="button" class="calx-link" data-fc="sync">${t('fedcal.sync', 'Read them again now')}</button>`
    : '';
  return html`<section class="calx-card"><h3>${t('fedcal.title', 'Friends’ boxes')}</h3>
    ${mine}${theirs}
    <p class="calx-hint">${t('fedcal.note', 'A friend’s box sees only what you share with it. Busy only sends the times and nothing else. Changes from a friend’s box are made here and named with who made them.')}</p>
  </section>`;
}

async function read(admin) {
  const [data, people] = await Promise.all([
    api.get(BASE),
    admin ? api.get('/api/calendar/people').catch(() => ({ people: [] })) : Promise.resolve({ people: [] }),
  ]);
  fc.data = data;
  fc.people = people?.people || [];
  fc.at = Date.now();
}

function draw(mount, admin) {
  const markup = String(friendsHtml(fc.data, admin));
  mount.innerHTML = markup;
  mount.hidden = !markup;
}

function checked(form, name) {
  return Boolean(/** @type {HTMLInputElement | null} */ (form.querySelector(`input[name="${name}"]`))?.checked);
}

/** Sends a form of the card; true when it was taken. */
export async function submitFriends(form) {
  const value = (name) => /** @type {HTMLInputElement | null} */ (form.elements.namedItem(name))?.value || '';
  try {
    if (form.dataset.fcForm === 'share') {
      const detail =
        /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="detail"]:checked'))?.value || 'busy';
      const level = detail === 'full' && checked(form, 'write') ? 'write' : 'read';
      await api.post(`${BASE}/shares`, {
        calendar: value('calendar'),
        peer: value('peer'),
        name: value('name').trim(),
        detail,
        level,
      });
    } else {
      const members = [...form.querySelectorAll('input[name="member"]:checked')].map(
        (i) => /** @type {HTMLInputElement} */ (i).value
      );
      const body = { members, everyone: checked(form, 'everyone'), level: checked(form, 'write') ? 'write' : 'read' };
      await api.patch(`${BASE}/incoming/${encodeURIComponent(form.dataset.id || '')}`, body);
    }
    fc.form = '';
    return true;
  } catch (err) {
    showToast(err?.message || t('fedcal.not_saved', 'That could not be saved.'), 'error');
    return false;
  }
}

async function act(el, admin) {
  try {
    if (el.dataset.fcStop) await api.delete(`${BASE}/shares/${encodeURIComponent(el.dataset.fcStop)}`);
    else if (el.dataset.fc === 'sync') await api.post(`${BASE}/sync`, {});
    return true;
  } catch (err) {
    showToast(err?.message || t('fedcal.not_saved', 'That could not be saved.'), 'error');
    return false;
  } finally {
    await read(admin).catch(() => {});
  }
}

/**
 * Draws the card into Settings' mount (again on every draw of Settings); `changed` reads the
 * calendars again after a change that adds or removes one.
 * @param {HTMLElement} mount
 * @param {any} state
 * @param {() => any} changed
 */
export async function renderFriends(mount, state, changed) {
  const admin = Boolean(state.data?.me?.admin);
  if (!fc.data || Date.now() - fc.at > FRESH_MS) {
    try {
      await read(admin);
    } catch {
      mount.hidden = true; // Calendar works on without the card
      return;
    }
  }
  draw(mount, admin);
  mount.addEventListener('click', async (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target).closest('[data-fc], [data-fc-stop], [data-fc-people]');
    if (!(el instanceof HTMLElement)) return;
    const what = el.dataset.fc || '';
    if (what === 'share' || what === 'cancel' || el.dataset.fcPeople) {
      fc.form = what === 'share' ? 'share' : el.dataset.fcPeople ? `people:${el.dataset.fcPeople}` : '';
      return draw(mount, admin);
    }
    if (await act(el, admin)) await changed();
    draw(mount, admin);
  });
  mount.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const form = /** @type {HTMLFormElement} */ (ev.target);
    if (!(await submitFriends(form))) return;
    await read(admin).catch(() => {});
    await changed();
    draw(mount, admin);
  });
}
