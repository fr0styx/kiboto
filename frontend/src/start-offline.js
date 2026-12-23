// "This Kiboto can't be reached" (later-sw): the page shown over the start page the browser kept, when
// Kiboto did not answer behind it (pwa.js hears it from the service worker). It says so plainly, tries
// again by itself every few seconds and when the device comes back online, and has Try again; as soon as
// Kiboto answers, the page loads fresh. Its words are a part of their own, which the kept start page
// brings in while online, so they are there when it is not.
import { t, loadTexts } from './i18n.js';
import './styles/start-offline.css';

await loadTexts('startkeep');

const ID = 'kb-unreachable';
export const AGAIN_MS = 5000;
const MARK =
  'M19 6H45A13 13 0 0 1 58 19V37.5A2.5 2.5 0 0 1 55.5 40H8.5A2.5 2.5 0 0 1 6 37.5V19A13 13 0 0 1 19 6ZM8.5 42.5H55.5A2.5 2.5 0 0 1 58 45V45A13 13 0 0 1 45 58H19A13 13 0 0 1 6 45V45A2.5 2.5 0 0 1 8.5 42.5ZM19 13H45A6.5 6.5 0 0 1 51.5 19.5V27A6.5 6.5 0 0 1 45 33.5H19A6.5 6.5 0 0 1 12.5 27V19.5A6.5 6.5 0 0 1 19 13ZM46.05 50.25A3.2 3.2 0 1 0 52.45 50.25A3.2 3.2 0 1 0 46.05 50.25ZM24.75 17.75A3.25 3.25 0 0 1 28 21V25.5A3.25 3.25 0 0 1 21.5 25.5V21A3.25 3.25 0 0 1 24.75 17.75ZM39.25 17.75A3.25 3.25 0 0 1 42.5 21V25.5A3.25 3.25 0 0 1 36 25.5V21A3.25 3.25 0 0 1 39.25 17.75Z';

/** Whether Kiboto answers now (its health, never from a cache). */
export async function answers(fetchFn = (u, o) => window.fetch(u, o)) {
  try {
    const res = await fetchFn('/api/health', { cache: 'no-store' });
    return Boolean(res && (res.status === 200 || res.status === 503));
  } catch {
    return false;
  }
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text) n.textContent = text;
  return n;
}

/**
 * Shows the page over everything (once), and loads Kiboto again as soon as it answers.
 * @returns {HTMLElement | null} the page, or null when it already shows
 */
export function showUnreachable(win = window, check = answers) {
  const doc = win.document;
  if (doc.getElementById(ID)) return null;
  const page = el('main', 'kb-unreach');
  page.id = ID;
  page.setAttribute('role', 'alert');
  page.setAttribute('aria-labelledby', `${ID}-title`);
  const mark = doc.createElementNS('http://www.w3.org/2000/svg', 'svg');
  mark.setAttribute('viewBox', '6 6 52 52');
  mark.setAttribute('aria-hidden', 'true');
  mark.classList.add('kb-unreach-mark');
  const path = doc.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('fill-rule', 'evenodd');
  path.setAttribute('d', MARK);
  mark.appendChild(path);
  const card = el('div', 'kb-unreach-card');
  const title = el('h1', 'kb-unreach-title', t('skp.title', 'This Kiboto can’t be reached'));
  title.id = `${ID}-title`;
  const body = el(
    'p',
    'kb-unreach-body',
    t(
      'skp.body',
      'Check that this device is on your home network, or connected through Tailscale. Kiboto opens by itself as soon as it answers.'
    )
  );
  const state = el('p', 'kb-unreach-state', t('skp.trying', 'Trying again every few seconds…'));
  state.setAttribute('role', 'status');
  const retry = el('button', 'btn-pill-toggle is-primary kb-unreach-retry', t('skp.retry', 'Try again'));
  /** @type {HTMLButtonElement} */ (retry).type = 'button';
  let busy = false;
  const again = async (manual = false) => {
    if (busy) return false;
    busy = true;
    if (manual) state.textContent = t('skp.checking', 'Checking…');
    const ok = await check();
    busy = false;
    if (ok) {
      win.location.reload();
      return true;
    }
    if (manual) state.textContent = t('skp.still', 'Still no answer. Kiboto keeps trying.');
    return false;
  };
  retry.addEventListener('click', () => again(true));
  card.append(mark, title, body, retry, state);
  page.appendChild(card);
  doc.body.appendChild(page);
  const timer = win.setInterval(() => again(), AGAIN_MS);
  win.addEventListener('online', () => again());
  win.addEventListener('kiboto:online', () => {
    win.clearInterval(timer);
    win.location.reload();
  });
  /** @type {HTMLElement} */ (retry).focus?.();
  return page;
}
