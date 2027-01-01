// The Bin inside File Explorer (the board FilesBin, bincv-a): its own page in the window's main pane,
// like Home. Items are grouped by the day they were deleted; each says where it was, who deleted it
// and when it goes for good, with Put back on every row. Delete for good on chosen items and Empty
// are for administrators only, and both always ask. Items from someone's own files show only to
// that person (the server leaves them out; an administrator gets their count and size for the Empty
// question). A bin on a sleeping drive is never read: the page names it and says it shows once awake.
import { openTrashPreview } from '../file-preview-loader.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { escapeHtml } from '../utils.js';
import { formatBytes, formatDate } from '../format.js';
import { showActionToast, showDangerConfirm, showToast } from '../toast.js';
import { hasScope } from '../route-access.js';
import { kindWord } from './file-kind.js';
import { kindIcon, kindOf } from './fm-kinds.js';
import { folderLabel, wherePath } from './fm-breadcrumbs.js';
import { signedUrl } from '../signed-url.js';
import { asleepAt } from './fm-places.js';
import { thumbKind } from './viewer-kit.js';
import { currentUser, wantsPicture } from './fm-view-prefs.js';
import { watchSideScroll } from '../side-scroll.js';

const DAY = 86400;
const SOON_DAYS = 7;
const URGENT_DAYS = 3;
let lastCount = /** @type {number | null} */ (null); // the sidebar's "12 items", once the bin was read

/** Who may empty the bins and delete chosen items for good: the scopes the server checks. */
export function mayEmpty(user) {
  const scopes = (user && user.scopes) || [];
  return hasScope(scopes, 'shares:manage') || hasScope(scopes, 'storage:admin');
}

/**
 * True for an item of the bin that goes for good within the next `days` days.
 * @param {{ leaves_at?: number }} file
 */
export function goesSoon(file, days = SOON_DAYS, now = Date.now() / 1000) {
  const at = Number(file && file.leaves_at) || 0;
  return at > 0 && at <= now + days * DAY;
}

/** "30 days left" (soon ones are marked by the row), "Tomorrow", "Goes within a day"; '' when unknown. */
export function goesText(file, now = Date.now() / 1000) {
  const at = Number(file && file.leaves_at) || 0;
  if (!at) return '';
  const left = (at - now) / DAY;
  if (left < 1) return t('fm.bin_goes_today', 'Goes within a day');
  if (left < 2) return t('jobsapp.tomorrow', 'Tomorrow');
  const days = Math.ceil(left); // deleted an hour ago, kept 30 days: "30 days left"
  return t('fmdate.days_left', '{n, plural, one {# day left} other {# days left}}', { n: days });
}

function startOfDay(sec) {
  const d = new Date(sec * 1000);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000;
}

/** The day group an item's deletion falls in: today, earlier this month, last month, older. */
export function dayGroup(ts, now = Date.now() / 1000) {
  const n = new Date(now * 1000);
  const month = new Date(n.getFullYear(), n.getMonth(), 1).getTime() / 1000;
  const before = new Date(n.getFullYear(), n.getMonth() - 1, 1).getTime() / 1000;
  if (ts >= startOfDay(now)) return 'today';
  if (ts >= month) return 'month';
  if (ts >= before) return 'last';
  return 'older';
}

function groupTitle(key, now) {
  if (key === 'today')
    return [t('fmsrch.today', 'Today'), formatDate(now, { weekday: 'short', day: 'numeric', month: 'short' }, '')];
  if (key === 'month') return [t('fmbin.this_month', 'Earlier this month'), ''];
  if (key === 'last') return [t('fmbin.last_month', 'Last month'), ''];
  return [t('activity.more', 'Older'), ''];
}

/** "Household › Recipes": the last two places of where it was, the whole path on hover. */
function wasIn(item) {
  const dir = String(item.original_path || '').replace(/\/[^/]*$/, '');
  if (!dir) return '';
  return wherePath(dir).split(' › ').slice(-2).join(' › ');
}

function whoPlain(item) {
  const name = item.mine ? t('fmdet.you', 'You') : item.deleted_by_name || item.deleted_by || '';
  return name || (item.original_path ? '–' : t('fmbin.network', 'Over the network'));
}

function provenanceText(item) {
  const parts = [wasIn(item), whoPlain(item)].filter((x) => x && x !== '–');
  return parts.join(' · ') || sizeLine(item);
}

/** The deleter's initial and name: "You", a name, or "Over the network" when nobody is recorded. */
function whoCell(item) {
  const name = item.mine ? t('fmdet.you', 'You') : item.deleted_by_name || item.deleted_by || '';
  const words = whoPlain(item);
  const tint = item.mine ? 0 : ([...String(item.deleted_by || '')].reduce((a, c) => a + c.charCodeAt(0), 0) % 4) + 1;
  const initial = name ? [...(item.deleted_by_name || item.deleted_by || name)][0].toUpperCase() : '';
  return html`${initial ? html`<span class="fmbin-av" data-tint="${tint}" aria-hidden="true">${initial}</span>` : ''}<span class="fmbin-who-name">${words}</span>`;
}

function sizeLine(item) {
  if (item.is_dir)
    return `${t('fm.kind_folder', 'Folder')} · ${t('fmstat.items', '{n, plural, one {# item} other {# items}}', { n: item.count || 0 })}`;
  return `${formatBytes(item.size || 0)} · ${kindWord(item)}`;
}

function svg(d, size = 16) {
  return raw(
    `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`
  );
}
const ICON = {
  eye: 'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  expand: 'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',
  undo: 'M3 12a9 9 0 1 0 3-6.7 M3 4v5h5',
  clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 7v5l3 2',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z',
  moon: 'M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z',
  bin: 'M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13',
  check: 'M5 12l5 5 9-10',
  close: 'M18 6L6 18M6 6l12 12',
};

/** What the page shows after the chips, the search and the sort. */
export function shownItems(state, now = Date.now() / 1000) {
  const q = String(state.query || '')
    .trim()
    .toLowerCase();
  let items = (state.data?.items || []).filter(
    (i) =>
      (state.filter !== 'mine' || i.mine) &&
      (state.filter !== 'soon' || goesSoon(i, SOON_DAYS, now)) &&
      (!state.from || i.root_path === state.from) &&
      (!q || `${i.name} ${i.original_path || ''}`.toLowerCase().includes(q))
  );
  const by = {
    new: (a, b) => b.deleted_at - a.deleted_at,
    old: (a, b) => a.deleted_at - b.deleted_at,
    big: (a, b) => (b.size || 0) - (a.size || 0),
  }[state.sort || 'new'];
  items = [...items].sort(by);
  return items;
}

function stateOf(fm) {
  if (!fm._bin)
    fm._bin = { data: null, filter: 'all', from: '', sort: 'new', query: '', sel: new Set(), activePath: '' };
  return fm._bin;
}

function previewTrashItem(item) {
  if (!item || item.is_dir || !item.path) return false;
  openTrashPreview(item.path, item.name, item.version).catch(() =>
    showToast(t('ui.preview_error', 'Preview error'), 'error')
  );
  return true;
}

function mainPane(fm) {
  return /** @type {HTMLElement | null} */ (fm.viewport?.closest('.fm-main-pane') || null);
}

function chip(value, label, on) {
  return html`<button type="button" class="fmbin-chip" data-bin-filter="${value}" aria-pressed="${on ? 'true' : 'false'}">${label}</button>`;
}

// Request the stored copy, never the original path (which may now hold another file).
function picture(item, large = false) {
  const icon = raw(kindIcon(kindOf(item), large ? 40 : 18));
  if (!item.path || item.is_dir || !thumbKind(item.name) || !wantsPicture(item) || asleepAt(item.path)) return icon;
  const size = large ? 'max_dim=640' : 'thumb=1';
  const version = item.version ? `&v=${encodeURIComponent(item.version)}` : '';
  const url = signedUrl(`/api/fs/preview/image?path=${encodeURIComponent(item.path)}&${size}&no_wake=1${version}`);
  return html`<img src="${url}" alt="" decoding="async" loading="lazy" />${icon}`;
}

// HTML normalizes literal carriage returns to newlines. Preserve exact stored file names.
function pathAttribute(path) {
  return raw(escapeHtml(path).replaceAll('\r', '&#13;'));
}

function previewLabel(item) {
  return `${t('fmbin.preview', 'Preview')} · ${item.name}`;
}

function previewCard(item) {
  if (!item?.path || item.is_dir || document.body.classList.contains('phone-shell')) return '';
  return html`<button type="button" class="fmbin-card fmbin-preview" data-bin-act="preview" data-bin-path="${pathAttribute(item.path)}" aria-label="${previewLabel(item)}">
      <span class="fmbin-picture">${picture(item, true)}</span>
      <strong>${item.name}</strong>
      <span class="fmbin-note">${sizeLine(item)}</span>
      <span class="fmbin-preview-link">${t('fmbin.preview', 'Preview')} ${svg(ICON.expand, 14)}</span>
    </button>`;
}

// Keep the row itself mounted so a second click can open Quick Look.
function focusItem(box, state, row) {
  const id = row.dataset.path;
  if (!id || id === state.activePath) return;
  state.activePath = id;
  box.querySelector('.fmbin-row.is-active')?.classList.remove('is-active');
  row.classList.add('is-active');
  box.querySelector('.fmbin-detail').innerHTML = previewCard(state.data.items.find((i) => i.path === id));
}

function rowHtml(item, sel, now) {
  const kind = kindOf(item);
  const goes = goesText(item, now);
  const soon = goesSoon(item, SOON_DAYS, now);
  const urgent = goesSoon(item, URGENT_DAYS, now);
  const label = t('fmw.select_named', 'Select {name}', { name: item.name });
  return html`<li class="fmbin-row${sel ? ' is-selected' : ''}" tabindex="0" data-bin-id="${item.id}" data-bin-name="${item.name}" data-path="${pathAttribute(item.path)}" aria-selected="${sel ? 'true' : 'false'}">
      <label class="fmbin-ck"><input type="checkbox" data-bin-check="${item.id}" aria-label="${label}"${raw(sel ? ' checked' : '')} /></label>
      <span class="fmbin-kind" data-kind="${kind}">${picture(item)}</span>
      <span class="fmbin-name"><span class="fmbin-title" title="${item.name}">${item.name}</span><span class="fmbin-sub">${sizeLine(item)}</span><span class="fmbin-phone-prov">${provenanceText(item)}</span></span>
      <span class="fmbin-was" title="${item.original_path || ''}">${wasIn(item)}</span>
      <span class="fmbin-who">${whoCell(item)}</span>
      <span class="fmbin-goes${soon ? ' is-soon' : ''}${urgent ? ' is-urgent' : ''}">${goes}</span>
      <span class="fmbin-act">
        ${item.path && !item.is_dir ? html`<button type="button" class="fmbin-open" data-bin-act="preview" data-bin-path="${pathAttribute(item.path)}" title="${t('fmbin.preview', 'Preview')}" aria-label="${previewLabel(item)}">${svg(ICON.eye)}<span>${t('fmbin.preview', 'Preview')}</span></button>` : ''}
        <button type="button" class="fmbin-back" data-bin-act="restore" data-bin-item="${item.id}">${t('fmbin.put_back', 'Put back')}</button></span>
    </li>`;
}

function listHtml(state, items, now) {
  if (!items.length)
    return html`<p class="fmbin-none">${state.data?.items?.length ? t('fmsrch.no_match', 'Nothing matches these filters.') : t('fmbin.empty', 'Trash is empty.')}</p>`;
  if (state.sort === 'big')
    return html`<ul class="fmbin-list">${items.map((i) => rowHtml(i, state.sel.has(i.path), now))}</ul>`;
  const groups = new Map();
  for (const i of items) {
    const key = dayGroup(i.deleted_at, now);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(i);
  }
  return [...groups].map(([key, rows]) => {
    const [title, sub] = groupTitle(key, now);
    return html`<h3 class="fmbin-day"><span>${title}</span>${sub ? html`<span class="fmbin-day-sub">${sub}</span>` : ''}</h3>
        <ul class="fmbin-list">${rows.map((i) => rowHtml(i, state.sel.has(i.path), now))}</ul>`;
  });
}

/** "How the bin works": the rules in words, the fullest bin's share of its drive, a link to Settings. */
function rulesHtml(data) {
  const rules = data?.rules || {};
  const days = rules.keep_days || 30;
  const percent = rules.max_percent_of_disk || 10;
  const meter = [...(data?.meters || [])].filter((m) => m.cap > 0).sort((a, b) => b.bytes / b.cap - a.bytes / a.cap)[0];
  const pct = meter ? Math.min(100, Math.max(meter.bytes ? 5 : 0, Math.round((meter.bytes / meter.cap) * 20) * 5)) : 0;
  const line = (icon, text) => html`<li>${svg(ICON[icon])}<span>${text}</span></li>`;
  return html`<section class="fmbin-card" aria-label="${t('fmbin.how', 'How Trash works')}" data-i18n-aria-label="fmbin.how">
      <h3 class="fmbin-card-title">${t('fmbin.how', 'How Trash works')}</h3>
      <ul class="fmbin-rules">
        ${line('undo', t('fmbin.rule_undo', 'Deleted things wait here {days} days, and you get Undo for 10 seconds.', { days }))}
        ${line('clock', t('fmbin.rule_days', 'After {days} days they go for good, on their own. Each row says when.', { days }))}
        ${line('shield', t('fmbin.rule_ask', 'Emptying always asks first. What was in someone’s own files shows only to them.'))}
        ${line('moon', t('fmbin.rule_awake', 'Old items go only while their drive is awake anyway.'))}
      </ul>
      <div class="fmbin-meter">
        ${
          meter
            ? html`<div class="fmbin-meter-top"><span>${t('fmbin.meter', 'Trash in {name}', { name: folderLabel(meter.root_path) })}</span><span class="fmbin-mono">${t('fmbin.of', '{used} of {cap}', { used: formatBytes(meter.bytes), cap: formatBytes(meter.cap) })}</span></div>
          <span class="fm-store-bar"><span class="fm-store-fill" data-pct="${pct}"></span></span>`
            : ''
        }
        <span class="fmbin-note">${t('fmbin.cap', 'Up to {percent} % of a drive. Past that, the oldest go first.', { percent })}</span>
      </div>
      <button type="button" class="fmbin-link" data-bin-act="settings">${t('fmbin.settings', 'Change in Files › Settings ›')}</button>
    </section>`;
}

/** Compact top summary card shown on phone-shell: storage meter, retention notice, guarded Empty. */
function phoneSummaryHtml(data, admin) {
  const rules = data?.rules || {};
  const days = rules.keep_days || 30;
  const items = data?.items || [];
  const bytes = items.reduce((a, i) => a + (i.size || 0), 0);
  const meter = [...(data?.meters || [])].filter((m) => m.cap > 0).sort((a, b) => b.bytes / b.cap - a.bytes / a.cap)[0];
  const pct = meter ? Math.min(100, Math.max(meter.bytes ? 5 : 0, Math.round((meter.bytes / meter.cap) * 20) * 5)) : 0;
  const countText = t('fmstat.items', '{n, plural, one {# item} other {# items}}', { n: items.length });
  const usageText = meter
    ? t('fmbin.of', '{used} of {cap}', { used: formatBytes(meter.bytes), cap: formatBytes(meter.cap) })
    : formatBytes(bytes);
  return html`<section class="fmbin-phone-summary" aria-label="${t('fmbin.how', 'How Trash works')}">
      <div class="fmbin-phone-sum-top">
        <div class="fmbin-phone-sum-stats">
          <span class="fmbin-phone-sum-used">${usageText}</span>
          <span class="fmbin-phone-sum-count"> · ${countText}</span>
        </div>
        ${
          admin && items.length
            ? html`<button type="button" class="fmbin-phone-empty" data-bin-act="empty" aria-haspopup="dialog">${t('fmbin.empty_short', 'Empty')}</button>`
            : ''
        }
      </div>
      ${meter ? html`<span class="fm-store-bar"><span class="fm-store-fill" data-pct="${pct}"></span></span>` : ''}
      <div class="fmbin-phone-sum-foot">
        <span class="fmbin-phone-ret">${t('fmbin.phone_retention', 'Items clear automatically after {days} days', { days })}</span>
        <button type="button" class="fmbin-link" data-bin-act="settings">${t('fmbin.retention_settings', 'Retention ›')}</button>
      </div>
    </section>`;
}

function openTrashRowSheet(fm, item, now = Date.now() / 1000) {
  const admin = mayEmpty(currentUser());
  const goes = goesText(item, now);
  const subParts = [wasIn(item), whoPlain(item), goes, item.is_dir ? '' : formatBytes(item.size || 0)].filter(
    (x) => x && x !== '–'
  );
  /** @type {Array<any>} */
  const actions = [
    {
      id: 'trash-restore',
      iconHref: '/zi-sprite.svg#zi-refresh-cw',
      label: t('fmbin.put_back', 'Put back'),
      onClick: () => putBack(fm, [item]),
    },
  ];
  if (!item.is_dir && item.path) {
    actions.push({
      id: 'trash-preview',
      iconHref: '/zi-sprite.svg#zi-eye',
      label: t('fmbin.preview', 'Preview'),
      onClick: () => previewTrashItem(item),
    });
  }
  if (admin) {
    actions.push({
      id: 'trash-delete',
      iconHref: '/zi-sprite.svg#zi-trash-2',
      label: t('fm.delete_for_good', 'Delete for good'),
      destructive: true,
      onClick: () => askForGood(fm, [item]),
    });
  }
  return import('../mobile-sheet.js')
    .then((m) => m.openMobileSheet({ title: item.name, subtitle: subParts.join(' · '), items: actions }))
    .catch(() => {});
}

function asleepNote(data) {
  const names = (data?.asleep || []).map((b) => folderLabel(b.root_path));
  if (!names.length) return '';
  return html`<span class="fmbin-asleep">${svg(ICON.moon, 13)}${names.map((name) => t('fmbin.asleep', 'Trash in {name} shows when awake', { name })).join(' · ')}</span>`;
}

/** The selection row: always there, so selecting moves nothing; its actions show once items are chosen. */
function selHtml(state, items, admin) {
  const chosen = (state.data?.items || []).filter((i) => state.sel.has(i.path));
  const bytes = chosen.reduce((a, i) => a + (i.size || 0), 0);
  const all = items.length > 0 && items.every((i) => state.sel.has(i.path));
  const words = chosen.length
    ? `${t('fm.selected_count', '{count} selected', { count: chosen.length })} · ${formatBytes(bytes)}`
    : `${t('fmstat.items', '{n, plural, one {# item} other {# items}}', { n: items.length })}`;
  return html`<div class="fmbin-sel${chosen.length ? ' has-sel' : ''}" role="toolbar" aria-label="${t('fm.selection_actions', 'Selection actions')}" data-i18n-aria-label="fm.selection_actions">
      <label class="fmbin-ck"><input type="checkbox" data-bin-all aria-label="${t('ui.select_all', 'Select all')}" data-i18n-aria-label="ui.select_all"${raw(all ? ' checked' : '')} /></label>
      <span class="fmbin-sel-words" aria-live="polite">${words}</span>
      <span class="fmbin-sel-acts">
        <button type="button" class="fmbin-primary" data-bin-act="restore-sel">${svg(ICON.undo, 14)}<span>${t('fmbin.put_back', 'Put back')}</span>${chosen.length ? html`<span class="fmbin-sel-n"> (${chosen.length})</span>` : ''}</button>
        ${admin ? html`<button type="button" class="fmbin-danger" data-bin-act="purge-sel">${t('fmbin.forgood_ask', 'Delete for good…')}</button>` : ''}
        <button type="button" class="fmbin-x" data-bin-act="clear" aria-label="${t('fmkeys.clear', 'Clear the selection')}" data-i18n-aria-label="fmkeys.clear" title="${t('fmkeys.clear', 'Clear the selection')}" data-i18n-title="fmkeys.clear">${svg(ICON.close, 14)}</button>
      </span>
    </div>`;
}

function fromOptions(state) {
  const roots = [...new Set((state.data?.items || []).map((i) => i.root_path).filter(Boolean))];
  const opt = (value, label) =>
    html`<option value="${value}"${raw(state.from === value ? ' selected' : '')}>${label}</option>`;
  return [
    opt('', t('fmbin.from_all', 'From: all places')),
    ...roots.map((r) => opt(r, t('fmbin.from', 'From: {name}', { name: folderLabel(r) }))),
  ];
}

function sortOptions(state) {
  const opt = (value, label) =>
    html`<option value="${value}"${raw((state.sort || 'new') === value ? ' selected' : '')}>${label}</option>`;
  return [
    opt('new', t('fmbin.sort_new', 'Sort: newest first')),
    opt('old', t('fmbin.sort_old', 'Sort: oldest first')),
    opt('big', t('fmbin.sort_big', 'Sort: largest first')),
  ];
}

/** Draws the page from what the bin view last read. */
export function drawBin(fm, now = Date.now() / 1000) {
  const pane = mainPane(fm);
  if (!pane) return null;
  const state = stateOf(fm);
  let box = /** @type {HTMLElement | null} */ (pane.querySelector(':scope > .fmbin'));
  if (!box) {
    box = document.createElement('div');
    box.className = 'fmbin';
    pane.prepend(box);
    wire(fm, box);
  }
  const data = state.data || { items: [] };
  const items = shownItems(state, now);
  const active = items.find((i) => i.path === state.activePath);
  if (!active) state.activePath = '';
  const soon = (data.items || []).filter((i) => goesSoon(i, SOON_DAYS, now)).length;
  const admin = mayEmpty(currentUser());
  if (document.body.classList.contains('phone-shell')) {
    document.body.classList.toggle('phone-selection-mode', state.sel.size > 0);
  }
  box.innerHTML = html`${phoneSummaryHtml(data, admin)}<div class="fmbin-chips" role="toolbar" aria-label="${t('space.show', 'Show')}" data-i18n-aria-label="space.show">
      ${chip('all', t('fmbin.all', 'Everything I may see'), state.filter === 'all')}
      ${chip('mine', t('fmbin.mine', 'Deleted by me'), state.filter === 'mine')}
      ${chip('soon', t('fmbin.soon', 'Goes this week · {n}', { n: soon }), state.filter === 'soon')}
      <span class="fmbin-sep" aria-hidden="true"></span>
      <select class="fmbin-chip fmbin-select" data-bin-from aria-label="${t('fmbin.from_all', 'From: all places')}" data-i18n-aria-label="fmbin.from_all">${fromOptions(state)}</select>
      <select class="fmbin-chip fmbin-select" data-bin-sort aria-label="${t('fmbin.sort_new', 'Sort: newest first')}" data-i18n-aria-label="fmbin.sort_new">${sortOptions(state)}</select>
      ${asleepNote(data)}
    </div>
    ${selHtml(state, items, admin)}
    <div class="fmbin-body">
      <div class="fmbin-main">
        <div class="fmbin-head" aria-hidden="true"><span></span><span></span><span>${t('fm.col_name', 'Name')}</span><span>${t('fmbin.was_in', 'Was in')}</span><span>${t('fmbin.by', 'Deleted by')}</span><span>${t('fmbin.goes', 'Goes for good')}</span><span></span></div>
        ${listHtml(state, items, now)}
      </div>
      <aside class="fmbin-side"><div class="fmbin-detail">${previewCard(active)}</div>${rulesHtml(data)}</aside>
    </div>`;
  if (active) {
    for (const row of box.querySelectorAll('.fmbin-row')) {
      if (row.getAttribute('data-path') === active.path) row.classList.add('is-active');
    }
  }
  const all = /** @type {HTMLInputElement | null} */ (box.querySelector('[data-bin-all]'));
  if (all) all.indeterminate = !all.checked && items.some((i) => state.sel.has(i.path)); // some, not all, chosen
  headerCount(fm, data);
  watchSideScroll(/** @type {HTMLElement | null} */ (box.querySelector('.fmbin-chips'))); // a phone scrolls the chips
  return box;
}

/** The window's head in the bin: "Bin" large with how many items and their size; Empty for admins. */
function headerCount(fm, data) {
  const head = fm.windowEl?.querySelector('.fm-head');
  if (!head) return;
  let title = /** @type {HTMLElement | null} */ (head.querySelector('.fmbin-headline'));
  if (!title) {
    title = document.createElement('span');
    title.className = 'fmbin-headline';
    head.querySelector('.fm-path-container')?.after(title);
  }
  const items = data.items || [];
  const bytes = items.reduce((a, i) => a + (i.size || 0), 0);
  const keepDays = Number(data?.rules?.keep_days || 30);
  const retText = t('fmbin.auto_purge_days', 'Auto-purges after {days, plural, one {# day} other {# days}}', {
    days: keepDays,
  });
  title.innerHTML = html`<span class="fmbin-h1">${t('fmside.bin', 'Trash')}</span><span class="fmbin-count">${t('fmstat.items', '{n, plural, one {# item} other {# items}}', { n: items.length })} · ${formatBytes(bytes)}</span><span class="fmbin-retention" data-bin-retention title="${retText}">${retText}</span>`;
  let empty = /** @type {HTMLButtonElement | null} */ (head.querySelector('.fmbin-empty'));
  if (!empty) {
    empty = document.createElement('button');
    empty.type = 'button';
    empty.className = 'fmbin-empty';
    empty.dataset.binAct = 'empty';
    empty.setAttribute('aria-haspopup', 'dialog');
    empty.addEventListener('click', () => askEmpty(fm));
    (head.querySelector('.fm-settings-btn') || head.lastElementChild)?.before(empty);
  }
  empty.innerHTML = html`${svg(ICON.bin)}<span>${t('fmbin.empty_ask', 'Empty Trash…')}</span>`;
  empty.setAttribute('aria-label', t('fmbin.empty_ask', 'Empty Trash…')); // a phone shows the icon alone
  empty.hidden = !mayEmpty(currentUser()) || !items.length;
  if (fm.searchInput) {
    fm.searchInput.placeholder = t('fmbin.search', 'Search Trash');
    fm.searchInput.setAttribute('aria-label', fm.searchInput.placeholder);
  }
}

function wire(fm, box) {
  box.addEventListener(
    'error',
    (e) => {
      if (e.target instanceof HTMLImageElement) e.target.remove();
    },
    true
  );
  box.addEventListener('focusin', (e) => {
    if (e.target.matches('.fmbin-row') && !document.body.classList.contains('phone-shell')) {
      focusItem(box, stateOf(fm), e.target);
    }
  });
  box.addEventListener('dblclick', (e) => {
    if (document.body.classList.contains('phone-shell') || e.target.closest('button, input, label')) return;
    const row = e.target.closest('.fmbin-row');
    if (row) previewTrashItem(stateOf(fm).data.items.find((i) => i.path === row.dataset.path));
  });
  box.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    const state = stateOf(fm);
    const f = /** @type {HTMLElement | null} */ (el.closest('[data-bin-filter]'));
    if (f) {
      state.filter = f.dataset.binFilter || 'all';
      drawBin(fm);
      return;
    }
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-bin-act]'));
    if (act) {
      const chosen = () => (state.data?.items || []).filter((i) => state.sel.has(i.path));
      const kind = act.dataset.binAct;
      if (kind === 'preview') {
        previewTrashItem(state.data.items.find((i) => i.path === act.dataset.binPath));
      } else if (kind === 'restore')
        putBack(
          fm,
          (state.data?.items || []).filter((i) => i.path === act.closest('.fmbin-row')?.getAttribute('data-path'))
        );
      else if (kind === 'restore-sel') putBack(fm, chosen());
      else if (kind === 'purge-sel') askForGood(fm, chosen());
      else if (kind === 'empty') askEmpty(fm);
      else if (kind === 'clear') {
        state.sel.clear();
        state.activePath = '';
        drawBin(fm);
      } else if (kind === 'settings') import('./fm-settings.js').then((m) => m.openFilesSettings(fm));
      return;
    }
    const row = /** @type {HTMLElement | null} */ (el.closest('.fmbin-row'));
    if (row && !el.closest('.fmbin-ck, input, button')) {
      const id = row.dataset.path || '';
      if (document.body.classList.contains('phone-shell')) {
        if (!id) return;
        if (state.sel.size > 0) {
          if (state.sel.has(id)) state.sel.delete(id);
          else state.sel.add(id);
          drawBin(fm);
          return;
        }
        const item = (state.data?.items || []).find((i) => i.path === id);
        if (item) void openTrashRowSheet(fm, item);
      } else {
        row.focus({ preventScroll: true });
        focusItem(box, state, row);
      }
    }
  });
  box.addEventListener('change', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    const state = stateOf(fm);
    if (el.dataset.binCheck) {
      const path = el.closest('.fmbin-row')?.getAttribute('data-path');
      if (!path) return;
      if (el.checked) state.sel.add(path);
      else state.sel.delete(path);
    } else if (el.hasAttribute('data-bin-all')) {
      for (const i of shownItems(state)) {
        if (el.checked) state.sel.add(i.path);
        else state.sel.delete(i.path);
      }
    } else if (el.hasAttribute('data-bin-from')) state.from = el.value;
    else if (el.hasAttribute('data-bin-sort')) state.sort = el.value;
    else return;
    if (el.dataset.binCheck || el.hasAttribute('data-bin-all')) {
      state.activePath = state.sel.size === 1 ? [...state.sel][0] : '';
    }
    const focused = el === document.activeElement;
    const path = el.closest('.fmbin-row')?.getAttribute('data-path');
    drawBin(fm);
    if (focused && el.dataset.binCheck) {
      for (const row of box.querySelectorAll('.fmbin-row')) {
        if (row.getAttribute('data-path') === path) row.querySelector('input')?.focus({ preventScroll: true });
      }
    } else if (focused && el.hasAttribute('data-bin-all')) box.querySelector('[data-bin-all]')?.focus();
  });
  box.addEventListener('keydown', (e) => {
    const state = stateOf(fm);
    const tgt = /** @type {HTMLElement | null} */ (e.target);
    const inField = Boolean(tgt && (/^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(tgt.tagName) || tgt.isContentEditable));
    if (e.key === 'Delete' && state.sel.size && mayEmpty(currentUser())) {
      e.preventDefault();
      askForGood(
        fm,
        (state.data?.items || []).filter((i) => state.sel.has(i.path))
      );
      return;
    }
    if (inField) {
      if (tgt?.tagName === 'BUTTON' && (e.key === 'Enter' || e.key === ' ')) e.stopPropagation();
      return;
    }
    if (e.key === ' ' || e.code === 'Space' || e.key === 'Enter') {
      const row = /** @type {HTMLElement | null} */ (tgt?.closest('.fmbin-row') || null);
      const id = row?.dataset.path || state.activePath || [...state.sel][0] || '';
      const item = shownItems(state).find((i) => i.path === id);
      if (item && previewTrashItem(item)) {
        e.preventDefault();
        e.stopPropagation();
      }
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      const rows = [...box.querySelectorAll('.fmbin-row')];
      if (!rows.length) return;
      const curRow = /** @type {HTMLElement | null} */ (tgt?.closest('.fmbin-row') || null);
      const idx = curRow ? rows.indexOf(curRow) : -1;
      const nextIdx = e.key === 'ArrowDown' ? Math.min(rows.length - 1, idx + 1) : Math.max(0, idx <= 0 ? 0 : idx - 1);
      const nextRow = /** @type {HTMLElement} */ (rows[nextIdx]);
      if (nextRow) {
        e.preventDefault();
        nextRow.focus();
      }
    }
  });
}

/** Reads the bin again and draws it (an item put back or deleted, the window opened at the bin). */
export async function loadBin(fm) {
  const state = stateOf(fm);
  try {
    const previous = new Map((state.data?.items || []).map((item) => [item.path, item.version]));
    state.data = await api.get('/api/fs/trash');
    for (const item of state.data.items || []) {
      if (previous.get(item.path) !== item.version) {
        state.sel.delete(item.path);
        if (state.activePath === item.path) state.activePath = '';
      }
    }
  } catch (err) {
    state.data = state.data || { items: [] };
    showToast(err.message, 'error');
  }
  const ids = new Set((state.data.items || []).map((i) => i.path));
  for (const id of [...state.sel]) if (!ids.has(id)) state.sel.delete(id);
  lastCount = (state.data.items || []).length;
  fm.sidebarTree?.render?.();
  return fm._inBin ? drawBin(fm) : null;
}

/** Opens the page in place of the list (the window is at a bin). */
export function showBin(fm) {
  const pane = mainPane(fm);
  pane?.classList.add('fm-at-bin');
  fm.windowEl?.classList.add('fm-bin-win');
  stateOf(fm).query = fm.searchInput?.value || '';
  drawBin(fm);
  return loadBin(fm);
}

/** Leaves the bin for a folder: the list comes back. */
export function leaveBin(fm) {
  const pane = mainPane(fm);
  if (!pane?.classList.contains('fm-at-bin')) return;
  pane.classList.remove('fm-at-bin');
  pane.querySelector(':scope > .fmbin')?.remove();
  fm.windowEl?.classList.remove('fm-bin-win');
  fm.windowEl?.querySelectorAll('.fm-head .fmbin-headline, .fm-head .fmbin-empty').forEach((el) => el.remove());
  if (fm._bin) {
    fm._bin.sel.clear();
    fm._bin.activePath = '';
  }
  if (document.body.classList.contains('phone-shell')) {
    document.body.classList.remove('phone-selection-mode');
  }
}

/** The search box in the bin looks through the bin's items, on this page. */
export function binSearch(fm, query) {
  stateOf(fm).query = query || '';
  drawBin(fm);
}

/** The sidebar's count beside Bin, once the bin was read in this page. */
export function binMeta() {
  return lastCount === null ? '' : t('fmstat.items', '{n, plural, one {# item} other {# items}}', { n: lastCount });
}

/** Puts items back where they were; one item's toast says where, with "Open the folder". */
export async function putBack(fm, items) {
  let back = 0;
  let last = null;
  for (const item of items) {
    try {
      last = await api.post('/api/fs/trash/restore', {
        item_id: item.id,
        item_path: item.path,
        item_version: item.version,
      });
      back++;
    } catch (err) {
      showToast(t('toast.restore_failed', 'Restore failed: {error}', { error: err.message }), 'error');
    }
  }
  if (!back) return 0;
  const dir = String(last?.path || '').replace(/\/[^/]*$/, '');
  if (back === 1 && dir)
    showActionToast(
      t('fmbin.back_in', '“{name}” is back in {folder}', {
        name: String(last.path).split('/').pop(),
        folder: folderLabel(dir),
      }),
      t('fmbin.open_folder', 'Open the folder'),
      () => fm.loadPath(dir),
      10000
    );
  else
    showToast(
      t('fm.restored_count', '{count, plural, one {Restored # item} other {Restored # items}}', { count: back }),
      'success'
    );
  fm.binChanged?.(items.map((i) => i.original_path).filter(Boolean));
  await loadBin(fm);
  return back;
}

/** Deletes chosen items for good, after asking (administrators only; the server checks too). */
export function askForGood(fm, items) {
  if (!items.length) return;
  showDangerConfirm(
    t('fm.delete_for_good_title', '{count, plural, one {Delete # item for good?} other {Delete # items for good?}}', {
      count: items.length,
    }),
    t('fmbin.forgood_msg', '{size}. This can’t be undone.', {
      size: formatBytes(items.reduce((a, i) => a + (i.size || 0), 0)),
    }),
    () => purge(fm, items),
    null,
    { okText: t('fm.delete_for_good', 'Delete for good'), cancelText: t('fmbin.keep', 'Keep them') }
  );
}

async function purge(fm, items) {
  try {
    const res = await api.post('/api/fs/trash/purge', {
      item_ids: items.map((i) => i.id),
      item_paths: items.map((i) => i.path),
      item_versions: items.every((i) => i.version) ? items.map((i) => i.version) : undefined,
    });
    const missed = (res?.results || []).filter((r) => !r.ok).length;
    if (missed) showToast(t('fmbin.some_failed', 'Some items could not be deleted for good.'), 'error');
  } catch (err) {
    showToast(err.message, 'error');
  }
  stateOf(fm).sel.clear();
  await loadBin(fm);
}

/** People named in the Empty question: "you, Alex and Den" (a deleter nobody recorded is left out). */
export function whoseWords(items) {
  const names = [];
  if (items.some((i) => i.mine)) names.push(t('wtg.g_you', 'you'));
  for (const i of items) {
    const n = !i.mine && (i.deleted_by_name || i.deleted_by);
    if (n && !names.includes(n)) names.push(n);
  }
  if (!names.length) return '';
  try {
    return new Intl.ListFormat(document.documentElement.lang || undefined, { type: 'conjunction' }).format(names);
  } catch {
    return names.join(', ');
  }
}

/** The plain Empty question (the owner's decision): how many, how big, whose; no word to type. */
export function askEmpty(fm) {
  const data = stateOf(fm).data || { items: [] };
  const items = data.items || [];
  const hidden = data.others_private || { items: 0, bytes: 0 };
  const count = items.length + (hidden.items || 0);
  const bytes = items.reduce((a, i) => a + (i.size || 0), 0) + (hidden.bytes || 0);
  const mine = items.filter((i) => i.mine);
  const whose = whoseWords(items);
  let msg = whose
    ? t('fmbin.empty_msg', '{size}, deleted by {people}. This can’t be undone.', {
        size: formatBytes(bytes),
        people: whose,
      })
    : t('fmbin.forgood_msg', '{size}. This can’t be undone.', { size: formatBytes(bytes) });
  if (hidden.items)
    msg += ` ${t('fmbin.empty_private', 'Also from people’s own files: {count} ({size}).', {
      count: t('fmstat.items', '{n, plural, one {# item} other {# items}}', { n: hidden.items }),
      size: formatBytes(hidden.bytes || 0),
    })}`;
  const tick =
    mine.length && mine.length < count
      ? {
          label: t('fmbin.only_mine', 'Only what I deleted ({count})', {
            count: t('fmstat.items', '{n, plural, one {# item} other {# items}}', { n: mine.length }),
          }),
        }
      : undefined;
  showDangerConfirm(
    t('fm.delete_for_good_title', '{count, plural, one {Delete # item for good?} other {Delete # items for good?}}', {
      count,
    }),
    msg,
    async (answer) => {
      if (answer?.ticked) {
        await purge(fm, mine);
        return;
      }
      try {
        const res = await api.delete('/api/fs/trash/empty', { confirmed: true });
        // a bin on a sleeping drive is never woken to be emptied: it is emptied once the drive is up
        if (res?.skipped_asleep)
          showToast(t('fmbin.empty_asleep', 'Emptied. Trash on a sleeping drive is emptied once it wakes.'), 'info');
        else
          showToast(t('toast.trash_emptied_storage_reclaimed', 'Trash emptied. The space is free again.'), 'success');
      } catch (err) {
        showToast(err.message, 'error');
      }
      stateOf(fm).sel.clear();
      await loadBin(fm);
    },
    null,
    {
      okText: t('fm.delete_for_good', 'Delete for good'),
      cancelText: t('fmbin.keep', 'Keep them'),
      tick,
      allowHtml: false,
    }
  );
}
