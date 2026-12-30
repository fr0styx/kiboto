/**
 * Delegated handlers that replace inline on*="" attributes, so the page works under a
 * Content-Security-Policy without 'unsafe-inline' scripts (FE-06).
 *
 *   data-action="click-target"  data-target="id"   click another element
 *   data-action="hide-target"   data-target="id"   hide an element
 *   data-action="open-recycle-bin"
 *   data-action="open-drive-health"
 *   data-action="open-drive-health-settings"  Drive health's own Settings
 *   data-action="open-app" data-app="photos"      open a dock app (dock/apps.js KNOWN_APPS)
 *   data-action="open-file-preview" data-path="…" data-name="…"
 *   data-action="deploy-compose-code" / "copy-code"  (inside .ai-chat-code-block)
 *   <img data-img-fallback="url">        swap to url once if loading fails
 *   <img data-img-fallback="hide">       hide on error
 *   <img data-img-fallback="hide-show-next[:display]">  hide, show the next sibling
 */
import { copyText } from './utils.js';
import { KibotoEventBus } from './event-bus.js';
import { signedUrl } from './signed-url.js';
const ACTIONS = {
  'click-target': (el) => document.getElementById(el.dataset.target)?.click(),
  'hide-target': (el) => {
    const t = document.getElementById(el.dataset.target);
    if (t) t.style.display = 'none';
  },
  'open-recycle-bin': () => window.openRecycleBin && window.openRecycleBin(),
  'open-drive-health': () => KibotoEventBus.emit('modal:smart:open', null),
  'open-drive-health-settings': () => KibotoEventBus.emit('modal:smart:open', { view: 'settings' }),
  'open-app': (el) => KibotoEventBus.emit('app:open', { id: el.dataset.app || '' }),
  'open-file-preview': (el) => {
    const path = el.dataset.path || '';
    const name = el.dataset.name || '';
    const rawPage = Number(el.dataset.page || 0);
    const page = Number.isFinite(rawPage) && rawPage > 0 ? Math.floor(rawPage) : null;
    KibotoEventBus.emit('open-file-preview', { path, name, page });
    return window.openFilePreviewModal && window.openFilePreviewModal(path, name, page ? { page } : null);
  },
  'deploy-compose-code': (el) => {
    const codeEl = el.closest('.ai-chat-code-block')?.querySelector('code');
    const code = codeEl?.innerText || codeEl?.textContent || '';
    if (code && window.deployComposeStackSnippet) window.deployComposeStackSnippet(code);
  },
  'copy-code': (el) => {
    const codeEl = el.closest('.ai-chat-code-block')?.querySelector('code');
    const code = codeEl?.innerText || codeEl?.textContent || '';
    const label = el.textContent;
    copyText(code).then(() => {
      el.textContent = '✓';
      setTimeout(() => {
        el.textContent = label;
      }, 1600);
    });
  },
};

function onClick(e) {
  const el = e.target.closest?.('[data-action]');
  if (!el || !ACTIONS[el.dataset.action]) return;
  ACTIONS[el.dataset.action](el, e);
}

// The one keyboard path for data-action elements that aren't buttons or links (UX-31): those
// get their click from the browser, and a11y.js leaves data-action elements to this handler.
const NATIVE = /^(BUTTON|A|INPUT|TEXTAREA|SELECT|SUMMARY)$/;

function onKey(e) {
  if (e.key !== 'Enter' && e.key !== ' ') return;
  const el = e.target.closest?.('[data-action]');
  if (!el || NATIVE.test(el.tagName) || !ACTIONS[el.dataset.action]) return;
  if (el !== e.target && NATIVE.test(e.target.tagName)) return; // typing in a field inside it
  e.preventDefault();
  ACTIONS[el.dataset.action](el, e);
}

function onImgError(e) {
  const img = e.target;
  if (!(img instanceof HTMLImageElement) || !img.dataset.imgFallback) return;
  const rule = img.dataset.imgFallback;
  if (rule === 'hide') {
    img.style.display = 'none';
  } else if (rule.startsWith('hide-show-next')) {
    img.style.display = 'none';
    if (img.nextElementSibling)
      /** @type {HTMLElement} */ (img.nextElementSibling).style.display = rule.split(':')[1] || 'inline';
  } else {
    delete img.dataset.imgFallback; // try the fallback once
    img.src = signedUrl(rule); // one of Kiboto's own addresses needs the page key's signature (ADR 0025)
  }
}

let _installed = false;
export function installDomActions(root = document) {
  if (_installed) return;
  _installed = true;
  root.addEventListener('click', onClick);
  root.addEventListener('keydown', onKey);
  root.addEventListener('error', onImgError, true); // error doesn't bubble; capture it
}

export const _actionsForTesting = ACTIONS;
