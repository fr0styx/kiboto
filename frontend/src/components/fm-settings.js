/**
 * Files' own Settings (filesui-c; filescv-a: the board FilesSettings), behind the gear in Files'
 * header and Settings › Apps › Files: a page over the whole window with ‹ Settings, a For me /
 * Household switch, Keyboard shortcuts, Find a setting and a grid of cards with segmented controls,
 * radio cards, pickers and switches. For me: the person's own choices, kept with their account and
 * applied at once. Household, for administrators only (others don't see it): the one bin rule, what
 * new links start with, which folders text search reads, and the upload limits. Changes save at once.
 */
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { filesChoices, saveFilesView, startingView } from './fm-view-prefs.js';
import { openShareLinksSettings } from './fm-helpers.js';

const ID = 'fm-settings-modal';

/**
 * The controls of the board FilesSettings, none of them a browser's own: a segmented control, radio
 * cards and a picker (a button with its list). Each keeps its value in a hidden input that carries
 * `data-cfg`, so a choice is one "change" on that input, as before.
 */
function hidden(key, chosen) {
  return html`<input type="hidden" data-cfg="${key}" value="${String(chosen)}" />`;
}

function seg(key, chosen, options, label) {
  return html`<div class="fm-seg" role="radiogroup" aria-label="${label}" data-ctl="${key}">${hidden(key, chosen)}${options.map(
    ([v, l]) =>
      html`<button type="button" role="radio" class="fm-seg-btn" data-v="${v}" aria-checked="${String(String(v) === String(chosen))}">${l}</button>`
  )}</div>`;
}

function cards(key, chosen, options, label) {
  return html`<div class="fm-rcards" role="radiogroup" aria-label="${label}" data-ctl="${key}">${hidden(key, chosen)}${options.map(
    ([v, l, note]) =>
      html`<button type="button" role="radio" class="fm-rcard" data-v="${v}" aria-checked="${String(String(v) === String(chosen))}"><span class="fm-rcard-dot" aria-hidden="true"></span><span class="fm-cfg-what"><span class="fm-cfg-label">${l}</span>${note ? html`<span class="fm-cfg-note">${note}</span>` : ''}</span></button>`
  )}</div>`;
}

function select(key, chosen, options, label) {
  const shown = options.find(([v]) => String(v) === String(chosen))?.[1] ?? String(chosen);
  return html`<div class="fm-pick" data-ctl="${key}">${hidden(key, chosen)}<button type="button" class="fm-pick-btn" aria-haspopup="listbox" aria-expanded="false" aria-label="${label}"><span class="fm-pick-val">${shown}</span><svg viewBox="0 0 24 24" width="13" height="13" stroke="currentColor" stroke-width="2.5" fill="none" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg></button><div class="fm-pick-menu" role="listbox" hidden>${options.map(
    ([v, l]) =>
      html`<button type="button" role="option" class="fm-pick-opt" data-v="${v}" aria-selected="${String(String(v) === String(chosen))}">${l}</button>`
  )}</div></div>`;
}

function check(key, on, label) {
  return html`<input type="checkbox" class="fm-switch-input" role="switch" data-cfg="${key}" aria-label="${label}"${raw(on ? ' checked' : '')} />`;
}

function row(label, control, note = '') {
  return html`<div class="fm-cfg-row"><div class="fm-cfg-what"><span class="fm-cfg-label">${label}</span>${
    note ? html`<span class="fm-cfg-note">${note}</span>` : ''
  }</div>${control}</div>`;
}

/** A card of the grid; a whole-width control (radio cards) goes in as it is. */
function group(title, rows, head = '') {
  return html`<section class="fm-cfg-group fm-cfg-card"><div class="fm-cfg-card-head"><h4 class="fm-cfg-title">${title}</h4>${head}</div>${rows}</section>`;
}

function note(text) {
  return html`<p class="fm-cfg-note fm-cfg-foot">${text}</p>`;
}

/** Shows a control's new value (the hidden input changed) on its buttons. */
function showValue(ctl, value) {
  ctl.querySelectorAll('[data-v]').forEach((b) => {
    const on = b.getAttribute('data-v') === String(value);
    b.setAttribute(b.getAttribute('role') === 'option' ? 'aria-selected' : 'aria-checked', String(on));
    if (on && b.classList.contains('fm-pick-opt')) {
      const val = ctl.querySelector('.fm-pick-val');
      if (val) val.textContent = b.textContent;
    }
  });
}

/** Clicks on the controls: open a picker, choose a value (the hidden input then says "change"). */
function wireControls(box) {
  const closePicks = (except = null) =>
    box.querySelectorAll('.fm-pick-menu:not([hidden])').forEach((m) => {
      if (m === except) return;
      m.hidden = true;
      m.parentElement?.querySelector('.fm-pick-btn')?.setAttribute('aria-expanded', 'false');
    });
  box.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    const btn = /** @type {HTMLElement | null} */ (el.closest('.fm-pick-btn'));
    if (btn) {
      const menu = /** @type {HTMLElement} */ (btn.nextElementSibling);
      closePicks(menu);
      menu.hidden = !menu.hidden;
      btn.setAttribute('aria-expanded', String(!menu.hidden));
      if (!menu.hidden) /** @type {HTMLElement | null} */ (menu.querySelector('[aria-selected="true"]'))?.focus();
      return;
    }
    const opt = /** @type {HTMLElement | null} */ (el.closest('[data-v]'));
    const ctl = /** @type {HTMLElement | null} */ (opt?.closest('[data-ctl]'));
    if (!opt || !ctl) return closePicks();
    const input = /** @type {HTMLInputElement} */ (ctl.querySelector('input[data-cfg]'));
    const value = String(opt.getAttribute('data-v'));
    closePicks();
    if (input.value === value) return;
    input.value = value;
    showValue(ctl, value);
    input.dispatchEvent(new Event('change', { bubbles: true }));
    /** @type {HTMLElement | null} */ (ctl.querySelector('.fm-pick-btn'))?.focus();
  });
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && box.querySelector('.fm-pick-menu:not([hidden])')) {
      e.stopPropagation();
      closePicks();
    }
  });
}

/** The For me part (four cards), from the person's saved choices and the window's view. */
export function forMeHtml(view, c) {
  const L = {
    start: t('fmcfg.start', 'Start in'),
    open: t('fmcfg.open', 'Open with'),
    tabs: t('fmcfg.tabs', 'Reopen my tabs'),
    view: t('fmcfg.view', 'View'),
    spacing: t('fmcfg.spacing', 'Spacing'),
    hidden: t('fmcfg.hidden', 'Show hidden files'),
    thumbs: t('fmcfg.thumbs', 'Pictures of files'),
    bin: t('fmcfg.ask_bin', 'Ask before moving to the bin'),
    clash: t('fmcfg.clash', 'When a name is taken'),
  };
  const shape = view.view === 'compact' ? 'list' : view.view;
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
      cards(
        'one_click',
        c.one_click ? 'one' : 'two',
        [
          [
            'two',
            t('fmcfg.double_opens', 'Double-click opens'),
            t('fmcfg.double_note', 'One click selects. Like Windows and Mac.'),
          ],
          ['one', t('fmcfg.one_opens', 'One click opens'), t('fmcfg.one_note', 'Tick boxes select.')],
        ],
        L.open
      ),
      note(t('fmcfg.touch', 'On a touch screen a tap always opens.')),
      row(L.tabs, check('reopen_tabs', c.reopen_tabs, L.tabs)),
    ])}
    ${group(t('fmcfg.look', 'Look'), [
      row(
        L.view,
        seg(
          'view',
          shape,
          [
            ['list', t('fmcfg.v_list', 'List')],
            ['icon', t('fmcfg.v_icons', 'Icons')],
            ['column', t('fmcfg.v_columns', 'Columns')],
          ],
          L.view
        )
      ),
      row(
        L.spacing,
        seg(
          'spacing',
          view.view === 'compact' ? 'compact' : 'roomy',
          [
            ['roomy', t('fmcfg.roomy', 'Roomy')],
            ['compact', t('fmcfg.compact', 'Compact')],
          ],
          L.spacing
        )
      ),
      row(L.hidden, check('hidden', view.hidden, L.hidden), t('fmcfg.hidden_note', 'Shown faded')),
    ])}
    ${group(t('fmcfg.thumbs', 'Pictures of files'), [
      cards(
        'thumbs',
        c.thumbs,
        [
          [
            'awake',
            t('fmcfg.thumbs_awake', 'When the drive is awake'),
            t('fmcfg.thumbs_awake_note', 'Others fill in later. Never wakes a drive.'),
          ],
          ['never', t('fmcfg.thumbs_never', 'Never'), ''],
        ],
        L.thumbs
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
      note(
        t('fmcfg.drag_note', 'Dragging moves on the same drive and copies to another. Hold Shift to move, Alt to copy.')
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
    pw: t('fmcfg.always_pw2', 'Always ask for a password'),
    upload: t('fmcfg.upload_links', 'Upload links take up to'),
    homes: t('fmcfg.homes', 'Read everyone’s own files too'),
  };
  const search = index
    ? [
        note(t('fmcfg.search_note', 'Lets search find words inside documents and PDFs, not only names.')),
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
  const linkAway = html`<p class="fm-cfg-note fm-cfg-foot">${t('fmcfg.away', 'Links from away from home')}: <strong>${s.links_away ? t('fmcfg.on', 'On') : t('fmcfg.off', 'Off')}</strong> · <button type="button" class="fm-cfg-link" data-cfg-go="away">${t('fmcfg.away_go', 'Settings › Away from home ›')}</button></p>`;
  return html`
    ${group(t('fmside.bin', 'Bin'), [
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
      note(
        t(
          'fmcfg.bin_note',
          'Only administrators delete for good. Everyone else can put their own things back. Old items go only while their drive is already awake.'
        )
      ),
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
      linkAway,
    ])}
    ${group(t('fmcfg.search', 'Search inside files'), search)}
    ${group(t('fmcfg.uploads', 'Uploads'), [
      row(t('fmcfg.largest', 'Largest single file'), html`<span class="fm-cfg-val">${s.uploads.max_file_gb} GB</span>`),
      row(
        t('fmcfg.unfinished', 'Keep unfinished uploads'),
        html`<span class="fm-cfg-val">${days(s.uploads.unfinished_days)}</span>`
      ),
      note(t('fmcfg.uploads_note', 'People see the limit before they start, not after.')),
      html`<button type="button" class="fm-cfg-link fm-cfg-foot" data-cfg-go="shares">${t('fmcfg.shares_go', 'Who can open each shared folder: Settings › Shared folders ›')}</button>`,
    ])}`;
}

/** A For me choice: saved with the account and applied to the open windows. */
function applyMine(fm, key, value) {
  const view = fm?.filesView?.() || startingView();
  if (key === 'view' || key === 'spacing') {
    // List with Compact spacing is the compact list; Roomy is the list
    const box = document.getElementById(ID);
    const spacing =
      key === 'spacing'
        ? value
        : /** @type {HTMLInputElement | null} */ (box?.querySelector('[data-cfg="spacing"]'))?.value;
    const shape =
      key === 'view'
        ? value
        : /** @type {HTMLInputElement | null} */ (box?.querySelector('[data-cfg="view"]'))?.value || 'list';
    const mode = shape === 'list' && spacing === 'compact' ? 'compact' : shape;
    return fm?.setViewMode ? fm.setViewMode(mode) : saveFilesView({ ...view, view: mode });
  }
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
    showValue(/** @type {HTMLElement} */ (input.closest('[data-ctl]') || input), value);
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

/** Fills the Household part; it stays hidden for someone who may not change it. */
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
  pane.innerHTML = html`<div class="fm-cfg-part-head"><h3 class="fm-cfg-part">${t('fmcfg.household', 'Household')}</h3><span class="fm-cfg-note">${t('fmcfg.household_note', 'Applies to everyone. Only administrators can change these; others don’t see this part.')}</span></div><div class="fm-cfg-grid">${householdHtml(s, index)}</div>`;
  pane.hidden = false;
  tab.hidden = false;
}

/** For me or Household: the switch marks one and brings its part into view. */
function showTab(modal, which) {
  modal.querySelectorAll('[data-cfg-tab]').forEach((b) => {
    const on = b.getAttribute('data-cfg-tab') === which;
    b.setAttribute('aria-checked', String(on));
  });
  const part = /** @type {HTMLElement | null} */ (
    modal.querySelector(which === 'household' ? '#fm-cfg-household' : '#fm-cfg-mine')
  );
  part?.scrollIntoView?.({ block: 'start', behavior: 'smooth' });
}

/** "Find a setting": only the settings whose words match stay in sight. */
function find(modal, words) {
  const q = words.trim().toLowerCase();
  let any = false;
  modal.querySelectorAll('.fm-cfg-card').forEach((card) => {
    const title = card.querySelector('.fm-cfg-title')?.textContent?.toLowerCase() || '';
    const whole = !q || title.includes(q);
    let shown = 0;
    card.querySelectorAll('.fm-cfg-row, .fm-rcards, .fm-cfg-foot').forEach((r) => {
      const hit = whole || (r.textContent || '').toLowerCase().includes(q);
      /** @type {HTMLElement} */ (r).hidden = !hit;
      if (hit) shown++;
    });
    /** @type {HTMLElement} */ (card).hidden = !shown;
    any = any || shown > 0;
  });
  /** @type {HTMLElement} */ (modal.querySelector('#fm-cfg-none')).hidden = any;
}

/** Files' keys, as the window answers them. */
const KEYS = [
  ['/', 'fmkeys.search', 'Search'],
  ['Enter', 'fmkeys.open', 'Open'],
  ['F2', 'fmkeys.rename', 'Rename'],
  ['Delete', 'fmkeys.bin', 'Move to the bin'],
  ['Ctrl A', 'fmkeys.all', 'Select all'],
  ['Ctrl C · Ctrl X · Ctrl V', 'fmkeys.copy', 'Copy, cut and paste'],
  ['Ctrl D', 'fmkeys.duplicate', 'Make a copy here'],
  ['Ctrl Z', 'fmkeys.undo', 'Undo the last move, rename or delete'],
  ['Alt ← · Alt →', 'fmkeys.back', 'Back and forward'],
  ['Esc', 'fmkeys.clear', 'Clear the selection'],
];

function keysHtml() {
  return html`<div class="fm-cfg-keys" id="fm-cfg-keys" hidden><dl class="fm-cfg-keylist">${KEYS.map(
    ([k, key, fb]) => html`<dt><kbd class="fm-search-key">${k}</kbd></dt><dd>${t(key, fb)}</dd>`
  )}</dl></div>`;
}

/**
 * Opens Files' Settings as a page over the window `fm` (the active one when not given; with no
 * window, over the screen): ‹ Settings, For me / Household, Keyboard shortcuts, Find a setting, and
 * the cards of both parts.
 * @param {any} [fm]
 * @param {'mine' | 'household'} [tab]
 */
export function openFilesSettings(fm = null, tab = 'mine') {
  const win = fm || /** @type {any} */ (window).getActiveFmInstance?.() || null;
  document.getElementById(ID)?.remove();
  const back = /** @type {HTMLElement | null} */ (document.activeElement);
  const modal = document.createElement('div');
  modal.id = ID;
  const host = win?.windowEl?.isConnected ? win.windowEl.querySelector('.fm-content') || win.windowEl : null;
  modal.className = host ? 'fm-cfg-page' : 'fm-cfg-page fm-cfg-layer';
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-labelledby', 'fm-cfg-title');
  modal.innerHTML = html`
    <div class="fm-cfg-head">
      <button type="button" class="fm-cfg-back" id="fm-cfg-close" aria-label="${t('fmcfg.back', 'Back to the files')}" data-i18n-aria-label="fmcfg.back"><svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2.5" fill="none" stroke-linecap="round" aria-hidden="true"><path d="M15 6l-6 6 6 6"></path></svg></button>
      <h2 class="fm-cfg-heading" id="fm-cfg-title">${t('fmcfg.settings', 'Settings')}</h2>
      <div class="fm-seg fm-cfg-switch-parts" role="radiogroup" aria-label="${t('fmcfg.parts', 'Part')}" data-i18n-aria-label="fmcfg.parts">
        <button type="button" role="radio" class="fm-seg-btn" data-cfg-tab="mine" aria-checked="true">${t('fmcfg.mine', 'For me')}</button>
        <button type="button" role="radio" class="fm-seg-btn" data-cfg-tab="household" aria-checked="false" hidden>${t('fmcfg.household', 'Household')}</button>
      </div>
      <span class="fm-cfg-saved"><svg viewBox="0 0 24 24" width="14" height="14" stroke="currentColor" stroke-width="2.5" fill="none" aria-hidden="true"><path d="M5 12l5 5 9-10"></path></svg>${t('fmcfg.saves', 'Changes save at once')}</span>
      <span class="fm-head-gap"></span>
      <button type="button" class="fm-word-btn fm-cfg-keys-btn" id="fm-cfg-keys-btn" aria-expanded="false" aria-controls="fm-cfg-keys">? ${t('fmcfg.keys', 'Keyboard shortcuts')}</button>
      <label class="fm-search-wrap fm-cfg-find"><svg viewBox="0 0 24 24" width="15" height="15" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="M20 20l-4-4"></path></svg><input type="search" id="fm-cfg-find" class="fm-search-input" placeholder="${t('fmcfg.find', 'Find a setting')}" data-i18n-placeholder="fmcfg.find" aria-label="${t('fmcfg.find', 'Find a setting')}" data-i18n-aria-label="fmcfg.find" /></label>
    </div>
    ${keysHtml()}
    <div class="fm-cfg-body">
      <div id="fm-cfg-mine"><div class="fm-cfg-part-head"><h3 class="fm-cfg-part">${t('fmcfg.mine', 'For me')}</h3><span class="fm-cfg-note">${t('fmcfg.mine_note', 'Only your account. Follows you to every device you sign in on.')}</span></div>
        <div class="fm-cfg-grid">${forMeHtml(win?.filesView?.() || startingView(), filesChoices())}</div></div>
      <div id="fm-cfg-household" hidden></div>
      <p class="fm-cfg-note" id="fm-cfg-none" hidden>${t('fmcfg.none', 'No setting has those words.')}</p>
    </div>`;
  (host || document.body).appendChild(modal);
  const close = () => {
    modal.remove();
    if (back?.isConnected) back.focus();
  };
  modal.querySelector('#fm-cfg-close').addEventListener('click', close);
  modal.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !e.defaultPrevented) {
      e.stopPropagation();
      close();
    }
  });
  modal
    .querySelectorAll('[data-cfg-tab]')
    .forEach((b) =>
      b.addEventListener('click', () => showTab(modal, /** @type {any} */ (b.getAttribute('data-cfg-tab'))))
    );
  const keysBtn = /** @type {HTMLElement} */ (modal.querySelector('#fm-cfg-keys-btn'));
  keysBtn.addEventListener('click', () => {
    const keys = /** @type {HTMLElement} */ (modal.querySelector('#fm-cfg-keys'));
    keys.hidden = !keys.hidden;
    keysBtn.setAttribute('aria-expanded', String(!keys.hidden));
  });
  modal
    .querySelector('#fm-cfg-find')
    .addEventListener('input', (e) => find(modal, /** @type {HTMLInputElement} */ (e.target).value));
  wireControls(modal);
  wire(modal, win, close);
  const ready = fillHousehold(modal).then(() => tab === 'household' && showTab(modal, 'household'));
  /** @type {HTMLElement} */ (modal.querySelector('#fm-cfg-close')).focus();
  return ready;
}
