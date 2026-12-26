// Photo settings (the boards PhotosSettings and PhotosSettingsPhone): the gear in Photos opens them
// over the app (the whole screen on a phone). A header with Back, "Changes save at once", a pill
// while Kib reads and Find a setting; then "For me", everyone's own (Looks; People and memories;
// Map; My phone and sharing) above "Household", for administrators only (Folders Photos reads,
// each with its state, the app that shows it and Take out of Photos; Kinds of photo; Faces with the
// face model and Immich). On a phone the For me | Household switch shows one of them at a time; on a
// desktop it jumps to it. Settings → My account and Kib's folder list open the same page. Every
// change is saved at once. Nothing here wakes a drive: folder states come from Kib's index.
import { formatBytes, formatDate, formatDateTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { trapFocus } from '../../utils.js';
import { errorText, photosApi } from './api.js';
import { bindModel, fetchErrorText, followDownload, modelHtml } from './face-model.js';
import { burstsCardWords } from './later-words.js';
import { switchFaces } from './people.js';

/** `faces`: whether face recognition is on, as Photos last heard (left out when it does not know);
 *  `reading`: the Library's status line (overview.reading), for the pill of anyone not an administrator.
 *  @typedef {{tab?: string, section?: string, faces?: boolean, reading?: any, onChange?: (prefs: any) => void, onPeople?: () => void, onClose?: () => void}} SheetOpts */

const SHEET = 'pa-settings';
const on = (/** @type {boolean} */ v) => raw(v ? ' checked' : '');
const picked = (/** @type {any} */ v, /** @type {any} */ want) => raw(String(v) === String(want) ? ' selected' : '');
const chevron = raw(
  '<svg class="pa-set-chev" viewBox="0 0 24 24" width="14" height="14" stroke="currentColor" stroke-width="2.5" fill="none" aria-hidden="true" focusable="false"><path d="M6 9l6 6 6-6"/></svg>'
);
const back = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2.5" fill="none" aria-hidden="true" focusable="false"><path d="M15 18l-6-6 6-6"/></svg>'
);
const icon = (/** @type {string} */ name, cls = '') =>
  html`<svg class="zi ${cls}" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;

/** One row: the words (and a note under them) and its control; a switch's whole row is its label. */
function row(/** @type {any} */ label, /** @type {any} */ control, /** @type {any} */ note = '', isSwitch = false) {
  const what = html`<span class="pa-set-what"><span class="pa-set-label">${label}</span>${note ? html`<span class="pa-set-note">${note}</span>` : ''}</span>`;
  return isSwitch
    ? html`<label class="pa-set-row is-switch">${what}${control}</label>`
    : html`<div class="pa-set-row">${what}${control}</div>`;
}

/** A labelled drop-down of the person's choices (on a phone the row is the button; the list is the phone's own). */
function choice(
  /** @type {string} */ key,
  /** @type {string} */ label,
  /** @type {[string, string][]} */ opts,
  /** @type {any} */ value
) {
  return html`<label class="pa-set-row is-pick"><span class="pa-set-what"><span class="pa-set-label">${label}</span></span>
    <span class="pa-set-pick"><select class="pa-set-select" data-pref="${key}">${opts.map(([v, words]) => html`<option value="${v}"${picked(value, v)}>${words}</option>`)}</select>${chevron}</span>
  </label>`;
}

/** A switch of the person's own (data-pref) or the household's (data-house). */
function toggle(
  /** @type {string} */ attr,
  /** @type {string} */ key,
  /** @type {string} */ label,
  /** @type {boolean} */ value,
  why = '',
  note = ''
) {
  const off = why ? html` disabled title="${why}"` : '';
  return row(
    label,
    html`<input type="checkbox" role="switch" class="pa-onoff" ${raw(`data-${attr}="${key}"`)}${on(value)}${off} />`,
    note,
    true
  );
}

/** A card of the grid, found again by `sec` (a section to open at). */
function card(/** @type {string} */ sec, /** @type {string} */ title, /** @type {any} */ body, head = '', cls = '') {
  return html`<section class="pa-set-card ${cls}" data-sec="${sec}"><div class="pa-set-card-head"><h4 class="pa-set-h">${title}</h4>${head}</div>${body}</section>`;
}

/** "8 Dec" for a skipped "12-08". */
export function skipText(/** @type {string} */ md) {
  const [m, d] = String(md || '')
    .split('-')
    .map(Number);
  if (!m || !d) return String(md || '');
  return formatDate(new Date(Date.UTC(2000, m - 1, d)), { day: 'numeric', month: 'short', timeZone: 'UTC' }, md);
}

/** People and memories: People, the people hidden, Memories, On this day and its skipped days, year albums. */
function peopleCard(/** @type {any} */ me, /** @type {any[]} */ people) {
  const hidden = new Set(me.hidden_people || []);
  const hide = people.length
    ? html`<details class="pa-set-more"><summary class="pa-set-sum"><span class="pa-set-faces" aria-hidden="true">${people
        .filter((p) => hidden.has(p.person_id))
        .slice(0, 2)
        .map(
          () => html`<span class="pa-set-face">?</span>`
        )}</span><span>${t('phset.hidden_n', '{n} hidden', { n: hidden.size })}</span></summary>
        <fieldset class="pa-who"><legend>${t('phs.hide_who', 'Hide these people from your People')}</legend>
          ${people.map((p) => html`<label class="kb-toggle"><input type="checkbox" data-hide-pid="${p.person_id}"${on(hidden.has(p.person_id))} /> <span>${p.name || t('photos.unnamed', 'Unnamed')}</span></label>`)}
        </fieldset></details>`
    : '';
  const reset = hidden.size
    ? html`<button type="button" class="pa-set-link" data-pref-reset>${t('phs.reset_people', 'Show everyone again')}</button>`
    : '';
  const skips = (me.skip_dates || []).map(
    (/** @type {string} */ d) =>
      html`<li><span class="pa-set-chip">${skipText(d)}<button type="button" class="pa-set-chip-x" data-skip-drop="${d}" title="${t('phs.skip_drop', 'Show {date} again', { date: skipText(d) })}" aria-label="${t('phs.skip_drop', 'Show {date} again', { date: skipText(d) })}">${icon('x')}</button></span></li>`
  );
  return card(
    'people',
    t('phset.people_h', 'People and memories'),
    html`${toggle('pref', 'people', t('phs.show_people', 'Show People'), me.people)}
      ${hide || reset ? html`<div class="pa-set-line">${hide}${reset}</div>` : ''}
      <div data-sec="memories">
        ${toggle('pref', 'memories', t('phb.show_memories', 'Show Memories'), me.memories !== false, '', t('phs.mem_note', 'Memories show only photos you may open.'))}
        ${toggle('pref', 'on_this_day', t('phs.on_this_day', 'Show On this day'), me.on_this_day)}
        <div class="pa-set-line pa-set-skips">${
          skips.length
            ? html`<span class="pa-set-note">${t('phset.skipped', 'Skipped:')}</span>
          <ul class="pa-skips" role="list">${skips}</ul>`
            : ''
        }
          <details class="pa-set-more"><summary class="pa-set-link">${t('phset.skip_a_date', 'Skip a date…')}</summary>
            <span class="pa-set-skipform"><input type="date" class="pa-input" data-skip-day data-i18n-aria-label="phs.skip_label" aria-label="${t('phs.skip_label', 'Skip a date in On this day')}" />
            <button type="button" class="btn-pill-toggle is-small" data-skip-add>${t('phs.skip_add', 'Skip')}</button></span>
          </details>
        </div>
        ${toggle('pref', 'year_albums', t('phs.year_albums', 'Show an album for each year'), me.year_albums)}
      </div>`
  );
}

/** "For me": everyone's own settings. `people` are the people in photos the person may open. */
/** @type {(() => {title: string, label: string, note: string}) | null} the "My edits" card's words, once loaded */
let editsWords = null;

export function mineHtml(/** @type {any} */ me, /** @type {any[]} */ people = []) {
  const seg = (/** @type {string} */ v, /** @type {string} */ words, /** @type {string} */ tip) =>
    html`<button type="button" class="pa-seg-btn" data-pref-seg="map_detail" data-v="${v}" title="${tip}" aria-pressed="${String(me.map_detail === v)}">${words}</button>`;
  const looks = card(
    'looks',
    t('phs.looks', 'Looks'),
    html`${choice(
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
      ${toggle('pref', 'square', t('photos.square', 'Square tiles'), Boolean(me.square), '', t('phset.square_note', 'Off: each photo keeps its shape.'))}`
  );
  const map = card(
    'map',
    t('photos.nav_map', 'Map'),
    html`${toggle('pref', 'map', t('phs.show_map', 'Show the map'), me.map)}
      <div class="pa-set-row is-stack"><span class="pa-set-what"><span class="pa-set-label" id="pa-set-detail">${t('phs.map_detail', 'Places on the map')}</span></span>
        <div class="pa-seg" role="group" aria-labelledby="pa-set-detail">${seg('coarse', t('ss.amount_less', 'Fewer'), t('phs.coarse', 'Fewer, larger areas'))}${seg('normal', t('phs.normal', 'In between'), t('phs.normal', 'In between'))}${seg('fine', t('ss.amount_more', 'More'), t('phs.fine', 'More, smaller areas'))}</div></div>`
  );
  const phone = card(
    'uploads',
    t('phset.phone_h', 'My phone and sharing'),
    html`${toggle('pref', 'my_uploads', t('phs.my_uploads', 'Show the photos I send from my phone'), me.my_uploads, '', t('phset.uploads_note', 'Phone uploads folder.'))}
      <div class="pa-set-line"><button type="button" class="pa-set-link is-go" data-open-backup>${t('phs.open_backup', 'Phone backup in Settings')}</button></div>
      <div class="pa-set-split" data-sec="sharing">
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
        ${toggle('pref', 'link_password', t('phs.link_password', 'Ask for a password for new links'), me.link_password, '', t('phset.pw_note', '“Never” always needs one.'))}
      </div>`
  );
  const words = burstsCardWords();
  const bursts = card(
    'rules',
    words.title,
    html`${toggle('pref', 'bursts', words.stack, Boolean(me.bursts), '', words.note)}
      <div class="pa-rules-slot" data-pa-rules></div>`
  );
  const w = editsWords?.();
  const edits = w ? card('edits', w.title, toggle('pref', 'sidecar', w.label, me.sidecar === true, '', w.note)) : '';
  return html`${looks}${peopleCard(me, people)}${map}${phone}${bursts}${edits}`;
}

const APP_WORDS = () => [
  ['both', t('phs.apps_both', 'Photos and Cinema')],
  ['photos', t('phs.apps_photos', 'Photos only')],
  ['videos', t('phs.apps_videos', 'Cinema only')],
];

/** A folder's name as the list shows it: the folder, after the one it is in when that is a person's or a share's. */
export function folderName(/** @type {string} */ path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  if (!parts.length) return path;
  return parts.length > 3 ? `${parts.at(-2)} › ${parts.at(-1)}` : /** @type {string} */ (parts.at(-1));
}

/** A folder's state line: reading now, waiting for its drive (a moon), or when it was read, and its photos. */
export function folderState(/** @type {any} */ f) {
  const n = t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: f.count || 0 });
  if (f.state === 'reading') return { cls: 'is-reading', text: `${t('vlib.state_reading', 'Reading now')} · ${n}` };
  if (f.state === 'waiting')
    return { cls: 'is-waiting', text: t('vlib.state_waiting', 'Waiting for its drive to wake') };
  if (!f.last_read) return { cls: 'is-never', text: t('vlib.state_never', 'Not read yet') };
  const when = formatDateTime(f.last_read, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  return { cls: 'is-ok', text: `${t('vlib.last_read', 'Read {when}', { when })} · ${n}` };
}

/** One folder Photos reads: its state, which app shows it, and its ⋯ menu (Take out of Photos). */
function folderHtml(/** @type {any} */ f) {
  const name = folderName(f.path);
  const st = folderState(f);
  return html`<li class="pa-set-folder" title="${f.path}">
    <span class="pa-set-fic" aria-hidden="true">${icon('folder')}</span>
    <span class="pa-set-fname"><strong>${name}</strong><span class="pa-set-fstate ${st.cls}">${st.cls === 'is-waiting' ? icon('moon', 'pa-set-moon') : html`<span class="pa-set-dot" aria-hidden="true"></span>`}<span>${st.text}</span></span></span>
    <label class="pa-set-shown"><span>${t('phset.shown_in', 'Shown in')}</span>
      <span class="pa-set-pick"><select class="pa-set-select" data-apps="${f.path}" aria-label="${t('phs.apps_for', 'Which app shows {name}', { name })}">
        ${APP_WORDS().map(([v, words]) => html`<option value="${v}"${picked(f.apps, v)}>${words}</option>`)}
      </select>${chevron}</span></label>
    ${
      f.apps === 'videos'
        ? html`<span class="pa-set-more-gap" aria-hidden="true"></span>`
        : html`<span class="pa-set-menu-at"><button type="button" class="pa-set-dots" data-folder-menu aria-haspopup="menu" aria-expanded="false" title="${t('phal.more', 'More for {name}', { name })}" aria-label="${t('phal.more', 'More for {name}', { name })}">${raw('<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true" focusable="false"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>')}</button>
          <span class="pa-set-menu" role="menu" hidden><button type="button" role="menuitem" class="pa-set-mi" data-folder-out="${f.path}" data-apps-now="${f.apps}">${t('phs.folder_out', 'Take out of Photos')}</button></span></span>`
    }
  </li>`;
}

/** The face model's part of Faces: on this NAS (with Delete model…), or the download and its state. */
function faceModelHtml(/** @type {any} */ faces) {
  const f = faces?.fetch;
  if (!f) return '';
  if (f.state !== 'ready') return modelHtml(faces);
  const size = formatBytes(f.download_bytes || f.total_bytes || 0, { decimals: 0, si: true });
  return html`<div class="pa-fm" data-fm-state="ready">
    ${f.error ? html`<p class="pa-note" role="alert">${fetchErrorText(f.error)}</p>` : ''}
    <div class="pa-set-model">${icon('check', 'pa-set-ok')}<span class="pa-set-what"><span class="pa-set-label">${t('phset.fm_on', 'Face model on this Kiboto')}</span><span class="pa-set-note">${t('phset.fm_kept', '{size} · kept when faces are off', { size })}</span></span></div>
    <div class="pa-set-line"><button type="button" class="btn-pill-toggle is-danger is-small" data-fm-delete>${t('phset.fm_delete', 'Delete model…')}</button>
      <button type="button" class="pa-set-link is-go" data-open-people>${t('phs.open_people', 'People settings')}</button></div>
  </div>`;
}

const DEVELOP_MB = [512, 1024, 2048, 4096, 8192];

/** Developing RAW photos on this NAS (LibRaw): the switch, and how much of them is kept. */
export function developHtml(/** @type {any} */ h) {
  const none = h.develop_ready ? '' : t('rawd.none', 'LibRaw is not on this Kiboto, so RAW photos show their preview.');
  const used = formatBytes(Number(h.develop_used) || 0);
  const sizes = DEVELOP_MB.map(
    (mb) => html`<option value="${mb}"${picked(h.develop_cache_mb, mb)}>${formatBytes(mb * 1048576)}</option>`
  );
  return html`${toggle('house', 'develop', t('rawd.switch', 'Develop RAW photos on this Kiboto'), Boolean(h.develop), none, none || t('rawd.note', 'Opening a RAW photo at full size, zooming in or downloading it as JPEG develops it here, one at a time. Off: the preview the camera stored is shown.'))}
    <label class="pa-set-row is-pick"><span class="pa-set-what"><span class="pa-set-label">${t('rawd.keep', 'Keep developed photos up to')}</span><span class="pa-set-note">${t('rawd.used', 'In use: {size}. The oldest go first.', { size: used })}</span></span>
      <span class="pa-set-pick"><select class="pa-set-select" data-develop-mb>${sizes}</select>${chevron}</span>
    </label>`;
}

/** "Household": the administrators' settings. `faces` is face recognition's state (null: unknown). */
export function householdHtml(/** @type {any} */ h, /** @type {any} */ faces = null) {
  const folders = h.folders || [];
  const total = folders
    .filter((/** @type {any} */ f) => f.apps !== 'videos')
    .reduce((n, /** @type {any} */ f) => n + (f.count || 0), 0);
  const noJxl = h.jxl_decoder ? '' : t('phs.jxl_none', 'This Kiboto cannot read JPEG XL yet.');
  const sharper = h.indexing?.sharper
    ? html` ${t('phs.ix_sharper', 'Photos waiting for a sharper, upright small picture: {n}. Each one is made while its drive is awake.', { n: h.indexing.sharper })}`
    : '';
  const count = folders.length
    ? html`<span class="pa-set-count">${t('offsite.folders_n', '{n, plural, one {# folder} other {# folders}}', { n: folders.length })} · ${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: total })}</span>`
    : '';
  const reading = h.indexing?.state === 'reading';
  const folderCard = card(
    'folders',
    t('phs.h_folders', 'Folders Photos reads'),
    html`<p class="pa-set-note">${t('phs.folders_note', 'One list for Photos, Cinema and search. Choose which app shows each folder; search reads them all.')}${sharper}</p>
      ${folders.length ? html`<ul class="pa-set-folders" role="list">${folders.map(folderHtml)}</ul>` : html`<p class="pa-set-note">${t('phs.folders_none', 'No folders yet. Add the folders that hold your photos.')}</p>`}
      <div class="pa-set-foot">
        <button type="button" class="btn-pill-toggle is-small" data-folder-add>${icon('plus')}<span>${t('phs.folder_add', 'Add a folder…')}</span></button>
        ${folders.length ? html`<button type="button" class="btn-pill-toggle is-small" data-scan ${reading ? html`disabled data-i18n-title="vlib.busy_all" title="${t('vlib.busy_all', 'Kib is reading now. Try again when it has finished.')}"` : ''}>${icon('refresh-cw')}<span>${t('vlib.read_all', 'Read all again')}</span></button>` : ''}
        <span class="pa-set-note pa-set-nowake">${icon('moon', 'pa-set-moon')}${t('phset.no_wake', 'Sleeping drives are never woken for this.')}</span>
      </div>`,
    count,
    'is-wide'
  );
  const types = card(
    'types',
    t('phs.h_types', 'Kinds of photo'),
    html`<p class="pa-set-note">${t('phs.types_note', 'JPEG, PNG, HEIC, HEIF, AVIF and DNG photos are always read.')}</p>
      ${toggle('house', 'raw', t('phs.raw', 'Also read RAW files from other cameras (through the preview inside them)'), h.raw)}
      ${toggle('house', 'jxl', t('phs.jxl', 'Also read JPEG XL photos'), h.jxl, noJxl, noJxl)}
      ${toggle('house', 'auto_add', t('phs.auto_add', 'Add Phone uploads folders and import destinations to Photos by themselves'), h.auto_add)}`
  );
  const developCard = card('develop', t('rawd.h', 'RAW photos'), developHtml(h));
  const faceCard = card(
    'faces',
    t('phs.h_faces', 'Face recognition'),
    html`${faces ? toggle('faces', 'on', t('phset.faces', 'Find faces in photos'), Boolean(faces.enabled), '', t('phs.faces_note', 'An administrator turns it on for the household; each person chooses under For me whether People shows for them.')) : ''}
      ${faceModelHtml(faces)}
      ${faces?.fetch?.state === 'ready' ? '' : html`<div class="pa-set-line"><button type="button" class="pa-set-link is-go" data-open-people>${t('phs.open_people', 'People settings')}</button></div>`}
      <div data-sec="immich">${toggle('house', 'immich', t('phs.immich', 'Show each person’s own Immich photos in Photos’ search'), h.immich, '', t('phs.immich_note', 'Only for people who connected their Immich account. Off until you turn it on.'))}</div>`
  );
  return html`${folderCard}${types}${developCard}${faceCard}`;
}

/** The pill in the header while Kib reads (or folders wait for their drive); nothing otherwise. */
export function pillHtml(/** @type {any} */ ix) {
  if (ix?.state === 'reading')
    return html`<span class="pa-set-pill is-reading" role="status"><span class="pa-set-dot" aria-hidden="true"></span>${t('phset.pill_reading', 'Kib is reading · {n} read so far', { n: Number(ix.files) || 0 })}</span>`;
  if (ix?.state === 'waiting' && ix.waiting)
    return html`<span class="pa-set-pill" role="status">${icon('moon', 'pa-set-moon')}${t('phset.pill_waiting', 'Folders waiting for a drive: {n}', { n: Number(ix.waiting) || 0 })}</span>`;
  return '';
}

/** The page's frame: Back, the title, the For me | Household switch (Household only for administrators), the find. */
export function sheetHtml(/** @type {boolean} */ admin, /** @type {string} */ tab, /** @type {any} */ ix = null) {
  const tabBtn = (/** @type {string} */ id, /** @type {string} */ words) =>
    html`<button type="button" class="pa-seg-btn" data-set-tab="${id}" aria-pressed="${String(tab === id)}">${words}</button>`;
  return html`<section class="${SHEET}" role="dialog" aria-modal="true" aria-labelledby="pa-set-title" data-pa-settings>
    <div class="pa-set-head">
      <button type="button" class="pa-set-back" data-set-close data-i18n-title="phset.back" title="${t('phset.back', 'Back to Photos')}" data-i18n-aria-label="phset.back" aria-label="${t('phset.back', 'Back to Photos')}">${back}<span class="pa-set-back-word" aria-hidden="true">${t('photos.title', 'Photos')}</span></button>
      <h2 class="pa-set-title" id="pa-set-title"><span class="pa-set-t-wide">${t('mgmt.title', 'Settings')}</span><span class="pa-set-t-narrow">${t('phs.title', 'Photo settings')}</span></h2>
      ${admin ? html`<div class="pa-seg pa-set-switch" role="group" data-i18n-aria-label="phs.title" aria-label="${t('phs.title', 'Photo settings')}">${tabBtn('me', t('phs.tab_me', 'For me'))}${tabBtn('household', t('phs.tab_household', 'Household'))}</div>` : ''}
      <span class="pa-set-saves">${icon('check', 'pa-set-ok')}${t('fmcfg.saves', 'Changes save at once')}</span>
      <span class="pa-set-pill-at" data-set-pill>${pillHtml(ix)}</span>
      <button type="button" class="pa-set-findbtn" data-set-findbtn data-i18n-title="mgmt.sidebar_search" title="${t('mgmt.sidebar_search', 'Find a setting')}" data-i18n-aria-label="mgmt.sidebar_search" aria-label="${t('mgmt.sidebar_search', 'Find a setting')}">${icon('search')}</button>
      <label class="pa-set-find">${icon('search', 'pa-set-find-ic')}<input type="search" class="pa-input" data-set-find maxlength="60" placeholder="${t('mgmt.sidebar_search', 'Find a setting')}" data-i18n-aria-label="mgmt.sidebar_search" aria-label="${t('mgmt.sidebar_search', 'Find a setting')}" /></label>
    </div>
    <div class="pa-set-panel" id="pa-set-panel" data-set-panel tabindex="-1"><p class="pa-note">${t('photos.loading', 'Reading…')}</p></div>
  </section>`;
}

/** Find a setting: keeps the rows (and their cards) whose words hold the words typed. */
export function applyFind(/** @type {HTMLElement} */ panel, /** @type {string} */ q) {
  const want = q.trim().toLocaleLowerCase();
  let any = false;
  panel.querySelectorAll('.pa-set-card').forEach((c) => {
    const title = (c.querySelector('.pa-set-h')?.textContent || '').toLocaleLowerCase();
    let shown = 0;
    c.querySelectorAll('.pa-set-row, .pa-set-folder').forEach((r) => {
      const hit = !want || title.includes(want) || (r.textContent || '').toLocaleLowerCase().includes(want);
      /** @type {HTMLElement} */ (r).hidden = !hit;
      if (hit) shown += 1;
    });
    /** @type {HTMLElement} */ (c).hidden = Boolean(want) && !shown && !title.includes(want);
    if (!(/** @type {HTMLElement} */ (c).hidden)) any = true;
  });
  const none = /** @type {HTMLElement|null} */ (panel.querySelector('[data-set-none]'));
  if (none) none.hidden = any;
}

/** Opens the page inside `win` (Photos' window). Resolves with the settings it read. */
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
  (win.querySelector('.pa-layout') || win).insertAdjacentHTML(
    'beforeend',
    String(sheetHtml(admin, tab, admin ? st.household.indexing : opts.reading))
  );
  const sheet = /** @type {HTMLElement} */ (win.querySelector('[data-pa-settings]'));
  const panel = /** @type {HTMLElement} */ (sheet.querySelector('[data-set-panel]'));
  const find = /** @type {HTMLInputElement} */ (sheet.querySelector('[data-set-find]'));
  // focus stays in the page (Tab, Escape) and goes back to the gear when it closes (OS10-UI-7)
  let untrap = () => {};
  const close = () => {
    untrap();
    sheet.remove();
    opts.onClose?.();
    /** @type {HTMLElement | null} */ (win.querySelector('[data-pa-gear]'))?.focus();
  };
  sheet.querySelector('[data-set-close]')?.addEventListener('click', close);
  untrap = trapFocus(sheet, close);
  // no list of people while face recognition is off: the server refuses it (409) and there is no one to hide
  const askPeople = st.me.people && opts.faces !== false;
  const [people, faces] = await Promise.all([
    askPeople
      ? photosApi.people().then(
          (r) => r?.people || [],
          () => []
        )
      : [],
    admin ? photosApi.faces().catch(() => null) : null,
    import('./edits-setting.js').then((m) => (editsWords = m.editsWords)).catch(() => null),
  ]);
  st.faces = faces;
  const draw = (/** @type {string} */ section = '') => {
    sheet
      .querySelectorAll('[data-set-tab]')
      .forEach((b) => b.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (b).dataset.setTab === tab)));
    // a redraw replaces the control that had the focus: the same control (or the panel) gets it back
    const had = /** @type {HTMLElement | null} */ (document.activeElement);
    const inside = Boolean(had && had !== panel && panel.contains(had));
    const again = inside && had ? sameControl(had) : '';
    panel.innerHTML = String(partsHtml(st, people, admin, tab));
    bindMine(panel, st, draw, opts);
    if (admin) bindHousehold(panel, st, draw, opts);
    applyFind(panel, find.value);
    if (inside) /** @type {HTMLElement} */ ((again && panel.querySelector(again)) || panel).focus();
    const at = section ? panel.querySelector(`[data-sec="${section}"]`) : null;
    if (at) /** @type {HTMLElement} */ (at).scrollIntoView?.({ block: 'start' });
  };
  sheet.querySelectorAll('[data-set-tab]').forEach((b) =>
    b.addEventListener('click', () => {
      tab = /** @type {HTMLElement} */ (b).dataset.setTab || 'me';
      draw(tab === 'household' ? 'household' : 'me'); // a phone shows that part; a desktop goes to it
    })
  );
  find.addEventListener('input', () => applyFind(panel, find.value));
  sheet.querySelector('[data-set-findbtn]')?.addEventListener('click', () => {
    sheet.classList.toggle('is-finding');
    if (sheet.classList.contains('is-finding')) find.focus();
  });
  draw(opts.section || '');
  /** @type {HTMLElement|null} */ (sheet.querySelector('[data-set-close]'))?.focus();
  return st;
}

/** For me, then Household for an administrator; `tab` is the part a phone shows. */
function partsHtml(
  /** @type {any} */ st,
  /** @type {any[]} */ people,
  /** @type {boolean} */ admin,
  /** @type {string} */ tab
) {
  const part = (
    /** @type {string} */ id,
    /** @type {string} */ title,
    /** @type {string} */ sub,
    /** @type {any} */ body
  ) =>
    html`<div class="pa-set-part${tab === id ? ' is-on' : ''}" data-sec="${id === 'me' ? 'me' : 'household'}">
      <h3 class="pa-set-part-h">${title} <span class="pa-set-part-sub">${sub}</span></h3>
      <div class="pa-set-grid">${body}</div></div>`;
  return html`${part('me', t('phs.tab_me', 'For me'), t('actv.for_me_sub', 'Only your account. Follows you to every device.'), mineHtml(st.me, people))}
    ${admin ? part('household', t('phs.tab_household', 'Household'), t('phset.house_note', 'Applies to everyone. Only administrators see and change these.'), householdHtml(st.household, st.faces)) : ''}
    <p class="pa-note" data-set-none hidden>${t('phset.find_none', 'No setting has these words.')}</p>`;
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
  panel.querySelectorAll('[data-pref-seg]').forEach((el) =>
    el.addEventListener('click', () => {
      const b = /** @type {HTMLElement} */ (el);
      if (b.getAttribute('aria-pressed') !== 'true') save({ [b.dataset.prefSeg || '']: b.dataset.v });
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
  // the rules' list fills its slot itself (rules.js, loaded when the card is drawn)
  const rules = /** @type {HTMLElement|null} */ (panel.querySelector('[data-pa-rules]'));
  if (rules) import('./rules.js').then((m) => m.fillRules(rules));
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
  const facesAgain = async () => {
    st.faces = await photosApi.faces().catch(() => st.faces);
    draw('faces');
  };
  panel.querySelectorAll('[data-house]').forEach((el) =>
    el.addEventListener('change', () => {
      const input = /** @type {HTMLInputElement} */ (el);
      run(() => photosApi.setHousehold({ [input.dataset.house || '']: input.checked }), '');
    })
  );
  panel.querySelector('[data-develop-mb]')?.addEventListener('change', (e) => {
    const mb = Number(/** @type {HTMLSelectElement} */ (e.target).value);
    run(() => photosApi.setHousehold({ develop_cache_mb: mb }), 'develop');
  });
  panel.querySelector('[data-faces="on"]')?.addEventListener('change', (e) =>
    switchFaces(
      /** @type {HTMLInputElement} */ (e.target),
      st.faces?.fetch,
      async (/** @type {any} */ body) => {
        await photosApi.setFaces(body).catch((/** @type {any} */ err) => showToast(errorText(err), 'error'));
        await facesAgain();
      },
      facesAgain
    )
  );
  bindModel(panel, facesAgain);
  followDownload(panel, st.faces, facesAgain);
  panel.querySelectorAll('[data-apps]').forEach((el) =>
    el.addEventListener('change', () => {
      const sel = /** @type {HTMLSelectElement} */ (el);
      run(() => photosApi.folderList({ action: 'apps', path: sel.dataset.apps, apps: sel.value }), 'folders');
    })
  );
  panel.querySelectorAll('[data-folder-menu]').forEach((el) =>
    el.addEventListener('click', () => {
      const menu = /** @type {HTMLElement|null} */ (el.nextElementSibling);
      if (!menu) return;
      menu.hidden = !menu.hidden;
      el.setAttribute('aria-expanded', String(!menu.hidden));
      if (!menu.hidden) /** @type {HTMLElement|null} */ (menu.querySelector('[role="menuitem"]'))?.focus();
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
    const done = (/** @type {string} */ chosen) => {
      const path = String(chosen || '')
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
    draw('folders');
  });
  panel.querySelectorAll('[data-open-people]').forEach((el) =>
    el.addEventListener('click', () => {
      panel.closest('[data-pa-settings]')?.remove();
      opts.onPeople?.();
    })
  );
}
