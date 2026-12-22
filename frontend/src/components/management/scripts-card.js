/**
 * Settings › System › Scheduled tasks: "Your own scripts". The main administrator's own scripts on
 * a timer, every run on record. Nothing runs until one is saved, and saving one (or another text,
 * schedule or folder for it) asks for their password again (elevation-password.js, as an app's
 * passwords do). Each script has its own pause switch. A script runs with Kiboto's rights unless it
 * is limited to one folder; the card says so before anything is saved. Jobs lists the runs and
 * leads here ("Open"): SHOW_RUNS names the script whose sheet opens with its last runs.
 *
 * Drawn from the Settings boards' parts (SettingsPage): a heading over a card of rows, each with the
 * row icon, the name, the schedule in words and the state line, and the pause switch at the row's
 * end; "New script" under the rows; a script opens in a sheet (sheet-head.js) at the window's right side,
 * where it is changed, run or deleted, and what it printed is behind "Last runs".
 */
import { api } from '../../api.js';
import { showToast, showDangerConfirm } from '../../toast.js';
import { t } from '../../i18n.js';
import { formatDateTime } from '../../format.js';
import { weekdayNames } from '../../server-text.js';
import { sheetHeadHtml, wireSheetX } from '../sheet-head.js';

const POLL_MS = 3000;
/** Jobs' "Open" on a script's run: its sheet opens with its last runs when the card draws. */
export const SHOW_RUNS = 'kb-scripts-show';
/** The sheet's sign: a prompt, as the rows' (the sprite's i-terminal). */
const ICON = 'M4 17l6-6-6-6 M12 19h8';
let _view = null;
/** @type {{ id: string, data: any, runs: boolean } | null} the script whose sheet is open */
let _showing = null;
let _timer = null;

const el = (tag, props = {}, ...kids) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids.filter((k) => k !== null && k !== undefined && k !== ''));
  return node;
};

/** "Every day at 03:30", in the reader's words. */
export function scheduleSaid(script) {
  const s = script.schedule || {};
  if (s.kind === 'hourly')
    return t('scripts.sum_hourly', 'Every hour at xx:{mm}', { mm: String(s.minute || 0).padStart(2, '0') });
  if (s.kind === 'daily') return t('scripts.sum_daily', 'Every day at {time}', { time: s.at });
  if (s.kind === 'weekly')
    return t('scripts.sum_weekly', '{days} at {time}', { days: weekdayNames(s.days || []), time: s.at });
  return t('scripts.sum_manual', 'Runs only when you press Run');
}

/** How the last run ended, or that there was none. */
export function lastRunSaid(script) {
  if (script.running)
    return t('scripts.running', 'Running since {when}', { when: formatDateTime(script.running.started) });
  const r = script.last_run;
  if (!r) return t('scripts.last_never', 'Has not run yet');
  const when = formatDateTime(r.started);
  if (r.ok) return t('scripts.last_ok', 'Last run {when}: finished well', { when });
  if (r.limit_failed)
    return t('scripts.last_limit', 'Last run {when}: not started, the folder limit could not be set up', { when });
  if (r.timed_out) return t('scripts.last_timeout', 'Last run {when}: stopped at its time limit', { when });
  if (r.stopped) return t('scripts.last_stopped', 'Last run {when}: stopped by hand', { when });
  return t('scripts.last_code', 'Last run {when}: ended with an error (code {code})', { when, code: r.exit_code });
}

function scopeSaid(script) {
  return script.limit_folder
    ? t('scripts.lim_folder', 'May change files only in {folder}', { folder: script.limit_folder })
    : t('scripts.lim_all', 'Full rights');
}

/** The row's state line and the colour of its dot: how the script stands now. */
export function stateOf(script) {
  const manual = (script.schedule || {}).kind === 'manual';
  if (script.held)
    return [
      t('scripts.held', 'Off since the update. Turn it on to let it run again (it asks for your password first).'),
      'warn',
    ];
  if (script.running) return [lastRunSaid(script), 'ok'];
  if (!script.enabled && !manual) return [t('scripts.sum_paused', 'Paused: it does not run on its schedule'), 'idle'];
  const r = script.last_run;
  return [lastRunSaid(script), !r ? 'idle' : r.ok ? 'ok' : 'warn'];
}

function failed(err) {
  showToast(t('scripts.failed', "That didn't work: {error}", { error: err?.message || '' }), 'error');
}

async function act(fn, done) {
  try {
    const res = await fn();
    if (res && Array.isArray(res.scripts)) _view = res;
    if (done && res !== null) showToast(done, 'success'); // null: the password was not given
    return true;
  } catch (err) {
    failed(err);
    return false;
  } finally {
    await refresh();
  }
}

/** Asks for the administrator's password when the server wants it, then sends again; null when cancelled. */
async function withPassword(send, body) {
  const { withElevationPassword } = await import('../elevation-password.js');
  try {
    return await withElevationPassword(send, {
      title: t('adminpw.title', 'Confirm with your password'),
      body,
      password: t('adminpw.password', 'Your password'),
      allow: t('adminpw.ok', 'Confirm'),
    });
  } catch (err) {
    if (/** @type {any} */ (err)?.error === 'cancelled') return null;
    throw err;
  }
}

/** The pause switch at the row's end: on while the script runs on its schedule. A manual script has
 *  none, unless it waits for the password since the update (turning it on lets it run at all). */
function pauseSwitch(script) {
  const manual = (script.schedule || {}).kind === 'manual';
  if (manual && !script.held) return null;
  const box = el('input', {
    type: 'checkbox',
    className: 'sth-switch',
    checked: Boolean(script.enabled) && !script.held,
  });
  box.setAttribute('role', 'switch');
  box.dataset.scriptPause = script.id;
  const words = manual ? t('scripts.may_run', 'Allowed to run') : t('scripts.f_enabled', 'Run it on its schedule');
  box.setAttribute('aria-label', `${words}: ${script.name}`);
  box.title = words;
  return box;
}

const terminalIcon = () => {
  const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  icon.setAttribute('class', 'sth-pool-ic');
  icon.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', '#i-terminal');
  icon.append(use);
  return icon;
};

/** One script's row, as a pool's on the Storage page; it opens the script's sheet. */
function row(script) {
  const [line, tone] = stateOf(script);
  const said = el('span', { className: 'sth-pool-state', textContent: line });
  said.dataset.tone = tone;
  const open = el(
    'button',
    { type: 'button', className: 'sth-pool' },
    terminalIcon(),
    el(
      'span',
      { className: 'sth-pool-text' },
      el(
        'span',
        { className: 'sth-pool-head' },
        el('strong', { textContent: script.name }),
        el('span', { className: 'sth-muted', textContent: scheduleSaid(script) })
      ),
      said
    ),
    el('span', { className: 'sth-chev' })
  );
  open.dataset.scriptOpen = script.id;
  const item = el('li', { className: 'scx-row' }, open, pauseSwitch(script));
  item.dataset.scriptRow = script.id;
  return item;
}

function field(labelText, control, hint = '') {
  return el(
    'label',
    { className: 'oa-field' },
    el('span', { textContent: labelText }),
    control,
    hint ? el('span', { className: 'scx-hint', textContent: hint }) : null
  );
}

/** The password prompt is a page overlay, not a dialog: the sheet steps aside while it asks (a modal
 *  sheet would leave the prompt out of reach), and comes back as it was if it is cancelled or fails. */
function aside(dlg, send) {
  return async (/** @type {Record<string, string>} */ extra) => {
    try {
      return await send(extra);
    } catch (err) {
      if (/** @type {any} */ (err)?.error === 'elevation_needs_password' && dlg.open) {
        dlg.dataset.aside = '1';
        if (typeof dlg.close === 'function') dlg.close();
        else dlg.removeAttribute('open');
      }
      throw err;
    }
  };
}

function back(dlg) {
  if (!dlg.dataset.aside) return;
  delete dlg.dataset.aside;
  if (dlg.isConnected && !dlg.open) {
    if (typeof dlg.showModal === 'function') dlg.showModal();
    else dlg.setAttribute('open', '');
  }
}

function shut(dlg) {
  _showing = null;
  delete dlg.dataset.aside;
  if (typeof dlg.close === 'function' && dlg.open) dlg.close();
  dlg.remove();
}

/** The form for a new script or the one being changed, in the sheet. */
function form(script, dlg) {
  const s = script || { name: '', body: '', schedule: { kind: 'daily', at: '03:30' }, timeout_min: 30 };
  const sched = s.schedule || {};
  const input = (props) => el('input', { className: 'oa-input', ...props });
  const name = input({ type: 'text', name: 'name', maxLength: 60, value: s.name, required: true });
  const body = el('textarea', {
    name: 'body',
    rows: 10,
    spellcheck: false,
    className: 'oa-input scr-body',
    value: s.body,
  });
  const kind = el('select', { name: 'kind', className: 'oa-input' });
  for (const [value, text] of [
    ['manual', t('scripts.when_manual', 'Only when you press Run')],
    ['hourly', t('scripts.when_hourly', 'Every hour')],
    ['daily', t('scripts.when_daily', 'Every day')],
    ['weekly', t('scripts.when_weekly', 'On some days of the week')],
  ])
    kind.append(el('option', { value, textContent: text, selected: (sched.kind || 'manual') === value }));
  const minute = input({ type: 'number', name: 'minute', min: '0', max: '59', value: String(sched.minute || 0) });
  const at = input({ type: 'time', name: 'at', value: sched.at || '03:30' });
  const days = el('div', { className: 'scr-days' });
  for (let d = 0; d < 7; d++) {
    const box = el('input', {
      type: 'checkbox',
      name: 'day',
      value: String(d),
      checked: (sched.days || []).includes(d),
    });
    days.append(el('label', { className: 'scr-day' }, box, el('span', { textContent: weekdayNames([d]) })));
  }
  const canLimit = Boolean(_view && _view.can_limit);
  const scope = el('select', { name: 'scope', className: 'oa-input' });
  scope.append(
    el('option', { value: 'all', textContent: t('scripts.scope_all', 'Everything Kiboto can reach (full rights)') }),
    el('option', {
      value: 'folder',
      textContent: t('scripts.scope_folder', 'Only one folder'),
      disabled: !canLimit,
      selected: Boolean(s.limit_folder),
    })
  );
  const folder = input({
    type: 'text',
    name: 'folder',
    value: s.limit_folder || '',
    placeholder: '/mnt/user/Downloads',
    spellcheck: false,
  });
  const timeout = input({
    type: 'number',
    name: 'timeout',
    min: '1',
    max: String((_view && _view.max_timeout_min) || 720),
    value: String(s.timeout_min || 30),
  });
  const minuteField = field(t('scripts.f_minute', 'Minutes past the hour'), minute);
  const atField = field(t('scripts.f_time', 'At'), at);
  const daysField = el(
    'div',
    { className: 'oa-field' },
    el('span', { textContent: t('scripts.f_days', 'On these days') }),
    days
  );
  const folderField = field(
    t('scripts.f_folder', 'The folder'),
    folder,
    t(
      'scripts.folder_hint',
      "The script can change files only in this folder. It can still read your other folders, and it cannot reach Kiboto's own settings, the drives themselves or your apps."
    )
  );
  const error = el('p', { className: 'nr-msg' });
  error.setAttribute('role', 'alert');
  const cancel = el('button', {
    type: 'button',
    className: 'btn-pill-toggle',
    textContent: t('scripts.cancel', 'Cancel'),
  });
  const save = el('button', {
    type: 'submit',
    className: 'btn-pill-toggle is-primary',
    textContent: t('ddns.save', 'Save'),
  });
  const f = el(
    'form',
    { className: 'kb-sheet-form nr-form scr-form' },
    field(t('scripts.f_name', 'Name'), name),
    field(
      t('scripts.f_body', 'Script'),
      body,
      t(
        'scripts.f_body_hint',
        'A shell script. To use another language, start with a line such as #!/usr/bin/env python3.'
      )
    ),
    el('div', { className: 'scx-when' }, field(t('scripts.f_when', 'When it runs'), kind), minuteField, atField),
    daysField,
    field(
      t('scripts.f_scope', 'What it may change'),
      scope,
      canLimit ? '' : t('scripts.no_limit', 'This system cannot limit a script to a folder.')
    ),
    folderField,
    el('div', { className: 'scx-timeout' }, field(t('scripts.f_timeout', 'Stop it after (minutes)'), timeout)),
    error,
    el('div', { className: 'kb-sheet-acts' }, cancel, save)
  );
  f.dataset.scriptForm = script ? script.id : 'new';
  const show = () => {
    minuteField.hidden = kind.value !== 'hourly';
    atField.hidden = !['daily', 'weekly'].includes(kind.value);
    daysField.hidden = kind.value !== 'weekly';
    folderField.hidden = scope.value !== 'folder';
  };
  kind.addEventListener('change', show);
  scope.addEventListener('change', show);
  show();
  cancel.addEventListener('click', () => (script ? fillSheet(dlg, script) : shut(dlg)));
  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    const schedule = { kind: kind.value };
    if (kind.value === 'hourly') schedule.minute = Number(minute.value) || 0;
    if (['daily', 'weekly'].includes(kind.value)) schedule.at = at.value;
    if (kind.value === 'weekly')
      schedule.days = [...days.querySelectorAll('input:checked')].map((b) => Number(b.value));
    const payload = {
      name: name.value,
      body: body.value,
      schedule,
      limit_folder: scope.value === 'folder' ? folder.value.trim() : '',
      timeout_min: Number(timeout.value) || 30,
    };
    // a new script, or another text, schedule or folder, asks for the password (the server decides)
    const path = script ? `/api/scripts/${encodeURIComponent(script.id)}` : '/api/scripts';
    const send = (/** @type {Record<string, string>} */ extra) =>
      script ? api.put(path, { ...payload, ...extra }) : api.post(path, { ...payload, ...extra });
    error.textContent = '';
    save.disabled = true;
    try {
      const saved = await withPassword(
        aside(dlg, send),
        t('scripts.pw_save', "A script runs with Kiboto's rights. Type your password to save it.")
      );
      back(dlg);
      if (!saved) return; // cancelled: the sheet is back as it was
      _view = saved;
      showToast(t('scripts.saved', 'Saved.'), 'success');
      shut(dlg);
      draw();
    } catch (err) {
      back(dlg);
      error.textContent = err?.message || t('scripts.failed', "That didn't work: {error}", { error: '' });
    } finally {
      save.disabled = false;
    }
  });
  return f;
}

function headOf(title, sub) {
  const box = document.createElement('div');
  box.innerHTML = sheetHeadHtml({ icon: ICON, id: 'scripts-sheet-title', title, sub });
  return /** @type {HTMLElement} */ (box.firstElementChild);
}

function editSheet(dlg, script) {
  const title = script
    ? t('scripts.edit_title', 'Change “{name}”', { name: script.name })
    : t('scripts.add', 'New script');
  dlg.replaceChildren(headOf(title, script ? scheduleSaid(script) : ''), form(script, dlg));
  /** @type {HTMLInputElement | null} */ (dlg.querySelector('input[name="name"]'))?.focus();
}

/** A script's sheet as it stands: state lines as the board's, its last runs, its actions. */
function fillSheet(dlg, script) {
  const busy = Boolean(script.running);
  const [line, tone] = stateOf(script);
  const facts = el('ul', { className: 'sth-scrubs' });
  const fact = (text, dot = 'idle') => {
    const li = el('li', { className: 'sth-scrub' }, el('span', { className: 'sth-scrub-said', textContent: text }));
    li.dataset.tone = dot;
    facts.append(li);
  };
  fact(line, tone);
  if (script.next_run && script.enabled && !script.held)
    fact(t('scripts.next', 'Next: {when}', { when: formatDateTime(script.next_run) }));
  fact(scopeSaid(script));
  const make = (action, text, cls = '') => {
    const b = el('button', { type: 'button', className: `btn-pill-toggle${cls}`, textContent: text });
    b.dataset.scriptAct = action;
    b.dataset.scriptId = script.id;
    return b;
  };
  const runs = el('details', { className: 'sth-more scx-runs', open: Boolean(_showing?.runs) });
  runs.append(
    el(
      'summary',
      {},
      el('span', { className: 'sth-link-text' }, el('strong', { textContent: t('scripts.output', 'Last runs') }))
    )
  );
  if (_showing?.data) runs.append(runsNode(script, _showing.data));
  runs.addEventListener('toggle', () => {
    if (_showing) _showing.runs = runs.open;
    if (runs.open && !_showing?.data) loadRuns(dlg, script.id);
  });
  dlg.replaceChildren(
    headOf(script.name, scheduleSaid(script)),
    facts,
    el('div', { className: 'sth-box' }, runs),
    el(
      'div',
      { className: 'kb-sheet-acts' },
      make('delete', t('scripts.delete', 'Delete'), ' is-danger scx-del'),
      make('edit', t('scripts.edit', 'Edit')),
      busy
        ? make('stop', t('scripts.stop', 'Stop'), ' is-primary')
        : script.held
          ? null
          : make('run', t('scripts.run', 'Run now'), ' is-primary')
    )
  );
}

async function loadRuns(dlg, id) {
  try {
    const data = await api.get(`/api/scripts/${encodeURIComponent(id)}/runs`);
    if (!_showing || _showing.id !== id) return;
    _showing.data = data;
  } catch (err) {
    failed(err);
    return;
  }
  const script = (_view?.scripts || []).find((s) => s.id === id);
  if (script && dlg.isConnected && !dlg.querySelector('form')) fillSheet(dlg, script);
}

/** Beside the list (the SettingsTaskSheet board): the sheet takes the right side of the Settings
 *  window's body, its full height, with the list still in view. A phone keeps its bottom sheet. */
function dock(dlg) {
  const body = document.querySelector('#management-window .management-window-body');
  const box = body?.getBoundingClientRect();
  if (!box || box.width < 700 || document.body.classList.contains('phone-shell')) return;
  dlg.classList.add('is-side');
  dlg.style.setProperty('--scx-top', `${Math.round(box.top)}px`);
  dlg.style.setProperty('--scx-right', `${Math.max(0, Math.round(window.innerWidth - box.right))}px`);
  dlg.style.setProperty('--scx-h', `${Math.round(box.height)}px`);
}

/** The sheet: a new script's form, or a script with how it stands, its last runs and its actions. */
function openSheet(script, runs = false) {
  document.getElementById('scripts-sheet')?.remove();
  const dlg = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
  dlg.id = 'scripts-sheet';
  dlg.className = 'nr-dialog kb-sheet scx-sheet';
  dlg.setAttribute('aria-labelledby', 'scripts-sheet-title');
  document.body.append(dlg);
  wireSheetX(dlg, () => shut(dlg));
  dlg.addEventListener('close', () => {
    if (!dlg.dataset.aside) shut(dlg); // Escape
  });
  dlg.addEventListener('click', onSheetClick);
  dock(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  if (script) {
    _showing = { id: script.id, data: null, runs };
    fillSheet(dlg, script);
    if (runs) loadRuns(dlg, script.id);
    // the sheet was empty as it opened, so it took the focus itself and showed a ring all round it
    if (document.activeElement === dlg)
      /** @type {HTMLElement | null} */ (dlg.querySelector('[data-sheet-x]'))?.focus();
  } else editSheet(dlg, null);
  return dlg;
}

/** Run now, Stop, Edit and Delete in the sheet. */
async function onSheetClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  const dlg = /** @type {HTMLDialogElement} */ (e.currentTarget);
  const action = target.dataset?.scriptAct;
  const id = target.dataset?.scriptId;
  const script = id && _view && (_view.scripts || []).find((s) => s.id === id);
  if (!action || !script) return;
  const path = `/api/scripts/${encodeURIComponent(id)}`;
  if (action === 'edit') editSheet(dlg, script);
  else if (action === 'run') await act(() => api.post(`${path}/run`, {}), t('scripts.started', 'Started.'));
  else if (action === 'stop') await act(() => api.post(`${path}/stop`, {}), t('scripts.stopped', 'Stopped.'));
  else if (action === 'delete') {
    shut(dlg); // the question is asked on the page, not over the sheet
    showDangerConfirm(
      t('scripts.del_title', 'Delete the script'),
      t('scripts.del_msg', 'Delete the script “{name}”? The record of its runs goes too.', { name: script.name }),
      () => act(() => api.delete(path), t('scripts.deleted', 'Deleted.')),
      null,
      { okText: t('scripts.delete', 'Delete') }
    );
  }
}

/** The last runs of a script, newest first, each with the end of what it printed. */
export function runsNode(script, data) {
  const box = el('div', { className: 'scr-runs' });
  box.dataset.scriptRuns = script.id;
  const runs = (data && data.runs) || [];
  if (!runs.length)
    box.append(el('span', { className: 'sth-muted', textContent: t('scripts.out_none', 'No runs on record.') }));
  for (const r of runs.slice(0, 5)) {
    const how =
      r.how === 'schedule'
        ? t('scripts.how_schedule', 'on its schedule')
        : t('scripts.how_hand', 'started by {who}', { who: r.who || '?' });
    box.append(el('span', { className: 'sth-muted', textContent: `${lastRunSaid({ last_run: r })} (${how})` }));
    const printed = r.output || t('scripts.out_empty', 'It printed nothing.');
    box.append(el('pre', { className: 'scr-out', textContent: printed, tabIndex: 0 }));
    if (r.output && r.output_bytes > r.output.length)
      box.append(
        el('span', {
          className: 'sth-muted',
          textContent: t('scripts.out_cut', 'Only the end of what it printed is kept.'),
        })
      );
  }
  return box;
}

/** The card: the heading, what it is, the rows in a card with "New script" under them, the warning. */
function draw() {
  const box = document.getElementById('sec-scripts');
  if (!box || !_view) return;
  const scripts = _view.scripts || [];
  const list = scripts.length
    ? el('ul', { className: 'sth-pools scx-list' }, ...scripts.map(row))
    : el('p', { className: 'sth-empty', textContent: t('scripts.none', 'No scripts yet.') });
  const acts = el('div', { className: 'sth-pool-acts' });
  if (scripts.length < (_view.max_scripts || 20))
    acts.append(
      el('button', {
        type: 'button',
        // the one main action of an empty list
        className: `btn-pill-toggle${scripts.length ? '' : ' is-primary'}`,
        id: 'scripts-add',
        textContent: t('scripts.add', 'New script'),
      })
    );
  box.replaceChildren(
    el('h3', { className: 'sth-h', id: 'scripts-title', textContent: t('scripts.title', 'Your own scripts') }),
    el('p', {
      className: 'sth-muted',
      textContent: t(
        'scripts.intro',
        'Run a script of your own on a timer, for example to copy a folder every night. Only the main administrator sees this. Nothing runs until you save a script, and saving one asks for your password.'
      ),
    }),
    el('div', { className: 'sth-box' }, list, acts),
    el('p', {
      className: 'sth-note scr-warn',
      textContent: t(
        'scripts.warn',
        "A script runs with Kiboto's rights: it can read and change every file Kiboto can, unless you limit it to one folder. A run that was due while this Kiboto was off is not made up for."
      ),
    })
  );
  const sheet = /** @type {HTMLDialogElement | null} */ (document.getElementById('scripts-sheet'));
  const shown = _showing && scripts.find((s) => s.id === _showing?.id);
  // the open sheet follows (a run that started or ended), unless its form is being filled in
  if (sheet && shown && !sheet.querySelector('form')) fillSheet(sheet, shown);
  watch();
}

/** While a run is going the card looks again every few seconds; otherwise it does not ask at all. */
function watch() {
  const going = Boolean(_view && (_view.scripts || []).some((s) => s.running));
  if (going && !_timer) _timer = setInterval(refresh, POLL_MS);
  if (!going && _timer) {
    clearInterval(_timer);
    _timer = null;
  }
}

async function refresh() {
  const box = document.getElementById('sec-scripts');
  if (!box || !box.isConnected) {
    if (_timer) clearInterval(_timer);
    _timer = null;
    return;
  }
  try {
    _view = await api.get('/api/scripts');
    if (_showing?.data) _showing.data = await api.get(`/api/scripts/${encodeURIComponent(_showing.id)}/runs`);
  } catch {
    return; // the next look tries again
  }
  draw();
}

/** The pause switch: pausing needs nothing; letting a script run again that was off before the
 *  update asks for the password once. */
async function onChange(e) {
  const box = /** @type {HTMLInputElement} */ (e.target);
  const id = box.dataset?.scriptPause;
  if (!id) return;
  const paused = !box.checked;
  const path = `/api/scripts/${encodeURIComponent(id)}/paused`;
  await act(
    () =>
      withPassword(
        (/** @type {Record<string, string>} */ extra) => api.put(path, { paused, ...extra }),
        t('scripts.pw_resume', 'This script was off before the update. Type your password to let it run again.')
      ),
    paused
      ? t('scripts.paused', 'Paused. It no longer runs on its schedule.')
      : t('scripts.resumed', 'It runs on its schedule again.')
  );
}

function onClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  if (target.id === 'scripts-add') {
    openSheet(null);
    return;
  }
  const id = /** @type {HTMLElement | null} */ (target.closest('[data-script-open]'))?.dataset.scriptOpen;
  const script = id && _view && (_view.scripts || []).find((s) => s.id === id);
  if (script) openSheet(script);
}

/** Jobs' "Open" on a script's run: that script's sheet opens with its last runs (the hint is used once). */
function showAsked() {
  let id = '';
  try {
    id = sessionStorage.getItem(SHOW_RUNS) || '';
    sessionStorage.removeItem(SHOW_RUNS);
  } catch {
    return; // no storage here: the card opens as it is
  }
  const script = id && (_view?.scripts || []).find((s) => s.id === id);
  if (script) openSheet(script, true);
}

/** Draws the card on System › Scheduled tasks (setui-b: it was on Security); false when it is not shown. */
export async function renderScriptsCard() {
  const anchor = document.getElementById('sec-outside-checks') || document.getElementById('sec-advisor-card');
  let box = document.getElementById('sec-scripts');
  if (!box && !anchor) return false;
  if (!box && anchor) {
    box = el('div', { id: 'sec-scripts', className: 'sth-part' });
    anchor.after(box);
  }
  const crumb = document.getElementById('scx-crumb'); // the page head's "Settings": back to the Overview
  if (crumb && !crumb.dataset.bound) {
    crumb.dataset.bound = '1';
    crumb.addEventListener('click', () => /** @type {any} */ (window).openManagementSection?.('settings/overview'));
  }
  try {
    _view = await api.get('/api/scripts');
  } catch (err) {
    // another administrator: a word on whose they are; an older server or no answer: nothing
    const other = /** @type {any} */ (err)?.status === 403;
    box.hidden = !other;
    if (other)
      box.replaceChildren(
        el('h3', { className: 'sth-h', textContent: t('scripts.title', 'Your own scripts') }),
        el(
          'div',
          { className: 'sth-box' },
          el('p', {
            className: 'sth-empty',
            textContent: t('scripts.main_only', 'Only the main administrator sees and changes scheduled scripts.'),
          })
        )
      );
    return false;
  }
  box.hidden = false;
  if (!box.dataset.bound) {
    box.dataset.bound = '1';
    box.addEventListener('click', onClick);
    box.addEventListener('change', onChange);
  }
  draw();
  showAsked();
  return true;
}

/** For tests: forget what was drawn. */
export function resetScriptsCardForTesting() {
  document.getElementById('scripts-sheet')?.remove();
  _view = null;
  _showing = null;
  if (_timer) clearInterval(_timer);
  _timer = null;
}
