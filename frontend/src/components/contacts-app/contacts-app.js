/**
 * Built-in native 3-pane Contacts app (Wave 1).
 * Manages personal ("My contacts", strictly private) and shared ("Household", kids read-only)
 * address books backed by CardDAV SQLite (`contacts.db` on system disk — zero pool/HDD wakes),
 * with 30-day Recently Deleted, duplicate finder & atomic merge, .vcf import/export, and birthdays.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/contacts-lazy.css';

await loadTexts('contacts');

export const WIN_ID = 'contacts-window';
export const DOCK_ID = 'contacts';
export const ICON = '#i-contacts';

const SAFE_PHOTO_RE = /^data:image\/(jpeg|png|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i;
const SAFE_HTTP_RE = /^https?:\/\//i;

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('ct.title', 'Contacts');

/** @type {any} */
let _overview = null;
/** @type {'all' | 'contacts' | 'household'} */
let _bookFilter = 'all';
let _groupFilter = '';
let _search = '';
/** @type {'contacts' | 'birthdays' | 'duplicates' | 'deleted'} */
let _mode = 'contacts';
let _selectedKey = ''; // `${book}:${name}`
let _editing = false;
/** @type {any} */
let _draft = null;
let _saving = false;
let _busy = false;
let _overviewSeq = 0;
let _panelSeq = 0;
let _errorMsg = '';
/** @type {any[]} */
let _duplicates = [];
/** @type {any[]} */
let _deleted = [];

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function cardKey(c) {
  return `${c.book}:${c.name}`;
}

function safePhotoUrl(url) {
  return typeof url === 'string' && SAFE_PHOTO_RE.test(url) ? url : '';
}

function safeWebUrl(url) {
  const s = String(url || '').trim();
  if (!s) return '';
  if (SAFE_HTTP_RE.test(s)) return s;
  if (/^[a-z0-9][a-z0-9.-]+\.[a-z]{2,}(\/|$)/i.test(s)) return `https://${s}`;
  return '';
}

function safeMailto(email) {
  const clean = String(email || '')
    .trim()
    .split(/[?&#]/)[0];
  return clean ? `mailto:${encodeURIComponent(clean)}` : '';
}

function safeTel(phone) {
  const clean = String(phone || '')
    .trim()
    .replace(/[^0-9+*#()\-.\s]/g, '');
  return clean ? `tel:${clean}` : '';
}

function initialsOf(name) {
  const parts = String(name || '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!parts.length) return '?';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function bookMeta(id) {
  const books = Array.isArray(_overview?.books) ? _overview.books : [];
  return books.find((b) => b.id === id) || { id, count: 0, can_edit: id === 'contacts', deleted_count: 0 };
}

function bookLabel(id) {
  return id === 'household' ? t('ct.book_household', 'Household') : t('ct.book_mine', 'My contacts');
}

function activeWriteBook() {
  if (_bookFilter === 'household' && bookMeta('household').can_edit) return 'household';
  return 'contacts';
}

function targetEditableBooks() {
  if (_bookFilter === 'contacts') return ['contacts'];
  if (_bookFilter === 'household') return bookMeta('household').can_edit ? ['household'] : [];
  const out = [];
  if (bookMeta('contacts').can_edit) out.push('contacts');
  if (bookMeta('household').can_edit) out.push('household');
  return out;
}

function filteredContacts() {
  const list = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  const q = _search.trim().toLowerCase();
  const g = _groupFilter.trim().toLowerCase();
  return list.filter((c) => {
    if (_bookFilter !== 'all' && c.book !== _bookFilter) return false;
    if (g && !(c.groups || []).some((x) => x.toLowerCase() === g)) return false;
    if (!q) return true;
    const hay = [
      c.fn,
      c.first_name,
      c.last_name,
      c.nickname,
      c.org,
      c.title,
      c.notes,
      ...(c.emails || []).map((e) => e.value),
      ...(c.phones || []).map((p) => p.value),
      ...(c.groups || []),
    ]
      .join(' ')
      .toLowerCase();
    return hay.includes(q);
  });
}

function selectedContact() {
  const all = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  return all.find((c) => cardKey(c) === _selectedKey) || null;
}

function hideWindow(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

export function closeContactsApp() {
  const win = document.getElementById(WIN_ID);
  _overviewSeq += 1;
  _panelSeq += 1;
  _overview = null;
  _bookFilter = 'all';
  _groupFilter = '';
  _search = '';
  _mode = 'contacts';
  _selectedKey = '';
  _editing = false;
  _draft = null;
  _saving = false;
  _busy = false;
  _errorMsg = '';
  _duplicates = [];
  _deleted = [];
  if (!win) return;
  hideWindow(win, 'close');
  win.remove();
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-ctw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window contacts-window" role="dialog" aria-labelledby="ct-win-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic ct-ic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="ct-win-title" data-i18n="ct.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="ct-shell">
        <nav class="ct-sidebar" id="ct-sidebar" aria-label="${t('ct.books_nav', 'Address books')}"></nav>
        <section class="ct-list-pane" aria-label="${t('ct.list_nav', 'Contact list')}">
          <div class="ct-list-head">
            <input type="search" id="ct-search" class="ct-search" placeholder="${t('ct.search_ph', 'Search contacts…')}" aria-label="${t('ct.search_ph', 'Search contacts…')}" />
            <div class="ct-list-actions" id="ct-list-actions"></div>
            <input type="file" id="ct-import-file" class="ct-hidden-file" accept=".vcf,.vcard,text/vcard" aria-label="${t('ct.import_vcf', 'Import .vcf')}" />
          </div>
          <div class="ct-list" id="ct-list"></div>
        </section>
        <section class="ct-detail-pane" id="ct-detail" aria-label="${t('ct.detail_nav', 'Contact details')}"></section>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
  wireEvents(win);
  return win;
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    d.restore?.(DOCK_ID);
  }
  restoreWindowSnap?.(win, DOCK_ID);
  bringToFront?.(win);
  return win;
}

async function loadOverview() {
  const seq = ++_overviewSeq;
  try {
    const res = await api.get('/api/contacts/overview');
    if (seq !== _overviewSeq || !isOpen()) return;
    _overview = res;
    _errorMsg = '';
    const list = filteredContacts();
    if (_selectedKey && !selectedContact()) {
      _selectedKey = list[0] ? cardKey(list[0]) : '';
    } else if (!_selectedKey && list.length) {
      _selectedKey = cardKey(list[0]);
    }
  } catch (err) {
    if (seq !== _overviewSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('ct.load_failed', 'Could not load contacts.');
  }
  renderAll();
}

async function loadDuplicates() {
  const seq = ++_panelSeq;
  const books = targetEditableBooks();
  try {
    const results = await Promise.all(
      books.map((b) =>
        api
          .get(`/api/contacts/${b}/duplicates`)
          .then((r) => (Array.isArray(r?.clusters) ? r.clusters : []).map((cl) => ({ ...cl, book: cl.book || b })))
      )
    );
    if (seq !== _panelSeq || !isOpen() || _mode !== 'duplicates' || _editing) return;
    _duplicates = results.flat();
    _errorMsg = '';
  } catch (err) {
    if (seq !== _panelSeq || !isOpen() || _mode !== 'duplicates' || _editing) return;
    _duplicates = [];
    _errorMsg = (err && err.message) || t('ct.load_failed', 'Could not load contacts.');
  }
  renderDetail();
}

async function loadDeleted() {
  const seq = ++_panelSeq;
  const books = targetEditableBooks();
  try {
    const results = await Promise.all(
      books.map((b) =>
        api
          .get(`/api/contacts/${b}/deleted`)
          .then((r) => (Array.isArray(r?.items) ? r.items : []).map((item) => ({ ...item, book: item.book || b })))
      )
    );
    if (seq !== _panelSeq || !isOpen() || _mode !== 'deleted' || _editing) return;
    _deleted = results.flat().sort((a, b) => Number(b.deleted_at || 0) - Number(a.deleted_at || 0));
    _errorMsg = '';
  } catch (err) {
    if (seq !== _panelSeq || !isOpen() || _mode !== 'deleted' || _editing) return;
    _deleted = [];
    _errorMsg = (err && err.message) || t('ct.load_failed', 'Could not load contacts.');
  }
  renderDetail();
}

function renderAvatar(contact, large = false) {
  const photo = safePhotoUrl(contact?.photo_data_url);
  const cls = large ? 'ct-avatar is-lg' : 'ct-avatar';
  if (photo) {
    return html`<span class="${cls}" aria-hidden="true"><img src="${photo}" alt="" /></span>`;
  }
  return html`<span class="${cls}" aria-hidden="true">${initialsOf(contact?.fn)}</span>`;
}

function renderSidebar() {
  const el = document.getElementById('ct-sidebar');
  if (!el) return;
  const mine = bookMeta('contacts');
  const hh = bookMeta('household');
  const total = mine.count + hh.count;
  const groups = Array.isArray(_overview?.groups) ? _overview.groups : [];
  const bdays = Array.isArray(_overview?.upcoming_birthdays) ? _overview.upcoming_birthdays : [];
  const totalDel = (mine.can_edit ? mine.deleted_count : 0) + (hh.can_edit ? hh.deleted_count : 0);
  const syncOn = Boolean(_overview?.carddav_enabled);

  const navBtn = (act, label, count, active, extraAttr = '') =>
    html`<button type="button" class="ct-nav-btn${active ? ' is-active' : ''}" aria-current="${active ? 'page' : 'false'}" ${raw(extraAttr)} data-ct-nav="${act}">
      <span>${label}</span>
      ${count !== null ? html`<span class="ct-nav-count">${count}</span>` : raw('')}
    </button>`;

  const groupHtml = groups.length
    ? html`<div class="ct-side-section">
        <p class="ct-side-heading">${t('ct.groups', 'Groups')}</p>
        ${raw(
          groups
            .map((g) =>
              navBtn(
                'group',
                g.name,
                g.count,
                _mode === 'contacts' && _groupFilter === g.name,
                html`data-ct-group="${g.name}"`
              )
            )
            .join('')
        )}
      </div>`
    : raw('');

  el.innerHTML = html`
    <div class="ct-side-section">
      <p class="ct-side-heading">${t('ct.books_heading', 'Address books')}</p>
      ${navBtn('book-all', t('ct.book_all', 'All contacts'), total, _mode === 'contacts' && _bookFilter === 'all' && !_groupFilter)}
      ${navBtn('book-contacts', t('ct.book_mine', 'My contacts'), mine.count, _mode === 'contacts' && _bookFilter === 'contacts' && !_groupFilter)}
      ${navBtn('book-household', t('ct.book_household', 'Household'), hh.count, _mode === 'contacts' && _bookFilter === 'household' && !_groupFilter)}
    </div>
    ${groupHtml}
    <div class="ct-side-section">
      <p class="ct-side-heading">${t('ct.tools', 'Tools')}</p>
      ${navBtn('birthdays', t('ct.birthdays', 'Upcoming birthdays'), bdays.length, _mode === 'birthdays')}
      ${navBtn('duplicates', t('ct.duplicates', 'Duplicates'), null, _mode === 'duplicates')}
      ${navBtn('deleted', t('ct.recently_deleted', 'Recently deleted'), totalDel, _mode === 'deleted')}
    </div>
    <div class="ct-sync-card">
      <div class="ct-sync-row">
        <span class="ct-sync-dot${syncOn ? ' is-on' : ''}" aria-hidden="true"></span>
        <span>${syncOn ? t('ct.sync_on', 'Phone sync is on') : t('ct.sync_off', 'Phone sync is off')}</span>
      </div>
      <p class="ct-sync-note">${t('ct.sync_note', 'Syncs with iPhone, Android, Mac, and Thunderbird over CardDAV.')}</p>
      <button type="button" class="ct-btn" data-ct-act="open-sync-settings">${t('ct.sync_setup', 'Phone sync settings')}</button>
    </div>
  `;
}

function renderListActions() {
  const el = document.getElementById('ct-list-actions');
  if (!el) return;
  const book = activeWriteBook();
  const canEdit = bookMeta(book).can_edit;
  el.innerHTML = html`
    <button type="button" class="ct-btn is-primary" data-ct-act="new" title="${canEdit ? t('ct.new_contact', 'New contact') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>+ ${t('ct.new_contact', 'New contact')}</button>
    <button type="button" class="ct-btn" data-ct-act="import" title="${canEdit ? t('ct.import_vcf', 'Import') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>${t('ct.import_vcf', 'Import')}</button>
    <button type="button" class="ct-btn" data-ct-act="export" title="${t('ct.export_vcf', 'Export')}">${t('ct.export_vcf', 'Export')}</button>
  `;
}

function renderList() {
  const el = document.getElementById('ct-list');
  if (!el) return;
  const list = filteredContacts();
  if (!list.length) {
    el.innerHTML = html`<div class="ct-empty">
      <p class="ct-empty-title">${_search ? t('ct.no_matches', 'No matching contacts') : t('ct.empty_list', 'No contacts yet')}</p>
      <p class="ct-empty-sub">${_search ? t('ct.try_other_search', 'Try another name, email, or phone number.') : t('ct.empty_list_sub', 'Add a contact or import a .vcf file from your phone.')}</p>
    </div>`;
    return;
  }
  el.innerHTML = list
    .map((c) => {
      const k = cardKey(c);
      const active = _mode === 'contacts' && k === _selectedKey;
      const sub = c.org || c.emails?.[0]?.value || c.phones?.[0]?.value || '';
      return html`<button type="button" class="ct-row${active ? ' is-active' : ''}" aria-current="${active ? 'page' : 'false'}" data-ct-select="${k}">
        ${renderAvatar(c, false)}
        <span class="ct-row-meta">
          <span class="ct-row-name">${c.fn}</span>
          ${sub ? html`<span class="ct-row-sub">${sub}</span>` : raw('')}
        </span>
        ${_bookFilter === 'all' && c.book === 'household' ? html`<span class="ct-pill">${t('ct.book_household', 'Household')}</span>` : raw('')}
      </button>`;
    })
    .join('');
}

function typeLabel(kind) {
  const k = String(kind || '').toLowerCase();
  if (k === 'work') return t('ct.type_work', 'Work');
  if (k === 'cell') return t('ct.type_mobile', 'Mobile');
  if (k === 'other') return t('ct.type_other', 'Other');
  return t('ct.type_home', 'Home');
}

function bannerHtml() {
  if (!_errorMsg) return raw('');
  return html`<div class="ct-banner" role="alert">
    <span>${_errorMsg}</span>
    <button type="button" class="ct-btn" data-ct-act="dismiss-error">${t('ct.dismiss', 'Dismiss')}</button>
  </div>`;
}

function renderContactView(c) {
  const canEdit = bookMeta(c.book).can_edit;
  const subParts = [c.title, c.org].filter(Boolean).join(' · ');

  const phonesHtml = (c.phones || []).length
    ? html`<section class="ct-card">
        <h3 class="ct-card-title">${t('ct.phones', 'Phone')}</h3>
        ${raw(
          c.phones
            .map((p) => {
              const href = safeTel(p.value);
              return html`<div class="ct-field-row">
                <span class="ct-field-label">${typeLabel(p.type)}</span>
                <span class="ct-field-val">${href ? html`<a class="ct-link" href="${href}">${p.value}</a>` : p.value}</span>
                <button type="button" class="ct-btn" data-ct-copy="${p.value}">${t('ct.copy', 'Copy')}</button>
              </div>`;
            })
            .join('')
        )}
      </section>`
    : raw('');

  const emailsHtml = (c.emails || []).length
    ? html`<section class="ct-card">
        <h3 class="ct-card-title">${t('ct.emails', 'Email')}</h3>
        ${raw(
          c.emails
            .map((em) => {
              const href = safeMailto(em.value);
              return html`<div class="ct-field-row">
                <span class="ct-field-label">${typeLabel(em.type)}</span>
                <span class="ct-field-val">${href ? html`<a class="ct-link" href="${href}">${em.value}</a>` : em.value}</span>
                <button type="button" class="ct-btn" data-ct-copy="${em.value}">${t('ct.copy', 'Copy')}</button>
              </div>`;
            })
            .join('')
        )}
      </section>`
    : raw('');

  const addrsHtml = (c.addresses || []).length
    ? html`<section class="ct-card">
        <h3 class="ct-card-title">${t('ct.addresses', 'Address')}</h3>
        ${raw(
          c.addresses
            .map((a) => {
              const formatted = [a.street, [a.city, a.region, a.postal].filter(Boolean).join(', '), a.country]
                .filter(Boolean)
                .join('\n');
              return html`<div class="ct-field-row">
                <span class="ct-field-label">${typeLabel(a.type)}</span>
                <span class="ct-field-val ct-notes">${formatted}</span>
              </div>`;
            })
            .join('')
        )}
      </section>`
    : raw('');

  const urlsHtml = (c.urls || []).length
    ? html`<section class="ct-card">
        <h3 class="ct-card-title">${t('ct.websites', 'Website')}</h3>
        ${raw(
          c.urls
            .map((u) => {
              const href = safeWebUrl(u.value);
              return html`<div class="ct-field-row">
                <span class="ct-field-label">${typeLabel(u.type)}</span>
                <span class="ct-field-val">
                  ${href ? html`<a class="ct-link" href="${href}" target="_blank" rel="noopener noreferrer">${u.value}</a>` : u.value}
                </span>
              </div>`;
            })
            .join('')
        )}
      </section>`
    : raw('');

  const extraRows = [];
  if (c.nickname) {
    extraRows.push(
      html`<div class="ct-field-row"><span class="ct-field-label">${t('ct.nickname', 'Nickname')}</span><span class="ct-field-val">${c.nickname}</span></div>`
    );
  }
  if (c.birthday) {
    extraRows.push(
      html`<div class="ct-field-row"><span class="ct-field-label">${t('ct.birthday', 'Birthday')}</span><span class="ct-field-val">${c.birthday}</span></div>`
    );
  }
  if ((c.groups || []).length) {
    extraRows.push(
      html`<div class="ct-field-row">
        <span class="ct-field-label">${t('ct.groups', 'Groups')}</span>
        <span class="ct-field-val ct-tags">${raw(c.groups.map((g) => html`<span class="ct-pill is-brand">${g}</span>`).join(''))}</span>
      </div>`
    );
  }
  const detailsHtml = extraRows.length
    ? html`<section class="ct-card"><h3 class="ct-card-title">${t('ct.details', 'Details')}</h3>${raw(extraRows.join(''))}</section>`
    : raw('');

  const notesHtml = c.notes
    ? html`<section class="ct-card"><h3 class="ct-card-title">${t('ct.notes', 'Notes')}</h3><p class="ct-notes">${c.notes}</p></section>`
    : raw('');

  return html`
    ${bannerHtml()}
    <div class="ct-detail-head">
      <div class="ct-detail-id">
        ${renderAvatar(c, true)}
        <div>
          <h2 class="ct-detail-name">${c.fn}</h2>
          ${subParts ? html`<p class="ct-detail-sub">${subParts}</p>` : raw('')}
          <div class="ct-tags"><span class="ct-pill">${bookLabel(c.book)}</span></div>
        </div>
      </div>
      <div class="ct-detail-actions">
        <button type="button" class="ct-btn is-primary" data-ct-act="edit" title="${canEdit ? t('ct.edit', 'Edit') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>${t('ct.edit', 'Edit')}</button>
        <button type="button" class="ct-btn is-danger" data-ct-act="delete" title="${canEdit ? t('ct.delete', 'Delete') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit && !_busy ? raw('') : raw('disabled')}>${t('ct.delete', 'Delete')}</button>
      </div>
    </div>
    ${phonesHtml}
    ${emailsHtml}
    ${addrsHtml}
    ${urlsHtml}
    ${detailsHtml}
    ${notesHtml}
  `;
}

function renderEditorForm() {
  const d = _draft;
  const isNew = !d.name;
  const hhCanEdit = bookMeta('household').can_edit;
  const hasYearlessBday = !d._clearBirthday && typeof d._origBirthday === 'string' && d._origBirthday.startsWith('--');
  const dynRows = (kind, list, ph, types) =>
    list
      .map(
        (item, idx) => html`<div class="ct-dyn-row">
          <select class="ct-select" data-ct-arr="${kind}" data-ct-idx="${idx}" data-ct-prop="type" aria-label="${t('ct.label', 'Label')}">
            ${raw(types.map((tp) => html`<option value="${tp}" ${item.type === tp ? raw('selected') : raw('')}>${typeLabel(tp)}</option>`).join(''))}
          </select>
          <input type="text" class="ct-input" value="${item.value || ''}" placeholder="${ph}" data-ct-arr="${kind}" data-ct-idx="${idx}" data-ct-prop="value" aria-label="${ph}" />
          <button type="button" class="ct-btn" data-ct-rem="${kind}:${idx}" aria-label="${t('ct.remove', 'Remove')}">×</button>
        </div>`
      )
      .join('');

  const addrRows = (d.addresses || [])
    .map(
      (a, idx) => html`<div class="ct-addr-row">
        <select class="ct-select" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="type" aria-label="${t('ct.label', 'Label')}">
          ${raw(['home', 'work', 'other'].map((tp) => html`<option value="${tp}" ${a.type === tp ? raw('selected') : raw('')}>${typeLabel(tp)}</option>`).join(''))}
        </select>
        <button type="button" class="ct-btn" data-ct-rem="addresses:${idx}" aria-label="${t('ct.remove', 'Remove')}">× ${t('ct.remove', 'Remove')}</button>
        <input type="text" class="ct-input" value="${a.street || ''}" placeholder="${t('ct.street', 'Street')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="street" aria-label="${t('ct.street', 'Street')}" />
        <input type="text" class="ct-input" value="${a.city || ''}" placeholder="${t('ct.city', 'City')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="city" aria-label="${t('ct.city', 'City')}" />
        <input type="text" class="ct-input" value="${a.region || ''}" placeholder="${t('ct.region', 'State / Region')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="region" aria-label="${t('ct.region', 'State / Region')}" />
        <input type="text" class="ct-input" value="${a.postal || ''}" placeholder="${t('ct.postal', 'Postal code')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="postal" aria-label="${t('ct.postal', 'Postal code')}" />
        <input type="text" class="ct-input" value="${a.country || ''}" placeholder="${t('ct.country', 'Country')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="country" aria-label="${t('ct.country', 'Country')}" />
      </div>`
    )
    .join('');

  return html`
    ${bannerHtml()}
    <form class="ct-form" id="ct-edit-form">
      <div class="ct-detail-head">
        <h2 class="ct-detail-name">${isNew ? t('ct.new_contact', 'New contact') : t('ct.edit_contact', 'Edit contact')}</h2>
        <div class="ct-detail-actions">
          <button type="button" class="ct-btn" data-ct-act="cancel-edit">${t('ct.cancel', 'Cancel')}</button>
          <button type="submit" class="ct-btn is-primary" title="${t('ct.save', 'Save')}" ${_saving ? raw('disabled') : raw('')}>${t('ct.save', 'Save')}</button>
        </div>
      </div>

      <section class="ct-card">
        <div class="ct-form-grid">
          ${
            isNew && hhCanEdit
              ? html`<div class="ct-form-field is-full">
                  <label class="ct-form-label" for="ct-f-book">${t('ct.books_heading', 'Address books')}</label>
                  <select id="ct-f-book" class="ct-select" name="book">
                    <option value="contacts" ${d.book === 'contacts' ? raw('selected') : raw('')}>${t('ct.book_mine', 'My contacts')}</option>
                    <option value="household" ${d.book === 'household' ? raw('selected') : raw('')}>${t('ct.book_household', 'Household')}</option>
                  </select>
                </div>`
              : raw('')
          }
          <div class="ct-form-field">
            <label class="ct-form-label" for="ct-f-first">${t('ct.first_name', 'First name')}</label>
            <input id="ct-f-first" class="ct-input" type="text" name="first_name" value="${d.first_name || ''}" />
          </div>
          <div class="ct-form-field">
            <label class="ct-form-label" for="ct-f-last">${t('ct.last_name', 'Last name')}</label>
            <input id="ct-f-last" class="ct-input" type="text" name="last_name" value="${d.last_name || ''}" />
          </div>
          <div class="ct-form-field is-full">
            <label class="ct-form-label" for="ct-f-fn">${t('ct.display_name', 'Display name')}</label>
            <input id="ct-f-fn" class="ct-input" type="text" name="fn" value="${d.fn || ''}" placeholder="${t('ct.display_name_ph', 'Optional — filled from first and last name')}" />
          </div>
          <div class="ct-form-field">
            <label class="ct-form-label" for="ct-f-org">${t('ct.company', 'Company')}</label>
            <input id="ct-f-org" class="ct-input" type="text" name="org" value="${d.org || ''}" />
          </div>
          <div class="ct-form-field">
            <label class="ct-form-label" for="ct-f-title">${t('ct.job_title', 'Job title')}</label>
            <input id="ct-f-title" class="ct-input" type="text" name="title" value="${d.title || ''}" />
          </div>
          <div class="ct-form-field">
            <label class="ct-form-label" for="ct-f-nick">${t('ct.nickname', 'Nickname')}</label>
            <input id="ct-f-nick" class="ct-input" type="text" name="nickname" value="${d.nickname || ''}" />
          </div>
          <div class="ct-form-field">
            <label class="ct-form-label" for="ct-f-bday">${t('ct.birthday', 'Birthday')}</label>
            <input id="ct-f-bday" class="ct-input" type="date" name="birthday" value="${/^\d{4}-\d{2}-\d{2}$/.test(d.birthday || '') ? d.birthday : ''}" />
            ${
              hasYearlessBday
                ? html`<div class="ct-detail-actions">
                    <span class="ct-sync-note">${t('ct.bday_yearless_note', 'Saved without year ({bday}) — leave date blank to keep it', { bday: d._origBirthday })}</span>
                    <button type="button" class="ct-btn" data-ct-act="clear-bday">${t('ct.clear_bday', 'Clear birthday')}</button>
                  </div>`
                : raw('')
            }
          </div>
          <div class="ct-form-field is-full">
            <label class="ct-form-label" for="ct-f-groups">${t('ct.groups_csv', 'Groups (comma-separated)')}</label>
            <input id="ct-f-groups" class="ct-input" type="text" name="groups" value="${(d.groups || []).join(', ')}" placeholder="${t('ct.groups_ph', 'Family, Work, Neighbors')}" />
          </div>
        </div>
      </section>

      <section class="ct-card">
        <div class="ct-detail-actions">
          <h3 class="ct-card-title">${t('ct.phones', 'Phone')}</h3>
          <button type="button" class="ct-btn" data-ct-add="phones">+ ${t('ct.add_phone', 'Add phone')}</button>
        </div>
        ${raw(dynRows('phones', d.phones, t('ct.phone_ph', '+1 555-0100'), ['cell', 'home', 'work', 'other']))}
      </section>

      <section class="ct-card">
        <div class="ct-detail-actions">
          <h3 class="ct-card-title">${t('ct.emails', 'Email')}</h3>
          <button type="button" class="ct-btn" data-ct-add="emails">+ ${t('ct.add_email', 'Add email')}</button>
        </div>
        ${raw(dynRows('emails', d.emails, t('ct.email_ph', 'name@example.com'), ['home', 'work', 'other']))}
      </section>

      <section class="ct-card">
        <div class="ct-detail-actions">
          <h3 class="ct-card-title">${t('ct.addresses', 'Address')}</h3>
          <button type="button" class="ct-btn" data-ct-add="addresses">+ ${t('ct.add_address', 'Add address')}</button>
        </div>
        ${raw(addrRows)}
      </section>

      <section class="ct-card">
        <div class="ct-detail-actions">
          <h3 class="ct-card-title">${t('ct.websites', 'Website')}</h3>
          <button type="button" class="ct-btn" data-ct-add="urls">+ ${t('ct.add_website', 'Add website')}</button>
        </div>
        ${raw(dynRows('urls', d.urls, 'https://example.com', ['home', 'work', 'other']))}
      </section>

      <section class="ct-card">
        <label class="ct-card-title" for="ct-f-notes">${t('ct.notes', 'Notes')}</label>
        <textarea id="ct-f-notes" class="ct-textarea" name="notes">${d.notes || ''}</textarea>
      </section>
    </form>
  `;
}

function renderBirthdaysView() {
  const bdays = Array.isArray(_overview?.upcoming_birthdays) ? _overview.upcoming_birthdays : [];
  if (!bdays.length) {
    return html`${bannerHtml()}<div class="ct-empty">
      <h2 class="ct-empty-title">${t('ct.no_birthdays', 'No upcoming birthdays')}</h2>
      <p class="ct-empty-sub">${t('ct.no_birthdays_sub', 'Add birthdays to your contacts to see upcoming celebrations here.')}</p>
    </div>`;
  }
  return html`
    ${bannerHtml()}
    <div class="ct-detail-head"><h2 class="ct-detail-name">${t('ct.birthdays', 'Upcoming birthdays')}</h2></div>
    <section class="ct-card">
      ${raw(
        bdays
          .map((b) => {
            const when =
              b.days_until === 0
                ? t('ct.today', 'Today')
                : t('ct.in_days', 'In {n, plural, one {# day} other {# days}}', { n: b.days_until });
            const age = b.turning_age ? ` · ${t('ct.turning_age', 'Turns {age}', { age: b.turning_age })}` : '';
            return html`<div class="ct-field-row">
              <span class="ct-field-val"><strong>${b.fn}</strong> <span class="ct-pill">${b.next_date}</span></span>
              <span class="ct-field-label">${when}${age}</span>
              <button type="button" class="ct-btn" data-ct-jump="${b.book}:${b.name}">${t('ct.view', 'View')}</button>
            </div>`;
          })
          .join('')
      )}
    </section>
  `;
}

function renderDuplicatesView() {
  const scopeLabel = _bookFilter === 'all' ? t('ct.book_all', 'All contacts') : bookLabel(_bookFilter);
  if (!_duplicates.length) {
    return html`${bannerHtml()}<div class="ct-empty">
      <h2 class="ct-empty-title">${t('ct.no_duplicates', 'No duplicates found')}</h2>
      <p class="ct-empty-sub">${t('ct.no_duplicates_sub', 'Checked {book} for matching names, emails, and phone numbers.', { book: scopeLabel })}</p>
    </div>`;
  }
  return html`
    ${bannerHtml()}
    <div class="ct-detail-head">
      <div>
        <h2 class="ct-detail-name">${t('ct.duplicates', 'Duplicates')}</h2>
        <p class="ct-detail-sub">${scopeLabel}</p>
      </div>
    </div>
    ${raw(
      _duplicates
        .map((cl) => {
          const [primary, ...others] = cl.contacts;
          const bk = cl.book || 'contacts';
          return html`<section class="ct-card">
            <div class="ct-tags"><span class="ct-pill">${bookLabel(bk)}</span></div>
            ${raw(
              others
                .map(
                  (dup) => html`<div class="ct-field-row">
                    <span class="ct-field-val"><strong>${primary.fn}</strong> (${primary.emails?.[0]?.value || primary.phones?.[0]?.value || ''})</span>
                    <span class="ct-field-val"><strong>${dup.fn}</strong> (${dup.emails?.[0]?.value || dup.phones?.[0]?.value || ''})</span>
                    <button type="button" class="ct-btn is-primary" data-ct-merge-a="${primary.name}" data-ct-merge-b="${dup.name}" data-ct-merge-book="${bk}" title="${t('ct.merge', 'Merge')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.merge', 'Merge')}</button>
                  </div>`
                )
                .join('')
            )}
          </section>`;
        })
        .join('')
    )}
  `;
}

function renderDeletedView() {
  const scopeLabel = _bookFilter === 'all' ? t('ct.book_all', 'All contacts') : bookLabel(_bookFilter);
  if (!_deleted.length) {
    return html`${bannerHtml()}<div class="ct-empty">
      <h2 class="ct-empty-title">${t('ct.no_deleted', 'Recently deleted is empty')}</h2>
      <p class="ct-empty-sub">${t('ct.deleted_sub', 'Deleted contacts stay recoverable here for 30 days.')}</p>
    </div>`;
  }
  return html`
    ${bannerHtml()}
    <div class="ct-detail-head">
      <div>
        <h2 class="ct-detail-name">${t('ct.recently_deleted', 'Recently deleted')}</h2>
        <p class="ct-detail-sub">${scopeLabel} · ${t('ct.deleted_sub', 'Deleted contacts stay recoverable here for 30 days.')}</p>
      </div>
      <button type="button" class="ct-btn is-danger" data-ct-act="empty-deleted" title="${t('ct.empty_deleted', 'Empty')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.empty_deleted', 'Empty')}</button>
    </div>
    <section class="ct-card">
      ${raw(
        _deleted
          .map(
            (item) => html`<div class="ct-field-row">
              <span class="ct-field-val"><strong>${item.fn}</strong>${item.email ? ` · ${item.email}` : ''} <span class="ct-pill">${bookLabel(item.book)}</span></span>
              <button type="button" class="ct-btn is-primary" data-ct-restore="${item.id}" data-ct-book="${item.book}" title="${t('ct.restore', 'Restore')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.restore', 'Restore')}</button>
              <button type="button" class="ct-btn is-danger" data-ct-purge="${item.id}" data-ct-book="${item.book}" title="${t('ct.delete_forever', 'Delete forever')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.delete_forever', 'Delete forever')}</button>
            </div>`
          )
          .join('')
      )}
    </section>
  `;
}

function renderDetail() {
  const el = document.getElementById('ct-detail');
  if (!el) return;
  if (_editing && _draft) {
    el.innerHTML = renderEditorForm();
    return;
  }
  if (_mode === 'birthdays') {
    el.innerHTML = renderBirthdaysView();
    return;
  }
  if (_mode === 'duplicates') {
    el.innerHTML = renderDuplicatesView();
    return;
  }
  if (_mode === 'deleted') {
    el.innerHTML = renderDeletedView();
    return;
  }
  const c = selectedContact();
  if (!c) {
    el.innerHTML = html`${bannerHtml()}<div class="ct-empty">
      <h2 class="ct-empty-title">${t('ct.pick_contact', 'Select a contact')}</h2>
      <p class="ct-empty-sub">${t('ct.pick_contact_sub', 'Choose someone from the list or create a new contact.')}</p>
    </div>`;
    return;
  }
  el.innerHTML = renderContactView(c);
}

function renderAll() {
  renderSidebar();
  renderListActions();
  renderList();
  renderDetail();
}

function syncDraftFromForm() {
  const form = document.getElementById('ct-edit-form');
  if (!form || !_draft) return;
  const val = (name) => /** @type {HTMLInputElement | null} */ (form.querySelector(`[name="${name}"]`))?.value ?? '';
  const bookEl = /** @type {HTMLSelectElement | null} */ (form.querySelector('[name="book"]'));
  if (bookEl) _draft.book = bookEl.value;
  _draft.first_name = val('first_name');
  _draft.last_name = val('last_name');
  _draft.fn = val('fn');
  _draft.org = val('org');
  _draft.title = val('title');
  _draft.nickname = val('nickname');
  const rawBday = val('birthday');
  if (rawBday) {
    _draft.birthday = rawBday;
    _draft._clearBirthday = false;
  } else if (
    !_draft._clearBirthday &&
    typeof _draft._origBirthday === 'string' &&
    _draft._origBirthday.startsWith('--')
  ) {
    // Preserve yearless RFC 6350 birthday (--MM-DD) when the date picker was left untouched
    _draft.birthday = _draft._origBirthday;
  } else {
    _draft.birthday = '';
  }
  _draft.notes = val('notes');
  _draft.groups = val('groups')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  for (const kind of ['phones', 'emails', 'urls']) {
    const arr = _draft[kind] || [];
    for (let i = 0; i < arr.length; i += 1) {
      const tEl = /** @type {HTMLSelectElement | null} */ (
        form.querySelector(`[data-ct-arr="${kind}"][data-ct-idx="${i}"][data-ct-prop="type"]`)
      );
      const vEl = /** @type {HTMLInputElement | null} */ (
        form.querySelector(`[data-ct-arr="${kind}"][data-ct-idx="${i}"][data-ct-prop="value"]`)
      );
      if (tEl) arr[i].type = tEl.value;
      if (vEl) arr[i].value = vEl.value;
    }
  }
  const addrs = _draft.addresses || [];
  for (let i = 0; i < addrs.length; i += 1) {
    for (const prop of ['type', 'street', 'city', 'region', 'postal', 'country']) {
      const aEl = /** @type {HTMLInputElement | HTMLSelectElement | null} */ (
        form.querySelector(`[data-ct-arr="addresses"][data-ct-idx="${i}"][data-ct-prop="${prop}"]`)
      );
      if (aEl) addrs[i][prop] = aEl.value;
    }
  }
}

async function saveDraft() {
  if (_saving || !_draft) return;
  syncDraftFromForm();
  _saving = true;
  renderDetail();
  const payload = {
    fn: _draft.fn,
    first_name: _draft.first_name,
    last_name: _draft.last_name,
    nickname: _draft.nickname,
    org: _draft.org,
    title: _draft.title,
    emails: (_draft.emails || []).filter((x) => x.value?.trim()),
    phones: (_draft.phones || []).filter((x) => x.value?.trim()),
    urls: (_draft.urls || []).filter((x) => x.value?.trim()),
    addresses: (_draft.addresses || []).filter((a) =>
      [a.street, a.city, a.region, a.postal, a.country].some((v) => String(v || '').trim())
    ),
    birthday: _draft.birthday || '',
    notes: _draft.notes || '',
    groups: _draft.groups || [],
    if_match: _draft.etag || '',
  };
  try {
    let res;
    if (_draft.name) {
      res = await api.put(`/api/contacts/${_draft.book}/${encodeURIComponent(_draft.name)}`, payload);
    } else {
      res = await api.post(`/api/contacts/${_draft.book}`, payload);
    }
    if (!isOpen()) return;
    const saved = res?.contact;
    _editing = false;
    _draft = null;
    _saving = false;
    if (saved) _selectedKey = cardKey(saved);
    showToast(t('ct.saved', 'Contact saved'), 'success');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _saving = false;
    _errorMsg = (err && err.message) || t('ct.save_failed', 'Could not save contact.');
    renderDetail();
  }
}

function startNewDraft() {
  _mode = 'contacts';
  _editing = true;
  _draft = {
    book: activeWriteBook(),
    name: '',
    etag: '',
    fn: '',
    first_name: '',
    last_name: '',
    nickname: '',
    org: '',
    title: '',
    birthday: '',
    _origBirthday: '',
    _clearBirthday: false,
    notes: '',
    groups: _groupFilter ? [_groupFilter] : [],
    phones: [{ type: 'cell', value: '' }],
    emails: [{ type: 'home', value: '' }],
    urls: [],
    addresses: [],
  };
  renderAll();
  /** @type {HTMLInputElement | null} */ (document.getElementById('ct-f-first'))?.focus();
}

function startEditSelected() {
  const c = selectedContact();
  if (!c) return;
  _editing = true;
  _draft = {
    ...c,
    _origBirthday: c.birthday || '',
    _clearBirthday: false,
    phones: (c.phones || []).map((x) => ({ ...x })),
    emails: (c.emails || []).map((x) => ({ ...x })),
    urls: (c.urls || []).map((x) => ({ ...x })),
    addresses: (c.addresses || []).map((x) => ({ ...x })),
    groups: [...(c.groups || [])],
  };
  if (!_draft.phones.length) _draft.phones.push({ type: 'cell', value: '' });
  if (!_draft.emails.length) _draft.emails.push({ type: 'home', value: '' });
  renderDetail();
  /** @type {HTMLInputElement | null} */ (document.getElementById('ct-f-first'))?.focus();
}

function wireEvents(win) {
  win.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && _editing) {
      e.preventDefault();
      _editing = false;
      _draft = null;
      renderDetail();
    }
  });

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | null} */ (e.target);
    if (el?.id === 'ct-search') {
      _search = el.value || '';
      renderList();
    }
  });

  win.addEventListener('change', async (e) => {
    const el = /** @type {HTMLInputElement | null} */ (e.target);
    if (el?.id === 'ct-import-file' && el.files?.[0]) {
      if (_busy) return;
      const file = el.files[0];
      el.value = '';
      _busy = true;
      try {
        const text = await file.text();
        const book = activeWriteBook();
        const res = await api.post(`/api/contacts/${book}/import`, { vcf: text });
        if (!isOpen()) return;
        const n = Number(res?.imported || 0);
        if (n > 0) {
          showToast(
            t('ct.imported_toast', 'Imported {n, plural, one {# contact} other {# contacts}}', { n }),
            'success'
          );
        } else {
          showToast(
            t('ct.import_none', 'No new contacts imported (skipped: {skipped}, errors: {errors})', {
              skipped: Number(res?.skipped || 0),
              errors: Number(res?.errors || 0),
            }),
            'warning'
          );
        }
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.import_failed', 'Could not import .vcf file.');
        renderDetail();
      } finally {
        _busy = false;
      }
    }
  });

  win.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (form?.id === 'ct-edit-form') {
      e.preventDefault();
      await saveDraft();
    }
  });

  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;

    const winBtn = target.closest('[data-ctw]');
    if (winBtn) {
      const act = winBtn.getAttribute('data-ctw');
      if (act === 'min') hideWindow(win, 'min');
      else if (act === 'max') applyWindowSnap?.(win, DOCK_ID, win.classList.contains('maximized') ? 'restore' : 'max');
      else if (act === 'close') closeContactsApp();
      return;
    }

    const navBtn = target.closest('[data-ct-nav]');
    if (navBtn) {
      const nav = navBtn.getAttribute('data-ct-nav');
      _editing = false;
      _draft = null;
      if (nav === 'book-all') {
        _mode = 'contacts';
        _bookFilter = 'all';
        _groupFilter = '';
        renderAll();
      } else if (nav === 'book-contacts') {
        _mode = 'contacts';
        _bookFilter = 'contacts';
        _groupFilter = '';
        renderAll();
      } else if (nav === 'book-household') {
        _mode = 'contacts';
        _bookFilter = 'household';
        _groupFilter = '';
        renderAll();
      } else if (nav === 'group') {
        _mode = 'contacts';
        _groupFilter = navBtn.getAttribute('data-ct-group') || '';
        renderAll();
      } else if (nav === 'birthdays') {
        _mode = 'birthdays';
        renderAll();
      } else if (nav === 'duplicates') {
        _mode = 'duplicates';
        renderSidebar();
        await loadDuplicates();
      } else if (nav === 'deleted') {
        _mode = 'deleted';
        renderSidebar();
        await loadDeleted();
      }
      return;
    }

    const selBtn = target.closest('[data-ct-select]');
    if (selBtn) {
      _mode = 'contacts';
      _editing = false;
      _draft = null;
      _selectedKey = selBtn.getAttribute('data-ct-select') || '';
      renderAll();
      return;
    }

    const jumpBtn = target.closest('[data-ct-jump]');
    if (jumpBtn) {
      _mode = 'contacts';
      _bookFilter = 'all';
      _groupFilter = '';
      _selectedKey = jumpBtn.getAttribute('data-ct-jump') || '';
      renderAll();
      return;
    }

    const copyBtn = target.closest('[data-ct-copy]');
    if (copyBtn) {
      await copyText(copyBtn.getAttribute('data-ct-copy') || '');
      showToast(t('ct.copied', 'Copied to clipboard'), 'success');
      return;
    }

    const addKind = target.closest('[data-ct-add]')?.getAttribute('data-ct-add');
    if (addKind && _draft) {
      syncDraftFromForm();
      if (addKind === 'addresses') {
        _draft.addresses = [
          ...(_draft.addresses || []),
          { type: 'home', street: '', city: '', region: '', postal: '', country: '' },
        ];
      } else {
        _draft[addKind] = [...(_draft[addKind] || []), { type: addKind === 'phones' ? 'cell' : 'home', value: '' }];
      }
      renderDetail();
      return;
    }

    const remSpec = target.closest('[data-ct-rem]')?.getAttribute('data-ct-rem');
    if (remSpec && _draft) {
      syncDraftFromForm();
      const [kind, idxStr] = remSpec.split(':');
      const idx = Number(idxStr);
      if (Array.isArray(_draft[kind])) _draft[kind].splice(idx, 1);
      renderDetail();
      return;
    }

    const mergeBtn = target.closest('[data-ct-merge-a]');
    if (mergeBtn) {
      if (_busy) return;
      const book = mergeBtn.getAttribute('data-ct-merge-book') || 'contacts';
      const primary_name = mergeBtn.getAttribute('data-ct-merge-a') || '';
      const secondary_name = mergeBtn.getAttribute('data-ct-merge-b') || '';
      _busy = true;
      renderDetail();
      try {
        await api.post(`/api/contacts/${book}/merge`, { primary_name, secondary_name });
        if (!isOpen()) return;
        showToast(t('ct.merged', 'Contacts merged'), 'success');
        await loadOverview();
        if (_mode === 'duplicates') await loadDuplicates();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.merge_failed', 'Could not merge contacts.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
      return;
    }

    const restoreBtn = target.closest('[data-ct-restore]');
    if (restoreBtn) {
      if (_busy) return;
      const restoreId = restoreBtn.getAttribute('data-ct-restore') || '';
      const book = restoreBtn.getAttribute('data-ct-book') || activeWriteBook();
      _busy = true;
      renderDetail();
      try {
        await api.post(`/api/contacts/${book}/deleted/${encodeURIComponent(restoreId)}/restore`, {});
        if (!isOpen()) return;
        showToast(t('ct.restored', 'Contact restored'), 'success');
        await loadOverview();
        if (_mode === 'deleted') await loadDeleted();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.restore_failed', 'Could not restore contact.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
      return;
    }

    const purgeBtn = target.closest('[data-ct-purge]');
    if (purgeBtn) {
      if (_busy) return;
      if (!window.confirm(t('ct.confirm_purge', 'Permanently delete this contact? This cannot be undone.'))) return;
      const purgeId = purgeBtn.getAttribute('data-ct-purge') || '';
      const book = purgeBtn.getAttribute('data-ct-book') || activeWriteBook();
      _busy = true;
      renderDetail();
      try {
        await api.delete(`/api/contacts/${book}/deleted/${encodeURIComponent(purgeId)}`);
        if (!isOpen()) return;
        await loadOverview();
        if (_mode === 'deleted') await loadDeleted();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.delete_failed', 'Could not delete contact.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
      return;
    }

    const act = target.closest('[data-ct-act]')?.getAttribute('data-ct-act');
    if (!act) return;
    if (act === 'new') {
      startNewDraft();
    } else if (act === 'edit') {
      startEditSelected();
    } else if (act === 'cancel-edit') {
      _editing = false;
      _draft = null;
      renderDetail();
    } else if (act === 'clear-bday' && _draft) {
      syncDraftFromForm();
      _draft.birthday = '';
      _draft._origBirthday = '';
      _draft._clearBirthday = true;
      renderDetail();
    } else if (act === 'delete') {
      const c = selectedContact();
      if (!c || _busy) return;
      _busy = true;
      renderDetail();
      try {
        await api.delete(`/api/contacts/${c.book}/${encodeURIComponent(c.name)}`);
        if (!isOpen()) return;
        showToast(t('ct.deleted_toast', 'Moved to Recently deleted'), 'success');
        _selectedKey = '';
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.delete_failed', 'Could not delete contact.');
        renderDetail();
      } finally {
        _busy = false;
      }
    } else if (act === 'import') {
      /** @type {HTMLInputElement | null} */ (document.getElementById('ct-import-file'))?.click();
    } else if (act === 'export') {
      const book = _bookFilter === 'household' ? 'household' : 'contacts';
      window.open(signedUrl(`/api/contacts/${book}/export.vcf`, SHORT_URL_SECS), '_blank', 'noopener');
    } else if (act === 'empty-deleted') {
      if (_busy) return;
      if (!window.confirm(t('ct.confirm_empty', 'Permanently delete all contacts in Recently deleted?'))) return;
      const books = targetEditableBooks();
      _busy = true;
      renderDetail();
      try {
        await Promise.all(books.map((b) => api.delete(`/api/contacts/${b}/deleted`)));
        if (!isOpen()) return;
        await loadOverview();
        if (_mode === 'deleted') await loadDeleted();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.delete_failed', 'Could not delete contact.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
    } else if (act === 'open-sync-settings') {
      import('../calendar-app/calendar-app.js')
        .then((m) => m.openCalendarApp?.({ view: 'settings' }))
        .catch((err) => console.error('Could not open Calendar sync settings:', err));
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderDetail();
    }
  });
}

export async function openContactsApp() {
  showWindow();
  await loadOverview();
}

export default { openContactsApp, closeContactsApp };
