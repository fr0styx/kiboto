import { applyTranslations } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';

let _consoleMarkup = null;

/** Injects #console-modal-overlay markup from src/windows/console-window.html once on demand. */
export function ensureConsoleDom(onInjected = null) {
  if (document.getElementById('console-modal-overlay') && document.getElementById('screen')) {
    onInjected?.();
    return Promise.resolve();
  }
  _consoleMarkup ||= import('../../windows/console-window.html?raw').then(
    ({ default: markup }) => markup,
    (err) => {
      _consoleMarkup = null;
      throw err;
    }
  );
  return _consoleMarkup.then((markup) => {
    if (!document.getElementById('console-modal-overlay')) {
      const slot = document.getElementById('console-window-slot');
      if (slot) slot.insertAdjacentHTML('beforebegin', markup);
      else document.body.insertAdjacentHTML('beforeend', markup);
      slot?.remove();
      applyTranslations(document.getElementById('console-modal-overlay') || document);
      KibotoEventBus.emit('console:dom-ready');
    }
    onInjected?.();
  });
}
