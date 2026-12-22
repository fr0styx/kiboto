/**
 * Kiboto OS: an app of your own that asks for full control of the machine (privileged, the Docker
 * socket, the host's processes, system folders…) is allowed only with an admin's password. The
 * server answers 409 "elevation_needs_password" with what the app asks for; this asks for the
 * password (and the code of the second sign-in step, when the account has one) in a danger dialog
 * and sends the request again with it. The root service checks the password itself.
 */
import { ApiError } from '../api.js';
import { t } from '../i18n.js';
import { serverSaid } from '../server-text.js';
import { showNetDialog, hideNetDialog } from './management/net-dialog.js';

// The dialog's look, fetched when this module loads, long before anyone is asked; loaded this way, its
// name stays out of the first page (many windows import this module)
import('../styles/elevation-password-lazy.css').catch(() => {});

const ID = 'elevation-password-overlay';
export const ELEVATION_REFUSAL = 'elevation_needs_password';

/** The error is the server asking for an admin's password. */
export function needsPassword(err) {
  return Boolean(err && /** @type {any} */ (err).error === ELEVATION_REFUSAL);
}

function close() {
  const overlay = document.getElementById(ID);
  if (!overlay) return;
  hideNetDialog(overlay);
  overlay.remove();
}

function field(labelText, input) {
  const label = document.createElement('label');
  label.className = 'cv-row-xs-strong';
  label.append(Object.assign(document.createElement('span'), { textContent: labelText }), input);
  return label;
}

/**
 * The danger dialog. `attempt(creds)` sends the request with the password; a wrong one keeps the
 * dialog open with the server's words. Resolves with attempt's answer, or null when cancelled.
 * @param {any} info the 409's body: app, reasons, code_needed, and admin_name_needed when the
 *   person is not an administrator (an administrator types their name and password on this screen)
 * @param {(creds: {current_password: string, mfa_code: string, admin_name?: string}) => Promise<any>} attempt
 * @param {{title?: string, body?: string, password?: string, allow?: string, serverBody?: boolean, primary?: boolean,
 *   remember?: {label: string, hint?: string, value: number, choices: {value: number, label: string}[]}} | null} [words]
 *   the dialog's own words for another question asked the same way (admin-password.js); serverBody:
 *   the server's own sentence explains what is asked; primary: the button is not a danger (opening
 *   something, not allowing full control); remember: a "Remember for" choice sent as remember_seconds
 */
export function askElevationPassword(info, attempt, words = null) {
  close();
  return new Promise((resolve, reject) => {
    const app = String(info?.app || '');
    const reasons = Array.isArray(info?.reasons) ? info.reasons.map(String).join(', ') : '';
    const overlay = document.createElement('div');
    overlay.id = ID;
    overlay.className = 'smart-modal-backdrop';
    overlay.setAttribute('role', 'alertdialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-labelledby', 'elevation-password-title');
    const win = document.createElement('div');
    win.className = 'smart-modal-window';
    const head = document.createElement('div');
    head.className = 'smart-modal-header';
    head.append(
      Object.assign(document.createElement('span'), {
        className: 'smart-modal-title',
        id: 'elevation-password-title',
        textContent: words?.title || t('elev.title', 'Allow full control?'),
      })
    );
    const body = document.createElement('div');
    body.className = 'smart-modal-body';
    const why = Object.assign(document.createElement('p'), {
      className: 'fw-why',
      textContent:
        words?.body ||
        ((words?.serverBody || info?.admin_name_needed) && serverSaid(info, String(info?.detail || ''))) ||
        t('elev.body', '{app} asks for full control of this machine: {reasons}. Only allow apps you trust.', {
          app,
          reasons,
        }),
    });
    const pw = Object.assign(document.createElement('input'), {
      id: 'elevation-password',
      type: 'password',
      autocomplete: 'current-password',
    });
    const code = Object.assign(document.createElement('input'), {
      id: 'elevation-code',
      type: 'text',
      inputMode: 'numeric',
      autocomplete: 'one-time-code',
    });
    const askName = Boolean(info?.admin_name_needed);
    const who = Object.assign(document.createElement('input'), {
      id: 'elevation-admin-name',
      type: 'text',
      autocomplete: 'off',
    });
    const error = Object.assign(document.createElement('p'), { className: 'fw-error', role: 'alert', hidden: true });
    const row = document.createElement('div');
    row.className = 'ddns-actions';
    const cancel = Object.assign(document.createElement('button'), {
      type: 'button',
      className: 'btn-pill-toggle',
      textContent: t('common.cancel', 'Cancel'),
    });
    const allow = Object.assign(document.createElement('button'), {
      type: 'button',
      id: 'elevation-allow',
      className: words?.primary ? 'btn-pill-toggle is-primary' : 'btn-pill-toggle is-danger',
      textContent: words?.allow || t('elev.allow', 'Allow'),
    });
    const remember = words?.remember ? rememberField(words.remember) : null;
    row.append(cancel, allow);
    const pwLabel = askName
      ? t('elev.admin_password', "The administrator's password")
      : words?.password || t('elev.password', "Your password (an admin's)");
    body.append(why);
    if (askName) body.append(field(t('elev.admin_name', "An administrator's user name"), who));
    body.append(field(pwLabel, pw));
    if (askName) body.append(field(t('elev.admin_code', 'Their second sign-in step code, if they have one'), code));
    else if (info?.code_needed) body.append(field(t('elev.code', 'Code of your second sign-in step'), code));
    if (remember) body.append(remember.label);
    body.append(error, row);
    win.append(head, body);
    overlay.append(win);
    document.body.append(overlay);
    const done = (value) => {
      close();
      resolve(value);
    };
    showNetDialog(overlay, () => done(null));
    cancel.onclick = () => done(null);
    // Enter, and the phone keyboard's Go key, allow as the button does (OS9-UI-23k)
    for (const input of [who, pw, code])
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !allow.disabled) {
          e.preventDefault();
          allow.click();
        }
      });
    allow.onclick = async () => {
      const missing = askName && !who.value.trim() ? who : !pw.value ? pw : null;
      if (missing) {
        error.textContent = missing === who ? t('elev.admin_name', "An administrator's user name") : pwLabel;
        error.hidden = false;
        missing.focus();
        return;
      }
      allow.disabled = true;
      /** @type {any} */
      const creds = { current_password: pw.value, mfa_code: code.value.trim() };
      if (remember) creds.remember_seconds = Number(remember.select.value);
      try {
        done(await attempt(askName ? { ...creds, admin_name: who.value.trim() } : creds));
      } catch (e) {
        allow.disabled = false;
        const err = /** @type {any} */ (e);
        if (err?.error === 'reauth_failed' || err?.error === 'reauth_needs_code' || err?.error === 'rate_limited') {
          error.textContent = serverSaid(err.body, err.message);
          error.hidden = false;
          pw.value = '';
          pw.focus();
          return;
        }
        close();
        reject(e);
      }
    };
  });
}

/** The "Remember for" choice under the password, with its hint. */
function rememberField(opts) {
  const select = Object.assign(document.createElement('select'), { id: 'elevation-remember' });
  for (const c of opts.choices) {
    const o = Object.assign(document.createElement('option'), { value: String(c.value), textContent: c.label });
    if (c.value === opts.value) o.selected = true;
    select.append(o);
  }
  const label = field(opts.label, select);
  if (opts.hint)
    label.append(Object.assign(document.createElement('span'), { className: 'elev-hint', textContent: opts.hint }));
  return { label, select };
}

/**
 * Sends `send({})`; when the server asks for an admin's password, asks for it and sends
 * `send({current_password, mfa_code})` again (with admin_name when the person is not an
 * administrator). Cancelling throws an ApiError 'cancelled'.
 * @param {(extra: {current_password?: string, mfa_code?: string, admin_name?: string}) => Promise<any>} send
 * @param {{title?: string, body?: string, password?: string, allow?: string, serverBody?: boolean} | null} [words]
 */
export async function withElevationPassword(send, words = null) {
  try {
    return await send({});
  } catch (e) {
    if (!needsPassword(e)) throw e;
    const got = await askElevationPassword(/** @type {any} */ (e).body || {}, (creds) => send(creds), words);
    if (got === null) throw new ApiError(t('common.cancel', 'Cancel'), { status: 409, error: 'cancelled' });
    return got;
  }
}

/**
 * The same for a request read as a fetch Response (a streamed install): sends `send({})`; when the
 * server answers 409 asking for an admin's password, asks for it and sends it again. Resolves
 * with the last Response, or null when cancelled.
 * @param {(extra: {current_password?: string, mfa_code?: string}) => Promise<Response>} send
 * @returns {Promise<Response | null>}
 */
export async function withElevationPasswordResponse(send) {
  const res = await send({});
  if (res.status !== 409) return res;
  const info = await (typeof res.clone === 'function' ? res.clone() : res).json().catch(() => ({}));
  if (!needsPassword(info)) return res;
  return askElevationPassword(info, async (creds) => {
    const again = await send(creds);
    if (again.status === 403 || again.status === 429) throw await ApiError.from(again); // the dialog stays open
    return again;
  });
}
