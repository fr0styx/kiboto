/**
 * One short gesture between long rests. No polling, frame loop or network activity.
 * Normal telemetry arrives often, so an unchanged state must not restart the wait.
 */
import { onReducedMotionChange, prefersReducedMotion } from '../motion.js';

/** @param {HTMLElement} button */
export function bindIdleGestures(button) {
  const doc = button.ownerDocument;
  const root = doc.documentElement;
  const gestures = ['peek-left', 'tilt-right', 'bob', 'peek-right', 'tilt-left'];
  let index = 0;
  let hovering = false;
  let last = '';
  let first = true;
  let timer;

  function allowedState() {
    if (
      !button.isConnected ||
      button.hidden ||
      doc.hidden ||
      hovering ||
      doc.activeElement === button ||
      prefersReducedMotion() ||
      root.matches('.is-desktop-locked, .auth-required') ||
      doc.body.matches('.desktop-locked, .lcd-direct, .phone-shell') ||
      button.dataset.alert === '1' ||
      button.classList.contains('is-tapped')
    )
      return '';
    const state = button.dataset.state;
    return state === 'idle' || state === 'standby' ? state : '';
  }

  function rest() {
    delete button.dataset.gesture;
    if (!last) return;
    const quiet = doc.body.dataset.performanceMode === 'eco' || last === 'standby';
    const delay = first ? 4500 + Math.random() * 2900 : (quiet ? 26000 : 10500) + Math.random() * 9500;
    timer = setTimeout(() => {
      if (allowedState() !== last) {
        sync();
        return;
      }
      first = false;
      button.dataset.gesture = last === 'standby' ? 'nod' : gestures[index++ % gestures.length];
      timer = setTimeout(rest, 2100);
    }, delay);
  }

  function sync() {
    const next = allowedState();
    if (next === last) return;
    clearTimeout(timer);
    last = next;
    rest();
  }
  const enter = () => {
    hovering = true;
    sync();
  };
  const leave = () => {
    hovering = false;
    sync();
  };
  const observer = new MutationObserver(sync);
  observer.observe(button, { attributes: true, attributeFilter: ['class', 'hidden', 'data-state', 'data-alert'] });
  observer.observe(root, { attributes: true, attributeFilter: ['class'] });
  observer.observe(doc.body, { attributes: true, attributeFilter: ['class', 'data-performance-mode'] });
  const off = onReducedMotionChange(sync);
  doc.addEventListener('visibilitychange', sync);
  button.addEventListener('pointerenter', enter);
  button.addEventListener('pointerleave', leave);
  button.addEventListener('focus', sync);
  button.addEventListener('blur', sync);
  sync();
  return () => {
    observer.disconnect();
    off();
    doc.removeEventListener('visibilitychange', sync);
    button.removeEventListener('pointerenter', enter);
    button.removeEventListener('pointerleave', leave);
    button.removeEventListener('focus', sync);
    button.removeEventListener('blur', sync);
    clearTimeout(timer);
    delete button.dataset.gesture;
  };
}
