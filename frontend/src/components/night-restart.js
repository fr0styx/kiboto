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
import { loadTexts, t } from '../i18n.js';
import { askRestart, restartHere } from './management/power-switch.js';

await loadTexts('nightrs');

const PATH = '/api/system/night-restart';

/** "Tuesday 29 December", from the server's "2026-12-29": the machine's own day, never moved by the browser's zone. */
function day(night) {
  const [y, m, d] = String(night).split('-').map(Number);
  return formatDate(new Date(y, m - 1, d), { weekday: 'long', day: 'numeric', month: 'long' });
}

/** What waits, in words: the kernel by name, else Debian's updates. */
const waits = (v) =>
  (v.what || []).some((name) => name.startsWith('linux-image'))
    ? t('nrs.kernel', 'A new Linux kernel is waiting. Everything keeps working until then.')
    : t('nrs.packages', 'Updates are waiting for it. Everything keeps working until then.');

/** The machines, as the note beside the buttons. */
export function machinesNote(v) {
  const n = v.machines;
  if (!n) return '';
  return v.saved
    ? t('nrs.saved', '{n, plural, one {# machine is saved first} other {# machines are saved first}}', { n })
    : t('nrs.down', '{n, plural, one {# machine shuts down first} other {# machines shut down first}}', { n });
}

/** The same as a sentence, in what is planned. */
function machinesLine(v) {
  const n = v.machines;
  if (!n) return '';
  return v.saved
    ? t(
        'nrs.saved_line',
        '{n, plural, one {# machine is saved first and goes on afterwards.} other {# machines are saved first and go on afterwards.}}',
        { n }
      )
    : t(
        'nrs.down_line',
        '{n, plural, one {# machine shuts down first and starts again afterwards.} other {# machines shut down first and start again afterwards.}}',
        { n }
      );
}

/** Why this machine cannot do it by itself at night. */
export function neverText(why) {
  const name = why?.name || '';
  switch (why?.code) {
    case 'passphrase':
      return t(
        'nrs.no_passphrase',
        'This machine asks for its passphrase when it starts, so it can’t restart by itself at night.'
      );
    case 'pool':
      return t(
        'nrs.no_pool',
        'The pool “{name}” would stay locked after a restart until someone opens it, so it can’t be done at night.',
        { name }
      );
    case 'folder':
      return t(
        'nrs.no_folder',
        'The encrypted folder “{name}” is open now and would be locked after a restart, so it can’t be done at night.',
        { name }
      );
    case 'copy_next':
      return t(
        'nrs.no_copy_next',
        'Another copy of the system is chosen for the next start. Restart it yourself, so you see how it comes up.'
      );
    case 'copy_now':
      return t(
        'nrs.no_copy_now',
        'This start is from a copy of the system. Restart it yourself to go back to the current one.'
      );
    case 'zfs':
      return t('nrs.no_zfs', 'ZFS is not built for the new kernel yet, so it can’t be done at night.');
    case 'secure_boot':
      return t(
        'nrs.no_secure_boot',
        'The next start needs one step at this machine’s own screen (Secure Boot), so it can’t be done at night.'
      );
    case 'no_command':
      return t('nrs.no_command', 'Kiboto can’t restart this machine from here.');
    default:
      return t(
        'nrs.no_unsure',
        'Kiboto can’t tell whether the storage opens by itself after a restart, so it can’t be done at night.'
      );
  }
}

/** What it waits for between 03:00 and 05:00. */
export function waitingText(why) {
  const then = t('nrs.then', 'Kiboto restarts when that is done. If that is after 05:00, not tonight.');
  switch (why?.code) {
    case undefined:
      return t('nrs.soon', 'Nothing is in the way now. Kiboto restarts in a few minutes.');
    case 'job': {
      const name = why.title_id ? t(why.title_id, why.name, why.title_params || {}) : why.name;
      return `${t('nrs.w_job', '“{name}” is still running.', { name })} ${then}`;
    }
    case 'drive_check':
      return `${t('nrs.w_drive', 'A drive check is still running.')} ${then}`;
    case 'move':
      return `${t('nrs.w_move', 'Kiboto’s data is still being moved off the system disk.')} ${then}`;
    case 'kiboto':
      return `${t('nrs.w_kiboto', 'Kiboto is changing its own files.')} ${then}`;
    case 'debian':
      return `${t('nrs.w_debian', 'Updates from Debian are being installed.')} ${then}`;
    default:
      return t(
        'nrs.w_unread',
        'Kiboto can’t tell whether other work is running, so it waits. If that lasts until 05:00, not tonight.'
      );
  }
}

/** Why it did not come to it last night. */
export function lastNightText(why) {
  const name = why?.name || '';
  switch (why?.code) {
    case 'machine':
      return t(
        'nrs.l_machine',
        '{n, plural, one {The machine “{name}” did not shut down within a minute, so Kiboto left everything running.} other {The machine “{name}” did not shut down within # minutes, so Kiboto left everything running.}}',
        { name, n: why.minutes }
      );
    case 'refused':
      return t('nrs.l_refused', 'The system did not take the restart, so everything keeps running.');
    case 'missed':
      return t('nrs.l_missed', 'Kiboto was not running at 03:00.');
    case 'job': {
      const job = why.title_id ? t(why.title_id, why.name, why.title_params || {}) : why.name;
      return t('nrs.l_job', '“{name}” was still running at 05:00.', { name: job });
    }
    case 'drive_check':
    case 'move':
    case 'kiboto':
    case 'debian':
    case 'unread':
    case 'late':
      return t('nrs.l_work', 'Other work was still running at 05:00.');
    default:
      return t('nrs.l_cannot', 'It would not have started again without someone at the machine.');
  }
}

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
        `${day(v.night)}.`,
        v.last_night ? `${t('nrs.last_title', 'Did not restart last night')}: ${lastNightText(v.last_night)}` : '',
        v.by === 'kiboto' ? t('nrs.by_itself', 'Planned by Kiboto, because an update needs it.') : '',
        machinesLine(v),
        v.by === 'kiboto'
          ? ''
          : t(
              'nrs.waits_for_work',
              'If a backup, a copy or a drive check is still running, Kiboto waits for it until 05:00.'
            ),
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
            'You called it off. Kiboto plans it again for tomorrow night, because “Restart when an update needs it” is on.'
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
        text: [v.last_night ? lastNightText(v.last_night) : '', waits(v)],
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

const button = ({ act, icon, label, main }) =>
  html`<button type="button" class="btn-pill-toggle${main ? ' is-primary' : ''}" data-nrs="${act}">
    ${icon ? raw(iconHtml(icon)) : ''}<span>${label()}</span>
  </button>`;

function cardHtml(v, may) {
  const c = cardOf(v);
  const text = c.text.filter(Boolean).join(' ');
  return html`<div class="nrs-top">
      <div class="nrs-words">
        <h3 class="nrs-title" id="nrs-title" tabindex="-1">${c.title}</h3>
        <p class="nrs-text" aria-live="polite">${text}</p>
      </div>
      <span class="nrs-state">${c.state}</span>
    </div>
    ${
      may
        ? html`<div class="nrs-acts">${c.acts.map(button)}${c.note ? html`<span class="nrs-note">${c.note}</span>` : ''}</div>`
        : ''
    }
    <div class="fw-error" role="alert" hidden></div>`;
}

function rowHtml(v) {
  const cannot = v.auto_never && !v.auto;
  return html`<div class="upd-daily nrs-row">
      <span class="upd-daily-text">
        <label class="upd-daily-name" for="nrs-auto">${t('nrs.auto', 'Restart when an update needs it')}</label>
        <span class="ab-xs-muted" id="nrs-auto-note">${
          cannot
            ? t('nrs.auto_cannot', 'Not on this machine: it asks for its passphrase when it starts.')
            : t(
                'nrs.auto_note',
                'At 03:00, and the bell says so beforehand. It waits for backups, copies and drive checks, and shuts machines down first.'
              )
        }</span>
      </span>
      <input type="checkbox" class="sth-switch" role="switch" id="nrs-auto" aria-describedby="nrs-auto-note" ${v.auto ? 'checked' : ''} ${cannot ? 'disabled' : ''} />
    </div>
    <div class="fw-error" role="alert" hidden></div>`;
}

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
  const draw = (/** @type {any} */ next) => renderNightRestart({ card, row }, st, next);
  const send = async (/** @type {HTMLElement} */ place, control, ask) => {
    control.disabled = true;
    try {
      await draw(await ask());
      return true;
    } catch (e) {
      const said = /** @type {HTMLElement} */ (place.querySelector('.fw-error'));
      said.textContent = e instanceof Error ? e.message : String(e);
      said.hidden = false;
      control.disabled = false;
      return false;
    }
  };
  if (row) {
    row.hidden = !v || !here;
    row.innerHTML = row.hidden ? '' : rowHtml(v);
    const sw = /** @type {HTMLInputElement | null} */ (row.querySelector('#nrs-auto'));
    sw?.addEventListener('change', async () => {
      const on = sw.checked;
      if (await send(row, sw, () => api.put(PATH, { auto: on }))) row.querySelector('input')?.focus();
      else sw.checked = !on;
    });
  }
  if (!card) return v;
  const needed = v ? v.needed : Boolean(st.restart_needed);
  card.hidden = !needed || Boolean(st.busy);
  if (card.hidden) {
    card.innerHTML = '';
    return v;
  }
  const answer = v || { needed: true, what: [] };
  card.innerHTML = cardHtml(answer, Boolean(here));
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
