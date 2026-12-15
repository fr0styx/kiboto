/**
 * The front screen's parts the Front screen app added (frontcv-a), drawn into the screen when it needs
 * them: the clock page (page 4: the night's page, or one the household turned on), a dot only for each
 * page that turns, a warning held on the screen until someone has looked at it in Kiboto, and a dark
 * screen while it is off for being idle (frontcv-b). The
 * screen itself (?mode=lcd) and the app's live preview load this; the page never does.
 */
import { getLanguage } from '../i18n.js';
import '../styles/lcd-hold-lazy.css';

export const CLOCK_PAGE = 4;

/** The clock page's element, made once inside the screen's pages. */
function clockPage(doc) {
  let page = doc.getElementById(`lcd-page-${CLOCK_PAGE}`);
  if (page) return page;
  const vp = doc.getElementById('lcd-viewport');
  if (!vp) return null;
  page = doc.createElement('div');
  page.className = 'lcd-page lcd-clock-page';
  page.id = `lcd-page-${CLOCK_PAGE}`;
  page.dataset.pageIndex = String(CLOCK_PAGE);
  const time = doc.createElement('span');
  time.className = 'lcd-clock-time';
  const day = doc.createElement('span');
  day.className = 'lcd-clock-day';
  page.append(time, day);
  vp.append(page);
  return page;
}

/** The day under the big clock, in the person's language: "Sun 13 Dec". */
export function dayWords(now = new Date(), lang = getLanguage()) {
  try {
    return new Intl.DateTimeFormat(lang || undefined, { weekday: 'short', day: 'numeric', month: 'short' }).format(now);
  } catch {
    return now.toDateString();
  }
}

/** A dot for each page that turns, in the order it turns and numbered so, as the device draws them
 *  (lcd_pil._header): the clock page gets one when it turns (fpfix-a). */
export function drawDots(doc = document, pages = /** @type {number[] | null} */ (null)) {
  const box = doc.getElementById('lcd-page-dots');
  if (!box) return;
  if (pages) {
    pages.forEach((p, i) => {
      let dot = /** @type {HTMLElement | null} */ (box.querySelector(`.lcd-dot[data-page="${Number(p)}"]`));
      if (!dot) {
        dot = doc.createElement('span');
        dot.className = 'lcd-dot';
        dot.dataset.page = String(Number(p));
      }
      dot.textContent = String(i + 1);
      box.append(dot); // the order the pages turn in
    });
  }
  box.querySelectorAll('.lcd-dot').forEach((d) => {
    const dot = /** @type {HTMLElement} */ (d);
    dot.hidden = Boolean(pages) && !pages.includes(Number(dot.dataset.page));
  });
}

/** Draws what the stats' `lcd` part asks for (front_screen.py lcd_stats). */
export function drawHold(s, doc = document, now = new Date()) {
  const lcd = (s && s.lcd) || {};
  const pages = Array.isArray(lcd.pages) ? lcd.pages : null;
  const showClock = lcd.page === CLOCK_PAGE;
  const page = showClock || doc.getElementById(`lcd-page-${CLOCK_PAGE}`) ? clockPage(doc) : null;
  if (page) {
    if (showClock) doc.querySelectorAll('.lcd-page').forEach((p) => p.classList.toggle('active', p === page));
    else page.classList.remove('active');
    const header = doc.getElementById('clock'); // the header's clock follows the person's 12/24 hours
    /** @type {HTMLElement} */ (page.querySelector('.lcd-clock-time')).textContent =
      (header && header.textContent) || '';
    /** @type {HTMLElement} */ (page.querySelector('.lcd-clock-day')).textContent = dayWords(now);
  }
  const screen = doc.getElementById('screen');
  if (screen) {
    screen.classList.toggle('lcd-at-clock', showClock);
    screen.classList.toggle('lcd-asleep', Boolean(lcd.asleep)); // off while idle (frontcv-b): dark
  }
  drawDots(doc, pages);
  let note = doc.getElementById('lcd-held-warning');
  if (lcd.held === 'warning' && lcd.warning && screen) {
    if (!note) {
      note = doc.createElement('div');
      note.id = 'lcd-held-warning';
      note.className = 'lcd-held-warning';
      note.setAttribute('role', 'status');
      screen.append(note);
    }
    note.textContent = String(lcd.warning);
  } else note?.remove();
  if (screen) screen.classList.toggle('lcd-has-warning', Boolean(note && note.isConnected));
  return { clock: showClock, warning: Boolean(note && note.isConnected) };
}
