/**
 * Install Windows for me (backend/services/vm_unattend.py), in the new Windows 11 machine's details:
 * off unless ticked. Ticked, Kiboto writes an answer file onto a small setup disc: it loads the
 * virtio drivers, makes the local account, sets language, region and keyboard, and installs the
 * guest tools at the first sign-in. The password goes onto that disc only; Kiboto removes the disc
 * once Windows has finished. No product key is ever filled in for the person.
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
// the new-machine wizard's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('vmnew');

const USER_RE = /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,19}$/;
const LOCALE_RE = /^[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|[0-9]{3}))?$/;
const KEYBOARD_RE = /^[0-9A-Fa-f]{4}:[0-9A-Fa-f]{8}$/;
const KEY_RE = /^[A-Z0-9]{5}(-[A-Z0-9]{5}){4}$/;
const RESERVED = new Set(['administrator', 'guest', 'defaultaccount', 'wdagutilityaccount', 'system', 'none']);

/** The browser's language as Windows names it (en-US), or en-US. */
export function browserLocale(lang = globalThis.navigator?.language) {
  const tag = String(lang || '').replace('_', '-');
  const [a, b] = tag.split('-');
  const guess = b ? `${a.toLowerCase()}-${b.toUpperCase()}` : '';
  return LOCALE_RE.test(guess) ? guess : 'en-US';
}

/** A fresh state: off, with the browser's language for all three. */
export function newWinSetup(lang = browserLocale()) {
  return { on: false, user: '', password: '', edition: 'pro', language: lang, region: lang, keyboard: lang, key: '' };
}

/** The block under the Windows details. */
export function winSetupHtml(w) {
  const opt = (v, label) => html`<option value="${v}" ${w.edition === v ? 'selected' : ''}>${label}</option>`;
  return html`<label class="vmx-check"><input type="checkbox" id="vmx-win-auto" ${w.on ? 'checked' : ''} aria-controls="vmx-win-setup" />
      <span>${t('vmwin.auto', 'Install Windows for me')}</span></label>
    <div id="vmx-win-setup" ${w.on ? '' : 'hidden'}>
      <p class="vmx-note is-warn">${t('vmwin.note', 'Microsoft changes Windows Setup now and then, so a step may still need you. The password goes onto a setup disc that Kiboto removes once Windows is installed.')}</p>
      <label class="vmx-label" for="vmx-win-user">${t('vmwin.user', 'Your user name in Windows')}</label>
      <input id="vmx-win-user" class="vmx-input" type="text" maxlength="20" value="${w.user}" autocomplete="off" />
      <label class="vmx-label" for="vmx-win-pass">${t('vmwin.pass', 'Password (8 characters or more)')}</label>
      <input id="vmx-win-pass" class="vmx-input" type="password" maxlength="127" value="${w.password}" autocomplete="new-password" />
      <label class="vmx-label" for="vmx-win-edition">${t('vmwin.edition', 'Windows edition')}</label>
      <select id="vmx-win-edition" class="tz-select vmx-select">${opt('home', 'Windows 11 Home')}${opt('pro', 'Windows 11 Pro')}${opt('education', 'Windows 11 Education')}</select>
      <label class="vmx-label" for="vmx-win-lang">${t('vmwin.lang', 'Language of your Windows disc, like en-US')}</label>
      <input id="vmx-win-lang" class="vmx-input" type="text" maxlength="16" value="${w.language}" translate="no" />
      <label class="vmx-label" for="vmx-win-region">${t('vmwin.region', 'Region formats, like de-DE')}</label>
      <input id="vmx-win-region" class="vmx-input" type="text" maxlength="16" value="${w.region}" translate="no" />
      <label class="vmx-label" for="vmx-win-kbd">${t('vmwin.kbd', 'Keyboard, like de-DE')}</label>
      <input id="vmx-win-kbd" class="vmx-input" type="text" maxlength="16" value="${w.keyboard}" translate="no" />
      <label class="vmx-label" for="vmx-win-key">${t('vmwin.key', 'Your product key (optional: without one, activate Windows later)')}</label>
      <input id="vmx-win-key" class="vmx-input" type="text" maxlength="29" value="${w.key}" autocomplete="off" spellcheck="false" placeholder="XXXXX-XXXXX-XXXXX-XXXXX-XXXXX" data-sample translate="no" />
    </div>`;
}

/** Reads the block back into the state. */
export function readWinSetup(root, w) {
  const v = (sel) => /** @type {HTMLInputElement | null} */ (root.querySelector(sel))?.value ?? '';
  const box = /** @type {HTMLInputElement | null} */ (root.querySelector('#vmx-win-auto'));
  if (!box) return;
  w.on = box.checked;
  w.user = v('#vmx-win-user').trim();
  w.password = v('#vmx-win-pass');
  w.edition = v('#vmx-win-edition') || 'pro';
  w.language = v('#vmx-win-lang').trim();
  w.region = v('#vmx-win-region').trim();
  w.keyboard = v('#vmx-win-kbd').trim();
  w.key = v('#vmx-win-key').trim().toUpperCase();
}

/** Shows or hides the fields as the box is ticked. */
export function toggleWinSetup(root) {
  const box = /** @type {HTMLInputElement | null} */ (root.querySelector('#vmx-win-auto'));
  const fields = /** @type {HTMLElement | null} */ (root.querySelector('#vmx-win-setup'));
  if (box && fields) fields.hidden = !box.checked;
}

/** What stops the wizard going on, in words, or "" (the server checks the same). */
export function winSetupProblem(w) {
  if (!w?.on) return '';
  if (!USER_RE.test(w.user) || /[. ]$/.test(w.user) || RESERVED.has(w.user.toLowerCase()))
    return t('vmwin.bad_user', 'Use a user name of up to 20 letters or digits, like "sam".');
  if (w.password.length < 8 || w.password.length > 127)
    return t('vmwin.bad_pass', 'Use a password of 8 characters or more.');
  if (![w.language, w.region].every((x) => LOCALE_RE.test(x)))
    return t('vmwin.bad_locale', 'Write the language and region like en-US or de-DE.');
  if (!LOCALE_RE.test(w.keyboard) && !KEYBOARD_RE.test(w.keyboard))
    return t('vmwin.bad_kbd', 'Write the keyboard like de-DE.');
  if (w.key && !KEY_RE.test(w.key))
    return t('vmwin.bad_key', 'A product key is five groups of five letters and digits.');
  return '';
}

/** What the create request carries for it, or null when it is off. */
export function winSetupPayload(w) {
  if (!w?.on) return null;
  const out = {
    user: w.user,
    password: w.password,
    edition: w.edition,
    language: w.language,
    region: w.region,
    keyboard: w.keyboard,
  };
  if (w.key) out.product_key = w.key;
  return out;
}
