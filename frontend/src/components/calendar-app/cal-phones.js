/**
 * Calendar on phones (ADR 0026): the "Your phones and computers" card of Calendar's Settings, and
 * the household's "Let phones sync calendars" switch. A phone password is made here, shown once,
 * listed with when and from which address it was last used, and removed here. Phones sign in at
 * /dav/ with the user name and a phone password, never the account password. "Get the set-up file"
 * and "Set up an iPhone" download the iPhone set-up file (.mobileconfig): this address, the user
 * name and /dav/, never a password; the iPhone asks for a phone password once. On Android, DAVx⁵
 * scans the address from a QR code beside it (calfix-a). Contacts (CardDAV, mkt-c) have a switch of
 * their own beside it, "Let phones sync contacts": the same phone passwords then open each person's
 * My contacts and the Household address book, and the steps say how to add them.
 */
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { formatDateTime } from '../../format.js';
import { api } from '../../api.js';
import { showToast } from '../../toast.js';
import { icon } from './cal-icons.js';

/** What the card shows: the server's answer, the password just made (shown once), the name form. */
export const phones = {
  /** @type {{on: boolean, contacts?: boolean, user: string, path: string, passwords: any[]} | null} */ data: null,
  /** @type {{password: string, name: string} | null} */ made: null,
  form: false,
  /** the page's own scheme (a test sets it) */
  protocol: () => location.protocol,
};

const PROFILE = '/api/calendar/phones/profile';

/** Reads the switch, the user name and the person's phone passwords. */
export async function loadPhones() {
  phones.data = await api.get('/api/calendar/phones').catch(() => null);
}

function when(secs) {
  return formatDateTime(new Date(secs * 1000), { dateStyle: 'medium', timeStyle: 'short' }, '');
}

function passwordRows(items, contacts) {
  if (!items.length) return html`<p class="calx-hint">${t('calx.no_passwords', 'No phone passwords yet.')}</p>`;
  return html`<ul class="calx-slist">${items.map((p) => {
    const at = { when: when(p.last_used_at), ip: p.last_used_ip || '?' };
    const used = contacts
      ? t('calx.ct_used', 'Calendar and contacts · used {when} from {ip}', at)
      : t('calx.used_from', 'Calendar only · used {when} from {ip}', at);
    const unused = contacts
      ? t('calx.ct_unused', 'Calendar and contacts · not used yet')
      : t('calx.not_used', 'Calendar only · not used yet');
    const sub = p.last_used_at ? used : unused;
    const label = t('calx.remove_link', 'Remove {name}', { name: p.name });
    return html`<li class="calx-srow">${icon('phone')}<span class="calx-sn"><strong>${p.name}</strong><span class="calx-hint">${sub}</span></span>
      <button type="button" class="calx-btn" data-calx-phone="remove" data-id="${p.token_id}" aria-label="${label}" title="${label}">${t('fa.forget', 'Remove')}</button></li>`;
  })}</ul>`;
}

function madeBox() {
  const m = phones.made;
  if (!m) return '';
  return html`<div class="calx-sform" role="status"><strong>${m.name}</strong><code class="calx-addr" data-calx-made>${m.password}</code>
    <p class="calx-hint">${t('calx.shown_once', 'Type it on the phone now. It is not shown again.')}</p>
    <div class="calx-formrow"><button type="button" class="calx-btn" data-calx-phone="copy">${t('tokens.copy', 'Copy')}</button><button type="button" class="calx-btn" data-calx-phone="profile">${icon('download')}${t('calx.set_up_iphone', 'Set up an iPhone')}</button><button type="button" class="calx-btn is-primary" data-calx-phone="done">${t('btn.done', 'Done')}</button></div></div>`;
}

function nameForm() {
  if (!phones.form) return '';
  return html`<form class="calx-sform" data-calx-phoneform><input class="calx-in" name="name" maxlength="64" required placeholder="${t('calx.phone_name', 'Name of the phone')}" aria-label="${t('calx.phone_name', 'Name of the phone')}" data-i18n-aria-label="calx.phone_name" />
    <div class="calx-formrow"><button type="button" class="calx-btn" data-calx-phone="cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${t('calx.add', 'Add')}</button></div></form>`;
}

/** Phones sync only over HTTPS (the server refuses /dav/ over plain http://, A11-UX-4): a page
 *  opened at an http:// address has no address a phone could use. */
export const overHttps = () => phones.protocol() === 'https:';

/** In place of the steps on a plain http:// page: what is missing, and where to set it up. */
function needsHttps() {
  return html`<div class="calx-sform" data-calx-https><p class="calx-hint">${t('calx.https_need', 'Phones need Kiboto’s https:// address. This page is open at a plain http:// address, and phones never sync that way: their passwords would travel unencrypted. Set up HTTPS, or open Kiboto at its Tailscale https:// address, then set up phones from there.')}</p>
    <button type="button" class="calx-link" data-calx="away">${t('calx.https_link', 'Set up HTTPS: Settings › Away from home')}${icon('right', 'calx-svg-s')}</button></div>`;
}

/** The "Your phones and computers" card. */
export function phonesCard() {
  const d = phones.data || { on: false, user: '', path: '/dav/', passwords: [] };
  const address = `https://${location.host || 'kiboto.local'}${d.path || '/dav/'}`;
  const step = (n, text) => html`<li><span class="calx-stepn">${n}</span><span>${text}</span></li>`;
  const secure = overHttps();
  const on = Boolean(d.on || d.contacts); // phones sync something: calendars, contacts or both
  const contactsHint = (words) => (d.contacts ? html`<p class="calx-hint" data-calx-contacts>${words}</p>` : '');
  const off = on
    ? secure
      ? ''
      : t('calx.https_link', 'Set up HTTPS: Settings › Away from home')
    : t('calx.phones_off', 'Phones don’t sync here yet. An administrator turns it on under Household.');
  const make = on && secure && !phones.made && !phones.form;
  return html`<section class="calx-card is-wide" data-calx-card="phones computers iphone android davx password tailscale contacts carddav"><div class="calx-ch"><h3>${t('calx.phones', 'Your phones and computers')}</h3><span class="calx-hint calx-ico">${icon('home')}${t('calx.phones_where', 'Over HTTPS only: at home, and away through Tailscale')}</span></div>
    <p class="calx-hint">${t('calx.phones_intro', 'Your calendars, the shared ones you’re in, and your tasks appear in the phone’s own calendar app. Changes made there show here too.')}</p>
    ${
      secure
        ? html`<div class="calx-steps">
      <div><h4>${t('calx.iphone', 'iPhone or iPad')}</h4><ol>${step(1, t('calx.ios_1', 'Make a password for the phone below.'))}${step(2, t('calx.ios_2', 'Get the set-up file and open it on the iPhone: Settings › Profile downloaded › Install.'))}${step(3, t('calx.ios_3', 'Type the phone password once when it asks.'))}</ol>
        <button type="button" class="calx-btn" data-calx-phone="profile"${on ? '' : html` disabled title="${off}"`}>${icon('download')}${t('calx.get_file', 'Get the set-up file')}</button>
        <p class="calx-hint">${t('calx.ios_unsigned', 'iOS calls the file “Not signed”: this Kiboto made it. It holds no password, only this address and your user name.')}</p>${contactsHint(t('calx.ct_ios', 'While phones sync contacts, the set-up file adds them too.'))}</div>
      <div><h4>${t('calx.android', 'Android')}</h4><div class="calx-addrqr"><ol>${step(1, t('calx.and_1', 'Install DAVx⁵ from the Play Store or F-Droid.'))}${step(2, t('calx.and_2', 'Make a password for the phone below.'))}${step(3, t('calx.and_3', 'In DAVx⁵ scan the code, sign in with your name and the phone password, tick calendars and tasks.'))}</ol>
        <div class="calx-qrbox"><span class="calx-qr" role="img" aria-label="${t('calx.qr_davx', 'QR code with the calendar address for DAVx⁵')}" data-i18n-aria-label="calx.qr_davx" data-calx-qr="${address}"></span><span class="calx-hint">${t('calx.scan_davx', 'Scan in DAVx⁵')}</span></div></div>
        <p class="calx-hint">${t('calx.address', 'Address:')}</p><code class="calx-addr">${address}</code>
        ${d.user ? html`<p class="calx-hint">${t('calx.user_name', 'User name:')}</p><code class="calx-addr">${d.user}</code>` : ''}
        ${contactsHint(t('calx.ct_and', 'Contacts: in DAVx⁵ also tick My contacts and Household. On a computer (Thunderbird, macOS Contacts), add a CardDAV account at the address above with your user name and a phone password.'))}</div>
    </div>`
        : needsHttps()
    }
    <div class="calx-sep"></div>
    <div class="calx-ch"><h4 class="is-plain">${t('calx.phone_passwords', 'Phone passwords')}</h4><button type="button" class="calx-btn is-primary" data-calx-phone="add"${make ? '' : html` disabled title="${off || t('calx.shown_once', 'Type it on the phone now. It is not shown again.')}"`}>${t('calx.make_password', 'Make a password for a phone')}</button></div>
    ${on ? '' : html`<p class="calx-hint">${off}</p>`}${madeBox()}${nameForm()}${passwordRows(d.passwords || [], Boolean(d.contacts))}
    <p class="calx-hint">${
      d.contacts
        ? t(
            'calx.ct_note',
            'A phone password opens your calendars, tasks and contacts only, nothing else. Your sign-in password never goes on a phone.'
          )
        : t(
            'calx.password_note',
            'A phone password opens your calendars and tasks only, nothing else. Your sign-in password never goes on a phone.'
          )
    }</p>
  </section>`;
}

/**
 * Draws the DAVx⁵ code in the Android column: the address as a caldavs:// link, which DAVx⁵ opens
 * with the address filled in (the helper and the qrcode library load only now). No code: the box goes.
 * @param {ParentNode} root
 */
export async function fillPhoneQr(root) {
  const box = /** @type {HTMLElement | null} */ (root.querySelector('[data-calx-qr]'));
  if (!box) return;
  try {
    const { fillQr, davLink } = await import('../family-calendar.js');
    await fillQr(box, davLink(box.dataset.calxQr || ''));
  } catch {
    box.closest('.calx-qrbox')?.remove();
    return;
  }
  if (!box.firstChild) box.closest('.calx-qrbox')?.remove();
}

/** One household switch row: its words, whether it is on, and which button it is. */
function switchRow(label, hint, on, what) {
  return html`<div class="calx-prow"><span class="calx-pl"><strong>${label}</strong><span class="calx-hint">${hint}</span></span><button type="button" class="calx-switch${on ? ' is-on' : ''}" role="switch" aria-checked="${on ? 'true' : 'false'}" data-calx-phone="${what}" aria-label="${label}"><span aria-hidden="true"></span></button></div>`;
}

/** The household's switches, in "Who may use it" (administrators): calendars, and contacts beside them. */
export function phonesSwitch() {
  const calendars = switchRow(
    t('calx.let_phones', 'Let phones sync calendars'),
    t(
      'calx.let_phones_hint',
      'Over HTTPS only, at home and through Tailscale, each phone with its own phone password. Off: no phone syncs.'
    ),
    Boolean(phones.data?.on),
    'switch'
  );
  const contacts = switchRow(
    t('calx.let_contacts', 'Let phones sync contacts'),
    t(
      'calx.let_contacts_hint',
      'Each person’s own contacts, and a Household address book that adults change and kids only look at. The same phone passwords. Off: no phone syncs contacts.'
    ),
    Boolean(phones.data?.contacts),
    'contacts'
  );
  return html`${calendars}${contacts}`;
}

async function act(fn) {
  try {
    await fn();
    return true;
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    return false;
  }
}

/** A click on one of the card's buttons; returns whether Settings should draw again. */
export async function onPhoneClick(btn) {
  const what = btn.dataset.calxPhone;
  if (what === 'add' || what === 'cancel') {
    phones.form = what === 'add';
    return true;
  }
  if (what === 'done') {
    phones.made = null;
    return true;
  }
  if (what === 'profile') {
    await act(() => api.downloadBlob(PROFILE, 'Kiboto calendars.mobileconfig'));
    return false;
  }
  if (what === 'copy') {
    const ok = await act(() => navigator.clipboard.writeText(phones.made?.password || ''));
    if (ok) showToast(t('tokens.copied', 'Copied'), 'success');
    return false;
  }
  if (what === 'remove') {
    await act(() => api.delete(`/api/calendar/phones/${encodeURIComponent(btn.dataset.id || '')}`));
  } else if (what === 'switch') {
    await act(() => api.patch('/api/calendar/phones/household', { on: !phones.data?.on }));
  } else if (what === 'contacts') {
    await act(() => api.patch('/api/calendar/phones/contacts', { on: !phones.data?.contacts }));
  } else return false;
  await loadPhones();
  return true;
}

/** The name form sent: a new phone password, shown once. */
export async function submitPhone(form) {
  const name = /** @type {HTMLInputElement} */ (form.querySelector('[name="name"]')).value.trim();
  if (!name) return false;
  const ok = await act(async () => {
    const res = await api.post('/api/calendar/phones', { name });
    phones.made = { password: res.password, name: res.item?.name || name };
  });
  if (!ok) return false;
  phones.form = false;
  await loadPhones();
  return true;
}
