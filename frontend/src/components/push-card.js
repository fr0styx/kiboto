/**
 * "Notifications on this device" (M1): subscribes this browser to the NAS's alerts.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { formatDate } from '../format.js';

export function pushSupport(win = window) {
  const nav = win.navigator;
  if (!nav || !('serviceWorker' in nav) || !('PushManager' in win) || !('Notification' in win)) {
    const ios = /iPhone|iPad/.test(nav ? nav.userAgent : '');
    return { ok: false, reason: ios ? 'ios-install' : 'unsupported' };
  }
  return { ok: true };
}

export function keyBytes(b64url) {
  const s = (b64url + '='.repeat((4 - (b64url.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/');
  return Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
}

/** A device as people know it, from the browser's user agent: "Chrome on Android". */
export function deviceName(ua) {
  const s = String(ua || '');
  const os = /Android/.test(s)
    ? 'Android'
    : /iPhone|iPad|iPod/.test(s)
      ? 'iOS'
      : /Windows/.test(s)
        ? 'Windows'
        : /Mac OS X|Macintosh/.test(s)
          ? 'macOS'
          : /CrOS/.test(s)
            ? 'ChromeOS'
            : /Linux/.test(s)
              ? 'Linux'
              : '';
  const browser = /Edg\//.test(s)
    ? 'Edge'
    : /OPR\/|Opera/.test(s)
      ? 'Opera'
      : /SamsungBrowser/.test(s)
        ? 'Samsung Internet'
        : /Firefox\/|FxiOS/.test(s)
          ? 'Firefox'
          : /Chrome\/|CriOS/.test(s)
            ? 'Chrome'
            : /Safari\//.test(s)
              ? 'Safari'
              : '';
  if (browser && os) return t('push.device_name', '{browser} on {os}', { browser, os });
  return browser || os || t('push.device_unknown', 'A browser');
}

/** The id the server gives a subscription (the first 16 hex digits of its endpoint's SHA-256). Web Crypto
 * is there only on a secure page, as push subscriptions are, so a page that has one can always work it out. */
export async function deviceIdOf(endpoint) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0'))
    .join('')
    .slice(0, 16);
}

/** What a device of the person gets now: pushes, nothing (paused), or (a kid's phone) nothing until an
 *  adult adds it; what waits for the app to check in is counted. */
export function deviceState(d, kid = false) {
  if (d.paused) return t('jobs.status_paused', 'Paused');
  if (kid && !d.linked_by) return t('push.kid_wait', 'Waiting for an adult to add it');
  const words = kid
    ? t('push.kid_added', 'Added by {name}: Calendar and shared folders', { name: d.linked_by })
    : t('push.gets', 'Gets pushes');
  return d.waiting ? `${words} · ${t('push.waiting', 'Waiting for the app: {n}', { n: d.waiting })}` : words;
}

/** Pauses a device, or lets it get pushes again. */
export async function setPaused(id, paused) {
  return api.put(`/api/push/devices/${encodeURIComponent(id)}`, { paused });
}

/** Your devices that get notifications, each with a way to pause them or stop them there (a lost phone,
 *  an old browser). */
export async function renderPushDevices(host, sub) {
  const devices = await api.get('/api/push/devices').catch(() => null);
  if (!Array.isArray(devices) || !devices.length) return;
  const mine = sub ? await deviceIdOf(sub.endpoint).catch(() => '') : '';
  const box = Object.assign(document.createElement('div'), { className: 'push-devices' });
  const head = Object.assign(document.createElement('div'), {
    className: 'kb-sub push-devices-head',
    textContent: t('push.devices_title', 'Your devices with notifications'),
  });
  const list = Object.assign(document.createElement('ul'), { className: 'push-device-list' });
  for (const d of devices) {
    const li = Object.assign(document.createElement('li'), { className: 'push-device' });
    const name = Object.assign(document.createElement('span'), { className: 'push-device-name' });
    name.textContent = deviceName(d.ua);
    const meta = Object.assign(document.createElement('span'), { className: 'kb-sub' });
    meta.textContent = t('push.since', 'Since {date}', { date: formatDate(Number(d.created) * 1000) });
    const kid = String(/** @type {any} */ (globalThis).kibotoUser?.role_id || '') === 'kid';
    const state = Object.assign(document.createElement('span'), {
      className: `push-device-state${d.paused || (kid && !d.linked_by) ? '' : ' is-on'}`,
      textContent: deviceState(d, kid),
    });
    const pause = Object.assign(document.createElement('button'), { type: 'button', className: 'ncx-sw push-pause' });
    pause.append(document.createElement('span'));
    pause.setAttribute('role', 'switch');
    pause.setAttribute('aria-checked', d.paused ? 'false' : 'true');
    pause.setAttribute('aria-label', `${t('push.gets', 'Gets pushes')}: ${name.textContent}`);
    pause.addEventListener('click', async () => {
      try {
        await setPaused(d.id, !d.paused);
      } catch (err) {
        showToast(err.message, 'error');
      }
      renderPushCard();
    });
    li.append(name);
    if (d.id === mine) {
      li.append(
        Object.assign(document.createElement('span'), {
          className: 'kb-tag kb-tag--ok',
          textContent: t('push.this_device', 'This device'),
        })
      );
    }
    li.append(meta, state, pause);
    const remove = Object.assign(document.createElement('button'), {
      type: 'button',
      className: 'btn-pill-toggle is-small',
      textContent: t('push.remove', 'Remove'),
    });
    remove.setAttribute('aria-label', `${t('push.remove', 'Remove')}: ${name.textContent}`);
    remove.addEventListener('click', async () => {
      try {
        if (d.id === mine) await disablePush();
        else await api.delete(`/api/push/devices/${encodeURIComponent(d.id)}`);
        showToast(t('push.removed', 'Notifications to that device are off.'), 'success');
      } catch (err) {
        showToast(err.message, 'error');
      }
      renderPushCard();
    });
    li.append(remove);
    list.append(li);
  }
  box.append(head, list);
  host.append(box);
}

async function currentSubscription() {
  const reg = await navigator.serviceWorker.ready;
  return reg.pushManager.getSubscription();
}

export async function enablePush() {
  const perm = await Notification.requestPermission();
  if (perm !== 'granted')
    throw new Error(t('push.denied', 'Notifications are blocked for this site in the browser settings.'));
  const { key } = await api.get('/api/push/vapid-public-key');
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
  await api.post('/api/push/subscribe', sub.toJSON());
}

export async function disablePush() {
  const sub = await currentSubscription();
  if (sub) {
    await api.post('/api/push/unsubscribe', { endpoint: sub.endpoint }).catch(() => {});
    await sub.unsubscribe();
  }
}

/** A phone, drawn like the Notification Center's other icons. */
function phoneIcon() {
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('class', 'push-ico');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const path = document.createElementNS(NS, 'path');
  path.setAttribute('d', 'M8 2h8a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z M11 18h2');
  svg.append(path);
  return svg;
}

export async function renderPushCard() {
  const host = document.getElementById('push-device-card');
  if (!host) return;
  const support = pushSupport();
  // the board's row (NotifSettings): a phone icon, the name and what it does; the buttons under the words
  const title = Object.assign(document.createElement('span'), {
    className: 'push-title',
    textContent: t('push.title', 'Notifications on this device'),
  });
  const desc = Object.assign(document.createElement('span'), { className: 'push-desc' });
  const words = Object.assign(document.createElement('span'), { className: 'push-words' });
  words.append(title, desc);
  const head = Object.assign(document.createElement('div'), { className: 'push-head' });
  head.append(phoneIcon(), words);
  host.replaceChildren(head);
  if (!support.ok) {
    desc.textContent =
      support.reason === 'ios-install'
        ? t(
            'push.ios',
            'On iPhone and iPad, add Kiboto to the home screen first (Share → Add to Home Screen), open it from there, then turn this on.'
          )
        : t('push.unsupported', 'This browser cannot receive notifications.');
    await renderPushDevices(host, null); // a lost phone can still be removed from here
    return;
  }
  desc.textContent = t(
    'push.desc',
    'Disk failures, ransomware alerts and other critical events appear on this phone or computer, even when Kiboto is closed.'
  );
  const sub = await currentSubscription().catch(() => null);
  const row = Object.assign(document.createElement('div'), { className: 'kb-row push-acts' });
  const toggle = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'btn-pill-toggle',
    textContent: sub ? t('push.turn_off', 'Turn off on this device') : t('push.turn_on', 'Turn on for this device'),
  });
  toggle.addEventListener('click', async () => {
    try {
      if (sub) await disablePush();
      else await enablePush();
      showToast(
        sub ? t('push.off', 'Notifications turned off on this device') : t('push.on', 'Notifications turned on'),
        'success'
      );
    } catch (err) {
      showToast(err.message, 'error');
    }
    renderPushCard();
  });
  row.append(toggle);
  if (sub) {
    const test = Object.assign(document.createElement('button'), {
      type: 'button',
      className: 'btn-pill-toggle',
      textContent: t('push.test', 'Send a test'),
    });
    test.addEventListener('click', async () => {
      try {
        await api.post('/api/push/test', {});
        showToast(t('push.test_sent', 'Test sent. It should appear in a few seconds.'), 'info');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
    row.append(test);
  }
  host.append(row);
  await renderPushDevices(host, sub);
}
