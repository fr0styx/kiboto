/**
 * Renaming several items at once with a live preview (FM phase 2): find and replace, numbering, or
 * the date a photo was taken. Each change of the fields shows the new names at once; the server
 * checks them in a trial run (POST /api/fs/rename-batch, dry_run) and says which ones can't be
 * used. Rename does them all or none, and the toast (and Ctrl+Z) gives the old names back.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast, showActionToast } from '../toast.js';
import { thumbKind } from './viewer-kit.js';
import { forgetUndo, lastUndo, rememberUndo } from './fm-undo.js';
import { openFmDialog, dlgButton } from './fm-dialog.js';
import { formatNumber } from '../format.js';

/** The most items one batch rename takes (the server's MAX_ITEMS in backend/api/files/batch.py). */
export const RENAME_MAX = 1000;

const CHECK_MS = 400;

/** A name as its stem and its extension (with the dot); folders and dot-files have none. */
export function splitName(name, isDir = false) {
  const n = String(name || '');
  const dot = n.lastIndexOf('.');
  if (isDir || dot <= 0 || dot === n.length - 1) return { stem: n, ext: '' };
  return { stem: n.slice(0, dot), ext: n.slice(dot) };
}

function escapeRe(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/** Find and replace in a name (in its stem only while the extension is kept). */
export function replaced(name, isDir, { find = '', replace = '', matchCase = false, keepExt = true }) {
  if (!find) return name;
  const re = new RegExp(escapeRe(find), matchCase ? 'g' : 'gi');
  if (!keepExt) return name.replace(re, replace);
  const { stem, ext } = splitName(name, isDir);
  return stem.replace(re, replace) + ext;
}

/** "Holiday 01.jpg", "Holiday 02.jpg", …: numbered in list order, wide enough for the last number. */
export function numberedNames(items, { base = '', start = 1, digits = 0, keepExt = true }) {
  const first = Number.isFinite(Number(start)) ? Math.max(0, Math.floor(Number(start))) : 1;
  const last = first + items.length - 1;
  const width = digits > 0 ? digits : Math.max(2, String(last).length);
  return items.map((it, i) => {
    const num = String(first + i).padStart(width, '0');
    const { stem, ext } = splitName(it.name, it.is_dir);
    const lead = String(base).trim() || stem;
    return `${lead} ${num}${keepExt ? ext : ''}`;
  });
}

/** A date taken ("2024-07-14T15:32:10", as the camera's clock said it) or a file time in seconds, as "2024-07-14 15.32.10". */
export function dateStamp(value) {
  if (typeof value === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d/.test(value)) {
    return value.slice(0, 19).replace('T', ' ').replace(/:/g, '.');
  }
  const d = new Date(Number(value) * 1000);
  if (Number.isNaN(d.getTime())) return '';
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}.${p(d.getMinutes())}.${p(d.getSeconds())}`;
}

/** Names from the date each photo was taken (its file date when unknown); the same second twice gets " (2)". */
export function datedNames(items, dates, { keepName = false } = {}) {
  const seen = new Map();
  return items.map((it) => {
    const { stem, ext } = splitName(it.name, it.is_dir);
    const stamp = dateStamp(dates[it.path] ?? it.mtime);
    if (!stamp) return it.name;
    let name = keepName ? `${stamp} ${stem}` : stamp;
    const n = (seen.get(name) || 0) + 1;
    seen.set(name, n);
    if (n > 1) name = `${name} (${n})`;
    return name + ext;
  });
}

/** The new name of every item for the chosen way. */
export function planNames(items, opts, dates = {}) {
  if (opts.mode === 'number') return numberedNames(items, opts);
  if (opts.mode === 'date') return datedNames(items, dates, opts);
  return items.map((it) => replaced(it.name, it.is_dir, opts));
}

/** The date each photo was taken, from Kib's photo index (one question per folder, at most five folders). */
export async function takenDates(items, apiGet = api.get) {
  const folders = [...new Set(items.map((it) => it.path.slice(0, it.path.lastIndexOf('/')) || '/'))].slice(0, 5);
  /** @type {Record<string, string>} */
  const dates = {};
  for (const folder of folders) {
    try {
      const res = await apiGet(`/api/fs/photo/timeline?folder=${encodeURIComponent(folder)}&limit=1000`);
      for (const day of res?.days || []) {
        for (const it of day.items || []) if (it.source !== 'mtime' && it.taken_at) dates[it.path] = it.taken_at;
      }
    } catch (err) {
      console.warn('Rename: no dates taken for', folder, err);
    }
  }
  return dates;
}

function field(id, label, input) {
  const wrap = document.createElement('label');
  wrap.className = 'fm-br-field';
  wrap.htmlFor = id;
  const span = document.createElement('span');
  span.textContent = label;
  input.id = id;
  wrap.append(span, input);
  return wrap;
}

/** @param {string|number} [value] @param {string} [type] */
function textInput(value = '', type = 'text') {
  const i = document.createElement('input');
  i.type = type;
  i.className = 'fm-br-input';
  i.value = String(value);
  i.spellcheck = false;
  return i;
}

function tick(id, label, on) {
  const wrap = document.createElement('label');
  wrap.className = 'fm-br-tick';
  const i = document.createElement('input');
  i.type = 'checkbox';
  i.id = id;
  i.checked = on;
  const span = document.createElement('span');
  span.textContent = label;
  wrap.append(i, span);
  return { wrap, input: i };
}

function modeChooser(hasPhotos) {
  const group = document.createElement('div');
  group.className = 'fm-chip-group fm-br-modes';
  group.setAttribute('role', 'radiogroup');
  group.setAttribute('aria-label', t('fmren.how', 'How to rename'));
  const modes = [
    ['replace', t('fmren.m_replace', 'Find and replace')],
    ['number', t('fmren.m_number', 'Number them')],
  ];
  if (hasPhotos) modes.push(['date', t('fmren.m_date', 'Date taken')]);
  for (const [value, label] of modes) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'fm-chip-scope';
    b.dataset.mode = value;
    b.setAttribute('role', 'radio');
    b.textContent = label;
    group.append(b);
  }
  return group;
}

/** The preview table: each name before and after, and the server's word where it can't be used. */
function previewRows(tbody, items, names, problems) {
  tbody.replaceChildren(
    ...items.map((it, i) => {
      const tr = document.createElement('tr');
      const before = document.createElement('td');
      before.textContent = it.name;
      const after = document.createElement('td');
      after.textContent = names[i];
      const said = document.createElement('td');
      const problem = problems[it.path];
      said.textContent = problem || (names[i] === it.name ? t('fmren.same', 'No change') : '');
      tr.classList.toggle('is-bad', Boolean(problem));
      tr.classList.toggle('is-same', names[i] === it.name);
      tr.append(before, after, said);
      return tr;
    })
  );
}

/**
 * Opens the dialog for `items` ({path, name, is_dir, mtime}); `onDone(dirs)` hears the folders that
 * changed after a rename or its undo.
 * @param {any[]} items
 * @param {(dirs: string[]) => void} [onDone]
 */
export function openBatchRename(items, onDone = () => {}) {
  const list = (items || []).filter((it) => it && it.name !== '..');
  if (list.length < 2) return null;
  if (list.length > RENAME_MAX) {
    // the server renames at most this many at once; it answered with a raw list of field errors
    showToast(
      t('fmren.too_many', 'At most {max} items can be renamed at once. Select fewer and rename them in parts.', {
        max: formatNumber(RENAME_MAX),
      }),
      'warning'
    );
    return null;
  }
  const hasPhotos = list.some((it) => !it.is_dir && thumbKind(it.name) === 'image');
  const dlg = openFmDialog({
    id: 'fm-batch-rename',
    title: t('fmren.title', '{n, plural, one {Rename # item} other {Rename # items}}', { n: list.length }),
    wide: true,
  });
  const opts = {
    mode: 'replace',
    find: '',
    replace: '',
    matchCase: false,
    keepExt: true,
    base: '',
    start: 1,
    digits: 0,
    keepName: false,
  };
  /** @type {Record<string, string>} */
  let dates = {};
  let datesAsked = false;
  /** @type {Record<string, string>} */
  let problems = {};
  let names = list.map((it) => it.name);
  let checkTimer = null;
  let asked = 0;
  let checkedOk = false;
  /** the last name check's failure, shown until the next check */
  let checkErr = '';

  const modes = modeChooser(hasPhotos);
  const fields = document.createElement('div');
  fields.className = 'fm-br-fields';
  const find = textInput();
  const repl = textInput();
  const base = textInput();
  base.placeholder = t('fmren.base_hint', 'Their own names');
  const start = textInput(1, 'number');
  start.min = '0';
  const matchCase = tick('fm-br-case', t('fmren.case', 'Match upper and lower case'), false);
  const keepExt = tick('fm-br-ext', t('fmren.keep_ext', 'Keep the extensions (.jpg, .pdf)'), true);
  const keepName = tick('fm-br-keep', t('fmren.keep_name', 'Keep the old name after the date'), false);
  const note = document.createElement('p');
  note.className = 'fm-br-note';
  note.setAttribute('aria-live', 'polite');
  const table = document.createElement('table');
  table.className = 'fm-br-table';
  const head = document.createElement('thead');
  head.innerHTML = '<tr><th scope="col"></th><th scope="col"></th><th scope="col"></th></tr>';
  const ths = head.querySelectorAll('th');
  ths[0].textContent = t('fmren.before', 'Now');
  ths[1].textContent = t('fmren.after', 'New name');
  ths[2].textContent = t('fmren.status', 'Note');
  const body = document.createElement('tbody');
  table.append(head, body);
  const wrap = document.createElement('div');
  wrap.className = 'fm-br-preview';
  wrap.append(table);

  const cancel = dlgButton(t('fm.cancel', 'Cancel'));
  const go = dlgButton(t('fmren.go', 'Rename'), 'is-primary');
  go.disabled = true;
  dlg.actions.append(cancel, go);
  dlg.body.append(modes, fields, note, wrap);
  cancel.addEventListener('click', dlg.close);

  const drawFields = () => {
    modes.querySelectorAll('[data-mode]').forEach((b) => {
      const on = /** @type {HTMLElement} */ (b).dataset.mode === opts.mode;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
    });
    if (opts.mode === 'number') {
      fields.replaceChildren(
        field('fm-br-base', t('fmren.base', 'Name'), base),
        field('fm-br-start', t('fmren.start', 'Start at'), start),
        keepExt.wrap
      );
    } else if (opts.mode === 'date') {
      fields.replaceChildren(keepName.wrap);
    } else {
      fields.replaceChildren(
        field('fm-br-find', t('fmren.find', 'Find'), find),
        field('fm-br-repl', t('fmren.replace', 'Replace with'), repl),
        matchCase.wrap,
        keepExt.wrap
      );
    }
  };

  const check = async () => {
    const changed = list
      .map((it, i) => ({ path: it.path, new_name: names[i] }))
      .filter((r, i) => r.new_name !== list[i].name);
    const mine = ++asked;
    if (!changed.length) {
      problems = {};
      checkedOk = false;
      draw(false);
      return;
    }
    try {
      const res = await api.post('/api/fs/rename-batch', { items: changed, dry_run: true });
      if (mine !== asked || !dlg.isOpen()) return;
      problems = {};
      for (const r of res?.results || []) {
        if (r && r.ok === false) problems[r.path] = r.text || r.detail || t('fmren.cant', "This name can't be used");
      }
      checkedOk = Boolean(res?.ok);
      checkErr = '';
    } catch (err) {
      if (mine !== asked) return;
      checkedOk = false;
      checkErr = err?.message || String(err);
    }
    draw(false);
  };

  const draw = (recheck = true) => {
    names = planNames(list, opts, dates);
    const count = names.filter((n, i) => n !== list[i].name).length;
    previewRows(body, list, names, recheck ? {} : problems);
    if (recheck) {
      checkedOk = false;
      checkErr = '';
      clearTimeout(checkTimer);
      checkTimer = setTimeout(check, CHECK_MS);
    }
    const bad = Object.keys(problems).length;
    go.disabled = recheck || !checkedOk || !count || bad > 0;
    go.textContent = count
      ? t('fmren.go_n', 'Rename {n, plural, one {# item} other {# items}}', { n: count })
      : t('fmren.go', 'Rename');
    if (!recheck && checkErr) note.textContent = checkErr;
    else if (!recheck && bad)
      note.textContent = t(
        'fmren.bad_n',
        '{n, plural, one {# name can’t be used} other {# names can’t be used}}: see the notes.',
        { n: bad }
      );
    else if (opts.mode === 'date') {
      const missing = list.filter((it) => !dates[it.path]).length;
      note.textContent = missing
        ? t(
            'fmren.no_date',
            '{n, plural, one {# item has} other {# items have}} no date taken, so the file’s date is used.',
            { n: missing }
          )
        : '';
    } else note.textContent = '';
  };

  modes.addEventListener('click', async (e) => {
    const b = /** @type {HTMLElement} */ (e.target).closest('[data-mode]');
    if (!b) return;
    opts.mode = /** @type {HTMLElement} */ (b).dataset.mode || 'replace';
    drawFields();
    if (opts.mode === 'date' && !datesAsked) {
      datesAsked = true;
      note.textContent = t('fmren.reading_dates', 'Reading the dates the photos were taken…');
      dates = await takenDates(list);
      if (!dlg.isOpen()) return;
    }
    draw();
  });
  const follow = (input, key, read = (v) => v) => {
    input.addEventListener('input', () => {
      opts[key] = read(input.type === 'checkbox' ? input.checked : input.value);
      draw();
    });
    input.addEventListener('change', () => {
      opts[key] = read(input.type === 'checkbox' ? input.checked : input.value);
      draw();
    });
  };
  follow(find, 'find');
  follow(repl, 'replace');
  follow(base, 'base');
  follow(start, 'start', (v) => Number(v) || 0);
  follow(matchCase.input, 'matchCase');
  follow(keepExt.input, 'keepExt');
  follow(keepName.input, 'keepName');

  go.addEventListener('click', async () => {
    const changed = list
      .map((it, i) => ({ path: it.path, new_name: names[i] }))
      .filter((r, i) => r.new_name !== list[i].name);
    if (!changed.length) return;
    go.disabled = true;
    try {
      const res = await api.post('/api/fs/rename-batch', { items: changed, dry_run: false });
      if (!res?.ok) {
        problems = {};
        for (const r of res?.results || []) if (r && r.ok === false) problems[r.path] = r.text || r.detail || '';
        checkedOk = false;
        draw(false);
        return;
      }
      dlg.close();
      const dirs = res.dirs || [];
      onDone(dirs);
      if (res.undo_token) {
        rememberUndo({ kind: 'batch', token: res.undo_token, dirs });
        showActionToast(
          t('fmren.done', '{n, plural, one {Renamed # item} other {Renamed # items}}', {
            n: res.renamed || changed.length,
          }),
          t('fm.undo', 'Undo'),
          () => undoBatch(res.undo_token, onDone)
        );
      }
    } catch (err) {
      showToast(
        t('fmren.failed', 'The items were not renamed: {error}', { error: err?.message || String(err) }),
        'error'
      );
      go.disabled = false;
    }
  });

  drawFields();
  draw();
  find.focus();
  return dlg;
}

/**
 * Gives a batch rename's items their old names back.
 * @param {string} token
 * @param {(dirs: string[]) => void} [onDone]
 */
export async function undoBatch(token, onDone = () => {}) {
  const last = /** @type {any} */ (lastUndo());
  if (last?.kind === 'batch' && last.token === token) forgetUndo(); // Ctrl+Z won't ask twice
  try {
    const res = await api.post('/api/fs/rename-batch/undo', { token });
    onDone(res?.dirs || []);
    showToast(
      res?.ok
        ? t('fmren.undone', 'The old names are back.')
        : t('fmren.undone_part', 'Some items could not get their old names back.'),
      res?.ok ? 'success' : 'warning'
    );
    return res;
  } catch (err) {
    showToast(err?.message || String(err), 'error');
    return null;
  }
}
