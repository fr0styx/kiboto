/**
 * Calendar reminders (D2): the "Remind me" choices, the bell an item with a reminder shows, and the
 * line that says when none of the person's devices gets notifications. The server sends each
 * reminder to the item's owner alone (backend/services/calendar_reminders.py); `remind_minutes` is
 * minutes before the start, all-day items counting from 9:00 of their day.
 */
import { t } from '../i18n.js';
import { html } from '../html.js';
import { api } from '../api.js';
import { showToast } from '../toast.js';

/** The choices, in minutes before the start, as the server accepts them. */
export const REMIND_CHOICES = [0, 5, 15, 30, 60, 1440];

/** A reminder in words ("15 minutes before"); '' for none. */
export function remindLabel(minutes) {
  switch (minutes) {
    case 0:
      return t('calr.at_start', 'At the time');
    case 5:
      return t('calr.m5', '5 minutes before');
    case 15:
      return t('calr.m15', '15 minutes before');
    case 30:
      return t('calr.m30', '30 minutes before');
    case 60:
      return t('calr.h1', '1 hour before');
    case 1440:
      return t('calr.d1', '1 day before');
    default:
      return '';
  }
}

/** The select's options, "No reminder" first; `selected` is minutes or null. */
export function remindOptionsHtml(selected = null) {
  const none = html`<option value="" ${selected == null ? 'selected' : ''}>${t('calr.none', 'No reminder')}</option>`;
  const rest = REMIND_CHOICES.map(
    (m) => html`<option value="${m}" ${selected === m ? 'selected' : ''}>${remindLabel(m)}</option>`
  );
  return html`${none}${rest}`;
}

/** What a select's value sends: minutes, or null for none. */
export function remindValue(value) {
  if (value === '' || value == null) return null;
  const n = Number(value);
  return REMIND_CHOICES.includes(n) ? n : null;
}

/** The bell on an item with a reminder (dimmed when it was missed while Kiboto was off); '' without one. */
export function remindBellHtml(item) {
  const label = remindLabel(item?.remind_minutes);
  if (!label) return '';
  const missed = item.remind_state === 'missed';
  const tip = missed
    ? t('calr.missed', 'Reminder missed: Kiboto was off')
    : t('calr.bell', 'Reminder: {when}', { when: label });
  return html`<span class="cag-bell${missed ? ' is-missed' : ''}" role="img" title="${tip}" aria-label="${tip}"><svg class="ic" aria-hidden="true"><use href="#i-bell"/></svg></span>`;
}

/**
 * Under the editor: when none of the person's devices gets notifications, says so, with a button
 * that turns them on in this browser (the same steps as Settings → Notifications). Hidden otherwise,
 * and when the list cannot be read.
 * @param {HTMLElement | null} host
 */
export async function renderPushHint(host) {
  if (!host) return false;
  host.hidden = true;
  const devices = await api.get('/api/push/devices').catch(() => null);
  if (!Array.isArray(devices) || devices.length) return false;
  const push = await import('./push-card.js');
  const text = Object.assign(document.createElement('span'), {
    textContent: t(
      'calr.no_device',
      'Reminders reach your phones and browsers once notifications are on. No device has them yet.'
    ),
  });
  host.replaceChildren(text);
  if (push.pushSupport().ok) {
    const btn = Object.assign(document.createElement('button'), {
      type: 'button',
      className: 'btn-pill-toggle is-small',
      textContent: t('calr.turn_on', 'Turn on notifications on this device'),
    });
    btn.addEventListener('click', async () => {
      try {
        await push.enablePush();
        showToast(t('push.on', 'Notifications turned on'), 'success');
        host.hidden = true;
      } catch (err) {
        showToast(/** @type {Error} */ (err).message, 'error');
      }
    });
    host.append(btn);
  }
  host.hidden = false;
  return true;
}
