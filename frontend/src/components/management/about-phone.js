/**
 * System › About and name on a phone or a narrow tablet (design q04): the box with its name and one
 * wide "Change the name…", what to open next as rows, the facts as label and value on one line each,
 * then the file for support. The same elements as the desktop's page, moved, so nothing is read or
 * drawn twice and everything that page has is here; turning back to a wide screen puts them back.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';

const NARROW = '(max-width: 820px)';
/** How the server names a background job that is not doing its work ("stopped" is one that finished). */
const FAILED = ['crashed', 'stalled'];

/** The box as Kiboto's drawings show it: a face over four bays. A picture only: it says nothing. */
const boxSvg = () => html`<svg class="about-box" viewBox="0 0 340 310" aria-hidden="true">
  <path class="about-box-top" d="M46 8H294A40 40 0 0 1 334 48V166A8 8 0 0 1 326 174H14A8 8 0 0 1 6 166V48A40 40 0 0 1 46 8Z" />
  <path class="about-box-tray" d="M14 182H326A8 8 0 0 1 334 190V262A40 40 0 0 1 294 302H46A40 40 0 0 1 6 262V190A8 8 0 0 1 14 182Z" />
  <rect class="about-box-dark" x="42" y="38" width="256" height="106" rx="26" />
  <path class="about-box-eyes" d="M114 98q17-30 34 0M192 98q17-30 34 0" />
  ${[34, 104, 174, 244].map((x) => html`<rect class="about-box-dark" x="${x}" y="196" width="62" height="88" rx="7" />`)}
</svg>`;

/** Whether every part Kiboto cannot work without answers, and how many background jobs run; null when unread. */
export function runningWords(health) {
  if (!health || !health.status || health.status === 'starting') return null;
  const states = Object.values(health.daemons || {}).map((d) => d?.state);
  const jobs = states.filter((s) => s === 'running').length;
  // a job that crashed or hangs leaves the status "ok": that word is about the parts Kiboto cannot work without
  const ok = health.status === 'ok' && !(health.stalled || []).length && !states.some((s) => FAILED.includes(s));
  return {
    ok,
    title: ok ? t('aboutph.ok', 'Everything is running') : t('aboutph.bad', 'Something has stopped'),
    line: jobs
      ? t('aboutph.jobs', '{n, plural, one {# background job runs} other {# background jobs run}}', { n: jobs })
      : '',
  };
}

function rowsHtml() {
  return html`<nav class="about-rows sth-box" id="about-rows" aria-label="${t('setcv.more_here', 'More on this page')}">
    <button type="button" class="sth-link" id="about-running" data-open-page="settings/overview" hidden>
      <span class="sth-link-text"><strong></strong><span class="sth-muted"></span></span
      ><span class="sth-chev" aria-hidden="true"></span>
    </button>
  </nav>`;
}

/** Where each element sits on the desktop's page, kept the first time so it can go back there. */
const home = new WeakMap();
function put(el, into, first = false) {
  if (!el || !into) return;
  if (!home.has(el)) {
    const mark = document.createComment('');
    el.before(mark);
    home.set(el, mark);
  }
  if (first) into.prepend(el);
  else into.append(el);
}

/**
 * Lays the page out for the width it has now.
 * @param {Document} root
 * @param {boolean} narrow
 */
export function layOut(root, narrow) {
  const pane = root.getElementById('mgmt-pane-about');
  const card = pane?.querySelector('.about-id');
  const side = root.getElementById('about-side');
  if (!pane || !card || !side) return;
  const el = (id) => root.getElementById(id);
  const uptime = el('about-system-uptime')?.parentElement;
  const moved = [el('about-upd'), el('machine-card'), pane.querySelector('.about-links'), uptime];
  if (narrow) {
    if (!el('about-rows')) {
      card.querySelector('.ab-logo')?.insertAdjacentHTML('afterend', String(boxSvg()));
      card.querySelector('.ab-row')?.after(document.createRange().createContextualFragment(String(rowsHtml())));
    }
    const rows = el('about-rows');
    for (const part of moved.slice(0, 3)) put(part, rows);
    put(uptime, el('about-server-name')?.parentElement);
  } else {
    for (const part of moved) if (part && home.has(part)) home.get(part).after(part);
  }
  // each part a card of its own
  for (const part of card.children) if (part.id !== 'about-rows') part.classList.toggle('sth-box', narrow);
  pane.classList.toggle('about-narrow', narrow);
}

/** Draws the page for this screen, and again when the screen changes. */
export async function fitAbout(root = document) {
  const media = window.matchMedia?.(NARROW);
  const narrow = () => Boolean(media?.matches || root.body?.classList.contains('phone-shell'));
  layOut(root, narrow());
  const pane = root.getElementById('mgmt-pane-about');
  if (media && pane && !pane.dataset.fits) {
    pane.dataset.fits = '1';
    media.addEventListener?.('change', () => layOut(root, narrow()));
  }
  const row = root.getElementById('about-running');
  if (!row) return;
  // the public health answer; it comes as 503 when a part has failed, with the same words in it
  const words = runningWords(
    await fetch('/api/health', { cache: 'no-store', credentials: 'omit' })
      .then((r) => r.json())
      .catch(() => null)
  );
  row.hidden = !words;
  if (!words) return;
  row.classList.toggle('is-bad', !words.ok);
  const [title, line] = row.querySelectorAll('.sth-link-text > *');
  title.textContent = words.title;
  line.textContent = words.line;
  /** @type {HTMLElement} */ (line).hidden = !words.line;
}
