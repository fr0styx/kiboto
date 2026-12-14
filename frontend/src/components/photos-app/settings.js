// Photo settings: the gear in Photos' title bar opens them over the app (the whole screen on a
// phone). Two tabs: "For me", everyone's own (how Photos starts and sorts, People, Memories, the
// map, their phone uploads, album links), and "Household", for administrators only (the folders
// Photos reads, kinds of photo, faces, Immich, new folders, how far Kib got). Settings → My account
// and Kib's folder list open the same sheet. Every change is saved at once.
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { wireTablist } from '../tab-a11y.js';
import { trapFocus } from '../../utils.js';
import { errorText, photosApi } from './api.js';

/** `faces`: whether face recognition is on, as Photos last heard (left out when it does not know).
 *  @typedef {{tab?: string, section?: string, faces?: boolean, onChange?: (prefs: any) => void, onPeople?: () => void}} SheetOpts */

const SHEET = 'pa-settings';
const on = (/** @type {boolean} */ v) => raw(v ? ' checked' : '');
const picked = (/** @type {any} */ v, /** @type {any} */ want) => raw(String(v) === String(want) ? ' selected' : '');

/** A labelled drop-down of the person's choices. */
function choice(
  /** @type {string} */ key,
  /** @type {string} */ label,
  /** @type {[string, string][]} */ opts,
  /** @type {any} */ value
) {
  return html`<label class="pa-field pa-set-row"><span>${label}</span>
    <select class="pa-input" data-pref="${key}">${opts.map(([v, words]) => html`<option value="${v}"${picked(value, v)}>${words}</option>`)}</select>
  </label>`;
}

/** A switch of the person's own (data-pref) or the household's (data-house). */
function toggle(
  /** @type {string} */ attr,
  /** @type {string} */ key,
  /** @type {string} */ label,
  /** @type {boolean} */ value,
  why = ''
) {
  const off = why ? html` disabled title="${why}"` : '';
  return html`<label class="kb-toggle pa-set-row"><input type="checkbox" role="switch" ${raw(`data-${attr}="${key}"`)}${on(value)}${off} /> <span>${label}</span></label>`;
}

/** "For me": everyone's own settings. `people` are the people in photos the person may open. */
export function mineHtml(/** @type {any} */ me, /** @type {any[]} */ people = []) {
  const hidden = new Set(me.hidden_people || []);
  return html`<section class="pa-set-sec" data-sec="looks"><h3 class="pa-set-h">${t('phs.looks', 'Looks')}</h3>
      ${choice(
        'start',
        t('phs.start', 'Photos opens on'),
        [
          ['timeline', t('phb.library', 'Library')],
          ['folders', t('phs.folders', 'Folders')],
        ],
        me.start
      )}
      ${choice(
        'order',
        t('phs.order', 'Order'),
        [
          ['newest', t('phs.newest', 'Newest first')],
          ['oldest', t('phs.oldest', 'Oldest first')],
        ],
        me.order
      )}
      ${choice(
        'group',
        t('phs.group', 'Group photos by'),
        [
          ['day', t('phs.day', 'Day')],
          ['month', t('phs.month', 'Month')],
          ['year', t('phs.year', 'Year')],
        ],
        me.group
      )}
    </section>
    <section class="pa-set-sec" data-sec="people"><h3 class="pa-set-h">${t('photos.nav_people', 'People')}</h3>
      ${toggle('pref', 'people', t('phs.show_people', 'Show People'), me.people)}
      ${
        people.length
          ? html`<fieldset class="pa-who"><legend>${t('phs.hide_who', 'Hide these people from your People')}</legend>
            ${people.map((p) => html`<label class="kb-toggle"><input type="checkbox" data-hide-pid="${p.person_id}"${on(hidden.has(p.person_id))} /> <span>${p.name || t('photos.unnamed', 'Unnamed')}</span></label>`)}
          </fieldset>`
          : ''
      }
      ${hidden.size ? html`<button type="button" class="btn-pill-toggle is-small" data-pref-reset>${t('phs.reset_people', 'Show everyone again')}</button>` : ''}
    </section>
    <section class="pa-set-sec" data-sec="memories"><h3 class="pa-set-h">${t('phs.memories', 'Memories')}</h3>
      ${toggle('pref', 'memories', t('phb.show_memories', 'Show Memories'), me.memories !== false)}
      <p class="pa-note">${t('phs.mem_note', 'Memories show only photos you may open.')}</p>
      ${toggle('pref', 'on_this_day', t('phs.on_this_day', 'Show On this day'), me.on_this_day)}
      ${toggle('pref', 'year_albums', t('phs.year_albums', 'Show an album for each year'), me.year_albums)}
      <div class="pa-set-row pa-row">
        <label class="pa-field"><span>${t('phs.skip_label', 'Skip a date in On this day')}</span>
          <input type="date" class="pa-input" data-skip-day /></label>
        <button type="button" class="btn-pill-toggle is-small" data-skip-add>${t('phs.skip_add', 'Skip')}</button>
      </div>
      <ul class="pa-skips" role="list">${(me.skip_dates || []).map(
        (/** @type {string} */ d) =>
          html`<li><span>${d}</span> <button type="button" class="btn-pill-toggle is-ghost is-small" data-skip-drop="${d}" aria-label="${t('phs.skip_drop', 'Show {date} again', { date: d })}">${t('phs.unskip', 'Show again')}</button></li>`
      )}</ul>
    </section>
    <section class="pa-set-sec" data-sec="map"><h3 class="pa-set-h">${t('photos.nav_map', 'Map')}</h3>
      ${toggle('pref', 'map', t('phs.show_map', 'Show the map'), me.map)}
      ${choice(
        'map_detail',
        t('phs.map_detail', 'Places on the map'),
        [
          ['coarse', t('phs.coarse', 'Fewer, larger areas')],
          ['normal', t('phs.normal', 'In between')],
          ['fine', t('phs.fine', 'More, smaller areas')],
        ],
        me.map_detail
      )}
    </section>
    <section class="pa-set-sec" data-sec="uploads"><h3 class="pa-set-h">${t('phs.uploads', 'My phone uploads')}</h3>
      ${toggle('pref', 'my_uploads', t('phs.my_uploads', 'Show the photos I send from my phone'), me.my_uploads)}
      <button type="button" class="btn-pill-toggle is-small" data-open-backup>${t('phs.open_backup', 'Phone backup in Settings')}</button>
    </section>
    <section class="pa-set-sec" data-sec="sharing"><h3 class="pa-set-h">${t('phs.sharing', 'Sharing')}</h3>
      ${choice(
        'link_days',
        t('phs.link_days', 'A new album link ends after'),
        [
          ['7', t('phs.days7', '7 days')],
          ['30', t('phs.days30', '30 days')],
          ['0', t('phs.never', 'Never (needs a password)')],
        ],
        me.link_days
      )}
      ${toggle('pref', 'link_password', t('phs.link_password', 'Ask for a password for new links'), me.link_password)}
    </section>`;
}

const APP_WORDS = () => [
  ['both', t('phs.apps_both', 'Photos and Videos')],
  ['photos', t('phs.apps_photos', 'Photos only')],
  ['videos', t('phs.apps_videos', 'Videos only')],
];

/** One line on how far Kib got with Photos' folders. */
export function indexingText(/** @type {any} */ ix) {
  if (!ix) return '';
  const state = {
    reading: () => t('phs.ix_reading', 'Kib is reading folders now.'),
    waiting: () => t('phs.ix_waiting', 'Kib is waiting for a drive to wake.'),
    idle: () => t('phs.ix_idle', 'Kib is not reading right now.'),
  };
  const head = (/** @type {Record<string, () => string>} */ (state)[ix.state] || state.idle)();
  const counts = t(
    'phs.ix_counts',
    'Photos known: {photos}. Files read in the last run: {files}. Folders waiting: {waiting}.',
    {
      photos: ix.photos || 0,
      files: ix.files || 0,
      waiting: ix.waiting || 0,
    }
  );
  // photos indexed before the sharper, upright small pictures: made again in the background
  const sharper = ix.sharper
    ? ` ${t('phs.ix_sharper', 'Photos waiting for a sharper, upright small picture: {n}. Each one is made while its drive is awake.', { n: ix.sharper })}`
    : '';
  return `${head} ${counts}${sharper}`;
}

/** "Household": the administrators' settings. */
export function householdHtml(/** @type {any} */ h) {
  const folders = h.folders || [];
  const name = (/** @type {string} */ p) => p.split('/').filter(Boolean).pop() || p;
  const noJxl = h.jxl_decoder ? '' : t('phs.jxl_none', 'This NAS cannot read JPEG XL yet.');
  return html`<section class="pa-set-sec" data-sec="folders"><h3 class="pa-set-h">${t('phs.h_folders', 'Folders Photos reads')}</h3>
      <p class="pa-note">${t('phs.folders_note', 'One list for Photos, Videos and search. Choose which app shows each folder; search reads them all.')}</p>
      <ul class="pa-set-folders" role="list">${folders.map(
        (/** @type {any} */ f) => html`<li class="pa-set-folder">
          <span class="pa-set-fname"><strong>${name(f.path)}</strong><small>${f.path}</small></span>
          <select class="pa-input" data-apps="${f.path}" aria-label="${t('phs.apps_for', 'Which app shows {name}', { name: name(f.path) })}">
            ${APP_WORDS().map(([v, words]) => html`<option value="${v}"${picked(f.apps, v)}>${words}</option>`)}
          </select>
          ${f.apps === 'videos' ? '' : html`<button type="button" class="btn-pill-toggle is-ghost is-small" data-folder-out="${f.path}" data-apps-now="${f.apps}">${t('phs.folder_out', 'Take out of Photos')}</button>`}
        </li>`
      )}</ul>
      ${folders.length ? '' : html`<p class="pa-note">${t('phs.folders_none', 'No folders yet. Add the folders that hold your photos.')}</p>`}
      <button type="button" class="btn-pill-toggle is-primary is-small" data-folder-add>${t('phs.folder_add', 'Add a folder…')}</button>
    </section>
    <section class="pa-set-sec" data-sec="types"><h3 class="pa-set-h">${t('phs.h_types', 'Kinds of photo')}</h3>
      <p class="pa-note">${t('phs.types_note', 'JPEG, PNG, HEIC, HEIF, AVIF and DNG photos are always read.')}</p>
      ${toggle('house', 'raw', t('phs.raw', 'Also read RAW files from other cameras (through the preview inside them)'), h.raw)}
      ${toggle('house', 'jxl', t('phs.jxl', 'Also read JPEG XL photos'), h.jxl, noJxl)}
    </section>
    <section class="pa-set-sec" data-sec="faces"><h3 class="pa-set-h">${t('phs.h_faces', 'Face recognition')}</h3>
      <p class="pa-note">${t('phs.faces_note', 'An administrator turns it on for the household; each person chooses under For me whether People shows for them.')}</p>
      <button type="button" class="btn-pill-toggle is-small" data-open-people>${t('phs.open_people', 'People settings')}</button>
    </section>
    <section class="pa-set-sec" data-sec="immich"><h3 class="pa-set-h">Immich</h3>
      ${toggle('house', 'immich', t('phs.immich', 'Show each person’s own Immich photos in Photos’ search'), h.immich)}
      <p class="pa-note">${t('phs.immich_note', 'Only for people who connected their Immich account. Off until you turn it on.')}</p>
    </section>
    <section class="pa-set-sec" data-sec="new"><h3 class="pa-set-h">${t('phs.h_new', 'New photo folders')}</h3>
      ${toggle('house', 'auto_add', t('phs.auto_add', 'Add Phone uploads folders and import destinations to Photos by themselves'), h.auto_add)}
    </section>
    <section class="pa-set-sec" data-sec="indexing"><h3 class="pa-set-h">${t('phs.h_indexing', 'Reading photos')}</h3>
      <p class="pa-note" role="status" data-ix>${indexingText(h.indexing)}</p>
      <button type="button" class="btn-pill-toggle is-small" data-scan>${t('phs.scan', 'Scan now')}</button>
      <p class="pa-note">${t('phs.scan_note', 'Drives that are asleep are not woken: their folders are read the next time they are awake.')}</p>
    </section>`;
}

/** The sheet's frame: title, Close, the tabs (Household only for administrators), the panel. */
export function sheetHtml(/** @type {boolean} */ admin, /** @type {string} */ tab) {
  const tabBtn = (/** @type {string} */ id, /** @type {string} */ words) =>
    html`<button type="button" role="tab" class="btn-pill-toggle is-small${tab === id ? ' active' : ''}" data-set-tab="${id}" aria-selected="${tab === id}" data-tab-target="pa-set-panel">${words}</button>`;
  return html`<section class="${SHEET}" role="dialog" aria-modal="true" aria-labelledby="pa-set-title" data-pa-settings>
    <div class="pa-set-head">
      <h2 class="pa-title" id="pa-set-title">${t('phs.title', 'Photo settings')}</h2>
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-set-close>${t('diagnostics.close_btn', 'Close')}</button>
    </div>
    <div class="pa-set-tabs" role="tablist" data-i18n-aria-label="phs.title" aria-label="${t('phs.title', 'Photo settings')}">
      ${tabBtn('me', t('phs.tab_me', 'For me'))}${admin ? tabBtn('household', t('phs.tab_household', 'Household')) : ''}
    </div>
    <div class="pa-set-panel" id="pa-set-panel" data-set-panel tabindex="-1"><p class="pa-note">${t('photos.loading', 'Reading…')}</p></div>
  </section>`;
}

/** Opens the sheet inside `win` (Photos' window). Resolves with the settings it read. */
export async function openSettings(/** @type {HTMLElement} */ win, /** @type {SheetOpts} */ opts = {}) {
  win.querySelector('[data-pa-settings]')?.remove();
  let st;
  try {
    st = await photosApi.settings();
  } catch (err) {
    showToast(errorText(err), 'error');
    return null;
  }
  const admin = Boolean(st.is_admin && st.household);
  let tab = opts.tab === 'household' && admin ? 'household' : 'me';
  // inside the app's area, under the title bar, so the window's own buttons stay in reach
  (win.querySelector('.pa-layout') || win).insertAdjacentHTML('beforeend', String(sheetHtml(admin, tab)));
  const sheet = /** @type {HTMLElement} */ (win.querySelector('[data-pa-settings]'));
  const panel = /** @type {HTMLElement} */ (sheet.querySelector('[data-set-panel]'));
  // focus stays in the sheet (Tab, Escape) and goes back to the gear when it closes (OS10-UI-7)
  let untrap = () => {};
  const close = () => {
    untrap();
    sheet.remove();
    /** @type {HTMLElement | null} */ (win.querySelector('[data-pa-gear]'))?.focus();
  };
  sheet.querySelector('[data-set-close]')?.addEventListener('click', close);
  untrap = trapFocus(sheet, close);
  // no list of people while face recognition is off: the server refuses it (409) and there is no one to hide
  const askPeople = st.me.people && opts.faces !== false;
  const people = askPeople ? (await photosApi.people().catch(() => null))?.people || [] : [];
  const draw = (/** @type {string} */ section = '') => {
    sheet.querySelectorAll('[data-set-tab]').forEach((b) => {
      const sel = /** @type {HTMLElement} */ (b).dataset.setTab === tab;
      b.classList.toggle('active', sel);
      b.setAttribute('aria-selected', String(sel));
    });
    // a redraw replaces the control that had the focus: the same control (or the panel) gets it back
    const had = /** @type {HTMLElement | null} */ (document.activeElement);
    const inside = Boolean(had && had !== panel && panel.contains(had));
    const again = inside && had ? sameControl(had) : '';
    panel.innerHTML = String(tab === 'household' ? householdHtml(st.household) : mineHtml(st.me, people));
    if (tab === 'household') bindHousehold(panel, st, draw, opts);
    else bindMine(panel, st, draw, opts);
    if (inside) /** @type {HTMLElement} */ ((again && panel.querySelector(again)) || panel).focus();
    const at = section ? panel.querySelector(`[data-sec="${section}"]`) : null;
    if (at) /** @type {HTMLElement} */ (at).scrollIntoView?.({ block: 'start' });
  };
  sheet.querySelectorAll('[data-set-tab]').forEach((b) =>
    b.addEventListener('click', () => {
      tab = /** @type {HTMLElement} */ (b).dataset.setTab || 'me';
      draw();
    })
  );
  wireTablist(/** @type {HTMLElement} */ (sheet.querySelector('[role="tablist"]')));
  draw(opts.section || '');
  /** @type {HTMLElement|null} */ (sheet.querySelector('[data-set-close]'))?.focus();
  return st;
}

/** A selector that finds the same control after the panel is drawn again: its first data-* attribute. */
export function sameControl(/** @type {HTMLElement} */ el) {
  const attr = [...el.attributes].find((a) => a.name.startsWith('data-'));
  if (!attr) return '';
  return attr.value ? `[${attr.name}="${attr.value.replace(/["\\]/g, '\\$&')}"]` : `[${attr.name}]`;
}

/** Saves some of the person's own settings and redraws. */
async function saveMine(
  /** @type {any} */ st,
  /** @type {any} */ body,
  /** @type {(s?: string) => void} */ draw,
  /** @type {SheetOpts} */ opts
) {
  try {
    st.me = (await photosApi.setMine(body)).me;
    opts.onChange?.(st.me);
  } catch (err) {
    showToast(errorText(err), 'error');
  }
  draw();
}

function bindMine(
  /** @type {HTMLElement} */ panel,
  /** @type {any} */ st,
  /** @type {(s?: string) => void} */ draw,
  /** @type {SheetOpts} */ opts
) {
  const save = (/** @type {any} */ body) => saveMine(st, body, draw, opts);
  panel.querySelectorAll('[data-pref]').forEach((el) =>
    el.addEventListener('change', () => {
      const input = /** @type {HTMLInputElement} */ (el);
      const key = input.dataset.pref || '';
      if (input.type === 'checkbox') save({ [key]: input.checked });
      else save({ [key]: key === 'link_days' ? Number(input.value) : input.value });
    })
  );
  panel.querySelectorAll('[data-hide-pid]').forEach((el) =>
    el.addEventListener('change', () => {
      const ids = [...panel.querySelectorAll('[data-hide-pid]')]
        .filter((c) => /** @type {HTMLInputElement} */ (c).checked)
        .map((c) => Number(/** @type {HTMLElement} */ (c).dataset.hidePid));
      save({ hidden_people: ids });
    })
  );
  panel.querySelector('[data-pref-reset]')?.addEventListener('click', () => save({ hidden_people: [] }));
  panel.querySelector('[data-skip-add]')?.addEventListener('click', () => {
    const day = /** @type {HTMLInputElement} */ (panel.querySelector('[data-skip-day]')).value; // YYYY-MM-DD
    if (/^\d{4}-\d\d-\d\d$/.test(day)) save({ skip_dates: [...(st.me.skip_dates || []), day.slice(5)] });
  });
  panel.querySelectorAll('[data-skip-drop]').forEach((el) =>
    el.addEventListener('click', () => {
      const d = /** @type {HTMLElement} */ (el).dataset.skipDrop;
      save({ skip_dates: (st.me.skip_dates || []).filter((/** @type {string} */ x) => x !== d) });
    })
  );
  panel
    .querySelector('[data-open-backup]')
    ?.addEventListener('click', () =>
      /** @type {any} */ (window).openManagementSection?.('mgmt-sec-system-group', 'mgmt-pane-backups')
    );
}

function bindHousehold(
  /** @type {HTMLElement} */ panel,
  /** @type {any} */ st,
  /** @type {(s?: string) => void} */ draw,
  /** @type {SheetOpts} */ opts
) {
  const run = async (/** @type {() => Promise<any>} */ call, /** @type {string} */ section) => {
    try {
      await call();
      st.household = (await photosApi.settings()).household || st.household;
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    draw(section);
  };
  panel.querySelectorAll('[data-house]').forEach((el) =>
    el.addEventListener('change', () => {
      const input = /** @type {HTMLInputElement} */ (el);
      run(() => photosApi.setHousehold({ [input.dataset.house || '']: input.checked }), '');
    })
  );
  panel.querySelectorAll('[data-apps]').forEach((el) =>
    el.addEventListener('change', () => {
      const sel = /** @type {HTMLSelectElement} */ (el);
      run(() => photosApi.folderList({ action: 'apps', path: sel.dataset.apps, apps: sel.value }), 'folders');
    })
  );
  panel.querySelectorAll('[data-folder-out]').forEach((el) =>
    el.addEventListener('click', () => {
      const d = /** @type {HTMLElement} */ (el).dataset;
      // a folder Videos shows too stays on the list for Videos; one for Photos only leaves the list
      const body =
        d.appsNow === 'both'
          ? { action: 'apps', path: d.folderOut, apps: 'videos' }
          : { action: 'remove', path: d.folderOut };
      run(() => photosApi.folderList(body), 'folders');
    })
  );
  panel.querySelector('[data-folder-add]')?.addEventListener('click', () => {
    const done = (/** @type {string} */ picked) => {
      const path = String(picked || '')
        .trim()
        .replace(/\/+$/, '');
      if (path) run(() => photosApi.folderList({ action: 'add', path, apps: 'both' }), 'folders');
    };
    const browse = /** @type {any} */ (window).openFolderBrowser;
    if (typeof browse === 'function') browse('/mnt/user/', done);
    else showToast(t('phs.no_browser', 'The folder browser is not loaded yet. Try again in a moment.'), 'warn');
  });
  panel.querySelector('[data-scan]')?.addEventListener('click', async () => {
    try {
      const res = await photosApi.scanNow();
      st.household.indexing = res.indexing;
      const n = (res.waiting || []).length;
      showToast(
        n
          ? t(
              'phs.scan_waiting',
              'Kib reads the folders on drives that are awake. Folders waiting for a drive to wake: {n}.',
              { n }
            )
          : t('phs.scan_started', 'Kib is reading Photos’ folders.'),
        'success'
      );
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    draw('indexing');
  });
  panel.querySelector('[data-open-people]')?.addEventListener('click', () => {
    panel.closest('[data-pa-settings]')?.remove();
    opts.onPeople?.();
  });
}
