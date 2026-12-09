/**
 * Files' own Settings (filesui-c), behind the gear in Files' toolbar and Settings › Apps › Files.
 * For me: the person's own choices, kept with their account and applied at once. Household, for
 * administrators only (others don't see it): the one Recycle Bin rule, what new links start with,
 * which folders text search reads, and the upload limits. Changes save at once.
 */
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { filesChoices, saveFilesView, startingView } from './fm-view-prefs.js';
import { openShareLinksSettings } from './fm-helpers.js';

const ID = 'fm-settings-modal';

function opt(value, label, chosen) {
  return html`<option value="${value}"${raw(String(value) === String(chosen) ? ' selected' : '')}>${label}</option>`;
}

function select(key, chosen, options, label) {
  return html`<select class="fm-cfg-select" data-cfg="${key}" aria-label="${label}">${options.map(([v, l]) => opt(v, l, chosen))}</select>`;
}

function check(key, on, label) {
  return html`<input type="checkbox" class="fm-cfg-switch" data-cfg="${key}" aria-label="${label}"${raw(on ? ' checked' : '')} />`;
}

function row(label, control, note = '') {
  return html`<div class="fm-cfg-row"><div class="fm-cfg-what"><span class="fm-cfg-label">${label}</span>${
    note ? html`<span class="fm-cfg-note">${note}</span>` : ''
  }</div>${control}</div>`;
}

function group(title, rows) {
  return html`<section class="fm-cfg-group"><h4 class="fm-cfg-title">${title}</h4>${rows}</section>`;
}

/** The For me part, from the person's saved choices and the window's view. */
export function forMeHtml(view, c) {
  const L = {
    start: t('fmcfg.start', 'Start in'),
    open: t('fmcfg.open', 'Open with'),
    tabs: t('fmcfg.tabs', 'Reopen my tabs'),
    view: t('fmcfg.view', 'View'),
    hidden: t('fmcfg.hidden', 'Show hidden files'),
    thumbs: t('fmcfg.thumbs', 'Pictures of files'),
    bin: t('fmcfg.ask_bin', 'Ask before moving to the bin'),
    clash: t('fmcfg.clash', 'When a name is taken'),
  };
  return html`
    ${group(t('fmcfg.opening', 'Opening'), [
      row(
        L.start,
        select(
          'start',
          c.start,
          [
            ['home', t('fmcfg.home', 'Home')],
            ['last', t('fmcfg.last', 'Where I left off')],
          ],
          L.start
        )
      ),
      row(
        L.open,
        select(
          'one_click',
          c.one_click ? 'one' : 'two',
          [
            ['two', t('fmcfg.double', 'Double click')],
            ['one', t('fmcfg.single', 'One click')],
          ],
          L.open
        ),
        t('fmcfg.touch', 'On a touch screen a tap always opens.')
      ),
      row(
        L.tabs,
        check('reopen_tabs', c.reopen_tabs, L.tabs),
        t('fmcfg.tabs_note', 'After a reload, each window comes back with its tabs.')
      ),
    ])}
    ${group(t('fmcfg.look', 'Look'), [
      row(
        L.view,
        select(
          'view',
          view.view,
          [
            ['list', t('fm.view_list', 'List view')],
            ['compact', t('fm.view_compact', 'Compact view')],
            ['icon', t('fm.view_icon', 'Icon view')],
            ['column', t('fmcol.view', 'Column view')],
          ],
          L.view
        )
      ),
      row(L.hidden, check('hidden', view.hidden, L.hidden)),
      row(
        L.thumbs,
        select(
          'thumbs',
          c.thumbs,
          [
            ['awake', t('fmcfg.thumbs_awake', 'When the drive is awake')],
            ['never', t('fmcfg.thumbs_never', 'Never')],
          ],
          L.thumbs
        ),
        t(
          'fmcfg.thumbs_note',
          'A drive that sleeps is never woken for a picture; its files show an icon until it is awake.'
        )
      ),
    ])}
    ${group(t('fmcfg.safety', 'Safety'), [
      row(
        L.bin,
        check('ask_bin', c.ask_bin, L.bin),
        t('fmcfg.ask_bin_note', 'Off: you get Undo for 10 seconds instead. Emptying the bin always asks.')
      ),
      row(
        L.clash,
        select(
          'conflict',
          c.conflict,
          [
            ['ask', t('fmcfg.clash_ask', 'Ask me')],
            ['keep_both', t('fmcfg.clash_both', 'Keep both')],
            ['skip', t('fmcfg.clash_skip', 'Skip')],
          ],
          L.clash
        )
      ),
    ])}`;
}

/** The Household part, from GET /api/fs/settings and GET /api/fs/content-index. */
export function householdHtml(s, index) {
  const days = (n) => t('fmcfg.days', '{n, plural, one {# day} other {# days}}', { n });
  const L = {
    keep: t('fmcfg.keep', 'Keep deleted items'),
    share: t('fmcfg.share', 'Use at most'),
    linkDays: t('fmcfg.link_days', 'New links stop after'),
    noEnd: t('fmcfg.no_end', 'Allow links with no end'),
    pw: t('fmcfg.always_pw', 'A password on every new link anyone makes'),
    upload: t('fmcfg.upload_links', 'Upload links take up to'),
    homes: t('fmcfg.homes', 'Read everyone’s own files too'),
  };
  const search = index
    ? [
        row(
          t('fmcfg.covered', 'Text search'),
          html`<span class="fm-cfg-val">${index.covered ? t('fmcfg.on', 'On') : t('fmcfg.off', 'Off')}</span>`,
          t('fmcfg.covered_note', 'An administrator who manages Kib adds folders from Files’ menu.')
        ),
        index.can_add !== false
          ? row(
              L.homes,
              check('index_all_homes', index.index_all_homes, L.homes),
              t('fmcfg.homes_note', 'Text search then reads each person’s own folder too.')
            )
          : '',
      ]
    : [row(t('fmcfg.search_off', 'Text search is not set up'), '')];
  return html`
    <p class="fm-cfg-note">${t('fmcfg.household_note', 'Applies to everyone. Only administrators can change these; others don’t see this part.')}</p>
    ${group(t('fmcfg.bin', 'Recycle Bin'), [
      row(
        L.keep,
        select(
          'bin.keep_days',
          s.bin.keep_days,
          s.choices.keep_days.map((n) => [n, days(n)]),
          L.keep
        )
      ),
      row(
        L.share,
        select(
          'bin.max_percent',
          s.bin.max_percent,
          s.choices.max_percent.map((n) => [n, t('fmcfg.percent', '{n} % of a drive', { n })]),
          L.share
        )
      ),
      html`<p class="fm-cfg-note">${t('fmcfg.bin_note', 'Only administrators delete for good. Everyone else can put their own things back. Old items go only while their drive is already awake.')}</p>`,
    ])}
    ${group(t('fmcfg.links', 'Links'), [
      row(
        L.linkDays,
        select(
          'links.default_days',
          s.links.default_days,
          s.choices.link_days.map((n) => [n, days(n)]),
          L.linkDays
        )
      ),
      row(
        L.noEnd,
        check('links.allow_no_end', s.links.allow_no_end, L.noEnd),
        t('fmcfg.no_end_note', 'A password is always needed for a link with no end.')
      ),
      row(L.pw, check('links.always_password', s.links.always_password, L.pw)),
      row(
        L.upload,
        select(
          'links.upload_mb',
          s.links.upload_mb,
          s.choices.upload_mb.map((n) => [n, `${n / 1024} GB`]),
          L.upload
        )
      ),
      row(
        t('fmcfg.away', 'Links from away from home'),
        html`<button type="button" class="btn-pill-toggle is-small is-ghost" data-cfg-go="away">${s.links_away ? t('fmcfg.on', 'On') : t('fmcfg.off', 'Off')} · ${t('fmcfg.away_go', 'Settings › Away from home ›')}</button>`
      ),
    ])}
    ${group(t('fmcfg.search', 'Search inside files'), search)}
    ${group(t('fmcfg.uploads', 'Uploads'), [
      row(t('fmcfg.largest', 'Largest single file'), html`<span class="fm-cfg-val">${s.uploads.max_file_gb} GB</span>`),
      row(
        t('fmcfg.unfinished', 'Keep unfinished uploads'),
        html`<span class="fm-cfg-val">${days(s.uploads.unfinished_days)}</span>`
      ),
    ])}
    <button type="button" class="btn-pill-toggle is-small is-ghost" data-cfg-go="shares">${t('fmcfg.shares_go', 'Who can open each shared folder: Settings › Shared folders ›')}</button>`;
}

/** A For me choice: saved with the account and applied to the open windows. */
function applyMine(fm, key, value) {
  const view = fm?.filesView?.() || startingView();
  if (key === 'view') return fm?.setViewMode ? fm.setViewMode(value) : saveFilesView({ ...view, view: value });
  if (key === 'hidden') {
    if (fm?.toggleHidden && Boolean(fm.showHidden) !== value) return fm.toggleHidden();
    return saveFilesView({ ...view, hidden: value });
  }
  const v = key === 'one_click' ? value === 'one' : value;
  saveFilesView({ ...view, [key]: v });
  if (key === 'thumbs') fm?.refresh?.({ background: true }); // pictures go or come back at once
  return null;
}

async function applyHousehold(path, value, input) {
  const [groupName, key] = path.split('.');
  try {
    if (path === 'index_all_homes') await api.put('/api/fs/content-index/settings', { index_all_homes: value });
    else await api.put('/api/fs/settings', { [groupName]: { [key]: value } });
  } catch (err) {
    showToast(err?.message || String(err), 'error');
    if (input.type === 'checkbox') input.checked = !value;
  }
}

function wire(box, fm, close) {
  box.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    const choice = input.dataset?.cfg;
    if (!choice) return;
    const value = input.type === 'checkbox' ? input.checked : input.value;
    const numbers = ['bin.keep_days', 'bin.max_percent', 'links.default_days', 'links.upload_mb'];
    const household = choice.includes('.') || choice.startsWith('index_');
    if (household) applyHousehold(choice, numbers.includes(choice) ? Number(value) : value, input);
    else applyMine(fm, choice, value);
  });
  box.addEventListener('click', (e) => {
    const go = /** @type {HTMLElement} */ (e.target).closest?.('[data-cfg-go]');
    if (!go) return;
    close();
    if (go.getAttribute('data-cfg-go') === 'away') openShareLinksSettings();
    else /** @type {any} */ (window).openManagementWindow?.('mgmt-sec-shares', 'mgmt-pane-storage-shares');
  });
}

/** Fills the Household tab; it stays hidden for someone who may not change it. */
async function fillHousehold(modal) {
  const tab = /** @type {HTMLElement} */ (modal.querySelector('[data-cfg-tab="household"]'));
  const pane = /** @type {HTMLElement} */ (modal.querySelector('#fm-cfg-household'));
  let s;
  try {
    s = await api.get('/api/fs/settings');
  } catch {
    return;
  }
  if (!s?.can_change || !modal.isConnected) return;
  const index = await api.get('/api/fs/content-index').catch(() => null);
  pane.innerHTML = householdHtml(s, index);
  tab.hidden = false;
}

function showTab(modal, which) {
  modal.querySelectorAll('[data-cfg-tab]').forEach((b) => {
    const on = b.getAttribute('data-cfg-tab') === which;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', String(on));
  });
  /** @type {HTMLElement} */ (modal.querySelector('#fm-cfg-mine')).hidden = which !== 'mine';
  /** @type {HTMLElement} */ (modal.querySelector('#fm-cfg-household')).hidden = which !== 'household';
}

/**
 * Opens Files' Settings over the window `fm` (the active one when not given).
 * @param {any} [fm]
 * @param {'mine' | 'household'} [tab]
 */
export function openFilesSettings(fm = null, tab = 'mine') {
  const win = fm || /** @type {any} */ (window).getActiveFmInstance?.() || null;
  document.getElementById(ID)?.remove();
  const back = /** @type {HTMLElement | null} */ (document.activeElement);
  const modal = document.createElement('div');
  modal.id = ID;
  modal.className = 'smart-modal-backdrop open fm-cfg-layer';
  const title = t('fmcfg.title', 'Files settings');
  modal.innerHTML = html`
    <div class="smart-modal-window fm-cfg-window" role="dialog" aria-modal="true" aria-labelledby="fm-cfg-title">
      <div class="smart-modal-header">
        <span class="smart-modal-title" id="fm-cfg-title">${title}</span>
        <div class="os-window-controls">
          <button type="button" class="win-btn close-btn" id="fm-cfg-close" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
        </div>
      </div>
      <div class="fm-cfg-tabs" role="tablist">
        <button type="button" role="tab" class="btn-pill-toggle is-small active" data-cfg-tab="mine" aria-selected="true">${t('fmcfg.mine', 'For me')}</button>
        <button type="button" role="tab" class="btn-pill-toggle is-small" data-cfg-tab="household" aria-selected="false" hidden>${t('fmcfg.household', 'Household')}</button>
        <span class="fm-cfg-note">${t('fmcfg.saves', 'Changes save at once')}</span>
      </div>
      <div class="smart-modal-body fm-cfg-body">
        <div id="fm-cfg-mine">${forMeHtml(win?.filesView?.() || startingView(), filesChoices())}</div>
        <div id="fm-cfg-household" hidden></div>
      </div>
    </div>`;
  document.body.appendChild(modal);
  const close = () => {
    modal.remove();
    if (back?.isConnected) back.focus();
  };
  modal.querySelector('#fm-cfg-close').addEventListener('click', close);
  modal.addEventListener('click', (e) => e.target === modal && close());
  modal.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      close();
    }
  });
  modal
    .querySelectorAll('[data-cfg-tab]')
    .forEach((b) =>
      b.addEventListener('click', () => showTab(modal, /** @type {any} */ (b.getAttribute('data-cfg-tab'))))
    );
  wire(modal, win, close);
  const ready = fillHousehold(modal).then(() => tab === 'household' && showTab(modal, 'household'));
  /** @type {HTMLElement} */ (modal.querySelector('#fm-cfg-close')).focus();
  return ready;
}
