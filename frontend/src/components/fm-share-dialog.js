/**
 * The share sheet (filesui-c; filescv-a: the board FilesShare): a large dialog inside the Files
 * window with the item's line, who at home can open it already (with "Add a person or a group" for
 * an administrator in a shared folder; a person's own folder stays theirs, and the sheet says so),
 * and a link for anyone else — who can use it, what they can do, when it stops (the household's
 * default, 7 days), a password, more options folded away. The choices stay in sight after the link
 * is made; the link is copied only on Copy link. Several items get a link each, with the same
 * choices. The form offers only what the household's link rules allow (Files' Settings); the server
 * checks the same rules. Kids and guests see only the people at home.
 */
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';
import { copyTextToClipboard } from '../utils.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { html, raw } from '../html.js';
import { setIconLabel } from '../ui/primitives.js';
import { formatBytes, showAwayButton, openShareLinksSettings } from './fm-helpers.js';
import { qrToggle, showLinkList, linkToken } from './fm-share-sheet.js';
import { whoPart, isAdmin, parentOf } from './fm-details.js';
import { inOwnFolder } from './fm-who.js';
import { kindIcon, kindOf } from './fm-kinds.js';
import { kindWord } from './file-kind.js';
import { wherePath as whereWords } from './fm-breadcrumbs.js';
import { canMakeLinks } from './fm-view-prefs.js';

/** The household's link rules until Files' Settings answers: the server's own defaults. */
export const LINK_RULES = { default_days: 7, allow_no_end: true, always_password: false, upload_mb: 5120, away: null };

const GB = 1024;

/** The household's rules for new links (Files' Settings › Household). */
export async function readLinkRules() {
  try {
    const s = await api.get('/api/fs/settings');
    return { ...LINK_RULES, ...(s?.links || {}), away: s ? Boolean(s.links_away) : null };
  } catch {
    return { ...LINK_RULES };
  }
}

function endsOptions() {
  return html`
    <option value="24">${t('fmshare.in_1', 'In 1 day')}</option>
    <option value="168" selected>${t('fmshare.in_7', 'In 7 days')}</option>
    <option value="720">${t('fmshare.in_30', 'In 30 days')}</option>
    <option value="0">${t('fmshare.no_end', 'No end')}</option>`;
}

function uploadOptions(chosen) {
  return [1, 5, 20, 100].map(
    (n) => html`<option value="${n * GB}"${raw(n * GB === chosen ? ' selected' : '')}>${n} GB</option>`
  );
}

/** The link part of the sheet: its switch, the made link, where it works, the choices and the actions. */
function linkPartHtml(asking) {
  const field = (label, control, id = '') => html`
    <label class="fm-share-field"${raw(id ? ` id="${id}"` : '')}><span class="fm-share-key">${label}</span>${control}</label>`;
  const row = (label, control, id = '') => html`
    <div class="fm-share-row"${raw(id ? ` id="${id}"` : '')}><span class="fm-share-key">${label}</span>${control}</div>`;
  return html`
    <section class="fm-share-part" id="fm-share-link-part">
      <div class="fm-share-link-head">
        <span class="fm-share-link-words"><h4 class="fm-share-part-title">${t('fmshare.link', 'Link')}</h4>
          <span class="fm-share-sub" id="fm-share-link-state">${t('fmshare.link_off', 'Off')}</span></span>
        <button type="button" class="fm-switch" id="fm-share-link-on" role="switch" aria-checked="false" aria-label="${t('fmshare.link', 'Link')}" data-i18n-aria-label="fmshare.link"><span class="fm-switch-knob"></span></button>
      </div>
      <div id="fm-share-links" class="fm-share-links-box"></div>
      <div id="fm-share-result-section" hidden>
        <div class="fm-share-made">
          <div class="fm-share-url-row">
            <input class="fm-share-input fm-share-url" type="text" id="fm-share-url-output" readonly aria-label="${t('fmshare.link', 'Link')}" data-i18n-aria-label="fmshare.link" />
            <button type="button" id="fm-share-copy-btn" class="btn-pill-toggle active is-primary">${t('links.copy', 'Copy link')}</button>
          </div>
          <div id="fm-share-made-list" class="fm-share-made-list" hidden></div>
          <div id="fm-share-qr" class="fm-share-qr" hidden></div>
        </div>
        <p class="fm-share-note" id="fm-share-meta-info"></p>
      </div>
      <div class="fm-share-reach" id="fm-share-reach">
        <span class="fm-share-chip is-on">${t('fmshare.at_home', 'Works at home')}</span>
        <span class="fm-share-chip" id="fm-share-away-state">${t('fmshare.not_away', 'Not from away from home')}</span>
        <button type="button" class="fm-share-text-btn" id="fm-share-away-open" hidden>
          ${t('fmshare.away_settings', 'Turn on in Settings › Away from home ›')}
        </button>
      </div>
      <fieldset id="fm-share-create-section" class="fm-share-fields">
        <div class="fm-share-three">
          ${field(t('fmshare.who', 'Who can use it'), html`<span class="fm-share-select is-fixed">${t('fmshare.anyone', 'Anyone with the link')}</span>`)}
          ${field(
            t('fmshare.can', 'They can'),
            html`<select class="fm-share-select" id="fm-share-kind">
              <option value="download">${t('fmshare.can_view', 'View and download')}</option>
              <option value="upload"${raw(asking ? ' selected' : '')}>${t('fmshare.can_send', 'Send files here, without seeing what is in it')}</option>
            </select>`,
            'fm-share-upload-row'
          )}
          ${field(t('fmshare.ends', 'Stops working'), html`<select class="fm-share-select" id="fm-share-expires">${endsOptions()}</select>`)}
        </div>
        <label class="fm-share-row fm-share-pw-line" for="fm-share-pw-on">
          <span class="fm-share-link-words"><span class="fm-share-key-strong">${t('fmshare.ask_pw', 'Ask for a password')}</span></span>
          <input type="checkbox" class="fm-share-switch fm-switch-input" role="switch" id="fm-share-pw-on" />
        </label>
        <div class="fm-share-row" id="fm-share-pw-row" hidden>
          <input class="fm-share-input" type="password" id="fm-share-password" autocomplete="new-password"
            aria-label="${t('fmshare.pw', 'Password for opening the link')}" data-i18n-aria-label="fmshare.pw" placeholder="${t('fmshare.pw', 'Password for opening the link')}" data-i18n-placeholder="fmshare.pw" />
        </div>
        <details class="fm-share-more">
          <summary class="fm-share-more-sum">${t('fmshare.more', 'More options')} <span class="fm-share-sub">${t('fmshare.more_hint', 'name for the link, download limit, upload size')}</span></summary>
          ${row(html`<label for="fm-share-label">${t('fmshare.name', 'Name for the link')}</label>`, html`<input class="fm-share-input" type="text" id="fm-share-label" maxlength="120" />`)}
          ${row(html`<label for="fm-share-max-dl">${t('fmshare.max_dl', 'Download limit')}</label>`, html`<input class="fm-share-input" type="number" id="fm-share-max-dl" min="1" placeholder="${t('ui.unlimited', 'Unlimited')}" />`, 'fm-share-max-row')}
          ${row(html`<label for="fm-share-upload-mb">${t('fmshare.upload_size', 'Upload size')}</label>`, html`<select class="fm-share-select" id="fm-share-upload-mb">${uploadOptions(LINK_RULES.upload_mb)}</select>`, 'fm-share-size-row')}
        </details>
        <p class="fm-share-sub" id="fm-share-fixed" hidden>${t('fmshare.fixed', 'These stay as the link was made. Stop it to make one with other choices.')}</p>
      </fieldset>
      <p class="fm-share-warn">${t('fmshare.note', 'Anyone who can view can keep a copy. A password stops strangers who find the link.')}</p>
      <div class="fm-share-actions" id="fm-share-make-actions">
        <button type="button" id="fm-share-mine" class="fm-share-text-btn">${t('fmshare.all_mine', 'All my links ›')}</button>
        <button type="button" id="fm-share-cancel" class="btn-pill-toggle">${t('common.cancel', 'Cancel')}</button>
        <button type="button" id="fm-share-submit" class="btn-pill-toggle active is-primary">${t('fmshare.make', 'Make the link')}</button>
      </div>
      <div class="fm-share-actions" id="fm-share-made-actions" hidden>
        <button type="button" id="fm-share-stop" class="btn-pill-toggle is-danger">${t('fmshare.stop', 'Stop the link')}</button>
        <span class="fm-head-gap"></span>
        <button type="button" id="fm-share-away" class="btn-pill-toggle" hidden>${t('fm.share_make_away', 'Make links work away from home')}</button>
        <button type="button" id="fm-share-mine-2" class="fm-share-text-btn">${t('fmshare.all_mine', 'All my links ›')}</button>
        <button type="button" id="fm-share-done" class="btn-pill-toggle active is-primary">${t('btn.done', 'Done')}</button>
      </div>
    </section>`;
}

function sheetHtml(title, line, icon, asking, links) {
  const intro = asking
    ? raw(
        t('fmshr.ask_intro', "A link people use to send files into {name}. They don't see what is in it.", {
          name: String(html`<strong class="fmx-strong">${title}</strong>`),
        })
      )
    : '';
  return html`
    <div class="smart-modal-window fm-share-popover fm-share-sheet" role="dialog" aria-labelledby="fm-share-title" data-dock-icon="#i-globe">
      <div class="fm-share-head">
        <span class="fm-share-icon" aria-hidden="true">${raw(icon)}</span>
        <span class="fm-share-head-words">
          <span class="fm-share-title" id="fm-share-title">${
            asking ? t('fmshr.ask_title', 'Ask for files') : title
          }</span>
          <span class="fm-share-sub" id="fm-share-item-line">${line}</span>
        </span>
        <button type="button" id="fm-share-close" class="fm-share-x" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn">✕</button>
      </div>
      <div class="smart-modal-body fm-share-body">
        ${intro ? html`<p class="fm-share-note">${intro}</p>` : ''}
        <section class="fm-share-part fm-share-people-part">
          <div class="fm-share-part-head"><h4 class="fm-share-part-title">${t('fmshare.people', 'People at home')}</h4>
            <span class="fm-share-sub">${t('fmshare.people_note2', 'They find it under Shared with me. No link needed.')}</span></div>
          <div id="fm-share-people"></div>
        </section>
        ${links ? linkPartHtml(asking) : html`<p class="fm-share-note">${t('fmshare.home_only', 'Kids and guests share with people at home only.')}</p>`}
      </div>
    </div>`;
}

/** Puts the household's rules on the form: its default end, "No end" only where allowed, a password where always asked. */
export function applyLinkRules(modal, rules) {
  const ends = /** @type {HTMLSelectElement | null} */ (modal.querySelector('#fm-share-expires'));
  if (ends) {
    const noEnd = /** @type {HTMLOptionElement | null} */ (ends.querySelector('option[value="0"]'));
    if (noEnd) noEnd.hidden = noEnd.disabled = !rules.allow_no_end;
    if (!ends.dataset.touched) ends.value = String((rules.default_days || 7) * 24);
  }
  const pwOn = /** @type {HTMLInputElement | null} */ (modal.querySelector('#fm-share-pw-on'));
  if (pwOn && rules.always_password) {
    pwOn.checked = true;
    pwOn.disabled = true; // the household asks for one on every link
    pwOn.dispatchEvent(new Event('change'));
  }
  const size = /** @type {HTMLSelectElement | null} */ (modal.querySelector('#fm-share-upload-mb'));
  if (size && !size.dataset.touched) size.value = String(rules.upload_mb);
  const state = modal.querySelector('#fm-share-away-state');
  if (state && rules.away !== null) {
    state.textContent = rules.away
      ? t('fmshare.away_on', 'Works away from home')
      : t('fmshare.not_away', 'Not from away from home');
    state.classList.toggle('is-on', rules.away);
  }
  const open = /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-away-open'));
  if (open) open.hidden = rules.away !== false || !isAdmin(); // only an administrator can turn it on
}

/** What the made link does, in one line. */
function metaWords(res) {
  const parts = [
    res.expires_at
      ? t('fmshare.ends_on', 'Stops working {when}', { when: formatDateTime(res.expires_at * 1000) })
      : t('links.never_ends', 'Never ends'),
  ];
  if (res.has_password) parts.push(t('fm.share_pw_protected', 'Password protected'));
  if (res.max_downloads) parts.push(t('fmshare.max_n', 'Download limit: {n}', { n: res.max_downloads }));
  if (res.kind === 'upload')
    parts.push(t('fmshare.meta_upload', 'People can send files here but not see what is in it'));
  parts.push(
    res.public_url
      ? t('fm.share_anywhere', 'Works from anywhere')
      : t('fm.share_home_only', 'Works at home and on your tailnet')
  );
  return parts.join(' • ');
}

/** The form's answers as the server takes them, or null after saying what is missing. */
function formBody(modal, path) {
  const val = (id) => /** @type {HTMLInputElement | null} */ (modal.querySelector(id))?.value ?? '';
  const hours = parseInt(val('#fm-share-expires'), 10) || 0;
  const pwOn = /** @type {HTMLInputElement | null} */ (modal.querySelector('#fm-share-pw-on'))?.checked;
  const pwd = pwOn ? val('#fm-share-password').trim() : '';
  if ((!(hours > 0) || pwOn) && !pwd) {
    // the server refuses a link without end and no password too (SET-01): say so where it is typed
    showToast(
      pwOn
        ? t('fmshare.pw_empty', 'Type the password, or turn the password off.')
        : t('links.always_needs_password', 'A link that never ends needs a password.'),
      'error'
    );
    const box = /** @type {HTMLInputElement | null} */ (modal.querySelector('#fm-share-pw-on'));
    if (box && !box.checked) {
      box.checked = true;
      box.dispatchEvent(new Event('change'));
    }
    /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-password'))?.focus();
    return null;
  }
  const upload = val('#fm-share-kind') === 'upload';
  const maxDl = parseInt(val('#fm-share-max-dl'), 10) || 0;
  return {
    path,
    expires_hours: hours > 0 ? hours : null,
    password: pwd || null,
    max_downloads: maxDl > 0 && !upload ? maxDl : null,
    kind: upload ? 'upload' : 'download', // a send-me-files link (NFEAT-2)
    label: val('#fm-share-label').trim() || null,
    ...(upload ? { max_upload_mb: parseInt(val('#fm-share-upload-mb'), 10) || null } : {}),
  };
}

/** The link's state beside its switch: off, or on and made just now. */
function linkState(modal, on, n = 1) {
  const sw = modal.querySelector('#fm-share-link-on');
  sw?.setAttribute('aria-checked', on ? 'true' : 'false');
  sw?.classList.toggle('is-on', on);
  const words = modal.querySelector('#fm-share-link-state');
  if (words)
    words.textContent = !on
      ? t('fmshare.link_off', 'Off')
      : n > 1
        ? t('fmshare.link_on_n', 'On · {n, plural, one {# link} other {# links}} made just now by you', { n })
        : t('fmshare.link_on_now', 'On · made just now by you');
}

/** "Copied" on the button for a moment: the only copy is the one asked for, with no toast. */
function copyButton(btn, url) {
  btn.onclick = () => {
    copyTextToClipboard(url);
    const word = t('links.copy', 'Copy link');
    btn.textContent = t('fmshare.copied', 'Copied');
    setTimeout(() => btn.isConnected && (btn.textContent = word), 1600);
  };
}

/**
 * Shows the made link(s): the address with Copy link and the QR code (one link) or a row per item
 * (several), what it does, and Stop the link. The choices stay in sight, fixed as made.
 * @param {HTMLElement} modal
 * @param {any[]} made [{ res, name }]
 */
function showMade(modal, made, done) {
  const urlOf = (res) => res.public_url || `${window.location.origin}${res.url}`;
  /** @type {HTMLElement} */ (modal.querySelector('#fm-share-result-section')).hidden = false;
  /** @type {HTMLElement} */ (modal.querySelector('#fm-share-make-actions')).hidden = true;
  /** @type {HTMLElement} */ (modal.querySelector('#fm-share-made-actions')).hidden = false;
  /** @type {HTMLFieldSetElement} */ (modal.querySelector('#fm-share-create-section')).disabled = true;
  /** @type {HTMLElement} */ (modal.querySelector('#fm-share-fixed')).hidden = false;
  linkState(modal, true, made.length);
  const copyBtn = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-copy-btn'));
  const urlRow = /** @type {HTMLElement} */ (modal.querySelector('.fm-share-url-row'));
  const list = /** @type {HTMLElement} */ (modal.querySelector('#fm-share-made-list'));
  const qrBox = /** @type {HTMLElement} */ (modal.querySelector('#fm-share-qr'));
  qrBox.hidden = true;
  qrBox.replaceChildren();
  if (made.length === 1) {
    const url = urlOf(made[0].res);
    /** @type {HTMLInputElement} */ (modal.querySelector('#fm-share-url-output')).value = url;
    modal.querySelector('.fm-qr-toggle')?.remove();
    copyBtn.after(qrToggle(qrBox, url)); // a phone's camera reads the link (FM phase 2)
    copyButton(copyBtn, url);
  } else {
    urlRow.hidden = true;
    list.hidden = false;
    list.replaceChildren(
      ...made.map(({ res, name }) => {
        const r = document.createElement('div');
        r.className = 'fm-share-made-row';
        const n = document.createElement('span');
        n.className = 'fm-share-made-name';
        n.textContent = name;
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'btn-pill-toggle is-small';
        b.textContent = t('links.copy', 'Copy link');
        copyButton(b, urlOf(res));
        r.append(n, b);
        return r;
      })
    );
  }
  modal.querySelector('#fm-share-meta-info').textContent = metaWords(made[0].res);
  /** @type {HTMLElement} */ (made.length === 1 ? copyBtn : modal.querySelector('#fm-share-done')).focus(); // Escape still closes
  const stop = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-stop'));
  stop.onclick = async () => {
    stop.disabled = true;
    try {
      for (const { res } of made) await api.delete(`/api/fs/share-links/${encodeURIComponent(linkToken(res))}`);
      KibotoEventBus.emit('fm:links', {});
      showToast(t('fmshr.stopped', 'The link no longer works.'), 'success');
      done();
    } catch (err) {
      stop.disabled = false;
      showToast(err?.message || String(err), 'error');
    }
  };
  /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-done')).onclick = done;
  showAwayButton(modal, made[0].res, done);
}

function wireForm(modal, paths, close, place) {
  const pwOn = /** @type {HTMLInputElement} */ (modal.querySelector('#fm-share-pw-on'));
  const pwRow = /** @type {HTMLElement} */ (modal.querySelector('#fm-share-pw-row'));
  pwOn.addEventListener('change', () => {
    pwRow.hidden = !pwOn.checked;
    place();
  });
  const kind = /** @type {HTMLSelectElement} */ (modal.querySelector('#fm-share-kind'));
  const kindShown = () => {
    const up = kind.value === 'upload';
    /** @type {HTMLElement} */ (modal.querySelector('#fm-share-max-row')).hidden = up;
    /** @type {HTMLElement} */ (modal.querySelector('#fm-share-size-row')).hidden = !up;
  };
  kind.addEventListener('change', kindShown);
  kindShown();
  for (const id of ['#fm-share-expires', '#fm-share-upload-mb']) {
    const sel = /** @type {HTMLElement} */ (modal.querySelector(id));
    sel.addEventListener('change', () => (sel.dataset.touched = '1'));
  }
  modal.querySelector('#fm-share-cancel').onclick = close;
  for (const id of ['#fm-share-mine', '#fm-share-mine-2'])
    modal.querySelector(id).onclick = () => import('./shared-links.js').then((m) => m.openSharedLinks());
  const sw = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-link-on'));
  sw.onclick = () =>
    /** @type {HTMLButtonElement} */ (
      modal.querySelector(sw.getAttribute('aria-checked') === 'true' ? '#fm-share-stop' : '#fm-share-submit')
    ).click();
  modal.querySelector('#fm-share-away-open').onclick = () => {
    close();
    openShareLinksSettings();
  };
  const submit = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-submit'));
  submit.onclick = async () => {
    const body = formBody(modal, paths[0]);
    if (!body) return;
    submit.disabled = true;
    submit.textContent = t('ui.generating', 'Generating…');
    try {
      const made = [];
      // the server makes a link per item: several items get one each, with the same choices
      for (const path of paths)
        made.push({
          res: await api.post('/api/fs/share-links', { ...body, path }),
          name: path.split('/').pop() || path,
        });
      KibotoEventBus.emit('fm:links', { path: paths[0] }); // the details panel shows the new link
      showMade(modal, made, close);
      place(); // taller now: keep it in the window
    } catch (err) {
      showToast(
        t('toast.failed_to_create_share_link', 'Failed to create share link: {error}', { error: err.message }),
        'error'
      );
      submit.disabled = false;
      setIconLabel(submit, '', t('fmshare.make', 'Make the link'));
    }
  };
}

/**
 * Who at home can open it, from the details panel's own part (faces and plain rights). An
 * administrator in a shared folder may add a person or a group where shared folders are decided; a
 * person's own folder stays theirs, and the sheet says so calmly.
 */
async function fillPeople(modal, items, fmInst) {
  const slot = modal.querySelector('#fm-share-people');
  if (!slot) return;
  const parent = parentOf(items[0].path);
  const many = items.length > 1;
  const side = many ? { currentPath: parent, canWrite: fmInst?.canWrite } : fmInst || null;
  const ctx = { side, alive: () => slot.isConnected };
  const part = await whoPart(many ? { kind: 'many', items } : { kind: 'one', item: items[0] }, ctx);
  if (!slot.isConnected) return;
  part.querySelector('h4')?.remove();
  const own = inOwnFolder(items[0].path);
  if (own) {
    part.querySelector('.fm-det-muted')?.remove();
    const note = document.createElement('p');
    note.className = 'fm-share-calm';
    note.textContent = t(
      'fmshare.own_private',
      'Your own folder stays yours: nobody at home can be added to it. Make a link below, or move it into a shared folder.'
    );
    part.append(note);
  } else if (isAdmin() && part.querySelector('.fm-det-link-btn')) {
    const add = document.createElement('button');
    add.type = 'button';
    add.className = 'fm-share-add';
    add.innerHTML = PERSON_PLUS; // a fixed picture
    add.append(document.createTextNode(t('fmshare.add_person', 'Add a person or a group')));
    add.addEventListener('click', () =>
      /** @type {HTMLButtonElement} */ (part.querySelector('.fm-det-link-btn')).click()
    );
    part.prepend(add);
  }
  slot.replaceChildren(...part.childNodes);
}

const PERSON_PLUS =
  '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 19v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1 M9 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M19 8v6 M16 11h6"></path></svg>';

/** The line under the title: what it is, where, and its size when known ("Folder in My files"). */
function itemLine(items, fmInst) {
  const where = whereWords(parentOf(items[0].path));
  if (items.length > 1)
    return t('fmshare.n_in', '{n, plural, one {# item} other {# items}} in {where}', {
      n: items.length,
      where,
    });
  const it = items[0];
  const known = fmInst?.fileList?.find((f) => f.path === it.path) || it;
  const kind = known.is_dir ? t('fm.kind_folder', 'Folder') : kindWord(known) || t('fm.kind_file', 'File');
  const line = t('fmshare.item_in', '{kind} in {where}', { kind, where });
  return !known.is_dir && Number(known.size) >= 0 && known.size !== undefined
    ? `${line} · ${formatBytes(known.size)}`
    : line;
}

/** Puts the sheet inside the Files window, at its right, never past its edges (or the screen's). */
function placeSheet(pop, winEl) {
  const r = winEl?.isConnected ? winEl.getBoundingClientRect() : null;
  const box =
    r && r.width > 360
      ? r
      : {
          left: 0,
          top: 0,
          right: window.innerWidth,
          bottom: window.innerHeight,
          width: window.innerWidth,
          height: window.innerHeight,
        };
  const m = 16;
  const w = Math.min(560, box.width - 2 * m);
  const top = Math.max(8, box.top + 44);
  pop.style.width = `${Math.round(w)}px`;
  pop.style.left = `${Math.round(Math.max(8, box.right - w - m))}px`;
  pop.style.top = `${Math.round(top)}px`;
  pop.style.maxHeight = `${Math.round(Math.min(box.bottom, window.innerHeight) - top - 8)}px`;
}

/**
 * The share sheet of an item, or of several (`path` a list: a link each, with the same choices).
 * @param {string | string[]} path
 * @param {string | null} fileName
 * @param {HTMLElement | null} [anchorEl] kept for callers; the sheet sits inside the window
 * @param {{ mode?: 'upload', isDir?: boolean }} [opts] `mode: 'upload'`: "Ask for files" chosen already
 */
export function openShareLinkModal(path, fileName, anchorEl = null, opts = {}) {
  void anchorEl;
  const paths = (Array.isArray(path) ? path : [path]).filter(Boolean);
  if (!paths.length) return;
  const asking = opts.mode === 'upload' && paths.length === 1;
  let modal = document.getElementById('modal-fm-share-link');
  if (!modal) {
    modal = document.createElement('div');
    modal.id = 'modal-fm-share-link';
    document.body.appendChild(modal);
  }
  // A pop-up window that does not block the rest: it stays open until closed, like other windows
  modal.className = 'dlg-modeless fm-share-layer';
  const fmInst = /** @type {any} */ (window).getActiveFmInstance?.();
  const known = (p) => fmInst?.fileList?.find((f) => f.path === p);
  const items = paths.map((p, i) => ({
    path: p,
    name: (i === 0 && fileName) || p.split('/').pop() || p,
    is_dir: i === 0 && opts.isDir !== undefined ? opts.isDir : Boolean(known(p)?.is_dir || (asking && i === 0)),
    size: known(p)?.size,
  }));
  const many = items.length > 1;
  const title = many
    ? t('fmshare.title_n', 'Share {n, plural, one {# item} other {# items}}', { n: items.length })
    : t('fmshare.title', 'Share “{name}”', { name: items[0].name });
  const icon = kindIcon(many ? 'file' : kindOf(items[0]), 22);
  const links = canMakeLinks(); // kids and guests make no links (the server refuses them too)
  modal.innerHTML = sheetHtml(asking ? items[0].name : title, itemLine(items, fmInst), icon, asking, links);
  const close = () => {
    modal.style.display = 'none';
    modal.classList.remove('open');
  };
  const pop = /** @type {HTMLElement} */ (modal.querySelector('.fm-share-popover'));
  const place = () => placeSheet(pop, fmInst?.windowEl);
  pop.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      close();
    }
  });
  modal.querySelector('#fm-share-close').onclick = close;
  fillPeople(modal, items, fmInst).catch((err) => console.warn('Who can open it:', err));
  if (links) {
    wireForm(modal, paths, close, place);
    /** @type {HTMLElement} */ (modal.querySelector('#fm-share-upload-row')).hidden = many || !items[0].is_dir; // a folder can also receive files
    readLinkRules().then((rules) => modal.isConnected && applyLinkRules(modal, rules));
    if (!many)
      showLinkList(/** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-links')), paths[0]).catch((err) =>
        console.warn('Share links unavailable:', err)
      );
  }
  modal.style.display = 'flex';
  modal.classList.add('open');
  place();
  /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-expires, #fm-share-close'))?.focus();
}
