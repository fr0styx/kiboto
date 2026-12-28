/**
 * System › Date and time: this Kiboto's clock as the machine shows it, whether it is in step with the
 * internet, its time zone (server-zone.js), and on Kiboto OS setting the clock from the internet and
 * the time servers it asks. Everything here is what the machine reported: no clock without its time,
 * no distance from the internet's time where it is not known. A person's own clock is under You.
 */
import { api } from '../../api.js';
import { formatDate, formatNumber, formatTime } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { isOpen } from '../../poll-while-open.js';
import { serverSaid } from '../../server-text.js';
import { renderServerZone, zoneKnown } from './server-zone.js';

const MINUTE = 60000;
/** While the time service waits for its first answer, how often it is asked, and how many times that fast. */
const WAITING = 5000;
const WAITS = 24;
/** A new reading this near the clock on the page is the answer's own travel time, not another time. */
const SAME = 1500;

/** The page's last drawing ends when it is opened again: one clock runs, not two. */
let _stop = () => {};

/**
 * How far this device's clock is from the machine's, from the time in the machine's own answer; null
 * when the answer has none, so nothing is shown in place of the machine's time. (The Date header is
 * not used: a proxy in front of Kiboto may write its own.)
 */
export function skewOf(answer, received = Date.now()) {
  const at = Number(answer?.now_ms);
  return Number.isFinite(at) && at > 0 ? at - received : null;
}

/** Whether the time service was told to set the clock and has had no answer yet. */
const waiting = (clock) => Boolean(clock?.managed && clock.can && clock.automatic && !clock.in_step);

/** "4 ms" from what the time service says ("+4.123ms", "-812us", "+1.204s"); "" for anything else. */
export function gapWords(offset) {
  const m = /^[+-]?(\d+(?:\.\d+)?)(us|µs|μs|ms|s)$/.exec(String(offset || '').trim());
  if (!m) return '';
  const ms = Number(m[1]) * (m[2] === 's' ? 1000 : m[2] === 'ms' ? 1 : 0.001);
  if (ms < 1) return t('dt.under_ms', 'less than 1 ms');
  return ms < 1000 ? `${formatNumber(Math.round(ms))} ms` : `${formatNumber(Math.round(ms / 100) / 10)} s`;
}

/** The line beside the clock: its words, and "ok" or "warn" for how they are drawn. */
export function stepLine(clock) {
  if (!clock) return { text: '', tone: '' };
  if (!clock.managed) return { text: t('dt.host_clock', 'The machine Kiboto runs on keeps this clock.'), tone: '' };
  if (!clock.can) return { text: t('machine.clock_cannot', 'This machine has nothing that sets its clock.'), tone: '' };
  if (!clock.automatic)
    return { text: t('machine.clock_off', 'Off: the clock is not checked and can drift.'), tone: 'warn' };
  if (!clock.in_step) return { text: t('ntp.waiting', 'Waiting for first response from time server.'), tone: '' };
  const gap = gapWords(clock.offset);
  return {
    text: gap
      ? t('dt.in_step_by', 'In step with the internet, {gap} apart', { gap })
      : t('dt.in_step', 'In step with the internet'),
    tone: 'ok',
  };
}

/** Whose time servers are asked, and which one answers now. */
export function serverWords(clock) {
  const own = Array.isArray(clock.servers) ? clock.servers : [];
  const which = own.length ? own.join(', ') : t('dt.default_servers', 'The system’s own.');
  if (!clock.server || !clock.automatic || own.includes(clock.server)) return which;
  return `${which} ${t('dt.answers', '{server} answers.', { server: clock.server })}`;
}

function clockHtml(now, zone, line) {
  const at = { timeZone: zone };
  return html`${
    now
      ? html`<time class="dt-now" datetime="${now.toISOString()}">${formatTime(now, { ...at, hour: '2-digit', minute: '2-digit' })}</time>`
      : ''
  }
    <div class="dt-text">
      ${
        now
          ? html`<strong class="dt-day">${formatDate(now, { ...at, weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</strong>`
          : ''
      }
      ${line.text ? html`<span class="dt-step" id="dt-step" data-tone="${line.tone}">${line.text}</span>` : ''}
    </div>`;
}

function setHtml(clock) {
  return html`<div class="dt-row">
      <label class="dt-text" for="machine-clock-toggle">
        <span class="dt-name">${t('machine.clock', 'Set the clock from the internet')}</span>
        <span class="sth-muted" id="machine-clock-status">
          ${
            clock.can
              ? t('dt.drifts', 'Without it the clock drifts a few seconds a week.')
              : t('machine.clock_cannot', 'This machine has nothing that sets its clock.')
          }
        </span>
      </label>
      <input
        type="checkbox"
        role="switch"
        class="sth-switch"
        id="machine-clock-toggle"
        aria-describedby="machine-clock-status"
        ${clock.automatic ? 'checked' : ''}
        ${clock.can ? '' : 'disabled'}
      />
    </div>
    ${
      clock.can
        ? html`<div class="dt-row">
            <div class="dt-text">
              <span class="dt-name">${t('ntp.btn_label', 'Time servers')}</span>
              <span class="sth-muted" id="dt-servers">${serverWords(clock)}</span>
            </div>
            <button type="button" class="btn-pill-toggle" id="machine-ntp-btn">${t('setcv.change', 'Change…')}</button>
          </div>`
        : ''
    }
    <p class="ddns-error" data-machine-error role="alert" hidden></p>`;
}

/** How the clock stands: the time service's own reading, else This machine's shorter one. */
async function readClock() {
  const read = (url) => api.get(url).catch(() => null);
  const live = await read('/api/system/machine/ntp');
  if (live) return { clock: live, skew: skewOf(live) };
  const st = await read('/api/system/machine');
  return { clock: st ? { managed: Boolean(st.managed), ...st.clock } : null, skew: null };
}

/** Calls `wake` when the page can be seen again (its window was minimised, the browser showed another tab). */
function whenBack(page, doc, wake) {
  const seen = () => {
    if (!doc.hidden) wake();
  };
  doc.addEventListener('visibilitychange', seen);
  const watch =
    typeof IntersectionObserver === 'function'
      ? new IntersectionObserver((all) => all.some((e) => e.isIntersecting) && seen())
      : null;
  watch?.observe(page);
  return () => {
    doc.removeEventListener('visibilitychange', seen);
    watch?.disconnect();
  };
}

/** Draws the page; returns how the clock stands (null when the page is not there). */
export async function renderDateTime(doc = document) {
  _stop();
  const face = doc.getElementById('dt-clock');
  const mount = doc.getElementById('machine-clock-mount');
  const page = face?.parentElement;
  let zone = '';
  /** @type {any} */ let clock = null;
  /** @type {number | null} */ let skew = null;
  /** @type {any} */ let next; // the timer
  let resting = false; // the page is not shown: nothing is asked until it is again
  let ended = false;
  let asked = 0; // the newest question: an older answer that comes after it is not drawn
  let quick = 0; // how many times it was asked fast
  const draw = () => {
    if (!face?.isConnected) return;
    const now = skew === null || !zoneKnown(zone) ? null : new Date(Date.now() + skew);
    const line = stepLine(clock);
    face.hidden = !now && !line.text;
    face.innerHTML = String(clockHtml(now, zone, line));
  };
  const zoned = renderServerZone(doc, (z) => {
    zone = z;
    draw();
  });
  if (!face || !mount || !page) return zoned.then(() => null);
  const you = /** @type {HTMLElement | null} */ (doc.getElementById('dt-open-you'));
  if (you) you.onclick = () => /** @type {any} */ (window).openManagementSection?.('settings/you/language');
  const el = (id) => /** @type {any} */ (mount.querySelector(`#${id}`));

  /** Asks the machine; false when a newer question overtook this one, or nothing answered. */
  const read = async () => {
    const mine = ++asked;
    const got = await readClock();
    if (ended || mine !== asked || (!got.clock && clock)) return false; // no answer: what is shown stays
    clock = got.clock;
    if (skew === null || got.skew === null || Math.abs(got.skew - skew) > SAME) skew = got.skew;
    draw();
    return true;
  };
  /** The next look: on the machine's minute, sooner while the time service waits for its first answer. */
  const plan = () => {
    clearTimeout(next);
    if (ended) return;
    const soon = waiting(clock) && quick < WAITS;
    next = setTimeout(tick, soon ? WAITING : MINUTE - ((Date.now() + (skew || 0)) % MINUTE) + 50);
  };
  const tick = async () => {
    if (ended) return;
    resting = doc.hidden || !face.isConnected || !isOpen(page);
    if (resting) return;
    quick = waiting(clock) ? quick + 1 : 0;
    draw();
    if (await read()) {
      const sw = el('machine-clock-toggle');
      if (!sw === Boolean(clock?.managed)) rows();
      // the rows say what holds now; a switch in use is left alone
      else if (sw && !sw.disabled && doc.activeElement !== sw) sw.checked = Boolean(clock.automatic);
      const servers = el('dt-servers');
      if (servers) servers.textContent = serverWords(clock);
    }
    plan();
  };
  const again = async () => {
    clearTimeout(next);
    quick = 0;
    await read();
    if (ended) return;
    rows();
    plan();
  };
  const rows = () => {
    mount.hidden = !clock?.managed;
    mount.innerHTML = clock?.managed ? String(setHtml(clock)) : '';
    const sw = el('machine-clock-toggle');
    sw?.addEventListener('change', async () => {
      sw.disabled = true;
      asked++; // an answer on its way is from before this change
      try {
        await api.put('/api/system/machine', { clock_automatic: sw.checked });
      } catch (e) {
        sw.checked = !sw.checked;
        sw.disabled = false;
        if (e?.error === 'cancelled') return;
        const err = /** @type {HTMLElement} */ (mount.querySelector('[data-machine-error]'));
        err.textContent = serverSaid(
          e?.body,
          e?.message || t('machine.failed', 'The machine did not take the change.')
        );
        err.hidden = false;
        return;
      }
      clock = { ...clock, automatic: sw.checked, in_step: false }; // taken; the next answer says the rest
      await again();
      el('machine-clock-toggle')?.focus();
    });
    el('machine-ntp-btn')?.addEventListener('click', () =>
      import('./ntp-dialog.js').then((m) => m.openNtpDialog(again))
    );
  };
  const unwatch = whenBack(page, doc, () => {
    if (resting) tick();
  });
  _stop = () => {
    ended = true;
    clearTimeout(next);
    unwatch();
  };
  await Promise.all([zoned, again()]);
  return clock;
}
