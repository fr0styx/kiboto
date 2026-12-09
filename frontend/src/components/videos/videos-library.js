/**
 * Video settings → Folders: which folders feed Videos, how many videos each holds for this person,
 * whether Kib is reading one now or waits for its drive to wake, when each was last read and how
 * many files it could not read. From GET /api/videos/library, which reads Kib's records and never
 * a folder, so no drive wakes.
 *
 * Videos has no folder list of its own: these are the folders Kib reads (Settings → Kib), which also
 * feed Photos and search. People who manage Kib add and remove folders here, press "Read again"
 * (Kib's own reader, which leaves sleeping drives asleep) and say what a folder holds when the guess
 * from its names is wrong. Everyone else sees the list without the buttons.
 */
import { api } from '../../api.js';
import { currentLocale } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showDangerConfirm, showPromptToast, showToast } from '../../toast.js';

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
          'Kib is turned off, so nothing reads the folders. Ask whoever runs this NAS to turn it on.'
        ),
    no_folders: canManage
      ? t('vlib.why_no_folders', 'No folder is read yet. Add the folders that hold your films and shows.')
      : t(
          'vlib.why_no_folders_ask',
          'No folder is read yet. Ask whoever runs this NAS to add the folders with films and shows.'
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

function kindSelect(f) {
  const names = kindNames();
  return html`<label class="vapp-field is-inline vlib-kind"><span>${t('vset.kind_label', 'What it holds')}</span>
    <select class="vapp-select" data-vlib-kind="${f.path}">
      ${KINDS.map((k) => html`<option value="${k}" ${f.kind === k ? 'selected' : ''}>${names[k]}</option>`)}
    </select></label>`;
}

function folderHtml(f, manage) {
  const facts = [
    t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: f.count || 0 }),
    f.last_read ? t('vlib.last_read', 'Read {when}', { when: ago(f.last_read) }) : '',
  ].filter(Boolean);
  return html`<li class="vlib-folder" data-vlib-folder="${f.path}">
    <div class="vlib-main">
      <svg class="vlib-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
      <div class="vlib-text">
        <span class="vlib-name">${f.name}</span>
        <span class="vapp-sub" title="${f.path}">${f.path}</span>
        <span class="vlib-facts">
          <span class="vlib-state is-${f.state}${!f.last_read && f.state === 'ok' ? ' is-never' : ''}">${stateText(f)}</span>
          ${facts.map((x) => html`<span>${x}</span>`)}
          ${f.errors ? html`<span class="vlib-errors">${t('vlib.errors', 'Files it could not read: {n}', { n: f.errors })}</span>` : ''}
        </span>
      </div>
    </div>
    ${
      manage
        ? html`<div class="vlib-actions">
          ${kindSelect(f)}
          <div class="vlib-btns" role="group" aria-label="${t('vset.actions_for', 'Actions for {name}', { name: f.name })}">
            <button type="button" class="btn-pill-toggle is-small" data-vlib-read="${f.path}" aria-label="${t('vset.read_named', 'Read {name} again', { name: f.name })}" ${f.state === 'reading' ? html`disabled title="${t('vlib.busy', 'Kib is reading this folder now.')}" data-i18n-title="vlib.busy"` : ''}>${t('vlib.read_again', 'Read again')}</button>
            <button type="button" class="btn-pill-toggle is-small is-ghost" data-vlib-remove="${f.path}" aria-label="${t('vlib.remove_named', 'Stop reading {name}', { name: f.name })}">${t('vlib.remove', 'Stop reading')}</button>
          </div>
        </div>`
        : f.kind && f.kind !== 'auto'
          ? html`<p class="vapp-sub vlib-kind-ro">${t('vset.holds', 'What it holds: {kind}', { kind: kindNames()[f.kind] || f.kind })}</p>`
          : ''
    }
  </li>`;
}

/** The status line at the top: what Kib is doing now. */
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

/** Video settings' Folders section, from GET /api/videos/library. */
export function foldersHtml(lib) {
  const manage = Boolean(lib.can_manage);
  const folders = lib.folders || [];
  const empty = folders.filter((f) => !f.count && f.last_read);
  const shown = folders.filter((f) => f.count || !f.last_read);
  const why = whyText(lib.why, manage);
  return html`<div class="vlib">
    <p class="vapp-note vlib-intro">${t('vlib.intro', 'Videos shows the videos Kib finds in these folders. The same folders feed Photos and search.')}</p>
    ${manage ? html`<p class="vapp-note">${t('vset.kind_note', '“What it holds” tells Kiboto how to sort a folder when its guess from the names is wrong. Home videos, and videos in camera folders such as DCIM, always show, whatever age limit someone has.')}</p>` : ''}
    <p class="vlib-status${lib.reading && lib.reading.active ? ' is-reading' : ''}" role="status" aria-live="polite" data-vlib-status>${readingText(lib)}</p>
    ${why ? html`<div class="vapp-empty is-inline" data-vlib-why="${lib.why}"><p>${why}</p></div>` : ''}
    ${
      manage
        ? html`<div class="vapp-actions"><button type="button" class="btn-pill-toggle is-primary" data-vlib-add>${t('vlib.add', 'Add a folder…')}</button>
          ${folders.length ? html`<button type="button" class="btn-pill-toggle" data-vlib-read-all ${lib.reading && lib.reading.active ? html`disabled title="${t('vlib.busy_all', 'Kib is reading now. Try again when it has finished.')}" data-i18n-title="vlib.busy_all"` : ''}>${t('vlib.read_all', 'Read all again')}</button>` : ''}</div>`
        : html`<p class="vapp-note" data-vlib-readonly>${t('vlib.read_only', 'Whoever runs this NAS chooses these folders. You see the ones you may open.')}</p>`
    }
    ${shown.length ? html`<ul class="vlib-list" role="list">${shown.map((f) => folderHtml(f, manage))}</ul>` : ''}
    ${
      empty.length
        ? html`<details class="vlib-more"><summary>${t('vlib.no_videos_in', 'Folders with no videos ({n})', { n: empty.length })}</summary>
          <ul class="vlib-list" role="list">${empty.map((f) => folderHtml(f, manage))}</ul></details>`
        : ''
    }
    ${
      (lib.excluded || []).length
        ? html`<details class="vlib-more"><summary>${t('vlib.never_read', 'Never read ({n})', { n: lib.excluded.length })}</summary>
          <p class="vapp-note">${t('vset.never_read_note', 'Kib never reads these folders, so no video in them shows in Videos, Photos or search.')}</p>
          <ul class="vlib-plain" role="list">${lib.excluded.map((p) => html`<li class="vapp-sub" title="${p}">${p}</li>`)}</ul></details>`
        : ''
    }
    ${manage ? html`<div class="vapp-actions"><button type="button" class="btn-pill-toggle is-ghost is-small" data-vset-place="kib">${t('vset.open_kib', 'Folder list in Kib’s settings')}</button></div>` : ''}
  </div>`;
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
        'Its videos leave Videos, Photos and search for everyone. No file is deleted, and you can add the folder again.'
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

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest(
      '[data-vlib-read],[data-vlib-read-all],[data-vlib-add],[data-vlib-remove]'
    );
    if (!el) return;
    const d = /** @type {HTMLElement} */ (el).dataset;
    if (d.vlibRead) read([d.vlibRead]);
    else if ('vlibReadAll' in d)
      read(
        [...host.body.querySelectorAll('[data-vlib-folder]')]
          .map((f) => /** @type {HTMLElement} */ (f).dataset.vlibFolder || '')
          .filter(Boolean)
      );
    else if ('vlibAdd' in d) add();
    else if (d.vlibRemove) remove(d.vlibRemove);
  }

  function onChange(e) {
    const sel = /** @type {HTMLSelectElement} */ (e.target);
    if (!sel.matches?.('[data-vlib-kind]')) return;
    act(
      () => api.put('/api/videos/library/kind', { path: sel.dataset.vlibKind, kind: sel.value }),
      (error) => t('vlib.kind_failed', 'The choice could not be kept: {error}', { error })
    );
  }

  host.body.addEventListener('click', onClick);
  host.body.addEventListener('change', onChange);
  return {
    update: poll,
    destroy() {
      alive = false;
      clearTimeout(timer);
      host.body.removeEventListener('click', onClick);
      host.body.removeEventListener('change', onChange);
    },
  };
}
