/**
 * The share sheet (filesui-c): who at home can open the item already, and a link for anyone else —
 * who can use it, what they can do, when it stops (the household's default, 7 days), a password,
 * more options folded away. The form offers only what the household's link rules allow (Files'
 * Settings); the server checks the same rules. Kids and guests see only the people at home.
 */
import { api } from '../api.js';
import { copyTextToClipboard } from '../utils.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { html, raw } from '../html.js';
import { setIconLabel } from '../ui/primitives.js';
import { placePopover, shareAnchorRect, showAwayButton, openShareLinksSettings } from './fm-helpers.js';
import { qrToggle, showLinkList, linkToken } from './fm-share-sheet.js';
import { whoPart, isAdmin } from './fm-details.js';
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

/** The link part of the sheet: the form, then the made link (hidden until there is one). */
function linkPartHtml(asking) {
  const row = (label, control, id = '') => html`
    <div class="fm-share-row"${raw(id ? ` id="${id}"` : '')}><span class="fm-share-key">${label}</span>${control}</div>`;
  return html`
    <section class="fm-share-part" id="fm-share-link-part">
      <h4 class="fm-share-part-title">${t('fmshare.link', 'Link')}</h4>
      <div id="fm-share-links" class="fm-share-links-box"></div>
      <div class="fm-share-reach" id="fm-share-reach">
        <span class="fm-share-chip is-on">${t('fmshare.at_home', 'Works at home')}</span>
        <span class="fm-share-chip" id="fm-share-away-state">${t('fmshare.not_away', 'Not from away from home')}</span>
        <button type="button" class="btn-pill-toggle is-small is-ghost" id="fm-share-away-open" hidden>
          ${t('fmshare.away_settings', 'Turn on in Settings › Away from home ›')}
        </button>
      </div>
      <div id="fm-share-create-section">
        ${row(t('fmshare.who', 'Who can use it'), html`<span class="fm-share-val">${t('fmshare.anyone', 'Anyone with the link')}</span>`)}
        ${row(
          t('fmshare.can', 'They can'),
          html`<select class="fm-share-select" id="fm-share-kind">
            <option value="download">${t('fmshare.can_view', 'View and download')}</option>
            <option value="upload"${raw(asking ? ' selected' : '')}>${t('fmshare.can_send', 'Send files here, without seeing what is in it')}</option>
          </select>`,
          'fm-share-upload-row'
        )}
        ${row(t('fmshare.ends', 'Stops working'), html`<select class="fm-share-select" id="fm-share-expires">${endsOptions()}</select>`)}
        ${row(
          html`<label for="fm-share-pw-on">${t('fmshare.ask_pw', 'Ask for a password')}</label>`,
          html`<input type="checkbox" class="fm-share-switch" id="fm-share-pw-on" />`
        )}
        <div class="fm-share-row" id="fm-share-pw-row" hidden>
          <input class="fm-share-input" type="password" id="fm-share-password" autocomplete="new-password"
            aria-label="${t('fmshare.pw', 'Password for opening the link')}" data-i18n-aria-label="fmshare.pw" placeholder="${t('fmshare.pw', 'Password for opening the link')}" data-i18n-placeholder="fmshare.pw" />
        </div>
        <details class="fm-share-more">
          <summary class="fm-share-more-sum">${t('fmshare.more', 'More options')}</summary>
          ${row(html`<label for="fm-share-label">${t('fmshare.name', 'Name for the link')}</label>`, html`<input class="fm-share-input" type="text" id="fm-share-label" maxlength="120" />`)}
          ${row(html`<label for="fm-share-max-dl">${t('fmshare.max_dl', 'Download limit')}</label>`, html`<input class="fm-share-input" type="number" id="fm-share-max-dl" min="1" placeholder="${t('ui.unlimited', 'Unlimited')}" />`, 'fm-share-max-row')}
          ${row(html`<label for="fm-share-upload-mb">${t('fmshare.upload_size', 'Upload size')}</label>`, html`<select class="fm-share-select" id="fm-share-upload-mb">${uploadOptions(LINK_RULES.upload_mb)}</select>`, 'fm-share-size-row')}
        </details>
        <p class="fm-share-note">${t('fmshare.note', 'Anyone who can view can keep a copy. A password stops strangers who find the link.')}</p>
        <div class="fm-share-actions">
          <button type="button" id="fm-share-mine" class="btn-pill-toggle is-ghost">${t('fmshare.all_mine', 'All my links ›')}</button>
          <button type="button" id="fm-share-cancel" class="btn-pill-toggle">${t('common.cancel', 'Cancel')}</button>
          <button type="button" id="fm-share-submit" class="btn-pill-toggle active is-primary">${t('fmshare.make', 'Make the link')}</button>
        </div>
      </div>
      <div id="fm-share-result-section" hidden>
        <div class="fm-share-made">
          <div class="fm-share-row">
            <input class="fm-share-input fm-share-url" type="text" id="fm-share-url-output" readonly aria-label="${t('fmshare.link', 'Link')}" data-i18n-aria-label="fmshare.link" />
            <button type="button" id="fm-share-copy-btn" class="btn-pill-toggle active is-primary">${t('links.copy', 'Copy link')}</button>
          </div>
          <div id="fm-share-qr" class="fm-share-qr" hidden></div>
        </div>
        <p class="fm-share-note" id="fm-share-meta-info"></p>
        <div class="fm-share-actions">
          <button type="button" id="fm-share-stop" class="btn-pill-toggle is-danger">${t('fmshare.stop', 'Stop the link')}</button>
          <button type="button" id="fm-share-away" class="btn-pill-toggle" hidden>${t('fm.share_make_away', 'Make links work away from home')}</button>
          <button type="button" id="fm-share-done" class="btn-pill-toggle is-primary">${t('btn.done', 'Done')}</button>
        </div>
      </div>
    </section>`;
}

function sheetHtml(name, asking, links) {
  const intro = asking
    ? raw(
        t('fmshr.ask_intro', "A link people use to send files into {name}. They don't see what is in it.", {
          name: String(html`<strong class="fmx-strong">${name}</strong>`),
        })
      )
    : '';
  return html`
    <div class="smart-modal-window fm-share-popover" role="dialog" aria-labelledby="fm-share-title" data-dock-icon="#i-globe">
      <div class="smart-modal-header">
        <span class="smart-modal-title" id="fm-share-title">${
          asking ? t('fmshr.ask_title', 'Ask for files') : t('fmshare.title', 'Share “{name}”', { name })
        }</span>
        <div class="os-window-controls">
          <button type="button" id="fm-share-close" class="win-btn close-btn" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
        </div>
      </div>
      <div class="smart-modal-body fm-share-body">
        ${intro ? html`<p class="fm-share-note">${intro}</p>` : ''}
        <div id="fm-share-people" class="fm-share-part"></div>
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

/** Shows the made link: copied already, with Copy, QR, what it does and "Stop the link". */
function showMade(modal, res, done) {
  const fullUrl = res.public_url || `${window.location.origin}${res.url}`;
  /** @type {HTMLElement} */ (modal.querySelector('#fm-share-create-section')).hidden = true;
  /** @type {HTMLElement} */ (modal.querySelector('#fm-share-result-section')).hidden = false;
  /** @type {HTMLInputElement} */ (modal.querySelector('#fm-share-url-output')).value = fullUrl;
  copyTextToClipboard(fullUrl);
  showToast(t('toast.share_link_generated_and_copied_to', 'Share link generated and copied to clipboard!'), 'success');
  const copyBtn = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-copy-btn'));
  const qrBox = /** @type {HTMLElement} */ (modal.querySelector('#fm-share-qr'));
  qrBox.hidden = true;
  qrBox.replaceChildren();
  copyBtn.after(qrToggle(qrBox, fullUrl)); // a phone's camera reads the link (FM phase 2)
  copyBtn.onclick = () => {
    copyTextToClipboard(fullUrl);
    showToast(t('toast.link_copied_to_clipboard', 'Link copied to clipboard!'), 'success');
  };
  modal.querySelector('#fm-share-meta-info').textContent = metaWords(res);
  const stop = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-stop'));
  stop.onclick = async () => {
    stop.disabled = true;
    try {
      await api.delete(`/api/fs/share-links/${encodeURIComponent(linkToken(res))}`);
      showToast(t('fmshr.stopped', 'The link no longer works.'), 'success');
      done();
    } catch (err) {
      stop.disabled = false;
      showToast(err?.message || String(err), 'error');
    }
  };
  /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-done')).onclick = done;
  showAwayButton(modal, res, done);
}

function wireForm(modal, path, close, place) {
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
  modal.querySelector('#fm-share-mine').onclick = () => import('./shared-links.js').then((m) => m.openSharedLinks());
  modal.querySelector('#fm-share-away-open').onclick = () => {
    close();
    openShareLinksSettings();
  };
  const submit = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-submit'));
  submit.onclick = async () => {
    const body = formBody(modal, path);
    if (!body) return;
    submit.disabled = true;
    submit.textContent = t('ui.generating', 'Generating…');
    try {
      const res = await api.post('/api/fs/share-links', body);
      showMade(modal, res, close);
      place(); // taller now: keep it on screen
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

/** Who at home can open it, from the details panel's own part, under the sheet's heading. */
async function fillPeople(modal, path, name, isDir, fmInst) {
  const slot = modal.querySelector('#fm-share-people');
  if (!slot) return;
  const ctx = { side: fmInst || null, alive: () => slot.isConnected };
  const part = await whoPart({ kind: 'one', item: { path, name, is_dir: isDir } }, ctx);
  if (!slot.isConnected) return;
  const title = part.querySelector('h4');
  if (title) title.textContent = t('fmshare.people', 'People at home');
  const note = document.createElement('p');
  note.className = 'fm-det-muted';
  note.textContent = t('fmshare.people_note', 'They open it in Files. No link needed.');
  part.append(note);
  slot.replaceChildren(...part.childNodes);
}

/**
 * The share sheet of an item.
 * @param {string} path
 * @param {string} fileName
 * @param {HTMLElement | null} [anchorEl]
 * @param {{ mode?: 'upload', isDir?: boolean }} [opts] `mode: 'upload'`: "Ask for files" chosen already
 */
export function openShareLinkModal(path, fileName, anchorEl = null, opts = {}) {
  const anchorRect = shareAnchorRect(anchorEl);
  const asking = opts.mode === 'upload';
  let modal = document.getElementById('modal-fm-share-link');
  if (!modal) {
    modal = document.createElement('div');
    modal.id = 'modal-fm-share-link';
    document.body.appendChild(modal);
  }
  // A pop-up window that does not block the rest: it stays open until closed, like other windows
  modal.className = 'dlg-modeless fm-share-layer';
  const name = fileName || path.split('/').pop() || path;
  const links = canMakeLinks(); // kids and guests make no links (the server refuses them too)
  modal.innerHTML = sheetHtml(name, asking, links);
  const close = () => {
    modal.style.display = 'none';
    modal.classList.remove('open');
  };
  const pop = /** @type {HTMLElement} */ (modal.querySelector('.fm-share-popover'));
  const place = () => placePopover(pop, anchorRect);
  pop.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      close();
    }
  });
  modal.querySelector('#fm-share-close').onclick = close;
  const fmInst = /** @type {any} */ (window).getActiveFmInstance?.();
  const isDir = opts.isDir ?? (asking || Boolean(fmInst?.fileList?.find((f) => f.path === path)?.is_dir));
  fillPeople(modal, path, name, isDir, fmInst).catch((err) => console.warn('Who can open it:', err));
  if (links) {
    wireForm(modal, path, close, place);
    /** @type {HTMLElement} */ (modal.querySelector('#fm-share-upload-row')).hidden = !isDir; // a folder can also receive files
    readLinkRules().then((rules) => modal.isConnected && applyLinkRules(modal, rules));
    showLinkList(/** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-links')), path).catch((err) =>
      console.warn('Share links unavailable:', err)
    );
  }
  modal.style.display = 'flex';
  modal.classList.add('open');
  place();
  /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-expires, #fm-share-close'))?.focus();
}
