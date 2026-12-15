// Files › Shared by me (filescv-d, the board FilesShared): a page of its own in the window's main
// pane, like Home and the Bin. Two parts: the shared folders opened to people at home (by name or
// group; only for the people who decide that, from the server's /fs/shared-by-me), each with
// Change for the share sheet; and every link the person made, with its kind, how it works, its
// state and how often it was used, Copy and "…". Mine / Everyone's for administrators (everyone's
// links, once a Settings dialog); the chips All, Working, Ended, Not working; newest or oldest
// first. Choosing a link opens the side panel: its address with Copy and a QR code, when it was
// made and opened, where it works, when it stops and its password (changed here by its maker
// while it works, within the household's link rules), More options… (the share sheet), Show in
// Files, and Stop sharing, which always asks first. A phone shows one column: the panel takes the
// page and Close goes back to the list.
import '../styles/fm-shared-lazy.css';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { formatDate, formatDateTime } from '../format.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { copyTextToClipboard } from '../utils.js';
import { hasScope } from '../route-access.js';
import { emptyStateHtml } from './empty-state.js';
import { daysLeft, kindIcon, kindOf } from './fm-kinds.js';
import { wherePath } from './fm-breadcrumbs.js';
import { currentUser } from './fm-view-prefs.js';
import { isAdmin, parentOf } from './fm-details.js';
import { linkKind, makerLine } from './shared-links.js';
import { drawQr, linkToken, linkUrl } from './fm-share-sheet.js';
import { endWords, openShareLinkModal, readLinkRules } from './fm-share-dialog.js';
import { openShareLinksSettings } from './fm-helpers.js';
import { FM_SHARED } from './fm-places.js';
import { watchSideScroll } from '../side-scroll.js';
import { wireTablists } from './tab-a11y.js';

const ICON = {
  copy: 'M8 8h12v12H8z M16 8V4H4v12h4',
  qr: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h3v3h-3z M20 14v.01 M14 20h.01 M17 17h4v4h-4',
  close: 'M6 6l12 12M18 6L6 18',
  inbox: 'M12 3v10 M8 9l4 4 4-4 M3 14h5l1 3h6l1-3h5v6H3z',
  album: 'M4 6h12v12H4z M8 3h12v12 M6 15l3-3 2 2 2-2 3 3',
};

const MORE =
  '<svg width="17" height="17" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>';

function svg(d, size = 17) {
  return raw(
    `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`
  );
}

let pendingTab = '';

/** The tab the page opens at next (Settings opens everyone's links). */
export function wantTab(tab) {
  pendingTab = tab === 'all' ? 'all' : 'mine';
}

function me() {
  const u = currentUser();
  return String(u?.username || u?.user?.username || '');
}

/** An administrator sees everyone's links (the server sends them all to storage administrators). */
export function seesEveryone(user = currentUser()) {
  const scopes = user?.scopes || user?.user?.scopes || [];
  return hasScope(scopes, 'storage:admin') || scopes.includes('superadmin');
}

function stateOf(fm) {
  if (!fm._sb)
    fm._sb = { tab: 'mine', filter: 'all', sort: 'new', query: '', chosen: '', links: null, folders: [], rules: null };
  return fm._sb;
}

function mainPane(fm) {
  return /** @type {HTMLElement | null} */ (fm.viewport?.closest('.fm-main-pane') || null);
}

const nameOf = (l) => l.label || l.filename || l.path || '';
const isMine = (l, who) => !l.created_by || String(l.created_by).toLowerCase() === who.toLowerCase();

/** The links of the tab, before the chips and the search narrow them. */
function tabLinks(s) {
  const who = me();
  return (s.links || []).filter((l) => s.tab === 'all' || isMine(l, who));
}

/** The folders the page lists: on Mine, under All and Working, by the search. */
function shownFolders(s) {
  if (s.tab !== 'mine' || !['all', 'valid'].includes(s.filter)) return [];
  const q = s.query.toLowerCase();
  return (s.folders || []).filter((f) => !q || String(f.name).toLowerCase().includes(q));
}

/** The links shown: the tab's, of the chosen chip, matching the search, newest or oldest first. */
export function shownLinks(s) {
  const q = s.query.toLowerCase();
  const list = tabLinks(s).filter(
    (l) => (s.filter === 'all' || linkKind(l) === s.filter) && (!q || nameOf(l).toLowerCase().includes(q))
  );
  const dir = s.sort === 'old' ? 1 : -1;
  return [...list].sort((a, b) => dir * ((Number(a.created_at) || 0) - (Number(b.created_at) || 0)));
}

/** Each chip's count: the tab's links of that kind, and on Mine the folders as working. */
export function chipCounts(s) {
  const links = tabLinks(s);
  const folders = s.tab === 'mine' ? (s.folders || []).length : 0;
  const of = (k) => links.filter((l) => linkKind(l) === k).length;
  return { all: links.length + folders, valid: of('valid') + folders, expired: of('expired'), broken: of('broken') };
}

const day = (secs) => formatDate(secs, { weekday: 'short', day: 'numeric', month: 'short' });

/** A link's state in a few words, for its row: "Until Wed 16 Dec", "Ended Wed 2 Dec", "Not working". */
export function stateWords(l) {
  const k = linkKind(l);
  if (k === 'broken') return t('fmsb.not_working', 'Not working');
  if (k === 'expired') {
    if (l.limit_reached) return t('links.used_up', 'All downloads used');
    return l.expires_at ? t('fmsb.ended_on', 'Ended {when}', { when: day(l.expires_at) }) : t('links.ended', 'Ended');
  }
  return l.expires_at
    ? t('fmsb.until', 'Until {when}', { when: day(l.expires_at) })
    : t('links.never_ends', 'Never ends');
}

/** What a link is and how it works: "Folder · view and download", "Send me files · into Uploads". */
export function howWords(l, who = me()) {
  let line;
  if (l.target_gone) line = t('fmlinks.gone', 'What it shares is no longer there');
  else if (l.kind === 'upload')
    line = `${t('links.kind_upload', 'Send me files')} · ${t('fmsb.into', 'into {name}', { name: l.filename || nameOf(l) })}`;
  else {
    const what =
      l.kind === 'album'
        ? t('links.kind_album', 'Photo album')
        : l.is_dir
          ? t('fm.kind_folder', 'Folder')
          : t('fm.kind_file', 'File');
    let how = t('fmsb.view_dl', 'view and download');
    if (l.has_password) how = t('fmsb.with_pw', 'with a password');
    else if (l.max_downloads) how = t('fmshare.max_n', 'Download limit: {n}', { n: l.max_downloads });
    line = `${what} · ${how}`;
  }
  const by = makerLine(l, who);
  return by ? `${line} · ${by}` : line;
}

function countWords(l) {
  return l.kind === 'upload'
    ? t('fmshr.received', '{n, plural, one {# file received} other {# files received}}', {
        n: Number(l.received_count) || 0,
      })
    : t('fmsb.opened', 'Opened: {n}', { n: Number(l.download_count) || 0 });
}

function linkIcon(l, size) {
  if (l.kind === 'upload')
    return html`<span class="fmbin-kind fmsb-kind" data-kind="upload">${svg(ICON.inbox, size)}</span>`;
  if (l.kind === 'album')
    return html`<span class="fmbin-kind fmsb-kind" data-kind="album">${svg(ICON.album, size)}</span>`;
  const kind = kindOf({ name: l.filename || nameOf(l), is_dir: l.is_dir });
  return html`<span class="fmbin-kind fmsb-kind" data-kind="${kind}">${raw(kindIcon(kind, size))}</span>`;
}

/** Copy works for a link that works and whose address the person may see. */
const mayCopy = (l) => linkKind(l) === 'valid' && !l.sealed && l.is_active !== false;

function copyWhyNot(l) {
  if (l.sealed)
    return t('links.sealed', "In another person's private folder: open that folder in Files to copy the link");
  return t('fmsb.copy_off', 'This link no longer works');
}

function linkRow(l, s) {
  const token = String(l.token);
  const on = s.chosen === token;
  const k = linkKind(l);
  const name = nameOf(l);
  const copy = mayCopy(l);
  return html`<li class="fmsb-row${on ? ' is-chosen' : ''}${k === 'valid' ? '' : ' is-ended'}" data-sb-row="${token}">
      <button type="button" class="fmsb-open" data-sb-open="${token}" aria-expanded="${on ? 'true' : 'false'}">
        ${linkIcon(l, 19)}
        <span class="fmsb-name"><span class="fmsb-title">${name}</span><span class="fmsb-sub">${howWords(l)}</span></span>
      </button>
      <span class="fmsb-state" data-state="${k}"><span class="fmsb-dot" aria-hidden="true"></span>${stateWords(l)}</span>
      <span class="fmsb-count">${countWords(l)}</span>
      <button type="button" class="fmsb-ico" data-sb-copy="${token}" aria-label="${t('fmsb.copy_for', 'Copy link for {name}', { name })}" title="${copy ? '' : copyWhyNot(l)}"${raw(copy ? '' : ' disabled')}>${svg(ICON.copy)}</button>
      <button type="button" class="fmsb-ico" data-sb-more="${token}" aria-haspopup="menu" aria-expanded="false" aria-label="${t('fmsb.more_for', 'More for {name}', { name })}">${raw(MORE)}</button>
    </li>`;
}

function whoWords(people) {
  return people
    .map((p) => {
      const who =
        p.kind === 'group' ? `${t('fmdet.group', 'Group {name}', { name: p.name })} (${p.members || 0})` : p.name;
      return p.level === 'write'
        ? t('fmsb.can_change', '{who} can change', { who })
        : t('fmsb.can_look', '{who} can only look', { who });
    })
    .join(' · ');
}

function folderRow(f) {
  const faces = (f.people || []).slice(0, 3).map((p, i) => {
    const tint = ([...String(p.id || '')].reduce((a, c) => a + c.charCodeAt(0), 0) + i) % 5;
    return html`<span class="fmbin-av fmsb-av" data-tint="${tint}">${[...String(p.name || '?')][0].toUpperCase()}</span>`;
  });
  return html`<li class="fmsb-row fmsb-folder">
      <span class="fmbin-kind fmsb-kind" data-kind="folder">${raw(kindIcon('folder', 19))}</span>
      <span class="fmsb-name"><span class="fmsb-title">${f.name}</span><span class="fmsb-sub">${wherePath(parentOf(f.path))}</span></span>
      <span class="fmsb-faces" aria-hidden="true">${faces}</span>
      <span class="fmsb-who">${whoWords(f.people || [])}</span>
      <button type="button" class="fmsb-btn" data-sb-change="${f.path}" data-sb-name="${f.name}" aria-label="${t('fmshare.title', 'Share “{name}”', { name: f.name })}">${t('myac.change', 'Change')}</button>
    </li>`;
}

function chip(value, label, n, on) {
  return html`<button type="button" class="fmbin-chip fmsb-chip" data-sb-filter="${value}" aria-pressed="${on ? 'true' : 'false'}"><span class="fmsb-dot" data-state="${value}" aria-hidden="true"></span>${label}<span class="fmsb-n">${n}</span></button>`;
}

function topHtml(s, everyone) {
  const n = chipCounts(s);
  const tab = (value, label) =>
    html`<button type="button" role="tab" class="fmsb-tab" data-sb-tab="${value}" aria-selected="${s.tab === value ? 'true' : 'false'}">${label}</button>`;
  const opt = (value, label) =>
    html`<option value="${value}"${raw(s.sort === value ? ' selected' : '')}>${label}</option>`;
  return html`<div class="fmsb-top">
      <div class="fmsb-titles"><h1 class="fmsb-h1">${t('fm.shared_by_me', 'Shared by me')}</h1>
        <span class="fmsb-note">${t('fmsb.sub', 'Folders you opened to people at home, and every link you made')}</span></div>
      ${
        everyone
          ? html`<div class="fmsb-tabs" role="tablist" aria-label="${t('fmsb.whose', 'Whose shares')}" data-i18n-aria-label="fmsb.whose">${tab('mine', t('fmsrch.mine', 'Mine'))}${tab('all', t('jobsapp.everyones', 'Everyone’s'))}</div>`
          : ''
      }
    </div>
    <div class="fmbin-chips fmsb-chips" role="toolbar" aria-label="${t('space.show', 'Show')}" data-i18n-aria-label="space.show">
      ${chip('all', t('fmlinks.all', 'All'), n.all, s.filter === 'all')}
      ${chip('valid', t('fmsb.working', 'Working'), n.valid, s.filter === 'valid')}
      ${chip('expired', t('links.ended', 'Ended'), n.expired, s.filter === 'expired')}
      ${chip('broken', t('fmsb.not_working', 'Not working'), n.broken, s.filter === 'broken')}
      <select class="fmbin-chip fmbin-select fmsb-sort" data-sb-sort aria-label="${t('fmbin.sort_new', 'Sort: newest first')}" data-i18n-aria-label="fmbin.sort_new">${opt('new', t('fmbin.sort_new', 'Sort: newest first'))}${opt('old', t('fmbin.sort_old', 'Sort: oldest first'))}</select>
    </div>`;
}

function listHtml(s) {
  if (s.links === null && s.error)
    return raw(
      emptyStateHtml(
        /** @type {any} */ ({
          title: t('links.load_failed', 'The links could not be loaded.'),
          body: s.error,
          action: { id: 'fmsb-retry', label: t('links.try_again', 'Try again') },
          compact: true,
        })
      )
    );
  if (s.links === null) return '';
  const folders = shownFolders(s);
  const links = shownLinks(s);
  if (!folders.length && !tabLinks(s).length && !(s.tab === 'mine' && s.folders.length))
    return raw(
      emptyStateHtml({
        icon: '🔗',
        title: t('links.empty', 'No shared links yet.'),
        body: t('links.empty_body', 'A file or folder you share from Files shows up here.'),
        compact: true,
      })
    );
  return html`${
    folders.length
      ? html`<section class="fmsb-sec" aria-labelledby="fmsb-people"><div class="fmsb-sec-head"><h2 class="fmsb-h2" id="fmsb-people">${t('fmsb.people', 'With people at home')}</h2><span class="fmsb-note">${t('fmsb.people_note', 'They find these under Shared with me. No link involved.')}</span></div>
          <ul class="fmsb-list">${folders.map(folderRow)}</ul></section>`
      : ''
  }<section class="fmsb-sec" aria-labelledby="fmsb-links"><div class="fmsb-sec-head"><h2 class="fmsb-h2" id="fmsb-links">${t('fmdet.links', 'Links')}</h2><span class="fmsb-note">${t('fmsb.links_note', 'Anyone who has a link can use it until it ends')}</span></div>
      ${
        links.length
          ? html`<ul class="fmsb-list">${links.map((l) => linkRow(l, s))}</ul>`
          : html`<p class="fmbin-none">${t('fmsrch.no_match', 'Nothing matches these filters.')}</p>`
      }</section>`;
}

/** The chosen link, if it is still listed in this tab. */
function chosenLink(s) {
  return tabLinks(s).find((l) => String(l.token) === s.chosen) || null;
}

/** The chosen link may be changed here: its maker's own, still working, its address known. */
export function mayChange(l, who = me()) {
  return Boolean(l) && isMine(l, who) && linkKind(l) === 'valid' && !l.sealed && l.is_active !== false;
}

function statusHtml(l) {
  const k = linkKind(l);
  const word =
    { valid: t('fmsb.working', 'Working'), expired: t('links.ended', 'Ended') }[k] ||
    t('fmsb.not_working', 'Not working');
  let detail = '';
  if (k === 'valid' && l.expires_at)
    detail = t('fmsb.until_long', 'until {when}', {
      when: formatDateTime(l.expires_at, {
        weekday: 'short',
        day: 'numeric',
        month: 'short',
        hour: '2-digit',
        minute: '2-digit',
      }),
    });
  const notes = [
    k === 'valid' && l.expires_at ? daysLeft({ leaves_at: l.expires_at }) : '',
    k === 'valid' && !l.expires_at ? t('links.never_ends', 'Never ends') : '',
    k !== 'valid' ? stateWords(l) : '',
    l.target_gone ? t('fmlinks.gone', 'What it shares is no longer there') : '',
    makerLine(l, me()),
    l.sealed ? copyWhyNot(l) : '',
  ].filter(Boolean);
  return html`<div class="fmsb-status" data-state="${k}"><span class="fmsb-dot" aria-hidden="true"></span>
      <span><b>${word}</b> ${detail}${notes.map((n) => html`<span class="fmsb-soft">${n}</span>`)}</span></div>`;
}

function optionsHtml(l, s) {
  const edit = mayChange(l);
  const rules = s.rules || {};
  const row = (label, control) => html`<div class="fmsb-opt"><span class="fmsb-opt-k">${label}</span>${control}</div>`;
  const fixed = (words) => html`<span class="fmsb-fixed">${words}</span>`;
  const ends = endWords(l.expires_at);
  const opt = (v, label) => html`<option value="${v}">${label}</option>`;
  const select = html`<select class="fmsb-select" data-sb-ends aria-label="${t('fmshare.ends', 'Stops working')}" data-i18n-aria-label="fmshare.ends">
      <option value="-1" selected>${ends}</option>${opt(24, t('fmshare.in_1', 'In 1 day'))}${opt(168, t('fmshare.in_7', 'In 7 days'))}${opt(720, t('fmshare.in_30', 'In 30 days'))}${rules.allow_no_end === false || !l.expires_at ? '' : opt(0, t('fmshare.no_end', 'No end'))}</select>`;
  const pwFixed = rules.always_password && l.has_password;
  const pwWhy = !edit
    ? t('fmsb.only_maker', 'Only the person who made a working link changes it')
    : pwFixed
      ? t('err.link_password_needed', 'Your household asks for a password on every link anyone makes.')
      : '';
  const pwOn = Boolean(l.has_password);
  return html`<div class="fmsb-opts">
      ${row(t('fmshare.who', 'Who can use it'), fixed(t('fmshare.anyone', 'Anyone with the link')))}
      ${row(t('fmshare.can', 'They can'), fixed(l.kind === 'upload' ? t('fmshare.can_send', 'Send files here, without seeing what is in it') : t('fmshare.can_view', 'View and download')))}
      ${row(t('fmshare.ends', 'Stops working'), edit ? select : fixed(k0(l)))}
      <div class="fmsb-opt"><span class="fmsb-opt-k"><span>${t('fmshare.ask_pw', 'Ask for a password')}</span><span class="fmsb-note">${pwOn ? t('stg.copy_on', 'On') : t('fmshare.link_off', 'Off')}</span></span>
        <button type="button" class="fm-switch fmsb-switch${pwOn ? ' is-on' : ''}" role="switch" data-sb-pw aria-checked="${pwOn ? 'true' : 'false'}" aria-label="${t('fmshare.ask_pw', 'Ask for a password')}" data-i18n-aria-label="fmshare.ask_pw" title="${pwWhy}"${raw(edit && !pwFixed ? '' : ' disabled')}><span class="fm-switch-knob"></span></button></div>
      <div class="fmsb-pw" data-sb-pw-row hidden>
        <input class="fm-share-input" type="password" data-sb-pw-input autocomplete="new-password" aria-label="${t('fmshare.pw', 'Password for opening the link')}" data-i18n-aria-label="fmshare.pw" placeholder="${t('fmshare.pw', 'Password for opening the link')}" data-i18n-placeholder="fmshare.pw" />
        <button type="button" class="fmbin-primary" data-sb-act="pw-save">${t('mgmt.sec_save', 'Save')}</button>
      </div>
    </div>`;
}

/** A link's end as fixed words, where it is not changed here. */
function k0(l) {
  return linkKind(l) === 'valid' ? endWords(l.expires_at) : stateWords(l);
}

function reachHtml(l, s) {
  const away = Boolean(l.public_url);
  const turnOn = !away && s.rules?.away === false && isAdmin();
  return html`<div class="fmsb-reach">
      <span class="fmsb-pill is-on"><span class="fmsb-dot" data-state="valid" aria-hidden="true"></span>${t('fmshare.at_home', 'Works at home')}</span>
      <span class="fmsb-pill${away ? ' is-on' : ''}"><span class="fmsb-dot" data-state="${away ? 'valid' : 'expired'}" aria-hidden="true"></span>${away ? t('fmshare.away_on', 'Works away from home') : t('fmsb.not_away', 'Not from away')}</span>
      ${turnOn ? html`<button type="button" class="fmbin-link fmsb-turn" data-sb-act="away">${t('fmsb.turn_on', 'Turn on ›')}</button>` : ''}
    </div>`;
}

function sideHtml(l, s) {
  const name = nameOf(l);
  const url = l.sealed ? '' : linkUrl(l);
  const stat = (k, v) => html`<div class="fmsb-stat"><dt>${k}</dt><dd>${v}</dd></div>`;
  const used =
    l.kind === 'upload'
      ? stat(t('fmsb.received', 'Received'), String(Number(l.received_count) || 0))
      : stat(t('fmrec.opened', 'Opened'), String(Number(l.download_count) || 0));
  const isDir = l.is_dir || l.kind === 'upload' || l.kind === 'album';
  return html`<aside class="fmsb-side" aria-label="${name}">
      <div class="fmsb-side-head">${linkIcon(l, 23)}
        <div class="fmsb-name"><h2 class="fmsb-h2 fmsb-side-title">${name}</h2><span class="fmsb-sub">${howWords(l).split(' · ')[0]} · ${l.path ? wherePath(parentOf(l.path)) : ''}</span></div>
        <button type="button" class="fmsb-ico" data-sb-act="close" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn">${svg(ICON.close, 16)}</button></div>
      ${statusHtml(l)}
      ${
        url
          ? html`<div class="fmsb-url-row"><span class="fmsb-url" title="${url}">${url.replace(/^https?:\/\//, '')}</span>
          <button type="button" class="fmbin-primary fmsb-copy" data-sb-copy="${l.token}" title="${mayCopy(l) ? '' : copyWhyNot(l)}"${raw(mayCopy(l) ? '' : ' disabled')}>${svg(ICON.copy, 15)}${t('fm.ctx_copy', 'Copy')}</button>
          <button type="button" class="fmsb-ico fmsb-qr-btn" data-sb-act="qr" aria-expanded="false" aria-label="${t('fmshr.show_qr', 'QR code')}" data-i18n-aria-label="fmshr.show_qr" title="${t('fmshr.show_qr', 'QR code')}" data-i18n-title="fmshr.show_qr">${svg(ICON.qr, 18)}</button></div>
          <div class="fm-share-qr" data-sb-qr hidden></div>`
          : ''
      }
      <dl class="fmsb-stats">${used}${stat(t('fmrec.created', 'Made'), l.created_at ? day(l.created_at) : '–')}${stat(t('links.password_yes', 'Password'), l.has_password ? t('actv.yes', 'Yes') : t('actv.no', 'No'))}</dl>
      ${reachHtml(l, s)}
      ${optionsHtml(l, s)}
      <div class="fmsb-acts">
        ${l.path && !l.sealed ? html`<button type="button" class="fmsb-btn" data-sb-act="more">${t('fmsb.more_opts', 'More options…')}</button><button type="button" class="fmsb-btn" data-sb-act="show">${t('ef.show', 'Show in Files')}</button>` : ''}
      </div>
      <div class="fmsb-stop">
        <button type="button" class="fmbin-danger" data-sb-act="stop">${t('links.stop', 'Stop sharing')}</button>
        <span class="fmsb-note">${isDir ? t('fmsb.stop_dir', 'The link stops working at once. The folder stays where it is.') : t('fmsb.stop_file', 'The link stops working at once. The file stays where it is.')}</span>
      </div>
    </aside>`;
}

/** Draws the page from what it last read. */
export function drawShared(fm) {
  const pane = mainPane(fm);
  if (!pane) return null;
  const s = stateOf(fm);
  let box = /** @type {HTMLElement | null} */ (pane.querySelector(':scope > .fmsb'));
  if (!box) {
    box = document.createElement('div');
    box.className = 'fmsb';
    pane.prepend(box);
    wire(fm, box);
  }
  const everyone = seesEveryone();
  if (!everyone) s.tab = 'mine';
  const chosen = chosenLink(s);
  if (!chosen) s.chosen = '';
  box.classList.toggle('has-side', Boolean(chosen));
  box.innerHTML = html`<div class="fmsb-main">${topHtml(s, everyone)}<div class="fmsb-body" aria-live="polite">${listHtml(s)}</div></div>${chosen ? sideHtml(chosen, s) : ''}`;
  watchSideScroll(/** @type {HTMLElement | null} */ (box.querySelector('.fmsb-chips')));
  wireTablists(box); // Mine and Everyone's by the arrow keys too (A11-UX-24)
  return box;
}

/** Reads the links, the folders opened to people and the household's link rules, then draws. */
export async function loadShared(fm) {
  const s = stateOf(fm);
  const [links, folders, rules] = await Promise.all([
    api.get('/api/fs/share-links').catch((err) => {
      s.error = err?.message || String(err);
      return null;
    }),
    isAdmin() ? api.get('/api/fs/shared-by-me').catch(() => null) : Promise.resolve(null),
    readLinkRules(),
  ]);
  s.links = links === null ? null : Array.isArray(links) ? links : [];
  if (links !== null) s.error = '';
  s.folders = Array.isArray(folders?.folders) ? folders.folders : [];
  s.rules = rules;
  return fm._atShared ? drawShared(fm) : null;
}

function copy(l) {
  if (!l || !mayCopy(l)) return;
  copyTextToClipboard(linkUrl(l));
  showToast(t('toast.link_copied_to_clipboard', 'Link copied to clipboard!'), 'success');
}

/** Asks, then stops the link; the page reads the links again. */
export function askStop(fm, l) {
  const name = nameOf(l);
  return showDangerConfirm(
    t('links.stop', 'Stop sharing'),
    t('links.stop_q', 'Stop sharing “{name}”? The link stops working at once. The file stays where it is.', { name }),
    async () => {
      try {
        await api.delete(`/api/fs/share-links/${encodeURIComponent(linkToken(l))}`);
        showToast(t('links.stopped', 'The link no longer works.'), 'success');
        if (stateOf(fm).chosen === String(l.token)) stateOf(fm).chosen = '';
      } catch (err) {
        showToast(err?.message || String(err), 'error');
      }
      return loadShared(fm);
    },
    null,
    { okText: t('links.stop', 'Stop sharing') }
  );
}

/** Changes the chosen link (its end or password) and draws it again from the server's answer. */
export async function changeLink(fm, l, body) {
  try {
    const res = await api.patch(`/api/fs/share-links/${encodeURIComponent(linkToken(l))}`, body);
    Object.assign(l, { expires_at: res?.expires_at ?? null, has_password: Boolean(res?.has_password) });
    showToast(t('fmsb.changed', 'The link is changed.'), 'success');
  } catch (err) {
    showToast(err?.message || String(err), 'error');
  }
  return drawShared(fm);
}

/** "…" on a row: Show in Files and Stop sharing, as a small menu under it. */
function openRowMenu(fm, btn, l) {
  closeMenus(fm);
  const menu = document.createElement('div');
  menu.className = 'fmsb-menu';
  menu.setAttribute('role', 'menu');
  menu.innerHTML = html`${l.path && !l.sealed ? html`<button type="button" role="menuitem" class="fmsb-mi" data-sb-menu="show">${t('ef.show', 'Show in Files')}</button>` : ''}<button type="button" role="menuitem" class="fmsb-mi is-danger" data-sb-menu="stop">${t('links.stop', 'Stop sharing')}</button>`;
  btn.setAttribute('aria-expanded', 'true');
  btn.after(menu);
  menu.addEventListener('click', (e) => {
    const act = /** @type {HTMLElement} */ (e.target).closest('[data-sb-menu]')?.getAttribute('data-sb-menu');
    closeMenus(fm);
    if (act === 'stop') askStop(fm, l);
    else if (act === 'show') showInFiles(fm, l);
  });
  menu.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    closeMenus(fm);
    btn.focus();
  });
  /** @type {HTMLElement | null} */ (menu.querySelector('button'))?.focus();
}

function closeMenus(fm) {
  const box = mainPane(fm)?.querySelector(':scope > .fmsb');
  box?.querySelectorAll('.fmsb-menu').forEach((m) => m.remove());
  box
    ?.querySelectorAll('[data-sb-more][aria-expanded="true"]')
    .forEach((b) => b.setAttribute('aria-expanded', 'false'));
}

function showInFiles(fm, l) {
  if (fm.showInFolder) return fm.showInFolder({ path: l.path });
  return fm.loadPath(parentOf(l.path));
}

/** The password switch: on opens the field (Save sends it); off asks the server to drop it. */
function passwordSwitch(fm, box, l) {
  if (l.has_password) return changeLink(fm, l, { password_off: true });
  const row = /** @type {HTMLElement | null} */ (box.querySelector('[data-sb-pw-row]'));
  if (!row) return null;
  row.hidden = !row.hidden;
  /** @type {HTMLElement | null} */ (row.querySelector('input'))?.focus();
  return null;
}

function sideAction(fm, box, act, l) {
  const s = stateOf(fm);
  if (act === 'close') {
    s.chosen = '';
    drawShared(fm);
    /** @type {HTMLElement | null} */ (box.querySelector(`[data-sb-open="${CSS.escape(String(l.token))}"]`))?.focus();
  } else if (act === 'stop') askStop(fm, l);
  else if (act === 'show') showInFiles(fm, l);
  else if (act === 'more') openShareLinkModal(l.path, nameOf(l), null, { isDir: Boolean(l.is_dir) });
  else if (act === 'away') openShareLinksSettings();
  else if (act === 'qr') {
    const qr = /** @type {HTMLElement | null} */ (box.querySelector('[data-sb-qr]'));
    const btn = box.querySelector('[data-sb-act="qr"]');
    if (!qr) return;
    qr.hidden = !qr.hidden;
    btn?.setAttribute('aria-expanded', qr.hidden ? 'false' : 'true');
    if (!qr.hidden && !qr.firstChild) drawQr(qr, linkUrl(l));
  } else if (act === 'pw-save') {
    const input = /** @type {HTMLInputElement | null} */ (box.querySelector('[data-sb-pw-input]'));
    const pw = String(input?.value || '').trim();
    if (!pw) {
      showToast(t('fmshare.pw_empty', 'Type the password, or turn the password off.'), 'error');
      input?.focus();
      return;
    }
    changeLink(fm, l, { password: pw });
  }
}

function wire(fm, box) {
  box.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    const s = stateOf(fm);
    if (!el.closest('.fmsb-menu, [data-sb-more]')) closeMenus(fm);
    const find = (token) => (s.links || []).find((l) => String(l.token) === token) || null;
    const pick = (attr) => /** @type {HTMLElement | null} */ (el.closest(`[${attr}]`))?.getAttribute(attr) ?? null;
    let v;
    if ((v = pick('data-sb-filter')) !== null) s.filter = v;
    else if ((v = pick('data-sb-tab')) !== null) s.tab = v;
    else if ((v = pick('data-sb-open')) !== null) s.chosen = s.chosen === v ? '' : v;
    else if ((v = pick('data-sb-copy')) !== null) return copy(find(v));
    else if ((v = pick('data-sb-more')) !== null) {
      const btn = /** @type {HTMLElement} */ (el.closest('[data-sb-more]'));
      if (btn.getAttribute('aria-expanded') === 'true') return closeMenus(fm);
      const l = find(v);
      return l ? openRowMenu(fm, btn, l) : null;
    } else if ((v = pick('data-sb-change')) !== null)
      return openShareLinkModal(v, pick('data-sb-name'), null, { isDir: true });
    else if (el.closest('#fmsb-retry')) return loadShared(fm);
    else if (el.closest('[data-sb-pw]')) return passwordSwitch(fm, box, chosenLink(s));
    else if ((v = pick('data-sb-act')) !== null) {
      const l = chosenLink(s);
      return l ? sideAction(fm, box, v, l) : null;
    } else return null;
    drawShared(fm);
    if (s.chosen && el.closest('[data-sb-open]'))
      /** @type {HTMLElement | null} */ (box.querySelector('.fmsb-side .fmsb-ico'))?.focus();
    return null;
  });
  box.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    const s = stateOf(fm);
    if (el.hasAttribute('data-sb-sort')) {
      s.sort = el.value === 'old' ? 'old' : 'new';
      drawShared(fm);
    } else if (el.hasAttribute('data-sb-ends')) {
      const l = chosenLink(s);
      const hours = Number(el.value);
      if (!l || hours === -1) return;
      if (hours === 0 && !l.has_password) {
        showToast(t('links.always_needs_password', 'A link that never ends needs a password.'), 'error');
        el.value = '-1';
        return;
      }
      changeLink(fm, l, { expires_hours: hours === 0 ? null : hours });
    }
  });
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && /** @type {HTMLElement} */ (e.target).hasAttribute('data-sb-pw-input')) {
      e.preventDefault();
      const l = chosenLink(stateOf(fm));
      if (l) sideAction(fm, box, 'pw-save', l);
    }
  });
}

/**
 * Shows the page in this window's pane: a place in its history like a folder, so Back returns to it.
 * @param {any} fm the window
 * @param {boolean} [isNavigatingHistory]
 * @param {{ background?: boolean }} [opts] a refresh: the links are read again, the rest stays
 */
export async function showShared(fm, isNavigatingHistory = false, opts = {}) {
  const s = stateOf(fm);
  if (pendingTab) {
    s.tab = pendingTab;
    s.chosen = '';
    pendingTab = '';
  }
  if (!(opts.background && fm._atShared)) {
    fm.abortController?.abort();
    fm.searchAbortController?.abort();
    clearTimeout(fm._liveTimer);
    fm._atShared = true;
    fm.currentPath = FM_SHARED; // nothing pastes, drops or uploads into a folder out of sight
    if (!isNavigatingHistory) fm.pane?.visit(FM_SHARED);
    fm.windowEl?.classList.add('fm-shared-win');
    mainPane(fm)?.classList.add('fm-at-shared');
    fm.isSearching = false;
    fm._serverSearch = null;
    s.query = '';
    if (fm.searchInput) {
      fm.searchInput.value = '';
      fm.searchInput.placeholder = t('fmsb.search', 'Search what you shared');
      fm.searchInput.setAttribute('aria-label', fm.searchInput.placeholder);
    }
    fm.fileList = [];
    fm.pane?.resetSelection?.();
    fm.updateSelectionToolbar?.();
    fm.updateNavButtons?.();
    if (fm.upBtn) fm.upBtn.disabled = true;
    if (fm.pathInput) fm.pathInput.value = '';
    if (fm.titleFolderSpan) fm.titleFolderSpan.textContent = `— ${t('fm.shared_by_me', 'Shared by me')}`;
    fm.sidebarTree?.updateActive?.(fm.currentPath);
    drawShared(fm);
  }
  return loadShared(fm);
}

/** The search box on this page looks through the names of what was shared. */
export function sharedSearch(fm, query) {
  stateOf(fm).query = String(query || '').trim();
  return drawShared(fm);
}
