/**
 * ZFS added when it is first needed (ADR 0027). Kiboto OS installs without ZFS: btrfs is the
 * default pool, and ZFS (built for this machine's kernel, a few minutes) comes the first time
 * someone picks it for a new pool, imports a ZFS pool found on the drives, or gets ZFS pools back
 * with restored settings. Loaded only then (a lazy chunk): the note, the steps while it is added,
 * and the Secure Boot restart it may end with. Kiboto Companion: the host's ZFS, nothing to add.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

/** The steps the server reports, in their order. */
export const STEPS = ['lists', 'headers', 'build', 'tools', 'events', 'load', 'key', 'pools'];

const POLL_MS = 3000;
const POLLS = 1200; // an hour: the build is minutes, a slow mirror can make it more

/** What a step says. */
export function stepWords(step) {
  const words = {
    lists: t('zfsadd.step_lists', "Reading Debian's package lists"),
    headers: t('zfsadd.step_headers', 'Getting the files for this kernel'),
    build: t('zfsadd.step_build', 'Building ZFS for this kernel (this takes a few minutes)'),
    tools: t('zfsadd.step_tools', "Installing ZFS's tools"),
    events: t('zfsadd.step_events', "Installing ZFS's event daemon"),
    load: t('zfsadd.step_load', 'Loading ZFS'),
    key: t('zfsadd.step_key', "Asking the firmware to trust this machine's key (Secure Boot)"),
    pools: t('zfsadd.step_pools', 'Bringing back the ZFS pools Kiboto knows'),
  };
  return words[step] || '';
}

/** The plain note where ZFS is chosen and is not on the machine yet. */
export function noteText(st) {
  if (st?.state === 'adding') return t('zfsadd.adding', 'ZFS is being added now; it takes a few minutes.');
  if (st?.state === 'restart') return restartText();
  return t('zfsadd.note', 'ZFS is added first; it takes a few minutes.');
}

function restartText() {
  return t(
    'zfsadd.restart',
    'Secure Boot is on: restart the machine. At its own screen a blue key screen asks to enroll a key, with the code shown there. ZFS is ready after that.'
  );
}

/** Where things stand: null on an older server or without the right to see it (callers go on as before). */
export async function zfsStatus(drives = false) {
  try {
    return await api.get(drives ? '/api/storage/zfs?drives=1' : '/api/storage/zfs');
  } catch {
    return null;
  }
}

/** The steps done, the one running, and how it ended, as a list. */
export function progressHtml(st) {
  if (!st) return '';
  const done = (st.done_steps || []).filter((s) => STEPS.includes(s));
  const now = st.busy && STEPS.includes(st.step) ? st.step : '';
  const end =
    st.state === 'ready'
      ? t('zfsadd.ready', 'ZFS is ready.')
      : st.state === 'restart'
        ? restartText()
        : st.state === 'failed'
          ? t('zfsadd.failed', 'ZFS could not be added: {error}', { error: st.error || '' })
          : '';
  return html`<ul class="zfs-add-steps">
      ${done.map((s) => html`<li class="is-done"><span aria-hidden="true">✓</span> ${stepWords(s)}</li>`)}
      ${now ? html`<li class="is-now"><span aria-hidden="true">…</span> ${stepWords(now)}</li>` : ''}
    </ul>
    ${end ? html`<p class="zfs-add-end${st.state === 'failed' ? ' is-error' : ''}">${end}</p>` : ''}`;
}

/** A status box in `host` (made once): what is shown while ZFS is added. */
export function showIn(host, st) {
  if (!host) return null;
  let box = /** @type {HTMLElement | null} */ (host.querySelector('.zfs-add-box'));
  if (!box) {
    box = document.createElement('div');
    box.className = 'zfs-add-box';
    box.setAttribute('role', 'status');
    box.setAttribute('aria-live', 'polite');
    host.appendChild(box);
  }
  box.innerHTML = String(
    html`<p class="zfs-add-head">${st?.busy ? t('zfsadd.adding', 'ZFS is being added now; it takes a few minutes.') : ''}</p>
      ${progressHtml(st)}`
  );
  return box;
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Adds ZFS and follows its steps until it ends; `show` gets each state. Resolves the last state.
 * A refusal (an update running, not an administrator) throws, with the server's words.
 * @param {(st: any) => void} [show]
 * @param {(ms: number) => Promise<unknown>} [wait]
 */
export async function addZfs(show = () => {}, wait = pause) {
  let st = await api.post('/api/storage/zfs', {});
  show(st);
  for (let i = 0; i < POLLS && st && !['ready', 'restart', 'failed'].includes(st.state); i++) {
    await wait(POLL_MS);
    st = (await zfsStatus()) || st;
    show(st);
  }
  return st;
}

/**
 * ZFS there before what needs it goes on: true at once when it is (or on Companion, or an older
 * server that does not say); else added, with its steps in `show`. False when it ended without
 * ZFS loaded (a Secure Boot restart is due, or it failed: `show` has said which).
 * @param {(st: any) => void} [show]
 * @param {(ms: number) => Promise<unknown>} [wait]
 */
export async function ensureZfs(show = () => {}, wait = pause) {
  const st = await zfsStatus();
  if (!st || st.ready || st.managed !== true) return true; // Companion, or a server that does not say
  if (st.state === 'restart') {
    show(st);
    return false;
  }
  const end = await addZfs(show, wait);
  return Boolean(end?.ready);
}

/** The note under the file system choice of a new pool: shown only for ZFS while it is not here. */
export async function noteForChoice(select, note) {
  if (!select || !note) return;
  if (select.value !== 'zfs') {
    note.hidden = true;
    return;
  }
  const st = await zfsStatus();
  note.hidden = !st || Boolean(st.ready) || st.managed !== true || select.value !== 'zfs';
  if (!note.hidden) note.textContent = noteText(st);
}

/**
 * ZFS pools that wait for ZFS: those in Kiboto's list (restored settings) and, with `drives`, those
 * found on the drives by their type. Draws a note with "Add ZFS" in `host` when there are any;
 * `then` runs once ZFS is ready (to look again). Resolves whether a note was drawn.
 */
export async function drawWaiting(host, { drives = false, then = () => {} } = {}) {
  if (!host) return false;
  const st = await zfsStatus(drives);
  const waiting =
    st && st.managed === true && !st.ready ? [...(st.waiting || []), ...(st.members || []).map((m) => m.name)] : [];
  const names = [...new Set(waiting)];
  if (!names.length) {
    host.innerHTML = '';
    host.hidden = true;
    return false;
  }
  host.hidden = false;
  const busy = st.state === 'adding';
  const why = busy ? t('zfsadd.adding', 'ZFS is being added now; it takes a few minutes.') : '';
  host.innerHTML = String(html`<div class="zfs-add-wait">
      <p>
        ${t('zfsadd.waiting', 'These ZFS pools wait for ZFS, which is not on this machine yet: {pools}.', {
          pools: names.join(', '),
        })}
        ${st.state === 'restart' ? restartText() : noteText(st)}
      </p>
      ${
        st.state === 'restart'
          ? ''
          : html`<button type="button" class="btn-pill-toggle zfs-add-go" title="${why}" ${busy ? 'disabled' : ''}>
              ${t('zfsadd.add', 'Add ZFS')}
            </button>`
      }
    </div>`);
  host.querySelector('.zfs-add-go')?.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement} */ (e.currentTarget);
    btn.disabled = true;
    btn.title = t('zfsadd.adding', 'ZFS is being added now; it takes a few minutes.');
    try {
      if (await ensureZfs((s) => showIn(host, s))) await then();
    } catch (err) {
      showIn(host, { state: 'failed', error: err instanceof Error ? err.message : String(err) });
      btn.disabled = false;
      btn.title = '';
    }
  });
  return true;
}
