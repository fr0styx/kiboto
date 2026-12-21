/**
 * An app sent the person to Kiboto's sign-in for apps (sso-1) without a Kiboto session here: the
 * server keeps the app's sign-in and sends the browser to /?sso_return=<ticket>. Once the person is
 * signed in (now, or already), the browser goes back to /sso/authorize/resume, where the "Continue as"
 * page carries on. `signin=1`: the server found no session, so only a real sign-in goes on.
 */
import { auth } from './api.js';
import { KibotoEventBus } from './event-bus.js';

const TICKET = /^[A-Za-z0-9_-]{20,128}$/;

export function resumeUrl(ticket) {
  return `/sso/authorize/resume?ticket=${encodeURIComponent(ticket)}`;
}

export function initSsoReturn(win = window, bus = KibotoEventBus) {
  const params = new URLSearchParams(win.location.search);
  const ticket = params.get('sso_return') || '';
  if (!TICKET.test(ticket)) return false;
  const again = params.get('signin') === '1';
  params.delete('sso_return');
  params.delete('signin');
  const q = params.toString();
  win.history.replaceState(null, '', win.location.pathname + (q ? `?${q}` : '') + win.location.hash);
  const go = () => win.location.replace(resumeUrl(ticket));
  if (!again && auth.hasToken()) go();
  else bus.on('auth:login', go);
  return true;
}
