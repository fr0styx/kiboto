/**
 * Bring photos home (NFEAT-3; filescv-e, the board FilesImport): one guided dialog in three steps.
 * 1. Where from: a Google Photos export, an iCloud Photos export (their .zip parts or the folder they
 *    unpack to), or straight from iCloud Photos with an Apple ID.
 * 2. Check (the export is looked at: zip directories and file names only) or Sign in (the Apple ID,
 *    then the code Apple sends; the password is used for that sign-in only and never kept).
 * 3. Where to: the folder, the space it needs against what is free there, how the photos are filed
 *    (a folder per year and month they were taken), and Bring them home, which runs as a job.
 * Right-clicking an export or a folder in Files skips step 1; Files › New and the empty Photos
 * page start at it.
 */
import { api } from '../api.js';
import { html, raw } from '../html.js';
import { formatBytes, formatDateTime, formatNumber } from '../format.js';
import { loadTexts, t } from '../i18n.js';
import { showToast } from '../toast.js';
import { placesFrom } from './fm-places.js';
import '../styles/photo-import-lazy.css';

await loadTexts('phimp');

const ID = 'modal-photo-import';
const svg = (d, cls = 'phi-ic') =>
  raw(
    `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${d}</svg>`
  );
const ICON = {
  home: '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>',
  cloud: '<path d="M7 18h10a4 4 0 0 0 .5-8A6 6 0 0 0 6 9.5 4.3 4.3 0 0 0 7 18z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  alert: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5M12 16.5h.01"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
  person: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
};

/** @typedef {'google' | 'icloud' | 'direct'} Source */
/** The open dialog's state; a new one with every open. */
let S = /** @type {any} */ ({});
let turn = 0; // a reply that arrives after the dialog moved on (closed, Back) is dropped

function close() {
  turn++;
  document.getElementById(ID)?.remove();
}

const modal = () => /** @type {HTMLElement | null} */ (document.getElementById(ID));
const $ = (/** @type {string} */ sel) => /** @type {any} */ (modal()?.querySelector(sel));

// ---------- where things are, in Files' words ----------

/** "My files › Downloads" for a path inside a named place; the path itself elsewhere. */
export function placeWords(path, roots = S.roots) {
  const p = String(path || '').replace(/\/+$/, '');
  const place = placesFrom(roots).find((n) => p === n.path || p.startsWith(`${n.path}/`));
  if (!place) return p;
  return [place.name, ...p.slice(place.path.length).split('/').filter(Boolean)].join(' › ');
}

/** Free bytes where `path` is, from the places' last reading (no drive is woken), or null. */
export function freeAt(path, roots = S.roots) {
  const p = String(path || '');
  const inside = (/** @type {any} */ h) =>
    h && (p === h.path || p.startsWith(`${String(h.path).replace(/\/+$/, '')}/`));
  const own = (roots?.household || []).find(inside);
  const free = (own || placesFrom(roots).find((n) => inside(n))?.place)?.space?.free;
  return typeof free === 'number' ? free : null;
}

/** "Needs about 38 GB. 162 GB free there.", or '' when the size is not known. */
export function spaceText(bytes, free) {
  if (!bytes && free === null) return '';
  if (!bytes) return t('fmhome.free', '{size} free', { size: formatBytes(/** @type {number} */ (free)) });
  if (free === null) return t('phi.space_need', 'Needs about {size}.', { size: formatBytes(bytes) });
  return t('phi.space', 'Needs about {size}. {free} free there.', {
    size: formatBytes(bytes),
    free: formatBytes(free),
  });
}

/** What the last iCloud download did, in a sentence. */
export function lastDownloadText(last) {
  if (!last) return '';
  return t('ic.last', 'Last download {when}: {imported} brought home, {duplicates} already there.', {
    when: formatDateTime(last.at * 1000),
    imported: last.imported || 0,
    duplicates: last.duplicates || 0,
  });
}

const kindText = (kind) =>
  ({
    google: t('phi.found_google', 'A Google Photos export'),
    icloud: t('phi.found_icloud', 'An iCloud Photos export'),
    direct: t('phi.src_direct', 'Straight from iCloud Photos'),
  })[kind] || t('phi.found_folder', 'A folder');

// ---------- the frame every step shares ----------

function steps(now) {
  const second = S.source === 'direct' ? t('ic.sign_in', 'Sign in') : t('phi.step_check', 'Check');
  const names = [t('phi.step_from', 'Where from'), second, t('phi.step_to', 'Where to')];
  return html`<ol class="phi-steps">
    ${names.map((name, i) => {
      const st = i + 1 < now ? 'done' : i + 1 === now ? 'now' : 'next';
      return html`<li class="phi-step is-${st}" aria-current="${st === 'now' ? 'step' : 'false'}">
        <span class="phi-step-n">${st === 'done' ? svg(ICON.check, 'phi-ic-sm') : i + 1}</span>
        <span class="phi-step-name">${name}</span>
      </li>`;
    })}
  </ol>`;
}

const btn = (id, label, primary = false, extra = '') =>
  html`<button type="button" class="btn-pill-toggle${primary ? ' is-primary' : ''}" id="${id}"${raw(extra)}>${label}</button>`;

/** Draws one step: header (title and what it is about), the tracker, the body and the buttons. */
function frame(/** @type {{ sub: string, step: number, body: any, actions: any, cloud?: boolean }} */ v) {
  let m = modal();
  if (!m) {
    m = document.createElement('div');
    m.id = ID;
    m.className = 'dlg-modeless open';
    m.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        close();
      }
    });
    document.body.appendChild(m);
  }
  const shut = t('diagnostics.close_btn', 'Close');
  m.innerHTML = html`<div class="smart-modal-window phi-window" role="dialog" aria-labelledby="phi-title" data-dock-icon="#i-image">
    <div class="phi-head">
      <span class="phi-tile${v.cloud ? ' is-cloud' : ''}">${svg(v.cloud ? ICON.cloud : ICON.home)}</span>
      <div class="phi-head-text">
        <h2 class="phi-title" id="phi-title">${t('phi.title', 'Bring photos home')}</h2>
        <p class="phi-sub">${v.sub}</p>
      </div>
      <button type="button" class="btn-pill-toggle is-ghost phi-x" id="phi-close" title="${shut}" aria-label="${shut}">${svg(ICON.close)}</button>
    </div>
    ${steps(v.step)}
    <div class="phi-body" aria-live="polite">${v.body}</div>
    <div class="phi-actions">${v.actions}</div>
  </div>`;
  $('#phi-close').addEventListener('click', close);
  return m;
}

const on = (sel, fn) => $(sel)?.addEventListener('click', fn);
const field = (id, icon, text, muted = false) =>
  html`<span class="phi-field${muted ? ' is-muted' : ''}" id="${id}">${svg(icon)}<span class="phi-field-text">${text}</span></span>`;

function chooseFolder(start, picked) {
  const browse = /** @type {any} */ (window).openFolderBrowser;
  if (typeof browse === 'function')
    browse(start, (p) => {
      if (p) picked(p);
    });
}

// ---------- step 1: where from ----------

function sourceView() {
  turn++;
  const card = (/** @type {Source} */ src, title, note) =>
    html`<label class="phi-src${S.source === src ? ' is-on' : ''}">
      <input type="radio" name="phi-src" value="${src}"${raw(S.source === src ? ' checked' : '')} />
      <span class="phi-dot" aria-hidden="true"></span>
      <span class="phi-src-text"><b>${title}</b><span>${note}</span></span>
    </label>`;
  const exp = S.source !== 'direct';
  const name = S.exportPath.replace(/\/+$/, '').split('/').pop();
  const parent = S.exportPath.replace(/\/+$/, '').split('/').slice(0, -1).join('/');
  const why = t('phi.pick_first', 'Choose the export first.');
  const ready = !exp || Boolean(S.exportPath);
  frame({
    sub: t('phi.sub', 'Copy your photos from Google or Apple onto this Kiboto'),
    step: 1,
    body: html`<fieldset class="phi-srcs">
        <legend class="phi-h">${t('phi.where', 'Where are your photos?')}</legend>
        ${card('google', kindText('google'), t('phi.src_google_note', 'The .zip files from Google Takeout, or the folder they unpack to'))}
        ${card('icloud', kindText('icloud'), t('phi.src_icloud_note', 'The .zip files Apple sends from privacy.apple.com, or their folder'))}
        ${card('direct', kindText('direct'), t('phi.src_direct_note', 'Sign in with your Apple ID. Kiboto downloads every photo.'))}
      </fieldset>
      ${
        exp
          ? html`<div class="phi-group">
            <span class="phi-h" id="phi-export-h">${t('phi.export', 'The export')}</span>
            <div class="phi-row">
              ${field('phi-export', ICON.file, S.exportPath ? name : why, !S.exportPath)}
              ${btn('phi-choose-export', t('phi.browse', 'Choose…'), false, ' aria-describedby="phi-export-h"')}
            </div>
            <p class="phi-note">${S.exportPath ? `${t('phi.export_in', 'In {place}.', { place: placeWords(parent) })} ` : ''}${t('phi.export_note', 'Upload the .zip files to this Kiboto first, or pick the folder they unpack to.')}</p>
          </div>`
          : ''
      }`,
    actions: html`${btn('phi-cancel', t('common.cancel', 'Cancel'))}
      ${btn('phi-next', t('common.next', 'Next'), true, ready ? '' : ` disabled title="${why}"`)}`,
  });
  modal()
    ?.querySelectorAll('input[name="phi-src"]')
    .forEach((r) =>
      r.addEventListener('change', () => {
        S.source = /** @type {HTMLInputElement} */ (r).value;
        sourceView();
        /** @type {HTMLElement} */ ($(`input[value="${S.source}"]`))?.focus();
      })
    );
  on('#phi-cancel', close);
  on('#phi-choose-export', () =>
    chooseFolder(parent || S.folder || S.roots?.home?.path || '', (p) => {
      S.exportPath = p;
      sourceView();
      $('#phi-next')?.focus();
    })
  );
  on('#phi-next', () => (S.source === 'direct' ? directView() : checkView()));
  /** @type {HTMLElement} */ ($('input[name="phi-src"]:checked'))?.focus();
}

// ---------- step 2: the check (exports) ----------

async function checkView() {
  const mine = ++turn;
  const look = (text) =>
    frame({
      sub: kindText(S.source),
      step: 2,
      body: html`<p class="phi-found" id="phi-found">${text}</p>`,
      actions: btn('phi-back', t('fm.back', 'Back')),
    });
  look(t('phi.looking', 'Looking at the export…'));
  on('#phi-back', sourceView);
  /** @type {HTMLElement} */ ($('#phi-back'))?.focus();
  let info;
  try {
    info = await api.get(`/api/media/photo-import/inspect?path=${encodeURIComponent(S.exportPath)}`);
  } catch (err) {
    info = { error: /** @type {Error} */ (err).message || t('phi.failed_read', 'The export could not be read.') };
  }
  await S.rootsP;
  if (mine !== turn) return;
  if (info.error || !(info.photos || info.videos)) {
    look(info.error || t('phi.none', 'There are no photos or videos in it.'));
    on('#phi-back', sourceView);
    /** @type {HTMLElement} */ ($('#phi-back'))?.focus();
    return;
  }
  S.info = info;
  if (info.kind === 'google' || info.kind === 'icloud') S.source = info.kind;
  const home = String(S.roots?.home?.path || '');
  // the board's default: My files › Photos for an export in the person's own folder; else beside it
  S.dest = home && S.exportPath.startsWith(`${home}/`) ? defaultDest() : info.destination || '';
  whereView();
}

// ---------- step 2: the sign-in (straight from iCloud) ----------

const adpBox = () =>
  html`<p class="phi-warn">${svg(ICON.alert)}<span>${t('phi.adp', 'Advanced Data Protection on? On the iPhone, turn on “Access iCloud Data on the Web” in iCloud settings first.')}</span></p>`;
const lockLine = (text) => html`<p class="phi-lock">${svg(ICON.lock)}<span>${text}</span></p>`;

async function directView() {
  const mine = ++turn;
  frame({
    sub: kindText('direct'),
    step: 2,
    cloud: true,
    body: html`<p class="phi-found">${t('ic.looking', 'Checking the iCloud sign-in…')}</p>`,
    actions: btn('phi-back', t('fm.back', 'Back')),
  });
  on('#phi-back', sourceView);
  let st;
  try {
    st = await api.get('/api/media/icloud');
  } catch (err) {
    if (mine !== turn) return;
    $('.phi-found').textContent = /** @type {Error} */ (err).message;
    return;
  }
  await S.rootsP;
  if (mine !== turn) return;
  if (!S.dest) S.dest = defaultDest();
  route(st);
}

function route(st) {
  S.ic = st;
  if (st.needs_code) codeView();
  else if (st.signed_in) whereView();
  else signInView();
}

function signInView() {
  turn++;
  const st = S.ic || {};
  frame({
    sub: kindText('direct'),
    step: 2,
    cloud: true,
    body: html`${st.error ? html`<p class="phi-found">${t('ic.again', 'Apple asks you to sign in again.')}</p>` : ''}
      <label class="phi-h" for="ic-id">${t('ic.apple_id', 'Apple ID')}</label>
      <input class="phi-input" id="ic-id" type="email" autocomplete="username" spellcheck="false" value="${st.apple_id || ''}" />
      <label class="phi-h" for="ic-pw">${t('ic.password', 'Password')}</label>
      <input class="phi-input" id="ic-pw" type="password" autocomplete="current-password" />
      ${lockLine(t('phi.pw_note', 'Your Apple password is used for this sign-in only. Kiboto does not keep it.'))}
      ${adpBox()}`,
    actions: html`${btn('phi-back', t('fm.back', 'Back'))}${btn('ic-sign-in', t('ic.sign_in', 'Sign in'), true)}`,
  });
  on('#phi-back', sourceView);
  const go = $('#ic-sign-in');
  const submit = async () => {
    const pw = $('#ic-pw');
    go.disabled = true;
    try {
      const next = await api.post('/api/media/icloud/sign-in', {
        apple_id: $('#ic-id').value.trim(),
        password: pw.value,
      });
      route(next);
    } catch (err) {
      pw.value = ''; // the password never stays in the page longer than one try
      go.disabled = false;
      showToast(/** @type {Error} */ (err).message, 'error');
    }
  };
  go.addEventListener('click', submit);
  $('#ic-pw').addEventListener('keydown', (/** @type {KeyboardEvent} */ e) => {
    if (e.key === 'Enter') submit();
  });
  /** @type {HTMLElement} */ ($(st.apple_id ? '#ic-pw' : '#ic-id')).focus();
}

const appleCard = (label, who, act) =>
  html`<div class="phi-card phi-apple">${svg(ICON.person)}
    <span class="phi-apple-text">${label ? html`<span>${label}</span>` : ''}<b>${who}</b></span>${act}</div>`;

function codeView() {
  turn++;
  const st = S.ic || {};
  frame({
    sub: kindText('direct'),
    step: 2,
    cloud: true,
    body: html`${appleCard(t('ic.apple_id', 'Apple ID'), st.apple_id || '', btn('ic-change', t('myac.change', 'Change')))}
      <label class="phi-h phi-code-h" for="ic-code">${t('ic.code_sent', 'Apple sent a code to your iPhone, iPad or Mac')}</label>
      <div class="phi-code">
        <input class="phi-code-input" id="ic-code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" aria-describedby="phi-code-help" />
        ${[0, 1, 2, 3, 4, 5].map(() => html`<span class="phi-box" aria-hidden="true"></span>`)}
      </div>
      <p class="phi-note" id="phi-code-help">${t('phi.code_help', 'Type it here. It works for a few minutes only.')}</p>
      ${lockLine(t('phi.pw_used', 'Your Apple password was used for this sign-in only. Kiboto does not keep it.'))}
      ${adpBox()}`,
    actions: html`${btn('phi-back', t('fm.back', 'Back'))}${btn('ic-verify', t('ic.verify', 'Continue'), true, ' disabled')}`,
  });
  on('#phi-back', sourceView);
  on('#ic-change', signInView);
  const input = $('#ic-code');
  const go = $('#ic-verify');
  const boxes = [...modal().querySelectorAll('.phi-box')];
  const fill = () => {
    const digits = input.value.replace(/\D/g, '').slice(0, 6);
    input.value = digits;
    boxes.forEach((b, i) => {
      b.textContent = digits[i] || '';
      b.classList.toggle('is-now', i === Math.min(digits.length, 5));
    });
    go.disabled = digits.length < 6;
  };
  const submit = async () => {
    if (go.disabled) return;
    go.disabled = true;
    try {
      route(await api.post('/api/media/icloud/code', { code: input.value }));
    } catch (err) {
      go.disabled = false;
      showToast(/** @type {Error} */ (err).message, 'error');
    }
  };
  input.addEventListener('input', fill);
  input.addEventListener('keydown', (/** @type {KeyboardEvent} */ e) => {
    if (e.key === 'Enter') submit();
  });
  go.addEventListener('click', submit);
  fill();
  input.focus();
}

// ---------- step 3: where to ----------

/** "4,812 photos" with the number large, as the board draws it (the words stay the language's own). */
function countHtml(said, n) {
  const at = said.indexOf(String(n));
  if (at < 0) return html`<span class="phi-sum-n">${said}</span>`;
  return html`<span class="phi-sum-n">${said.slice(0, at)}<b>${formatNumber(n)}</b>${said.slice(at + String(n).length)}</span>`;
}

function summaryHtml() {
  if (S.source !== 'direct') {
    const i = S.info;
    return html`<div class="phi-card phi-sum">
      ${countHtml(t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: i.photos || 0 }), i.photos || 0)}
      ${countHtml(t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: i.videos || 0 }), i.videos || 0)}
      <span class="phi-sum-size">${formatBytes(i.bytes || 0)}</span>
    </div>`;
  }
  const st = S.ic || {};
  const who = t('ic.signed_in', 'Signed in as {apple_id}.', { apple_id: st.apple_id || '' });
  return html`${appleCard('', who, btn('ic-sign-out', t('ic.sign_out', 'Sign out')))}
    ${st.downloading ? html`<p class="phi-note">${t('ic.running', 'A download is running. You can follow it in Tasks.')}</p>` : ''}
    ${st.last_download ? html`<p class="phi-note" id="ic-last">${lastDownloadText(st.last_download)}</p>` : ''}`;
}

/** The filing, drawn: the folder, a year in it and a month in that (the folders the job makes). */
function treeHtml() {
  const now = new Date();
  const top = placeWords(S.dest).split(' › ').pop() || S.dest;
  const rows = [top, String(now.getFullYear()), String(now.getMonth() + 1).padStart(2, '0')];
  return html`<ul class="phi-tree">${rows.map((r, i) => html`<li class="phi-tree-row is-${i}">${svg(ICON.folder)}${r}</li>`)}</ul>`;
}

function whereView() {
  turn++;
  const direct = S.source === 'direct';
  const promises = [
    direct
      ? t('phi.p_again', 'Photos brought home before are not downloaded again.')
      : t('phi.p_skip', 'Photos already in the folder are skipped.'),
    direct ? '' : t('phi.p_export', 'The export itself is not changed.'),
    t('phi.p_jobs', 'It runs in Tasks. You can close this window.'),
  ].filter(Boolean);
  const bytes = direct ? 0 : S.info?.bytes || 0;
  const free = freeAt(S.dest);
  const busy = direct && S.ic?.downloading;
  const why = busy
    ? t('ic.running', 'A download is running. You can follow it in Tasks.')
    : t('phi.pick_dest', 'Choose a folder first.');
  const ready = !busy && Boolean(S.dest);
  frame({
    sub: kindText(S.source),
    step: 3,
    cloud: direct,
    body: html`${summaryHtml()}
      <div class="phi-group">
        <span class="phi-h" id="phi-dest-h">${t('phi.dest', 'Put them in')}</span>
        <div class="phi-row">
          ${field('phi-dest', ICON.folder, S.dest ? placeWords(S.dest) : why, !S.dest)}
          ${btn('phi-browse', t('phi.browse', 'Choose…'), false, ' aria-describedby="phi-dest-h"')}
        </div>
        <p class="phi-note${free !== null && bytes > free ? ' is-warn' : ''}" id="phi-space">${spaceText(bytes, free)}</p>
      </div>
      <div class="phi-group">
        <span class="phi-h">${t('phi.filed', 'Filed by the month they were taken')}</span>
        ${treeHtml()}
      </div>
      <ul class="phi-promises">${promises.map((p) => html`<li>${svg(ICON.check)}${p}</li>`)}</ul>`,
    actions: html`${btn('phi-back', t('fm.back', 'Back'))}${btn('phi-start', t('phi.start', 'Bring them home'), true, ready ? '' : ` disabled title="${why}"`)}`,
  });
  on('#phi-back', sourceView);
  on('#phi-browse', () =>
    chooseFolder(S.dest || S.folder, (p) => {
      S.dest = p;
      whereView();
      $('#phi-start')?.focus();
    })
  );
  on('#ic-sign-out', async () => {
    try {
      route(await api.delete('/api/media/icloud'));
    } catch (err) {
      showToast(/** @type {Error} */ (err).message, 'error');
    }
  });
  on('#phi-start', start);
  /** @type {HTMLElement} */ ($('#phi-start:not([disabled])') || $('#phi-browse'))?.focus();
}

async function start() {
  const go = $('#phi-start');
  go.disabled = true;
  try {
    if (S.source === 'direct') await api.post('/api/media/icloud/download', { destination: S.dest });
    else await api.post('/api/media/photo-import', { source: S.exportPath, destination: S.dest });
    showToast(t('phi.started', 'The import started. You can follow it in Tasks.'), 'success');
    close();
  } catch (err) {
    showToast(/** @type {Error} */ (err).message || t('phi.failed', 'The import could not start.'), 'error');
    go.disabled = false;
  }
}

// ---------- the ways in ----------

/** Where photos go when nothing else says: My files › Photos, else the folder Files is in. */
const defaultDest = () => {
  const home = String(S.roots?.home?.path || '');
  return home ? `${home}/Photos` : S.folder;
};

function begin(state) {
  close();
  const s = { source: 'google', exportPath: '', folder: '', dest: '', info: null, ic: null, roots: null, ...state };
  S = s;
  // the places' names and free space (the answer Files' sidebar reads, cached; no drive is woken)
  s.rootsP = Promise.resolve()
    .then(() => api.get('/api/fs/roots', { ttlMs: 15000 }))
    .catch(() => null)
    .then((r) => (s.roots = r || null));
}

/** Right-click on an export (a .zip or a folder) in Files: straight to the check. */
export function openPhotoImport(path) {
  begin({ exportPath: String(path || '') });
  return checkView();
}

/** Right-click on a folder in Files: straight to the iCloud sign-in, the photos going into that folder. */
export function openICloudPhotos(folder) {
  begin({ source: 'direct', folder: String(folder || ''), dest: String(folder || '') });
  return directView();
}

/** Files › New and the empty Photos page: step 1. `folder` is where Files is (where Choose… starts). */
export function openBringHome(/** @type {{ folder?: string }} */ opts = {}) {
  begin({ folder: String(opts.folder || '').startsWith('/') ? String(opts.folder) : '' });
  sourceView();
  return S.rootsP;
}
