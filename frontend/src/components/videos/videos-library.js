/**
 * Video settings → Folders: which folders feed Videos, how many videos each holds for this person,
 * whether Kib is reading one now or waits for its drive to wake, when each was last read and how
 * many files it could not read. From GET /api/videos/library, which reads Kib's records and never
 * a folder, so no drive wakes.
 *
 * Videos has no folder list of its own: these are the folders Kib reads (Settings → Kib), which also
 * feed Photos and search. People who manage Kib add folders here and, from each folder's ⋯ menu,
 * say what it holds when the guess from its names is wrong, press "Read again" (Kib's own reader,
 * which leaves sleeping drives asleep) or stop reading it. Everyone else sees the list without them.
 */
import { api } from '../../api.js';
import { currentLocale } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showDangerConfirm, showPromptToast, showToast } from '../../toast.js';
import { openMenu } from './videos-actions.js';

export const POLL_MS = 4000; // how often the view asks again while Kib reads
export const KINDS = ['auto', 'films', 'shows', 'home'];

/** "5 minutes ago", "yesterday", "3 days ago" (epoch seconds); "" for never. */
export function ago(secs, now = Date.now()) {
  if (!secs) return '';
  const diff = Math.round(Number(secs) - now / 1000);
  const steps = /** @type {const} */ ([
    ['year', 31536000],
    ['month', 2592000],
    ['week', 604800],
    ['day', 86400],
    ['hour', 3600],
    ['minute', 60],
  ]);
  const rtf = new Intl.RelativeTimeFormat(currentLocale(), { numeric: 'auto' });
  for (const [unit, size] of steps) {
    if (Math.abs(diff) >= size) return rtf.format(Math.round(diff / size), unit);
  }
  return rtf.format(0, 'minute');
}

/** Why the person sees no videos yet, in words (why = the server's reason). */
export function whyText(why, canManage) {
  const texts = {
    kib_off: canManage
      ? t(
          'vlib.why_kib_off',
          'Kib is turned off, so nothing reads your folders. Turn it on in Kib’s settings, the gear in Kib’s window.'
        )
      : t(
          'vlib.why_kib_off_ask',
          'Kib is turned off, so nothing reads the folders. Ask whoever runs this Kiboto to turn it on.'
        ),
    no_folders: canManage
      ? t('vlib.why_no_folders', 'No folder is read yet. Add the folders that hold your films and shows.')
      : t(
          'vlib.why_no_folders_ask',
          'No folder is read yet. Ask whoever runs this Kiboto to add the folders with films and shows.'
        ),
    reading: t('vlib.why_reading', 'Kib is reading your folders now. Videos appear here as it finds them.'),
    not_read: t('vlib.why_not_read', 'Kib has not read these folders yet. It reads them while their drives are awake.'),
    no_videos: t('vlib.why_no_videos', 'Kib read your folders and found no videos you may open.'),
  };
  return texts[why] || '';
}

function stateText(f) {
  if (f.state === 'reading') return t('vlib.state_reading', 'Reading now');
  if (f.state === 'waiting') return t('vlib.state_waiting', 'Waiting for its drive to wake');
  if (!f.last_read) return t('vlib.state_never', 'Not read yet');
  return t('vlib.state_ok', 'Up to date');
}

const kindNames = () => ({
  auto: t('vset.kind_auto', 'Kiboto guesses from the names'),
  films: t('vlib.kind_films', 'Films'),
  shows: t('vlib.kind_shows', 'TV shows'),
  home: t('vlib.kind_home', 'Home videos'),
});

const MOON = html`<svg class="vlib-moon" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>`;

/** One folder: its name, its state with the count of videos, what it holds, and ⋯ for managers. */
function folderHtml(f, manage) {
  // a folder that is up to date says how many videos it holds; one waiting or being read says only that
  const ok = f.state === 'ok' && f.last_read;
  const state = ok
    ? `${stateText(f)} · ${t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: f.count || 0 })}`
    : stateText(f);
  const read = f.last_read ? t('vlib.last_read', 'Read {when}', { when: ago(f.last_read) }) : '';
  const kind = f.kind && f.kind !== 'auto' ? kindNames()[f.kind] || f.kind : t('vsg.kind_auto', 'Kiboto guesses');
  return html`<li class="vlib-folder" data-vlib-folder="${f.path}" data-vlib-name="${f.name}" data-vlib-kind-now="${f.kind || 'auto'}" data-vlib-state="${f.state}">
    <div class="vlib-text">
      <span class="vlib-name" title="${f.path}">${f.name}</span>
      <span class="vlib-state is-${f.state}${!f.last_read && f.state === 'ok' ? ' is-never' : ''}" title="${read}">${f.state === 'waiting' ? MOON : html`<i class="vlib-dot" aria-hidden="true"></i>`}${state}</span>
      <span class="vlib-holds">${t('vsg.holds', 'Holds: {kind}', { kind })}</span>
      ${f.errors ? html`<span class="vlib-errors">${t('vlib.errors', 'Files it could not read: {n}', { n: f.errors })}</span>` : ''}
    </div>
    ${
      manage
        ? html`<button type="button" class="vlib-more-b" data-vlib-more="${f.path}" aria-haspopup="menu" aria-label="${t('vset.actions_for', 'Actions for {name}', { name: f.name })}" title="${t('vset.actions_for', 'Actions for {name}', { name: f.name })}"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg></button>`
        : ''
    }
  </li>`;
}

/** What Kib is doing now, in words (the Folders card's status line and the header's pill). */
export function readingText(lib) {
  const r = lib.reading || {};
  if (r.active) {
    return r.folder
      ? t('vlib.reading_in', 'Reading {folder}… Files read so far: {n}.', {
          folder: r.folder,
          n: r.files || 0,
        })
      : t('vlib.reading', 'Reading… Files read so far: {n}.', { n: r.files || 0 });
  }
  if (r.waiting)
    return t('vlib.waiting', 'Folders waiting for a drive to wake: {n}.', {
      n: r.waiting,
    });
  return t('vlib.idle', 'Kib is not reading anything now.');
}

/** Video settings' Folders card, from GET /api/videos/library. */
export function foldersHtml(lib) {
  const manage = Boolean(lib.can_manage);
  const folders = lib.folders || [];
  const empty = folders.filter((f) => !f.count && f.last_read);
  const shown = folders.filter((f) => f.count || !f.last_read);
  const why = whyText(lib.why, manage);
  const busy = Boolean(lib.reading && lib.reading.active);
  return html`<div class="vlib">
    <p class="vset-n">${t('vsg.folders_note', 'The same list feeds Photos and search.')}</p>
    <p class="vlib-status${busy ? ' is-reading' : ''}" role="status" aria-live="polite" data-vlib-status>${busy || (lib.reading && lib.reading.waiting) ? readingText(lib) : ''}</p>
    ${why ? html`<div class="vapp-empty is-inline" data-vlib-why="${lib.why}"><p>${why}</p></div>` : ''}
    ${shown.length ? html`<ul class="vlib-list" role="list">${shown.map((f) => folderHtml(f, manage))}</ul>` : ''}
    ${
      manage
        ? html`<div class="vset-acts"><button type="button" class="vset-btn" data-vlib-add><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>${t('vlib.add', 'Add a folder…')}</button>
          ${folders.length ? html`<button type="button" class="vset-btn" data-vlib-read-all ${busy ? html`disabled title="${t('vlib.busy_all', 'Kib is reading now. Try again when it has finished.')}" data-i18n-title="vlib.busy_all"` : ''}>${t('vlib.read_all', 'Read all again')}</button>` : ''}</div>`
        : html`<p class="vset-n" data-vlib-readonly>${t('vlib.read_only', 'Whoever runs this Kiboto chooses these folders. You see the ones you may open.')}</p>`
    }
    <p class="vset-n vlib-awake">${MOON}${t('vsg.awake', 'Folders are read while their drives are awake.')}</p>
    ${
      empty.length
        ? html`<details class="vlib-more"><summary>${t('vlib.no_videos_in', 'Folders with no videos ({n})', { n: empty.length })}</summary>
          <ul class="vlib-list" role="list">${empty.map((f) => folderHtml(f, manage))}</ul></details>`
        : ''
    }
    ${
      (lib.excluded || []).length
        ? html`<details class="vlib-more"><summary>${t('vlib.never_read', 'Never read ({n})', { n: lib.excluded.length })}</summary>
          <p class="vset-n">${t('vset.never_read_note', 'Kib never reads these folders, so no video in them shows in Cinema, Photos or search.')}</p>
          <ul class="vlib-plain" role="list">${lib.excluded.map((p) => html`<li class="vapp-sub" title="${p}">${p}</li>`)}</ul></details>`
        : ''
    }
  </div>`;
}

/** The ⋯ menu's entries for one folder: what it holds (a choice), Read again and Stop reading. */
export function folderEntries(row) {
  const d = row.dataset;
  const names = kindNames();
  return [
    { head: t('vset.kind_label', 'What it holds') },
    ...KINDS.map((k) => ({ act: 'kind', arg: k, label: names[k], checked: d.vlibKindNow === k })),
    ...(d.vlibState === 'reading' ? [] : [{ act: 'read', label: t('vlib.read_again', 'Read again') }]),
    { act: 'remove', label: t('vlib.remove', 'Stop reading') },
  ];
}

/**
 * The view's behaviour inside `body`: buttons, the kind choice and asking again while Kib reads.
 * host: {body, get, reload()}; returns {update(lib), destroy()}.
 */
export function bindLibrary(host) {
  let timer = /** @type {any} */ (null);
  let alive = true;

  function poll(lib) {
    clearTimeout(timer);
    if (alive && lib && lib.reading && lib.reading.active) timer = setTimeout(() => alive && host.reload(), POLL_MS);
  }

  /** Does it, then reads the view again; `said(error)` words a failure. */
  async function act(fn, said) {
    try {
      await fn();
      host.reload();
    } catch (err) {
      showToast(said(/** @type {any} */ (err)?.message || ''), 'error');
    }
  }

  const read = (paths) =>
    act(
      () =>
        api.post('/api/ai/index/sync', {
          path: paths[0],
          paths,
          recursive: true,
          background: true,
          respect_standby: true,
        }),
      (error) => t('vlib.read_failed', 'Kib could not start reading: {error}', { error })
    );

  function add() {
    const done = (picked) => {
      const path = String(picked || '')
        .trim()
        .replace(/\/+$/, '');
      if (path)
        act(
          () => api.post('/api/ai/folders', { action: 'add', target: 'watched', path }),
          (error) => t('vlib.add_failed', 'The folder could not be added: {error}', { error })
        );
    };
    const browse = /** @type {any} */ (window).openFolderBrowser;
    if (typeof browse === 'function') browse('/mnt/user/', done);
    else
      showPromptToast(
        t('vlib.add_title', 'Add a folder'),
        t('vlib.add_prompt', 'The folder that holds your videos:'),
        '/mnt/user/',
        done
      );
  }

  function remove(path) {
    const name = path.split('/').filter(Boolean).pop() || path;
    showDangerConfirm(
      t('vlib.remove_title', 'Stop reading {name}?', { name }),
      t(
        'vlib.remove_text',
        'Its videos leave Cinema, Photos and search for everyone. No file is deleted, and you can add the folder again.'
      ),
      () =>
        act(
          () => api.post('/api/ai/folders', { action: 'remove', target: 'watched', path }),
          (error) => t('vlib.remove_failed', 'The folder could not be removed: {error}', { error })
        ),
      null,
      { okText: t('vlib.remove', 'Stop reading') }
    );
  }

  const setKind = (path, kind) =>
    act(
      () => api.put('/api/videos/library/kind', { path, kind }),
      (error) => t('vlib.kind_failed', 'The choice could not be kept: {error}', { error })
    );

  /** The folder's ⋯ menu, over the window (a sheet at the bottom on phones). */
  function more(btn) {
    const row = /** @type {HTMLElement | null} */ (btn.closest('[data-vlib-folder]'));
    const path = row?.dataset.vlibFolder;
    if (!row || !path) return;
    const win = /** @type {HTMLElement} */ (host.body.closest('.os-window') || host.body);
    openMenu(win, btn, folderEntries(row), row.dataset.vlibName || path, (what, arg) => {
      if (what === 'kind') setKind(path, arg);
      else if (what === 'read') read([path]);
      else if (what === 'remove') remove(path);
    });
  }

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest('[data-vlib-more],[data-vlib-read-all],[data-vlib-add]');
    if (!el) return;
    const d = /** @type {HTMLElement} */ (el).dataset;
    if (d.vlibMore) more(el);
    else if ('vlibReadAll' in d)
      read(
        [...host.body.querySelectorAll('[data-vlib-folder]')]
          .map((f) => /** @type {HTMLElement} */ (f).dataset.vlibFolder || '')
          .filter(Boolean)
      );
    else if ('vlibAdd' in d) add();
  }

  host.body.addEventListener('click', onClick);
  return {
    update: poll,
    destroy() {
      alive = false;
      clearTimeout(timer);
      host.body.removeEventListener('click', onClick);
    },
  };
}
