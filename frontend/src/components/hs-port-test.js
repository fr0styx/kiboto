/**
 * The phone test of this NAS's own remote access server (frontend/port-test/index.html, batch H2):
 * the router forwards TCP 443 and UDP 3478, and only a device outside the home can tell. Opened at
 * home (signed in, from the QR code of the setup window), the page learns the server's name; with
 * Wi-Fi off it opens https://<name>/health (an opaque answer is enough: a refused connection or a
 * bad certificate rejects) and asks the relay's STUN on UDP 3478 for the phone's own address (a
 * "srflx" candidate). The result is kept in this tab and sent to the NAS once Wi-Fi is back. No
 * outside service is asked. Its words are the setup window's part ("hsetup").
 */
import { auth, PAGE_KEY_HEADER } from '../api.js';
import { loadTexts, t } from '../i18n.js';

await loadTexts('hsetup');

const API = '/api/network/headscale/port-test';
const KEPT = 'kiboto_hs_port_test';
const HOME_MS = 3000; // a quick look whether the NAS is still reachable (Wi-Fi still on)
const HTTPS_MS = 10000;
const STUN_MS = 8000;
const SEND_EVERY_MS = 3000;
const SEND_TRIES = 200; // ten minutes to turn Wi-Fi back on

/** A call to the NAS with this browser's sign-in (cookie and page key). */
export function call(method, body = null, { fetchFn = globalThis.fetch, ms = HOME_MS } = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  const key = auth.getPageKey();
  return fetchFn(API, {
    method,
    credentials: 'same-origin',
    cache: 'no-store',
    signal: ctl.signal,
    headers: { 'Content-Type': 'application/json', ...(key ? { [PAGE_KEY_HEADER]: key } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  }).finally(() => clearTimeout(timer));
}

/** Whether https://<name>/health answers (TCP 443 forwarded and a certificate the phone trusts). */
export async function httpsWorks(name, { fetchFn = globalThis.fetch, ms = HTTPS_MS } = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  try {
    await fetchFn(`https://${name}/health`, { mode: 'no-cors', cache: 'no-store', signal: ctl.signal });
    return true;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/** Whether the relay's STUN on UDP 3478 told the phone its address (a server-reflexive candidate). */
export function stunWorks(name, port, { Peer = globalThis.RTCPeerConnection, ms = STUN_MS } = {}) {
  if (typeof Peer !== 'function') return Promise.resolve(false);
  return new Promise((resolve) => {
    const pc = new Peer({ iceServers: [{ urls: `stun:${name}:${port}` }] });
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try {
        pc.close();
      } catch {
        /* already closed */
      }
      resolve(ok);
    };
    const timer = setTimeout(() => finish(false), ms);
    pc.onicecandidate = (e) => {
      if (!e.candidate) return finish(false); // gathering ended without one
      const c = e.candidate;
      if (c.type === 'srflx' || / typ srflx /.test(String(c.candidate || ''))) finish(true);
    };
    pc.createDataChannel('kiboto');
    pc.createOffer()
      .then((offer) => pc.setLocalDescription(offer))
      .catch(() => finish(false));
  });
}

/** Whether the NAS still answers from here: then Wi-Fi is still on and the test would test home. */
export async function stillHome(opts = {}) {
  try {
    const r = await call('GET', null, opts);
    return r.ok;
  } catch {
    return false;
  }
}

/** The result kept in this tab until it reaches the NAS. */
export function kept(store = globalThis.sessionStorage) {
  try {
    const v = JSON.parse(store.getItem(KEPT) || 'null');
    return v && typeof v.https === 'boolean' && typeof v.stun === 'boolean' ? v : null;
  } catch {
    return null;
  }
}

function keep(result, store = globalThis.sessionStorage) {
  try {
    if (result) store.setItem(KEPT, JSON.stringify(result));
    else store.removeItem(KEPT);
  } catch {
    /* no session storage: sent now or never */
  }
}

/** Sends a kept result, again every few seconds until the NAS answers (Wi-Fi back on). */
export async function sendKept({
  store = globalThis.sessionStorage,
  tries = SEND_TRIES,
  every = SEND_EVERY_MS,
  ...opts
} = {}) {
  for (let i = 0; i < tries; i++) {
    const result = kept(store);
    if (!result) return true;
    try {
      const r = await call('POST', result, opts);
      if (r.ok) {
        keep(null, store);
        return true;
      }
    } catch {
      /* not home yet */
    }
    await new Promise((resolve) => setTimeout(resolve, every));
  }
  return false;
}

/** The words for a finished test. */
export function resultWords(r) {
  if (r.https && r.stun) return t('hsup.pt_both', 'Both work: the server and the relay answered over mobile data.');
  if (r.https)
    return t('hsup.pt_https', 'The server answered; the relay (UDP 3478) didn’t. Phones still connect, more slowly.');
  return t(
    'hsup.pt_none',
    'The server didn’t answer over mobile data. Check the forwarding of TCP 443 on your router.'
  );
}

const $ = (id) => /** @type {HTMLElement} */ (document.getElementById(id));

function say(text) {
  $('pt-note').textContent = text;
}

/** The page: learn the name at home, test without Wi-Fi, send when home again. */
export async function start() {
  document.title = t('hsup.pt_title', 'Phone test');
  $('pt-title').textContent = t('hsup.pt_title', 'Phone test');
  const button = /** @type {HTMLButtonElement} */ ($('pt-test'));
  button.textContent = t('hsup.pt_test', 'Run the test');
  if (kept()) {
    say(t('hsup.pt_send', 'Turn Wi-Fi back on: the result goes to the NAS as soon as it is reachable.'));
    if (await sendKept()) say(t('hsup.pt_sent', 'Sent. The setup window on the NAS shows the result.'));
    return;
  }
  let info;
  try {
    const r = await call('GET');
    if (r.status === 401 || r.status === 403) {
      say(
        t('hsup.pt_sign_in', 'Sign in to Kiboto on this phone first (as an administrator), then scan the code again.')
      );
      return;
    }
    info = await r.json();
  } catch {
    say(t('hsup.pt_no_nas', 'This phone can’t reach the NAS. Open this page at home, on Wi-Fi.'));
    return;
  }
  if (!info?.on || !info.hostname) {
    say(t('hsup.pt_off', 'The remote access server is not on. Start it in the setup window first.'));
    return;
  }
  say(t('hsup.pt_ready', 'Now turn Wi-Fi off on this phone, then tap Run the test.'));
  button.hidden = false;
  button.addEventListener('click', async () => {
    button.disabled = true;
    if (await stillHome()) {
      say(t('hsup.pt_wifi_on', 'Wi-Fi still reaches the NAS. Turn Wi-Fi off first, then tap Run the test again.'));
      button.disabled = false;
      return;
    }
    say(t('hsup.pt_testing', 'Testing over mobile data…'));
    const [https, stun] = await Promise.all([httpsWorks(info.hostname), stunWorks(info.hostname, info.ports.udp)]);
    keep({ https, stun });
    say(
      `${resultWords({ https, stun })} ${t('hsup.pt_send', 'Turn Wi-Fi back on: the result goes to the NAS as soon as it is reachable.')}`
    );
    if (await sendKept())
      say(
        `${resultWords({ https, stun })} ${t('hsup.pt_sent', 'Sent. The setup window on the NAS shows the result.')}`
      );
  });
}
