import { applyTranslations } from '../../i18n.js';

let _consoleDom = null;

/** Injects #console-modal-overlay markup from src/windows/console-window.html once on demand. */
export function ensureConsoleDom(onInjected = null) {
  if (document.getElementById('console-modal-overlay')) {
    onInjected?.();
    return Promise.resolve();
  }
  _consoleDom ||= import('../../windows/console-window.html?raw')
    .then(({ default: markup }) => {
      if (!document.getElementById('console-modal-overlay')) {
        const slot = document.getElementById('console-window-slot');
        if (slot) slot.insertAdjacentHTML('beforebegin', markup);
        else document.body.insertAdjacentHTML('beforeend', markup);
        slot?.remove();
      }
      applyTranslations(document.getElementById('console-modal-overlay') || document);
      onInjected?.();
    })
    .catch((err) => {
      _consoleDom = null;
      throw err;
    });
  return _consoleDom;
}
