import './error-text.js';
/**
 * Passkeys in the browser (RES-3): turn the server's options into what navigator.credentials needs,
 * turn the answer back into JSON, and sign in with one. Browsers offer passkeys only on a secure page
 * with a name (https://<name>, or localhost), never on http://<an IP address>.
 */

import { ApiError } from './api.js';
import { t } from './i18n.js';

export { passkeysAvailable } from './passkeys-check.js';

/** base64url text → ArrayBuffer */
export function fromB64(text) {
  const s = String(text || '')
    .replace(/-/g, '+')
    .replace(/_/g, '/');
  const bin = atob(s + '==='.slice((s.length + 3) % 4));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

/** ArrayBuffer (or a view) → base64url text */
export function toB64(buf) {
  const bytes =
    buf instanceof ArrayBuffer ? new Uint8Array(buf) : new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
  let bin = '';
  for (let i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

const withIds = (list) => (list || []).map((c) => ({ ...c, id: fromB64(c.id) }));

/** The server's creation options ({publicKey: …}, base64url) as navigator.credentials.create wants them. */
export function creationOptions(publicKey) {
  return {
    ...publicKey,
    challenge: fromB64(publicKey.challenge),
    user: { ...publicKey.user, id: fromB64(publicKey.user.id) },
    excludeCredentials: withIds(publicKey.excludeCredentials),
  };
}

/** The server's request options as navigator.credentials.get wants them. */
export function requestOptions(publicKey) {
  const out = { ...publicKey, challenge: fromB64(publicKey.challenge) };
  if (publicKey.allowCredentials) out.allowCredentials = withIds(publicKey.allowCredentials);
  return out;
}

/** A PublicKeyCredential as the JSON the server reads (the browser's own toJSON when it has one). */
export function credentialJSON(cred) {
  if (typeof cred.toJSON === 'function') return cred.toJSON();
  const r = cred.response;
  const response = { clientDataJSON: toB64(r.clientDataJSON) };
  if (r.attestationObject) response.attestationObject = toB64(r.attestationObject);
  if (r.authenticatorData) response.authenticatorData = toB64(r.authenticatorData);
  if (r.signature) response.signature = toB64(r.signature);
  if (r.userHandle) response.userHandle = toB64(r.userHandle);
  return {
    id: cred.id,
    rawId: toB64(cred.rawId),
    type: cred.type,
    response,
    clientExtensionResults:
      typeof cred.getClientExtensionResults === 'function' ? cred.getClientExtensionResults() : {},
  };
}

async function postJSON(fetchImpl, url, body, signal) {
  const init = {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(body),
  };
  if (signal) init.signal = signal;
  const res = await fetchImpl(url, init);
  const data = await res.json().catch(() => ({}));
  // in the reader's language, as every other error (OS9-UI-6)
  if (!res.ok) throw Object.assign(ApiError.fromBody(res.status, data, res.statusText), { data, status: res.status });
  return data;
}

/** Tell the browser's passkey manager to drop a stale credential when the server returns 404. */
export function notifyUnknownPasskey(
  rpId,
  credentialId,
  pkc = typeof PublicKeyCredential !== 'undefined' ? PublicKeyCredential : null
) {
  const fn = /** @type {any} */ (pkc)?.signalUnknownCredential;
  if (!rpId || !credentialId || typeof fn !== 'function') return;
  try {
    Promise.resolve(fn.call(pkc, { rpId, credentialId })).catch(() => {});
  } catch {
    /* unsupported or blocked by browser */
  }
}

/** Checks whether Passkey Conditional UI (autofill-assisted sign-in) is available in this browser. */
export async function passkeyConditionalAvailable(
  pkc = typeof PublicKeyCredential !== 'undefined' ? PublicKeyCredential : null
) {
  if (typeof pkc?.isConditionalMediationAvailable !== 'function') return false;
  try {
    return Boolean(await pkc.isConditionalMediationAvailable());
  } catch {
    return false;
  }
}

async function finishPasskeyAssertion(fetchImpl, opts, cred, signal) {
  const rpId = opts?.options?.publicKey?.rpId || (typeof window !== 'undefined' ? window.location?.hostname : '');
  try {
    return await postJSON(
      fetchImpl,
      '/api/auth/passkey/login',
      { ticket: opts.ticket, credential: credentialJSON(cred) },
      signal
    );
  } catch (err) {
    const status = /** @type {any} */ (err)?.status;
    if (status === 404 && cred?.id) notifyUnknownPasskey(rpId, cred.id);
    throw err;
  }
}

/** Signs in with a passkey: alone, or with the token the password step gave (the second step).
 * Returns the sign-in answer (status ok, token, user), as /api/auth/login does. */
export async function passkeySignIn({
  mfaToken = '',
  rememberMe = true,
  fetchImpl = window.fetch.bind(window),
  credentials = navigator.credentials,
  signal = undefined,
} = {}) {
  const opts = await postJSON(
    fetchImpl,
    '/api/auth/passkey/login/options',
    {
      mfa_token: mfaToken,
      remember_me: rememberMe,
    },
    signal
  );
  const getOpts = { publicKey: requestOptions(opts.options.publicKey) };
  if (signal) getOpts.signal = signal;
  const cred = await credentials.get(getOpts);
  if (!cred) throw new Error(t('passkey.none_chosen', 'No passkey was chosen.'));
  return finishPasskeyAssertion(fetchImpl, opts, cred, signal);
}

/** Starts a non-modal Passkey Conditional UI request for username autofill; abort via signal before modal clicks. */
export async function passkeyConditionalSignIn({
  rememberMe = true,
  fetchImpl = window.fetch.bind(window),
  credentials = navigator.credentials,
  signal = undefined,
} = {}) {
  if (!(await passkeyConditionalAvailable())) return null;
  const opts = await postJSON(
    fetchImpl,
    '/api/auth/passkey/login/options',
    {
      mfa_token: '',
      remember_me: rememberMe,
    },
    signal
  );
  /** @type {CredentialRequestOptions} */
  const getOpts = { publicKey: requestOptions(opts.options.publicKey), mediation: 'conditional' };
  if (signal) getOpts.signal = signal;
  const cred = await credentials.get(getOpts);
  if (!cred) return null;
  return finishPasskeyAssertion(fetchImpl, opts, cred, signal);
}

/**
 * Makes a passkey for the signed-in person (api: the app's API client) and saves it under name.
 * reauth: their password, and the two-step code when it is on; the server asks for them again.
 */
export async function addPasskey(api, name, credentials = navigator.credentials, reauth = {}) {
  const opts = await api.post('/api/auth/passkeys/options', reauth);
  const cred = await credentials.create({ publicKey: creationOptions(opts.options.publicKey) });
  if (!cred) throw new Error(t('passkey.none_made', 'No passkey was made.'));
  return api.post('/api/auth/passkeys', { ticket: opts.ticket, credential: credentialJSON(cred), name });
}
