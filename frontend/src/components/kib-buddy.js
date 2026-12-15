/**
 * Kib on the desktop: the Kiboto mark as a small character (the display with Kib's eyes, the
 * drive tray and the amber light, docs/BRAND.md) floats in a corner. It bobs, looks around,
 * blinks and now and then hops; pointed at, it perks up. A click opens Kib's own window, without
 * going through Settings. It sits above the desktop icons and below every window; phones have
 * their own launcher and do not show it, and with reduced motion it stays still.
 */
import { t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';

/** Opens Kib's window on its chat. */
export function openKib(win = /** @type {any} */ (window)) {
  win.openKibWindow?.('mgmt-pane-ai-chat');
}

/** Wires Kib's face, which index.html draws (so it is there in the first frame, instant refresh);
 *  returns the button, or null on a page without it. */
export function initKibBuddy(doc = document) {
  const btn = doc.getElementById('kib-buddy');
  if (!btn || btn.dataset.wired) return btn;
  btn.dataset.wired = '1';
  const label = t('ai.tab_chat', 'Ask Kib'); // an invitation: it opens the chat in the Kib window
  btn.setAttribute('aria-label', label);
  btn.title = label;
  /** @type {HTMLElement} */ (btn.querySelector('.kib-buddy-label')).textContent = label;
  btn.addEventListener('click', () => {
    btn.classList.remove('is-tapped');
    void btn.offsetWidth; // restart the hop on every click
    btn.classList.add('is-tapped');
    openKib(doc.defaultView);
  });
  btn.addEventListener('animationend', (e) => {
    if (/** @type {AnimationEvent} */ (e).animationName === 'kib-buddy-tap') btn.classList.remove('is-tapped');
  });
  // the person may put it away in Kib's settings (For me, Kib on the desktop, kibcv-a)
  const follow = (/** @type {any} */ u) => {
    if (!u) return; // until the account is read it stays as the last visit left it (boot-hints.js)
    btn.hidden = u.preferences?.kib?.buddy === false;
    KibotoEventBus.emit('boot:shown', { name: 'nokib', shown: btn.hidden });
  };
  follow(/** @type {any} */ (globalThis).kibotoUser);
  KibotoEventBus.on?.('session:user', follow);
  return btn;
}
