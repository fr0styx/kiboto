/**
 * Silencing an alert in the Notification Center (notifui-2): the ••• of a card opens a menu that says which
 * alert it is about and offers a day, a week or until the person turns it back on (a phone's sheet an hour
 * too). A failing drive, a pool that lost a copy, a strange sign-in and a power cut can be silent for a week
 * at most: the last choice then says so and cannot be picked (the server refuses it too).
 *
 * What one silence covers is the card's `group` (backend/event_groups.py), said in words by `about` (the app,
 * the drive, the pool), `exact` or neither (the processor: there is one). services/silences.py does the rest.
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { formatDate, formatTime } from '../../format.js';
import { icon } from './icons.js';
// words of its own (frontend/scripts/locale-parts.mjs)
await loadTexts('notifsil');

/** Sentences in a row: a space between them, but none after a Chinese full stop. */
export const sentences = (/** @type {string[]} */ ...all) =>
  all.filter(Boolean).reduce((said, next) => said + (/(^|[。！？])$/.test(said) ? '' : ' ') + next, '');

/** Whether the person silences alerts at all: a helper is here for a week at most, and the server refuses
 *  what is not on their small list (backend/helper_access.py). */
export const maySilence = () => /** @type {any} */ (globalThis).kibotoUser?.role_id !== 'helper';

/**
 * What the ••• of a card silences, or null for a card without one: an invitation or a shared folder comes
 * once, and an entry the server did not group stands for nothing but itself.
 * @param {any} e the card's newest entry
 * @param {any} signin or a sign-in of the person's own that needs a look
 * @param {string} title the card's title
 */
export function silenceOf(e, signin, title) {
  if (!maySilence()) return null;
  if (signin) {
    const device = signin.kind === 'device';
    return {
      group: device ? 'signin.device' : 'signin.wrong',
      title: device
        ? t('notifc.sil_devices', 'New devices on your account')
        : t('notifc.sil_wrong', 'Wrong passwords on your account'),
      week: true,
      signin: true,
    };
  }
  if (!e?.group || (e.mine && e.details?.alert !== 'files_upload')) return null;
  return {
    group: e.group,
    title,
    about: e.about || '',
    exact: !!e.exact,
    week: !!e.week,
    mine: !!e.mine,
    top: e.level === 'critical',
  };
}

/** Which alerts a silence covers: "Only for Jellyfin." ('' for a sign-in, whose name says it). */
export function aboutWords(/** @type {any} */ s) {
  if (s.signin || String(s.group).startsWith('signin.')) return '';
  if (s.about) return t('notifc.sil_only', 'Only for {about}.', { about: s.about });
  return s.exact
    ? t('notifc.sil_exact', 'Only with exactly these words.')
    : t('notifc.sil_every', 'Every time it happens.');
}

/** "Until Tue, 5 Jan, 14:02", "Until 14:02" today, or "Until I turn it back on". */
export function untilWords(/** @type {any} */ s, now = Date.now()) {
  if (!s.until) return t('notifc.sil_ever', 'Until I turn it back on');
  const at = new Date(s.until * 1000);
  const today = at.toDateString() === new Date(now).toDateString();
  const day = today ? '' : `${formatDate(at, { weekday: 'short', day: 'numeric', month: 'short' })}, `;
  return t('notifc.sil_until', 'Until {when}', { when: day + formatTime(at, undefined, '') });
}

/** What a silence is about: its card's title in the reader's language. */
export function silencedName(/** @type {any} */ s, /** @type {any} */ ctx) {
  if (s.group === 'signin.device') return t('notifc.sil_devices', 'New devices on your account');
  if (s.group === 'signin.wrong') return t('notifc.sil_wrong', 'Wrong passwords on your account');
  return ctx.eventView({ title: s.title, details: s.text || {} }).title;
}

/** A card's ••• or, for a swipe on a phone, its Silence; '' for a card that has none. */
export function silenceButton(/** @type {any} */ c, swipe = false) {
  if (!c.silence) return '';
  const words = t('notifc.silence', 'Silence');
  if (swipe)
    return html`<button type="button" class="ncx-swipe-btn" data-ncx-act="silence" data-key="${c.key}" tabindex="-1">${icon('belloff')}${words}</button>`;
  return html`<button type="button" class="ncx-more" data-ncx-act="silence" data-key="${c.key}" aria-haspopup="menu" aria-expanded="false" title="${words}" aria-label="${t('notifc.silence_it', 'Silence “{title}”', { title: c.silence.title })}">${icon('more')}</button>`;
}

/** The end of the panel: what is silenced, and the way to where it is turned back on. */
export function silencedHtml(/** @type {any[]} */ silenced) {
  const [first] = silenced;
  if (!first) return '';
  const more = silenced.length - 1;
  const words = more ? t('notifc.sil_more', '{title} and {n} more', { title: first.name, n: more }) : first.name;
  return html`<div class="ncx-silenced"><span class="ncx-gic">${icon('belloff')}</span>
    <span class="ncx-grp-main"><span class="ncx-grp-name">${t('notifc.silenced', 'Silenced')}</span><span class="ncx-note ncx-one">${words}${more ? '' : ` · ${untilWords(first)}`}</span></span>
    <button type="button" class="ncx-link" data-ncx="silenced" aria-label="${t('myac.change', 'Change')}: ${t('notifc.silenced', 'Silenced')}">${t('myac.change', 'Change')}</button></div>`;
}

/**
 * The Silenced for me card of the settings: which alert, about what, how often it came since, until when.
 * @param {any[] | null | undefined} items undefined while they are read, null when they could not be
 * @param {any} ctx eventView
 */
export function silencedCard(items, ctx) {
  const row = (/** @type {any} */ s) => {
    const name = silencedName(s, ctx);
    const since = Number.isInteger(s.since) ? t('notifc.sil_since', 'Since then: {n}', { n: s.since }) : '';
    const sub = [aboutWords(s).replace(/[.。]$/, ''), since].filter(Boolean).join(' · ');
    const again = t('notifc.sil_again', 'Tell me again');
    return html`<li class="ncs-sil">${icon('belloff', 'ncx-svg ncx-moon')}
      <span class="ncs-sil-t"><b>${name}</b>${sub ? html`<span class="ncx-note">${sub}</span>` : ''}</span>
      <span class="ncs-sil-until">${untilWords(s)}</span>
      <button type="button" class="ncx-sec" data-ncs-again="${s.group}" aria-label="${again}: ${name}">${again}</button></li>`;
  };
  let note = '';
  if (items === null) note = t('notifc.sil_unread', 'The list could not be read. Open this page again.');
  else if (items?.length) note = t('notifc.sil_desc', 'Only you don’t see these. They stay in History.');
  else if (items) note = t('notifc.sil_none', 'Nothing is silenced. The ••• on a notification does it.');
  return html`<div class="ncs-sil-head"><h3 id="ncs-sil-h" class="ncs-h" tabindex="-1">${t('notifc.sil_title', 'Silenced for me')}</h3><span class="ncx-note">${note}</span></div>
    ${items?.length ? html`<ul class="ncs-sils">${items.map(row)}</ul>` : ''}`;
}

export function menuHtml(/** @type {any} */ s, phone = false) {
  const item = (
    /** @type {string} */ span,
    /** @type {string} */ ic,
    /** @type {string} */ words,
    note = '',
    off = false
  ) =>
    html`<button type="button" role="menuitem" tabindex="-1" class="ncx-mi" data-span="${span}"${off ? html` aria-disabled="true"` : ''}>${icon(ic)}<span><span class="ncx-mi-t">${words}</span>${note ? html`<span class="ncx-note">${note}</span>` : ''}</span></button>`;
  const heading = t('notifc.silence_it', 'Silence “{title}”', { title: s.title });
  const worse = s.signin || s.mine || s.top ? '' : t('notifc.sil_worse', 'If it gets worse, you still hear of it.');
  const scope = sentences(aboutWords(s), worse);
  // what silent means, under the longest time there is
  const note = s.mine
    ? t('notifc.sil_note_mine', 'Not counted, no push, no e-mail. Still under Earlier.')
    : t('notifc.sil_note', 'Not counted, no push, no e-mail. Still in History.');
  const cap = t(
    'notifc.sil_cap',
    'A week at most for a failing drive, a pool that lost a copy, a strange sign-in and a power cut.'
  );
  // the menu itself can have the focus: a press on its heading leaves it in the menu, where Esc closes that alone
  return html`<div class="ncx-menu" role="menu" tabindex="-1" aria-label="${heading}"${scope ? html` aria-describedby="ncx-menu-scope"` : ''}>
    <div class="ncx-menu-h"><b>${heading}</b>${scope ? html`<span id="ncx-menu-scope" class="ncx-note">${scope}</span>` : ''}</div>
    ${phone ? item('hour', 'clock', t('notifc.sil_hour', 'For an hour')) : ''}
    ${item('day', 'clock', t('notifc.sil_day', 'For a day'))}
    ${item('week', 'clock', t('notifc.sil_week', 'For a week'), s.week ? note : '')}
    ${item('ever', 'belloff', t('notifc.sil_ever', 'Until I turn it back on'), s.week ? cap : note, s.week)}
  </div>`;
}

/** @type {{ host: HTMLElement, key: string, panel: HTMLElement } | null} the open menu, one at a time */
let shown = null;

const buttonOf = () =>
  /** @type {HTMLElement[]} */ (Array.from(shown?.panel.querySelectorAll('.ncx-more') || [])).find(
    (b) => b.dataset.key === shown?.key
  );

function onPressBeside(/** @type {Event} */ ev) {
  const at = /** @type {Element} */ (ev.target);
  // a press on its own ••• closes it by the click that follows
  if (!shown?.host.contains(at) && at.closest?.('.ncx-more') !== buttonOf()) closeSilenceMenu({ focus: false });
}

/** Closes the menu; whether one was open. With `focus`, its ••• has the focus again. */
export function closeSilenceMenu({ focus = true } = {}) {
  if (!shown) return false;
  const btn = buttonOf();
  document.removeEventListener('pointerdown', onPressBeside, true);
  shown.host.remove();
  shown = null;
  btn?.setAttribute('aria-expanded', 'false');
  if (focus) btn?.focus();
  return true;
}

/** After the panel was drawn again: the ••• of the open menu is marked open; a menu whose card went closes. */
export function markMenuButton(/** @type {HTMLElement} */ panel) {
  if (shown?.panel !== panel) return;
  const btn = buttonOf();
  if (btn) btn.setAttribute('aria-expanded', 'true');
  else closeSilenceMenu();
}

/** Under its button, or above it where there is no room; never past the panel's edges. */
function place(/** @type {HTMLElement} */ menu, /** @type {HTMLElement} */ btn, /** @type {HTMLElement} */ panel) {
  const box = panel.getBoundingClientRect();
  const at = btn.getBoundingClientRect();
  const below = at.bottom - box.top + 4;
  const room = box.height - menu.offsetHeight - 8;
  menu.style.top = `${Math.max(8, below <= room ? below : Math.min(room, at.top - box.top - menu.offsetHeight - 4))}px`;
  menu.style.right = `${Math.max(8, box.right - at.right)}px`;
}

/**
 * Opens the menu of a card's ••• in the panel (outside what a redraw replaces); a second press closes it.
 * @param {HTMLElement} panel
 * @param {HTMLElement} btn the ••• or, on a phone, the Silence under a swipe
 * @param {any} what silenceOf()
 * @param {{ phone: boolean, pick: (span: string) => void }} opts
 */
export function openSilenceMenu(panel, btn, what, { phone, pick }) {
  const key = btn.dataset.key || '';
  const again = shown?.key === key;
  closeSilenceMenu();
  if (again) return;
  const host = document.createElement('div');
  host.className = `ncx-menu-host${phone ? ' is-sheet' : ''}`;
  host.innerHTML = String(menuHtml(what, phone));
  panel.appendChild(host);
  shown = { host, key, panel };
  const menu = /** @type {HTMLElement} */ (host.querySelector('.ncx-menu'));
  const items = /** @type {HTMLElement[]} */ (Array.from(host.querySelectorAll('.ncx-mi')));
  const own = buttonOf();
  own?.setAttribute('aria-expanded', 'true');
  if (!phone && own) place(menu, own, panel);
  host.addEventListener('click', (ev) => {
    ev.stopPropagation(); // the panel's own clicks are its cards'
    const it = /** @type {HTMLElement} */ (ev.target).closest('.ncx-mi');
    if (it?.getAttribute('aria-disabled') === 'true') return;
    if (it) {
      closeSilenceMenu();
      pick(/** @type {HTMLElement} */ (it).dataset.span || 'day');
    } else if (ev.target === host) closeSilenceMenu(); // beside a phone's sheet
  });
  host.addEventListener('keydown', (ev) => {
    const i = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    const to = { ArrowDown: i + 1, ArrowUp: Math.max(i, 0) - 1, Home: 0, End: items.length - 1 }[ev.key];
    if (to !== undefined) items[(to + items.length) % items.length].focus();
    else if (ev.key === 'Escape' || ev.key === 'Tab') closeSilenceMenu();
    else return;
    ev.preventDefault();
    ev.stopPropagation(); // Esc closes the menu, not the panel with it
  });
  document.addEventListener('pointerdown', onPressBeside, true);
  items[0].focus();
}
