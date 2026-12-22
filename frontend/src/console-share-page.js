// The page a console share link opens (ADR 0016): no account, one machine's screen, nothing else.
// The token is read from the #fragment and sent once (the server answers with a cookie bound to
// this browser), then the fragment is cleared. Watching only is enforced by Kiboto's proxy; the
// screen here is only told not to send input, so nothing looks clickable that isn't.
import { formatTime } from './format.js';
import { initI18n, t } from './i18n.js';

const $ = (id) => /** @type {HTMLElement} */ (document.getElementById(id));

/** The link's token from the address, removed from it at once. */
export function takeToken(loc = window.location, hist = window.history) {
  const hash = String(loc.hash || '').replace(/^#/, '');
  if (hash) hist.replaceState(null, '', loc.pathname + loc.search);
  return /^zcs_[A-Za-z0-9_-]{20,120}$/.test(hash) ? hash : '';
}

/** What the server's refusal means for the person holding the link. */
export function refusalWords(why) {
  const words = {
    unknown: t('cshare.unknown', "This link isn't valid."),
    revoked: t('cshare.revoked', 'Sharing was stopped.'),
    expired: t('cshare.expired', 'This link has ended.'),
    other_device: t('cshare.other_device', 'This link is already open in another browser.'),
    outside: t('cshare.outside', 'Console links open only on the home network or the tailnet.'),
    pin_wrong: t('cshare.pin_wrong', "The PIN isn't right."),
    wait: t('cshare.wait', 'Too many tries. Wait a few minutes.'),
    no_cookie: t('cshare.no_cookie', 'Open the link you were given again.'),
    off: t('cshare.off', 'Console links are turned off on this Kiboto.'),
  };
  return words[why] || t('cshare.failed', "The screen couldn't be opened.");
}

function note(lines, withPin = false, onPin = null) {
  const box = $('cs-note');
  box.hidden = false;
  const card = document.createElement('div');
  card.className = 'card';
  for (const line of lines) {
    const p = document.createElement('p');
    p.textContent = line;
    card.appendChild(p);
  }
  if (withPin && onPin) {
    const form = document.createElement('form');
    const label = document.createElement('label');
    label.htmlFor = 'cs-pin';
    label.textContent = t('cshare.pin', 'PIN');
    const input = document.createElement('input');
    Object.assign(input, { id: 'cs-pin', inputMode: 'numeric', maxLength: 6, autocomplete: 'off' });
    const submit = document.createElement('button');
    submit.type = 'submit';
    submit.textContent = t('cshare.open', 'Open the screen');
    form.append(label, input, submit);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      onPin(input.value.trim());
    });
    card.appendChild(form);
  }
  box.replaceChildren(card);
  /** @type {HTMLElement | null} */ (box.querySelector('input, button'))?.focus();
}

async function post(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    referrerPolicy: 'same-origin', // the page says no-referrer; Kiboto's same-site check needs the Origin
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  let data = {};
  try {
    data = await res.json();
  } catch (_) {}
  return { ok: res.ok, status: res.status, data };
}

function showMode(info) {
  $('cs-title').textContent = info.vm_name || 'Kiboto';
  $('cs-mode').textContent =
    info.mode === 'control'
      ? t('cshare.mode_control', 'You can use this screen')
      : t('cshare.mode_view', 'Watching only');
  $('cs-left').textContent = t('cshare.until', 'Until {time}', { time: formatTime(Number(info.expires_at) * 1000) });
}

async function connect() {
  const res = await post('/console-share/ticket');
  if (!res.ok) {
    note([refusalWords(res.data.why)]);
    return;
  }
  showMode(res.data);
  const { default: RFB } = await import('@novnc/novnc');
  const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const rfb = new RFB($('cs-screen'), `${scheme}//${window.location.host}${res.data.ws_path}`, {
    wsProtocols: ['binary'],
    shared: true,
  });
  rfb.viewOnly = res.data.mode !== 'control';
  rfb.scaleViewport = true;
  rfb.resizeSession = false;
  rfb.addEventListener('connect', () => {
    $('cs-note').hidden = true;
  });
  rfb.addEventListener('disconnect', () => {
    note([t('cshare.closed', 'The screen closed.')]);
    const again = document.createElement('button');
    again.type = 'button';
    again.textContent = t('cshare.again', 'Open it again');
    again.addEventListener('click', () => connect());
    $('cs-note').querySelector('.card')?.appendChild(again);
  });
}

async function open(token, pin = '') {
  const res = await post('/console-share/open', { token, pin });
  if (res.ok) return connect();
  const why = res.data.why || '';
  if (why === 'pin_needed' || why === 'pin_wrong') {
    note(
      [why === 'pin_wrong' ? refusalWords(why) : t('cshare.pin_needed', 'Type the PIN you were given.')],
      true,
      (p) => open(token, p)
    );
    return undefined;
  }
  note([refusalWords(why)]);
  return undefined;
}

export async function start() {
  await initI18n({ full: true });
  document.documentElement.lang = document.documentElement.lang || 'en';
  const token = takeToken();
  note([t('cshare.opening', 'Opening the screen…')]);
  if (token) await open(token);
  else await connect(); // opened before in this browser: its cookie is the credential
}

if (typeof document !== 'undefined' && document.getElementById('cs-screen')) start();
