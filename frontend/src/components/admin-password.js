/**
 * Kiboto OS: making someone an administrator, adding one or setting another administrator's
 * password is recorded with the root service, which checks your own password itself. The server
 * answers 409 "admin_password_needed"; this asks for your password in the same dialog as allowing
 * an app full control, and sends the request again with it.
 */
import { ApiError, api } from '../api.js';
import { t } from '../i18n.js';
import { serverSaid } from '../server-text.js';
import { askElevationPassword } from './elevation-password.js';

export const ADMIN_PASSWORD_NEEDED = 'admin_password_needed';

/**
 * Sends `send({})` (a fetch Response); when the server asks for your own password, asks for it and
 * sends `send({current_password})` again. Resolves with the last Response, or null when cancelled.
 * @param {(extra: {current_password?: string}) => Promise<Response>} send
 * @returns {Promise<Response | null>}
 */
export async function withOwnPassword(send) {
  const res = await send({});
  if (res.status !== 409) return res;
  const info = await (typeof res.clone === 'function' ? res.clone() : res).json().catch(() => ({}));
  if (info?.error !== ADMIN_PASSWORD_NEEDED) return res;
  return askElevationPassword(
    { code_needed: false },
    async (creds) => {
      const typed = creds.current_password;
      const again = await send({ current_password: typed });
      if (again.status === 403) throw await ApiError.from(again); // a wrong password keeps the dialog open
      return again;
    },
    words(info)
  );
}

/** The dialog's words, with what the server said. */
function words(info) {
  return {
    title: t('adminpw.title', 'Confirm with your password'),
    body: serverSaid(info, info?.detail || ''),
    password: t('adminpw.password', 'Your password'),
    allow: t('adminpw.ok', 'Confirm'),
  };
}

/**
 * `api.post(url, body)`; when the server asks for your own password, asks for it in the same dialog
 * and posts again with it (a wrong one keeps the dialog open). The answer, or null when cancelled;
 * any other failure is thrown as api.post throws it.
 * @param {string} url
 * @param {Record<string, any>} [body]
 * @param {Record<string, any>} [options] api.post's own (e.g. {confirmed: true}), for both posts
 * @returns {Promise<any>}
 */
export async function postWithOwnPassword(url, body = {}, options = undefined) {
  const post = (/** @type {Record<string, any>} */ sent) =>
    options === undefined ? api.post(url, sent) : api.post(url, sent, options);
  try {
    return await post(body);
  } catch (e) {
    const err = /** @type {any} */ (e);
    if (err?.status !== 409 || err?.error !== ADMIN_PASSWORD_NEEDED) throw e;
    return askElevationPassword(
      { code_needed: false },
      (creds) => post({ ...body, current_password: creds.current_password }), // gitleaks:allow (the typed password field)
      words(err.body)
    );
  }
}
