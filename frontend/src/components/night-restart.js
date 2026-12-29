/**
 * Settings › Updates on Kiboto OS: the card "Restart to finish" when an update waits for a restart, with
 * "Tonight at 03:00" beside "Restart now", and the setting that plans the night by itself (off by default).
 * What the card says comes from GET /api/system/night-restart (`phase`); the server decides, this only words
 * it. Its words are a part of their own (frontend/scripts/locale-parts.mjs "nightrs").
 */
import '../styles/night-restart.css';
import { api } from '../api.js';
import { formatDate } from '../format.js';
import { html, raw } from '../html.js';
import { iconHtml } from '../icons.js';
import { getLanguage, loadTexts, t } from '../i18n.js';
import { askRestart, restartHere } from './management/power-switch.js';
import { heldText, lastNightText, machineKind, neverText, sentences, waitingText } from './night-restart-why.js';

await loadTexts('nightrs');

const PATH = '/api/system/night-restart';

/** "Tuesday 29 December", from the server's "2026-12-29": the machine's own day, never moved by the browser's zone. */
function day(night) {
  const [y, m, d] = String(night).split('-').map(Number);
  const said = formatDate(new Date(y, m - 1, d), { weekday: 'long', day: 'numeric', month: 'long' });
  const lang = getLanguage(); // French and Spanish write a weekday small, and here it begins a sentence
  return said.charAt(0).toLocaleUpperCase(lang) + said.slice(1) + (lang === 'zh' ? '。' : '.');
}

/** What waits, in words: the kernel by name, else Debian's updates. */
const waits = (v) =>
  (v.what || []).some((name) => name.startsWith('linux-image'))
    ? t('nrs.kernel', 'A new Linux kernel is waiting. Everything keeps working until then.')
    : t('nrs.packages', 'Updates are waiting for a restart. Everything keeps working until then.');

/** The machines, as the note beside the buttons. */
export function machinesNote(v) {
  const n = v.machines;
  if (!n) return '';
  const kind = machineKind(n, v.light);
  return v.saved
    ? t('nrs.saved', '{n, plural, one {# {kind} is saved first} other {# {kind} are saved first}}', { n, kind })
    : t('nrs.down', '{n, plural, one {# {kind} shuts down first} other {# {kind} shut down first}}', { n, kind });
}

/** The same as a sentence, in what is planned. */
function machinesLine(v) {
  const n = v.machines;
  if (!n) return '';
  const kind = machineKind(n, v.light);
  return v.saved
    ? t(
        'nrs.saved_line',
        '{n, plural, one {# {kind} is saved first and goes on afterwards.} other {# {kind} are saved first and go on afterwards.}}',
        { n, kind }
      )
    : t(
        'nrs.down_line',
        '{n, plural, one {# {kind} shuts down first and starts again afterwards.} other {# {kind} shut down first and start again afterwards.}}',
        { n, kind }
      );
}

/** What it cannot wait for, where files can come in that way. */
const unseenText = (v) =>
  v.unseen
    ? t('nrs.unseen', 'Copies that other computers make over NFS, SFTP or iSCSI are cut off: Kiboto can’t see them.')
    : '';

/** French has a space before it, one that never begins a line. */
const colon = () => ({ zh: '：', fr: '\u00a0:' })[getLanguage()] || ':';
const away = () => t('nrs.away', 'During the restart, files and apps are away for a few minutes.');

const TONIGHT = { act: 'tonight', icon: 'moon', main: true };
const NOW = { act: 'now', icon: 'refresh-cw', label: () => t('hset.restart_now', 'Restart now') };
const OFF = { act: 'off', label: () => t('nrs.dont', 'Don’t restart tonight') };
const tonight = (v) => ({
  ...TONIGHT,
  label: () => (v.tonight === false ? t('nrs.tomorrow', 'Tomorrow at 03:00') : t('nrs.tonight', 'Tonight at 03:00')),
});

/**
 * The card's title, text, state in a word and buttons, for one answer of the server.
 * @returns {{ state: string, warn: boolean, title: string, text: string[], note?: string,
 *   acts: { act: string, icon?: string, main?: boolean, label: () => string }[] }}
 */
export function cardOf(v) {
  const needed = { state: t('nrs.s_needed', 'Restart needed'), warn: true };
  const planned = { state: t('nrs.s_planned', 'Planned'), warn: false };
  switch (v.phase) {
    case 'planned': {
      const text = [
        day(v.night),
        v.last_night
          ? sentences(`${t('nrs.last_title', 'Did not restart last night')}${colon()}`, lastNightText(v.last_night))
          : '',
        v.by === 'kiboto' ? t('nrs.by_itself', 'Planned by Kiboto, because an update needs it.') : '',
        machinesLine(v),
        away(),
        v.by === 'kiboto'
          ? ''
          : t(
              'nrs.waits_for_work',
              'If a backup, a copy or a drive check is still running, Kiboto waits for it until 05:00.'
            ),
        unseenText(v),
      ];
      return v.tonight === false
        ? {
            ...planned,
            title: t('nrs.t_tomorrow', 'Restarts tomorrow at 03:00'),
            text,
            acts: [{ ...OFF, label: () => t('nrs.call_off', 'Call it off') }, NOW],
          }
        : { ...planned, title: t('nrs.t_tonight', 'Restarts tonight at 03:00'), text, acts: [OFF, NOW] };
    }
    case 'waiting':
      return {
        state: t('nrs.s_since', 'Since 03:00'),
        warn: false,
        title: t('nrs.t_waiting', 'Waiting to restart'),
        text: [waitingText(v.why)],
        acts: [OFF],
      };
    case 'power':
      return {
        ...planned,
        title: t('nrs.t_power', 'Finishes tonight by itself'),
        text: [
          t(
            'nrs.power',
            'This machine switches off at {off} and starts again at {on}, as your power schedule says. That finishes the updates too.',
            { off: v.power?.off_at, on: v.power?.wake_at }
          ),
        ],
        acts: [NOW],
      };
    case 'called_off':
      return {
        ...needed,
        title: t('nrs.t_called_off', 'No restart tonight'),
        text: [
          t(
            'nrs.called_off',
            'It was called off. Kiboto plans it again for tomorrow night, because “Restart when an update needs it” is on.'
          ),
        ],
        acts: [
          v.tonight === false
            ? tonight(v)
            : { ...TONIGHT, label: () => t('nrs.after_all', 'Tonight at 03:00 after all') },
          NOW,
        ],
        note: machinesNote(v),
      };
    case 'never':
      return {
        ...needed,
        title: t('nrs.t_needed', 'Restart to finish'),
        text: [waits(v), neverText(v.why)],
        acts: [{ ...NOW, main: true }],
        note: machinesNote(v),
      };
    case 'offer':
      return {
        ...needed,
        title: v.last_night
          ? t('nrs.last_title', 'Did not restart last night')
          : t('nrs.t_needed', 'Restart to finish'),
        // after a night it did not come to, why not matters more than what waits
        text: [v.last_night ? lastNightText(v.last_night) : waits(v), heldText(v), away()],
        acts: [tonight(v), NOW],
        note: machinesNote(v),
      };
    default: // the night could not be asked about: the restart itself is still offered
      return {
        ...needed,
        title: t('nrs.t_needed', 'Restart to finish'),
        text: [waits(v)],
        acts: [{ ...NOW, main: true }],
      };
  }
}

export { lastNightText, neverText, waitingText };

const button = ({ act, icon, label, main }) =>
  html`<button type="button" class="btn-pill-toggle${main ? ' is-primary' : ''}" data-nrs="${act}">
    ${icon ? raw(iconHtml(icon)) : ''}<span>${label()}</span>
  </button>`;

function cardHtml(v, may, busy) {
  const c = cardOf(v);
  const acts = busy ? c.acts.filter((a) => a.act !== 'now') : c.acts; // a restart now is refused meanwhile
  const text = sentences(...c.text);
  return html`<div class="nrs-top">
      <div class="nrs-words">
        <h3 class="nrs-title" id="nrs-title" tabindex="-1">${c.title}</h3>
        <p class="nrs-text" aria-live="polite">${text}</p>
      </div>
      <span class="nrs-state">${c.state}</span>
    </div>
    ${
      may
        ? html`<div class="nrs-acts">${acts.map(button)}${c.note ? html`<span class="nrs-note">${c.note}</span>` : ''}</div>`
        : ''
    }
    <div class="fw-error" role="alert" hidden></div>`;
}

function rowHtml(v) {
  return html`<div class="upd-daily nrs-row">
      <span class="upd-daily-text">
        <label class="upd-daily-name" for="nrs-auto">${t('nrs.auto', 'Restart when an update needs it')}</label>
        <span class="ab-xs-muted" id="nrs-auto-note">${sentences(
          v.auto_never
            ? v.tpm
              ? t('nrs.auto_may', 'Not on this machine: it may ask for a passphrase when it starts.')
              : t('nrs.auto_cannot', 'Not on this machine: it asks for its passphrase when it starts.')
            : t(
                'nrs.auto_note',
                'At 03:00, and the bell says so beforehand. It waits for backups, copies and drive checks, and shuts virtual and light machines down first.'
              ),
          v.auto_never || v.phase === 'planned' ? '' : unseenText(v)
        )}</span>
      </span>
      <input type="checkbox" class="sth-switch" role="switch" id="nrs-auto" aria-describedby="nrs-auto-note" ${v.auto ? 'checked' : ''} ${v.auto_never && !v.auto ? 'disabled' : ''} />
    </div>
    <div class="fw-error" role="alert" hidden></div>`;
}

/** @type {{ card: HTMLElement | null, row: HTMLElement | null, st: any } | null} the page as it is open now */
let _open = null;
// planned or called off somewhere else, the bell or Security: an open page says it too
const CHANGED = 'kiboto:night-restart';
document.addEventListener(CHANGED, (e) => {
  if (/** @type {CustomEvent} */ (e).detail === PATH) return; // chosen here, and drawn already
  if (_open?.card?.isConnected) void renderNightRestart(_open, _open.st);
});

/**
 * Draws the card and the setting's row.
 * @param {{ card: HTMLElement | null, row: HTMLElement | null }} places
 * @param {{ restart_needed?: boolean, busy?: boolean }} st what the Kernel part knows: whether a restart is
 *   needed, and whether something installs now (a restart is refused then, so none is offered)
 * @param {any} shown an answer already here
 */
export async function renderNightRestart({ card, row }, st, shown = null) {
  const here = await restartHere();
  let v = shown;
  if (!v) {
    try {
      v = await api.get(PATH);
    } catch {
      v = null;
    }
  }
  _open = { card, row, st };
  const draw = (/** @type {any} */ next) => renderNightRestart({ card, row }, st, next);
  /** Sends a choice. A refusal is said where it was made, over the state as it is now: that says why. */
  const send = async (/** @type {HTMLElement} */ place, control, ask) => {
    control.disabled = true;
    try {
      await draw(await ask());
      document.dispatchEvent(new CustomEvent(CHANGED, { detail: PATH })); // Security may be open beside this
      return true;
    } catch (e) {
      const which = control.id ? `#${control.id}` : `[data-nrs="${control.dataset.nrs}"]`;
      const now = await api.get(PATH).catch(() => null);
      if (now) await draw(now);
      else control.disabled = false;
      const said = /** @type {HTMLElement | null} */ (place.querySelector('.fw-error'));
      if (said) {
        said.textContent = e instanceof Error ? e.message : String(e);
        said.hidden = false;
      }
      const to = place.querySelector(`${which}:not(:disabled)`) || place.querySelector('#nrs-title');
      /** @type {HTMLElement | null} */ (to)?.focus();
      return false;
    }
  };
  if (row) {
    row.hidden = !v || !here;
    row.innerHTML = row.hidden ? '' : rowHtml(v);
    const sw = /** @type {HTMLInputElement | null} */ (row.querySelector('#nrs-auto'));
    sw?.addEventListener('change', async () => {
      const on = sw.checked;
      if (await send(row, sw, () => api.put(PATH, { auto: on }))) {
        // off where it cannot be turned on: the switch takes no focus any more
        const to = row.querySelector('input:not(:disabled)') || document.getElementById('hset-title');
        /** @type {HTMLElement | null} */ (to)?.focus();
      } else sw.checked = !on; // where the state could not be read again
    });
  }
  if (!card) return v;
  const needed = v ? v.needed : Boolean(st.restart_needed);
  // while something installs a restart is not offered, but one that is planned can still be called off
  const busy = Boolean(st.busy);
  card.hidden = !needed || (busy && !['planned', 'waiting'].includes(v?.phase));
  if (card.hidden) {
    card.innerHTML = '';
    return v;
  }
  const answer = v || { needed: true, what: [] };
  card.innerHTML = cardHtml(answer, Boolean(here), busy);
  card.classList.toggle('is-planned', !cardOf(answer).warn);
  card.querySelectorAll('[data-nrs]').forEach((el) => {
    const b = /** @type {HTMLButtonElement} */ (el);
    b.addEventListener('click', async () => {
      if (b.dataset.nrs === 'now') return void askRestart(here?.machines);
      const done = await send(card, b, () => api.post(PATH, { tonight: b.dataset.nrs === 'tonight' }));
      if (done) /** @type {HTMLElement | null} */ (card.querySelector('#nrs-title'))?.focus();
    });
  });
  return v;
}
