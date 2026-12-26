/**
 * Media pools (mkt-v2), the screens: drives of any size, each with its own files, shown as one folder;
 * one drive (two from five drives for files on) keeps a SnapRAID safety copy that can rebuild any one
 * failed drive. Kiboto OS only. Loaded on demand from the new-pool sheet and from Settings › Storage.
 *
 * - The new-pool sheet's third choice: which drive keeps the safety copy, the file system of the drives
 *   for files (ext4 or XFS), the space and plain words on what is protected; then the usual typed name
 *   and password (the drives are erased).
 * - Storage's pool list shows each media pool, which opens only its own page (no erase or grow there).
 * - The pool's page: the protection line, Protect now, a held nightly sync with Look first and Sync
 *   anyway, the drives, a guide to replace a drive, and Remove pool (files kept: nothing is erased).
 */
import { api } from '../api.js';
import { clockTime, formatDateTime, formatNumber, formatPercent } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showDangerConfirm, showPromptToast, showToast } from '../toast.js';
import '../styles/media-pools-lazy.css'; // tokens only

const LIST = '/api/storage/media-pools';

await loadTexts('mediapool');
const POLL_MS = 5000;
const STALE_DAYS = 3; // a last safety copy older than this reads as a warning
const NAME = /^[A-Za-z][A-Za-z0-9_-]{0,31}$/;
const TWO_SAFETY_FROM = 5;

/** Drive-maker sizes (1 TB = 10^12 bytes), as on the drive's label: 12 TB, 1.5 TB, 500 GB. */
export function sizeText(bytes) {
  const gb = (Number(bytes) || 0) / 1e9;
  return gb >= 1000
    ? `${formatNumber(gb / 1000, { maximumFractionDigits: 1 })} TB`
    : `${formatNumber(Math.round(gb))} GB`;
}

const poolUrl = (name, part = '') => `${LIST}/${encodeURIComponent(name)}${part ? `/${part}` : ''}`;
const errorText = (e) => (e instanceof Error ? e.message : String(e || ''));

// --- the new-pool sheet ---------------------------------------------------------------------------------

/**
 * What the sheet says for the ticked drives: the space, which drive keeps the safety copy, and what is
 * wrong (the server checks it all again). `drives` is [{dev, size}], `safety` the chosen safety drives.
 * Returns {ok, lines, problem}.
 */
export function mediaPlan(drives, safety) {
  const list = (drives || []).filter((d) => d && d.dev);
  const keep = (safety || []).filter((dev) => list.some((d) => d.dev === dev));
  const data = list.filter((d) => !keep.includes(d.dev));
  if (!data.length || !keep.length)
    return {
      ok: false,
      lines: [],
      problem: t(
        'mpl.pick',
        'Choose at least two drives: one or more for files, and one as large as the largest of them for the safety copy.'
      ),
    };
  const largest = data.reduce((a, d) => (d.size > a.size ? d : a), data[0]);
  const small = keep.map((dev) => list.find((d) => d.dev === dev)).find((d) => d && d.size < largest.size);
  if (small)
    return {
      ok: false,
      lines: [],
      problem: t(
        'mpl.small',
        'The safety drive {drive} ({size}) is smaller than the largest drive for files ({largest}). Choose a safety drive at least as large.',
        { drive: small.dev, size: sizeText(small.size), largest: sizeText(largest.size) }
      ),
    };
  const space = data.reduce((n, d) => n + d.size, 0);
  return {
    ok: true,
    problem: '',
    lines: [
      t('mpl.space', 'These drives give about {space} for files. The safety drive holds no files of its own.', {
        space: sizeText(space),
      }),
    ],
  };
}

/** The sheet's media-pool part, put in once: the safety drive, the file system and the plain words. */
function addSheetParts(modal) {
  const sum = modal.querySelector('#create-pool-mixed-sum');
  if (!sum || modal.querySelector('#create-pool-media')) return;
  sum.insertAdjacentHTML(
    'afterend',
    html`<div class="mpl-sheet" id="create-pool-media" hidden>
      <div class="mpl-fields">
        <label class="mpl-field"
          ><span>${t('mpl.safety', 'Drive for the safety copy')}</span>
          <select id="create-pool-media-safety" class="tz-select-input"></select
        ></label>
        <label class="mpl-field" id="create-pool-media-safety2-box" hidden
          ><span>${t('mpl.safety2', 'Second safety drive (optional)')}</span>
          <select id="create-pool-media-safety2" class="tz-select-input"></select
        ></label>
        <label class="mpl-field"
          ><span>${t('mpl.fs', 'File system of the drives for files')}</span>
          <select id="create-pool-media-fs" class="tz-select-input">
            <option value="ext4">${t('mpl.fs_ext4', 'ext4 (recommended)')}</option>
            <option value="xfs">XFS</option>
          </select></label
        >
      </div>
      <div class="pmx-sum" id="create-pool-media-sum" aria-live="polite"></div>
      <ul class="mpl-words">
        <li>${t('mpl.w_own', 'Each drive keeps its own files and can be read on its own; together they show as one folder.')}</li>
        <li>${t('mpl.w_fail', 'If any one drive fails, its files are rebuilt from the safety copy onto a new drive.')}</li>
        <li>
          ${t('mpl.w_night', 'The safety copy is brought up to date every night at 03:00. Files added or changed since the last night are not protected yet.')}
        </li>
      </ul>
    </div>`
  );
}

/** The ticked drives of the sheet, with their sizes. */
function tickedDrives(modal) {
  return [...modal.querySelectorAll('input[name="pool-disk"]:checked')].map((el) => ({
    dev: /** @type {HTMLInputElement} */ (el).value,
    size: Number(/** @type {HTMLElement} */ (el).dataset.size) || 0,
  }));
}

function fillSelect(select, drives, chosen, none = '') {
  if (!select) return '';
  const options = drives.map((d) => {
    const o = document.createElement('option');
    o.value = d.dev;
    o.textContent = `${d.dev} · ${sizeText(d.size)}`;
    return o;
  });
  if (none) {
    const o = document.createElement('option');
    o.value = '';
    o.textContent = none;
    options.unshift(o);
  }
  select.replaceChildren(...options);
  const keep = [...select.options].some((o) => o.value === chosen) ? chosen : select.options[0]?.value || '';
  select.value = keep;
  return keep;
}

/** The chosen safety drives of the sheet. */
function chosenSafety(modal) {
  const one = /** @type {HTMLSelectElement | null} */ (modal.querySelector('#create-pool-media-safety'))?.value;
  const box = /** @type {HTMLElement | null} */ (modal.querySelector('#create-pool-media-safety2-box'));
  const two = box && !box.hidden ? /** @type {HTMLSelectElement} */ (box.querySelector('select')).value : '';
  return [one, two].filter((dev, i, all) => dev && all.indexOf(dev) === i);
}

/** Keeps the media part current: the safety drive (the largest ticked one by default), the second one
 *  from five drives for files on, and the space or what is wrong. */
export function followSheet(modal) {
  const drives = tickedDrives(modal);
  const one = /** @type {HTMLSelectElement | null} */ (modal.querySelector('#create-pool-media-safety'));
  const largest = drives.reduce((a, d) => (!a || d.size > a.size ? d : a), null);
  const first = fillSelect(one, drives, one?.value && one.dataset.chosen ? one.value : largest?.dev || '');
  const box = /** @type {HTMLElement | null} */ (modal.querySelector('#create-pool-media-safety2-box'));
  if (box) {
    box.hidden = drives.length < TWO_SAFETY_FROM + 2; // five drives for files besides two safety drives
    const two = /** @type {HTMLSelectElement} */ (box.querySelector('select'));
    fillSelect(
      two,
      drives.filter((d) => d.dev !== first),
      two.value,
      t('mpl.safety2_none', 'None')
    );
  }
  const plan = mediaPlan(drives, chosenSafety(modal));
  const sum = /** @type {HTMLElement | null} */ (modal.querySelector('#create-pool-media-sum'));
  if (sum) {
    const p = document.createElement('p');
    p.textContent = plan.ok ? plan.lines.join(' ') : plan.problem;
    sum.replaceChildren(p);
    sum.dataset.tone = plan.ok ? 'ok' : 'warn';
  }
  return plan;
}

/**
 * Wires the media-pool choice of the new-pool sheet (once per opening). On Companion the choice is
 * there but greyed out: "Available on Kiboto OS". Returns {submit} for the sheet's Create button.
 */
export function wireMediaPath(modal, path) {
  addSheetParts(modal);
  const part = /** @type {HTMLElement | null} */ (modal.querySelector('#create-pool-media'));
  const radio = /** @type {HTMLInputElement | null} */ (
    modal.querySelector('input[name="create-pool-path"][value="media"]')
  );
  const follow = () => {
    const on = Boolean(path?.media?.());
    if (part) part.hidden = !on;
    if (on) followSheet(modal);
  };
  modal.querySelector('#create-pool-path')?.addEventListener('change', follow);
  modal.querySelector('#create-pool-disks-container')?.addEventListener('change', follow);
  const one = /** @type {HTMLSelectElement | null} */ (modal.querySelector('#create-pool-media-safety'));
  if (one)
    one.onchange = () => {
      one.dataset.chosen = '1';
      followSheet(modal);
    };
  const two = modal.querySelector('#create-pool-media-safety2');
  if (two) /** @type {HTMLElement} */ (two).onchange = () => followSheet(modal);
  if (one) delete one.dataset.chosen;
  follow();
  const ready = api
    .get(LIST)
    .then((res) => Boolean(res?.available))
    .catch(() => false)
    .then((available) => {
      if (radio) radio.disabled = !available;
      const note = modal.querySelector('#create-pool-media-os');
      if (note) /** @type {HTMLElement} */ (note).hidden = available;
      return available;
    });
  return {
    ready,
    follow,
    submit: (/** @type {any} */ ctx) => submitMedia(modal, ctx),
  };
}

/** Makes the media pool from the sheet: checks, the typed name and the password, then the server. */
export async function submitMedia(modal, { ask, errorBox, submitBtn, close, onSuccess }) {
  const say = (text) => {
    if (!errorBox) return;
    errorBox.textContent = text;
    errorBox.style.display = text ? 'block' : 'none';
  };
  say('');
  const name = /** @type {HTMLInputElement | null} */ (modal.querySelector('#create-pool-name'))?.value.trim() || '';
  if (!NAME.test(name)) {
    say(t('mpl.bad_name', 'Pool name: letters, digits, - and _, up to 32, starting with a letter.'));
    return false;
  }
  const drives = tickedDrives(modal);
  const safety = chosenSafety(modal);
  const plan = mediaPlan(drives, safety);
  if (!plan.ok) {
    say(plan.problem);
    return false;
  }
  const data = drives.map((d) => d.dev).filter((dev) => !safety.includes(dev));
  const fs = /** @type {HTMLSelectElement | null} */ (modal.querySelector('#create-pool-media-fs'))?.value || 'ext4';
  const typed = await ask(
    t('chassis.erase_title', 'Erase and format disks'),
    t('chassis.erase_msg', 'Every selected disk ({disks}) will be erased. Type the pool name "{name}" to confirm.', {
      disks: [...data, ...safety].join(', '),
      name,
    }),
    'text'
  );
  if (typed === null) return false;
  const password = await ask(
    t('chassis.confirm_pwd_title', 'Confirm with your password'),
    t('chassis.confirm_pwd_msg', 'Enter your Kiboto password to create the pool.'),
    'password'
  );
  if (password === null) return false;
  if (submitBtn) submitBtn.disabled = true;
  const body = { name, data, parity: safety, fs, confirm_name: typed, current_password: password };
  try {
    try {
      await api.post(LIST, body, { confirmed: true });
    } catch (err) {
      if (!(err && err.error === 'disks_not_safe' && err.body && err.body.erasable)) throw err;
      const erase = await new Promise((resolve) =>
        showDangerConfirm(
          t('chassis.disks_have_data', 'Disks contain data'),
          `${err.message} ${t('chassis.erase_continue', 'Erase everything on them and continue?')}`,
          () => resolve(true),
          () => resolve(false),
          { allowHtml: false }
        )
      );
      if (!erase) throw err;
      await api.post(LIST, { ...body, erase_existing_data: true }, { confirmed: true });
    }
    close?.();
    showToast(
      t('mpl.made', 'The media pool {name} is ready. Its first safety copy is made tonight at 03:00.', { name }),
      'success'
    );
    onSuccess?.();
    return true;
  } catch (err) {
    say(errorText(err) || t('chassis.pool_create_failed', 'Could not create the storage pool'));
    return false;
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

// --- the pool's state in words -----------------------------------------------------------------------------

const RUNS = {
  sync: () => t('mpl.run_sync', 'Protecting the files now'),
  diff: () => t('mpl.run_diff', 'Looking for changed files'),
  scrub: () => t('mpl.run_scrub', 'Checking the safety copy'),
  fix: () => t('mpl.run_fix', 'Rebuilding a drive'),
};

/** The protection line of a media pool: [text, tone]; tone ok, idle, busy or warn. */
export function protectionLine(p, now = Date.now() / 1000) {
  const run = p?.run;
  if (run?.status === 'running') {
    const what = (RUNS[run.action] || RUNS.sync)();
    return [
      typeof run.percent === 'number'
        ? t('mpl.running', '{what}: {percent} done', { what, percent: formatPercent(run.percent) })
        : what,
      'busy',
    ];
  }
  if (p?.held)
    return [t('mpl.held_line', 'Tonight’s protection is held: an administrator chooses what happens'), 'warn'];
  if (run?.status === 'error')
    return [
      run.reason === 'empty_drive'
        ? t(
            'mpl.failed_empty',
            'The last run stopped: a drive for files is empty or missing. Put it back or replace it.'
          )
        : t('mpl.failed', 'The last run did not finish. Look at the drives below, then choose Protect now.'),
      'warn',
    ];
  const at = Number(p?.last_sync_ok_at) || 0;
  if (!at)
    return [
      t('mpl.never', 'Not protected yet: the first safety copy is made tonight at {time}, or now with Protect now.', {
        time: clockTime(p?.schedule?.sync_at || '03:00'),
      }),
      'warn',
    ];
  const when = formatDateTime(at);
  if (now - at > STALE_DAYS * 86400)
    return [t('mpl.stale', 'Last safety copy {when}: more than three days ago. Choose Protect now.', { when }), 'warn'];
  if (p.not_protected === 0) return [t('mpl.all', 'Every file is protected (safety copy of {when}).', { when }), 'ok'];
  if (typeof p.not_protected === 'number')
    return [
      t('mpl.some', 'Protected up to {when}. Files changed since, not protected yet: {n}', {
        when,
        n: formatNumber(p.not_protected),
      }),
      'idle',
    ];
  return [
    t('mpl.since', 'Protected up to {when}. Changes since then are protected by the next sync.', { when }),
    'idle',
  ];
}

/** "Media pool · Drives: 3 · ext4", under the pool's name. */
export function kindLine(p) {
  const drives = Array.isArray(p?.drives) ? p.drives : [];
  return [
    t('mpl.kind', 'Media pool'),
    t('mpl.drives_n', 'Drives: {n}', { n: drives.length }),
    String(p?.fs || 'ext4') === 'xfs' ? 'XFS' : 'ext4',
  ].join(' · ');
}

/** A drive's place in words: "Drive for files 2", "Safety drive". */
export function slotName(slot) {
  const s = String(slot || '');
  if (s === 'p1') return t('mpl.slot_p1', 'Safety drive');
  if (s === 'p2') return t('mpl.slot_p2', 'Second safety drive');
  return t('mpl.slot_d', 'Drive for files {n}', { n: s.slice(1) });
}

const HEALTH = {
  ok: () => t('mpl.h_ok', 'healthy'),
  watch: () => t('mpl.h_watch', 'worth watching'),
  soon: () => t('mpl.h_soon', 'replace soon'),
  now: () => t('mpl.h_now', 'replace now'),
};

/** One drive's line: its name now, size and state; [text, tone]. */
export function driveLine(d) {
  const parts = [d?.device || '?', sizeText(d?.size_bytes)];
  if (!d?.mounted) return [[...parts, t('mpl.h_missing', 'missing')].join(' · '), 'warn'];
  const h = HEALTH[d?.health];
  if (h) parts.push(h());
  return [parts.join(' · '), d?.health === 'ok' || !d?.health ? 'ok' : 'warn'];
}

/** The drives a place may take: free, at least as large as the old drive (a safety drive: as the largest
 *  drive for files). */
export function fitsPlace(p, slot, free) {
  const drives = Array.isArray(p?.drives) ? p.drives : [];
  const old = drives.find((d) => d.slot === slot);
  const need = String(slot).startsWith('p')
    ? Math.max(0, ...drives.filter((d) => d.role === 'data').map((d) => Number(d.size_bytes) || 0))
    : Number(old?.size_bytes) || 0;
  return (free || []).filter((d) => (Number(d.size_bytes) || 0) >= need);
}

// --- Storage's pool list -------------------------------------------------------------------------------------

function poolRow(p, open) {
  const li = document.createElement('li');
  const row = document.createElement('button');
  row.type = 'button';
  row.className = 'sth-pool mpl-row';
  row.dataset.mediaPool = p.name;
  row.innerHTML = html`<svg class="sth-pool-ic" aria-hidden="true"><use href="#i-storage" /></svg
    ><span class="sth-pool-text"
      ><span class="sth-pool-head"><strong>${p.name}</strong><span class="sth-muted">${kindLine(p)}</span></span
      ><span class="sth-pool-state mpl-state"></span></span
    ><span class="sth-chev" aria-hidden="true"></span>`;
  const [line, tone] = protectionLine(p);
  const state = /** @type {HTMLElement} */ (row.querySelector('.mpl-state'));
  state.textContent = line;
  state.dataset.tone = tone === 'busy' ? 'idle' : tone;
  row.addEventListener('click', () => open(p.name));
  li.append(row);
  return li;
}

/** Adds the media pools to Settings › Storage's pool list; each opens its own page. Resolves the pools. */
export async function drawMediaRows(root, { admin = false, changed = () => {} } = {}) {
  const list = root.getElementById ? root.getElementById('sth-pools') : null;
  if (!list) return [];
  const pools = await api
    .get(LIST)
    .then((res) => (Array.isArray(res?.pools) ? res.pools : []))
    .catch(() => []);
  list.querySelectorAll('.mpl-row').forEach((el) => el.closest('li')?.remove());
  if (!pools.length) return [];
  list.querySelector('.sth-empty')?.remove();
  list.append(...pools.map((p) => poolRow(p, (name) => openMediaPool(name, { admin, changed }))));
  return pools;
}

// --- the pool's own page -------------------------------------------------------------------------------------

function heldHtml(p, looked) {
  const removed = Number(p.held?.removed) || 0;
  const files = looked?.removed || [];
  return html`<section class="mpl-banner" data-tone="warn" aria-labelledby="mpl-held-h">
    <h3 id="mpl-held-h">${t('mpl.held_h', 'Tonight’s protection is held')}</h3>
    <p>
      ${t(
        'mpl.held_said',
        'Files that would be removed from the safety copy at once: {removed}. That can be a slip or harmful software. Look at them first, or sync anyway if you removed them on purpose.',
        { removed: formatNumber(removed) }
      )}
    </p>
    ${
      files.length
        ? html`<p class="mpl-muted">
              ${t('mpl.look_some', 'The first {shown} of them:', { shown: formatNumber(files.length) })}
            </p>
            <ul class="mpl-removed" translate="no">
              ${files.map((f) => html`<li>${f}</li>`)}
            </ul>`
        : ''
    }
    <div class="mpl-acts">
      <button type="button" class="btn-pill-toggle" data-mpl="look">${t('mpl.look', 'Look first')}</button>
      <button type="button" class="btn-pill-toggle is-danger" data-mpl="anyway">${t('mpl.anyway', 'Sync anyway')}</button>
    </div>
  </section>`;
}

function replaceHtml(p, free) {
  const drives = p.drives || [];
  const broken = drives.find((d) => !d.mounted || d.health === 'now' || d.health === 'soon');
  const slot = broken?.slot || drives[0]?.slot || '';
  return html`<details class="mpl-guide" id="mpl-replace" ${broken ? 'open' : ''}>
    <summary>${t('mpl.replace_h', 'Replace a drive')}</summary>
    <ol class="drive-guide-steps">
      <li>${t('mpl.r1', 'Find the drive marked missing or to replace in the list above.')}</li>
      <li>
        ${t('mpl.r2', 'Get a new drive at least as large as that one. A new safety drive must be at least as large as the largest drive for files.')}
      </li>
      <li>${t('mpl.r3', 'Shut the server down, swap the drive, and start the server again.')}</li>
      <li>
        ${t('mpl.r4', 'Choose the place and the new drive here. Kiboto erases the new drive and rebuilds the files of that place onto it from the safety copy; Tasks shows how far it is. Keep the server on until it has finished.')}
      </li>
      <li>${t('mpl.r5', 'Files changed after the last safety copy cannot be rebuilt.')}</li>
    </ol>
    <div class="mpl-fields">
      <label class="mpl-field"
        ><span>${t('mpl.place', 'Place')}</span>
        <select id="mpl-slot" class="tz-select-input">
          ${drives.map((d) => html`<option value="${d.slot}" ${d.slot === slot ? 'selected' : ''}>${slotName(d.slot)}</option>`)}
        </select></label
      >
      <label class="mpl-field"
        ><span>${t('mpl.new_drive', 'New drive')}</span>
        <select id="mpl-disk" class="tz-select-input"></select
      ></label>
    </div>
    <p class="mpl-muted" id="mpl-no-drive" hidden>
      ${t('mpl.no_drive', 'No free drive is large enough for this place. Put the new drive in, then open this page again.')}
    </p>
    <div class="mpl-acts">
      <button type="button" class="btn-pill-toggle is-danger" data-mpl="replace" disabled>
        ${t('mpl.replace', 'Rebuild onto the new drive')}
      </button>
    </div>
  </details>`;
}

/** The page's body for one pool (GET /api/storage/media-pools, one row). */
export function pageHtml(p, { admin = false, free = [], looked = null } = {}) {
  const [line, tone] = protectionLine(p);
  const sched = p.schedule || {};
  const scrub = Number(p.last_scrub_at) || 0;
  const running = p.run?.status === 'running';
  return html`<p class="drive-guide-who">
      ${t('mpl.sub', '{kind} · about {space} for files', { kind: kindLine(p), space: sizeText(p.space_bytes) })}
    </p>
    ${p.held ? heldHtml(p, looked) : ''}
    <section class="mpl-status" aria-labelledby="mpl-status-h">
      <h3 class="mpl-h" id="mpl-status-h">${t('mpl.protection', 'Protection')}</h3>
      <p class="mpl-line" data-tone="${tone}" aria-live="polite">${line}</p>
      <p class="mpl-muted">
        ${t('mpl.when', 'A safety copy is made every night at {time}. Last check of the safety copy: {checked}.', {
          time: clockTime(sched.sync_at || '03:00'),
          checked: scrub ? formatDateTime(scrub) : t('mpl.not_yet', 'not yet'),
        })}
      </p>
      ${
        admin
          ? html`<div class="mpl-acts">
              <button type="button" class="btn-pill-toggle is-primary" data-mpl="protect" ${running || p.held ? 'disabled' : ''}
                title="${running ? t('mpl.busy', 'A run is under way.') : p.held ? t('mpl.held_first', 'Choose Look first or Sync anyway above.') : ''}">
                ${t('mpl.protect', 'Protect now')}
              </button>
            </div>`
          : ''
      }
    </section>
    <section aria-labelledby="mpl-drives-h">
      <h3 class="mpl-h" id="mpl-drives-h">${t('mpl.drives', 'Drives')}</h3>
      <ul class="mpl-drives">
        ${(p.drives || []).map((d) => {
          const [said, dTone] = driveLine(d);
          return html`<li>
            <strong>${slotName(d.slot)}</strong><span class="mpl-drive-state" data-tone="${dTone}" translate="no">${said}</span>
          </li>`;
        })}
      </ul>
    </section>
    ${admin ? replaceHtml(p, free) : ''}
    ${
      admin
        ? html`<section class="sth-erase mpl-remove" aria-labelledby="mpl-remove-h">
            <span class="sth-link-text"
              ><strong id="mpl-remove-h">${t('mpl.remove_h', 'Remove pool')}</strong
              ><span class="sth-muted"
                >${t('mpl.remove_line', 'Kiboto stops using these drives as one pool. Nothing is erased: each drive keeps its own files and can be used on its own.')}</span
              ></span
            >
            <button type="button" class="btn-pill-toggle is-danger" data-mpl="remove">${t('mpl.remove', 'Remove pool…')}</button>
          </section>`
        : ''
    }`;
}

/** The free drives for the replace guide, as the new-pool sheet lists them. */
async function freeDrives() {
  try {
    const overview = await api.get('/api/storage/overview');
    return (overview?.unassigned_disks || [])
      .filter((d) => !d.assigned)
      .map((d) => ({ dev: String(d.dev || d.name || ''), size_bytes: Number(d.size_bytes) || 0, model: d.model || '' }))
      .filter((d) => /^[a-z][a-z0-9]{1,31}$/.test(d.dev));
  } catch {
    return [];
  }
}

function askPassword(message) {
  return new Promise((resolve) =>
    showPromptToast(
      t('chassis.confirm_pwd_title', 'Confirm with your password'),
      message,
      '',
      (v) => resolve(v || null),
      () => resolve(null),
      { inputType: 'password', okText: t('common.continue', 'Continue') }
    )
  );
}

/** Remove pool, files kept: the pool's name typed, then the password. Resolves true when removed. */
export async function removePool(name) {
  const ok = await new Promise((resolve) =>
    showDangerConfirm(
      t('mpl.remove_title', 'Remove {pool}', { pool: name }),
      t(
        'mpl.remove_msg',
        'Kiboto stops using these drives as one pool and forgets its safety copy. Nothing is erased: each drive keeps its own files in its folder "files" and can be used on its own. Shared folders must not use the pool. Type the pool’s name to go on.'
      ),
      () => resolve(true),
      () => resolve(false),
      { okText: t('mpl.remove_h', 'Remove pool'), typeToConfirm: name, allowHtml: false }
    )
  );
  if (!ok) return false;
  const password = await askPassword(t('mpl.remove_pwd', 'Enter your Kiboto password to remove the pool.'));
  if (password === null) return false;
  try {
    await api.post(poolUrl(name, 'remove'), { confirm_name: name, current_password: password }, { confirmed: true });
  } catch (e) {
    showToast(errorText(e), 'error');
    return false;
  }
  showToast(t('mpl.removed', '{pool} was removed. Its drives keep their files.', { pool: name }), 'success');
  return true;
}

/** Opens a media pool's page; `changed` runs after anything changed it. Returns the dialog. */
export async function openMediaPool(name, { admin = false, changed = () => {} } = {}) {
  document.getElementById('media-pool-page')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'media-pool-page';
  dlg.className = 'drive-guide mpl-page';
  dlg.setAttribute('aria-labelledby', 'mpl-title');
  let timer = null;
  let pool = null;
  let free = /** @type {any[]} */ ([]);
  let looked = null;
  const close = () => {
    if (timer) clearTimeout(timer);
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  const sayError = (text) => {
    const box = /** @type {HTMLElement | null} */ (dlg.querySelector('#mpl-error'));
    if (!box) return;
    box.textContent = text;
    box.hidden = !text;
  };
  const followReplace = () => {
    const slot = /** @type {HTMLSelectElement | null} */ (dlg.querySelector('#mpl-slot'))?.value || '';
    const pick = /** @type {HTMLSelectElement | null} */ (dlg.querySelector('#mpl-disk'));
    const fits = fitsPlace(pool, slot, free);
    if (pick)
      pick.replaceChildren(
        ...fits.map((d) => {
          const o = document.createElement('option');
          o.value = d.dev;
          o.textContent = [d.dev, sizeText(d.size_bytes), d.model].filter(Boolean).join(' · ');
          return o;
        })
      );
    const none = /** @type {HTMLElement | null} */ (dlg.querySelector('#mpl-no-drive'));
    if (none) none.hidden = fits.length > 0;
    const go = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('[data-mpl="replace"]'));
    if (go) go.disabled = !fits.length || pool?.run?.status === 'running';
  };
  const draw = (error = '') => {
    const guideOpen = /** @type {HTMLDetailsElement | null} */ (dlg.querySelector('#mpl-replace'))?.open;
    dlg.innerHTML = html`<h2 id="mpl-title" class="drive-guide-title" translate="no">${name}</h2>
      ${pool ? pageHtml(pool, { admin, free, looked }) : ''}
      <p class="fw-error" id="mpl-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-mpl="close">${t('dg.close', 'Close')}</button>
      </div>`;
    const guide = /** @type {HTMLDetailsElement | null} */ (dlg.querySelector('#mpl-replace'));
    if (guide && guideOpen !== undefined) guide.open = guideOpen;
    if (pool) followReplace();
    dlg.querySelector('#mpl-slot')?.addEventListener('change', followReplace);
    if (pool?.run?.status === 'running' && !timer) timer = setTimeout(refresh, POLL_MS);
  };
  const refresh = async () => {
    timer = null;
    if (!dlg.isConnected) return;
    try {
      const res = await api.get(LIST);
      pool = (res?.pools || []).find((p) => p.name === name) || null;
      if (!pool) {
        close();
        return;
      }
      draw();
    } catch (e) {
      draw(errorText(e));
    }
  };
  const act = async (what, button) => {
    sayError('');
    if (button) button.disabled = true;
    try {
      if (what === 'close') return close();
      if (what === 'protect') await api.post(poolUrl(name, 'run'), { action: 'sync' });
      if (what === 'look') looked = await api.post(poolUrl(name, 'hold'), { choice: 'look_first' });
      if (what === 'anyway') {
        const password = await askPassword(
          t('mpl.anyway_pwd', 'Sync anyway removes those files from the safety copy too. Enter your Kiboto password.')
        );
        if (password === null) {
          if (button) button.disabled = false;
          return;
        }
        await api.post(poolUrl(name, 'hold'), { choice: 'sync_anyway', current_password: password });
        looked = null;
      }
      if (what === 'replace') {
        const slot = /** @type {HTMLSelectElement} */ (dlg.querySelector('#mpl-slot')).value;
        const disk = /** @type {HTMLSelectElement} */ (dlg.querySelector('#mpl-disk')).value;
        await api.post(poolUrl(name, 'replace'), { slot, disk });
        showToast(t('mpl.rebuilding', 'Rebuilding onto {drive}. Tasks shows how far it is.', { drive: disk }), 'info');
      }
      if (what === 'remove') {
        if (await removePool(name)) {
          close();
          changed();
        } else if (button) button.disabled = false;
        return;
      }
      changed();
      await refresh();
    } catch (e) {
      if (/** @type {any} */ (e)?.error !== 'cancelled') sayError(errorText(e));
      if (button?.isConnected) button.disabled = false;
    }
  };
  dlg.addEventListener('click', (e) => {
    const button = /** @type {HTMLButtonElement | null} */ (/** @type {Element} */ (e.target).closest('[data-mpl]'));
    if (button && !button.disabled) act(button.dataset.mpl || '', button);
  });
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });
  document.body.append(dlg);
  draw();
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  if (admin) free = await freeDrives();
  await refresh();
  return dlg;
}
