/**
 * The share sheet (filesui-c; filescv-a: the board FilesShare): a large dialog inside the Files
 * window with the item's line, who at home can open it already (with "Add a person or a group" for
 * an administrator in a shared folder; a person's own folder stays theirs, and the sheet says so;
 * filescv-b: a field with suggestions and a menu per person, fm-share-people.js), and a link for
 * anyone else (one already made shows as on, with how often it was opened) — who can use it, what they can do, when it stops (the household's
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
import { formatDate, formatDateTime } from '../format.js';
import { html, raw } from '../html.js';
import { setIconLabel } from '../ui/primitives.js';
import { formatBytes, showAwayButton, openShareLinksSettings } from './fm-helpers.js';
import { qrToggle, showLinkList, linkToken } from './fm-share-sheet.js';
import { whoPart, isAdmin, parentOf } from './fm-details.js';
import { inOwnFolder } from './fm-who.js';
import { kindIcon, kindOf } from './fm-kinds.js';
import { kindWord } from './file-kind.js';
import { wherePath as whereWords } from './fm-breadcrumbs.js';
import { canMakeLinks, currentUser } from './fm-view-prefs.js';
import { fillPeopleEditor } from './fm-share-people.js';
import { folderSize, wantFolderSizes } from './fm-folder-sizes.js';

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

const DAY_S = 86400;

/** "20 Dec": the day a link made now stops working, beside "In 7 days". */
function dayOf(secs) {
  return formatDate(secs * 1000, { day: 'numeric', month: 'short' });
}

/** The ends a new link may have, each with its day ("In 7 days · 20 Dec"). */
export function endsOptions(now = Date.now() / 1000) {
  const end = (days, label) => `${label} · ${dayOf(now + days * DAY_S)}`;
  return html`
    <option value="24">${end(1, t('fmshare.in_1', 'In 1 day'))}</option>
    <option value="168" selected>${end(7, t('fmshare.in_7', 'In 7 days'))}</option>
    <option value="720">${end(30, t('fmshare.in_30', 'In 30 days'))}</option>
    <option value="0">${t('fmshare.no_end', 'No end')}</option>`;
}

/** A made link's end in the "Stops working" choice: "In 7 days · 20 Dec", else its day and time. */
export function endWords(expiresAt, now = Date.now() / 1000) {
  if (!expiresAt) return t('fmshare.no_end', 'No end');
  const days = Math.round((Number(expiresAt) - now) / DAY_S);
  const named = {
    1: t('fmshare.in_1', 'In 1 day'),
    7: t('fmshare.in_7', 'In 7 days'),
    30: t('fmshare.in_30', 'In 30 days'),
  };
  return named[days]
    ? `${named[days]} · ${dayOf(Number(expiresAt))}`
    : formatDateTime(Number(expiresAt), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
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
            <button type="button" id="fm-share-copy-btn" class="btn-pill-toggle active is-primary">${raw(COPY_PIC)}<span class="fm-share-copy-word">${t('links.copy', 'Copy link')}</span></button>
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
      <p class="fm-share-warn">${raw(SHIELD)}<span>${t('fmshare.copy_warning', 'Anyone who can view can keep a copy. A password stops strangers who find the link, not the people you send it to.')}</span></p>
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
  if (size) {
    // only sizes up to the household's "Upload links take up to": the server refuses more (A11-QA-2)
    for (const opt of Array.from(size.options)) opt.hidden = opt.disabled = Number(opt.value) > rules.upload_mb;
    if (!size.dataset.touched || Number(size.value) > rules.upload_mb) size.value = String(rules.upload_mb);
  }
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

/**
 * One made link in words: "On · made today by you · times opened: 2" (just now, today or its day; by
 * you or by its maker; how often it was opened, or how many files came in through it).
 * @param {any} res a link of /fs/share-links
 */
export function linkOnWords(res, now = Date.now() / 1000) {
  const made = Number(res?.created_at) || 0;
  const me = String(currentUser()?.username || currentUser()?.user?.username || '').toLowerCase();
  const by = String(res?.created_by || '');
  const mine = !by || by.toLowerCase() === me;
  const today = made && new Date(made * 1000).toDateString() === new Date(now * 1000).toDateString();
  let words;
  if (!made || now - made < 120) words = t('fmshare.link_on_now', 'On · made just now by you');
  else if (mine)
    words = today
      ? t('fmshare.made_today', 'On · made today by you')
      : t('fmshare.made_on', 'On · made {when} by you', { when: dayOf(made) });
  else
    words = today
      ? t('fmshare.made_today_by', 'On · made today by {name}', { name: by })
      : t('fmshare.made_on_by', 'On · made {when} by {name}', { when: dayOf(made), name: by });
  if (res?.kind === 'upload')
    return `${words} · ${t('fmshr.received', '{n, plural, one {# file received} other {# files received}}', { n: Number(res.received_count) || 0 })}`;
  const opened = Number(res?.download_count) || 0;
  if (!opened) return words;
  return `${words} · ${opened === 1 ? t('fmshare.opened_once', 'opened once') : t('fmshare.opened_n', 'times opened: {n}', { n: opened })}`;
}

/** The link's state beside its switch: off, or on (made just now, or the one made before). */
function linkState(modal, on, n = 1, res = null) {
  const sw = modal.querySelector('#fm-share-link-on');
  sw?.setAttribute('aria-checked', on ? 'true' : 'false');
  sw?.classList.toggle('is-on', on);
  const words = modal.querySelector('#fm-share-link-state');
  if (words)
    words.textContent = !on
      ? t('fmshare.link_off', 'Off')
      : n > 1
        ? t('fmshare.link_on_n', 'On · {n, plural, one {# link} other {# links}} made just now by you', { n })
        : linkOnWords(res);
}

/** "Copied" on the button for a moment: the only copy is the one asked for, with no toast. */
function copyButton(btn, url) {
  btn.onclick = () => {
    copyTextToClipboard(url);
    const word = btn.querySelector('.fm-share-copy-word') || btn;
    word.textContent = t('fmshare.copied', 'Copied');
    setTimeout(() => btn.isConnected && (word.textContent = t('links.copy', 'Copy link')), 1600);
  };
}

/** The QR code's button beside Copy link: a picture of a QR code, named for those who can't see it. */
function qrButton(box, url) {
  const b = qrToggle(box, url);
  b.className = 'fm-share-qr-btn';
  b.innerHTML = QR_PIC; // a fixed picture
  const name = t('fmshare.show_qr', 'Show the QR code');
  b.setAttribute('aria-label', name);
  b.title = name;
  return b;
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
  linkState(modal, true, made.length, made[0].res);
  const copyBtn = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-copy-btn'));
  const urlRow = /** @type {HTMLElement} */ (modal.querySelector('.fm-share-url-row'));
  const list = /** @type {HTMLElement} */ (modal.querySelector('#fm-share-made-list'));
  const qrBox = /** @type {HTMLElement} */ (modal.querySelector('#fm-share-qr'));
  qrBox.hidden = true;
  qrBox.replaceChildren();
  if (made.length === 1) {
    const url = urlOf(made[0].res);
    /** @type {HTMLInputElement} */ (modal.querySelector('#fm-share-url-output')).value = url;
    modal.querySelector('.fm-share-qr-btn')?.remove();
    copyBtn.after(qrButton(qrBox, url)); // a phone's camera reads the link (FM phase 2)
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

/**
 * A link made before, shown as the sheet's link: on, its address, and its choices as it was made.
 * @param {HTMLElement} modal
 * @param {any} res
 * @param {string} name
 * @param {() => void} close
 */
function showExisting(modal, res, name, close) {
  const q = (sel) => /** @type {HTMLInputElement | HTMLSelectElement | null} */ (modal.querySelector(sel));
  const kind = q('#fm-share-kind');
  if (kind) kind.value = res.kind === 'upload' ? 'upload' : 'download';
  kind?.dispatchEvent(new Event('change'));
  const ends = /** @type {HTMLSelectElement | null} */ (q('#fm-share-expires'));
  if (ends) {
    const opt = document.createElement('option');
    opt.value = 'made';
    opt.textContent = endWords(res.expires_at);
    ends.append(opt);
    ends.value = 'made';
    ends.dataset.touched = '1'; // the household's default does not replace it
  }
  const pw = /** @type {HTMLInputElement | null} */ (q('#fm-share-pw-on'));
  if (pw) pw.checked = Boolean(res.has_password);
  const label = q('#fm-share-label');
  if (label) label.value = res.label || '';
  const max = q('#fm-share-max-dl');
  if (max) max.value = res.max_downloads ? String(res.max_downloads) : '';
  showMade(modal, [{ res, name }], close);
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
    modal.querySelector(id).onclick = () => {
      close(); // Files › Shared by me takes the window (filescv-d)
      return import('./shared-links.js').then((m) => m.openSharedLinks());
    };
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
 * Who at home can open it. An administrator in a shared folder gets the editor (a field with
 * suggestions, a menu per person); everyone else, and every other place, the details panel's own
 * part (faces and plain rights). A person's own folder stays theirs, and the sheet says so calmly.
 */
async function fillPeople(modal, items, fmInst) {
  const slot = /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-people'));
  if (!slot) return;
  const parent = parentOf(items[0].path);
  const many = items.length > 1;
  const own = inOwnFolder(items[0].path);
  if (!own && isAdmin() && (await fillPeopleEditor(slot, many ? parent : items[0].path))) return;
  if (!slot.isConnected) return;
  const side = many ? { currentPath: parent, canWrite: fmInst?.canWrite } : fmInst || null;
  const ctx = { side, alive: () => slot.isConnected };
  const part = await whoPart(many ? { kind: 'many', items } : { kind: 'one', item: items[0] }, ctx);
  if (!slot.isConnected) return;
  part.querySelector('h4')?.remove();
  if (own) {
    part.querySelector('.fm-det-muted')?.remove();
    const note = document.createElement('p');
    note.className = 'fm-share-calm';
    note.textContent = t(
      'fmshare.own_private',
      'Your own folder stays yours: nobody at home can be added to it. Make a link below, or move it into a shared folder.'
    );
    part.append(note);
  }
  slot.replaceChildren(...part.childNodes);
}

const SHIELD =
  '<svg class="fm-share-warn-pic" viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M12 8v5 M12 16v.5"></path></svg>';
const QR_PIC =
  '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" aria-hidden="true"><path d="M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h3v3h-3z M20 14v.01 M14 20h.01 M17 17h4v4h-4"></path></svg>';
const COPY_PIC =
  '<svg viewBox="0 0 24 24" width="15" height="15" stroke="currentColor" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 8h12v12H8z M16 8V4H4v12h4"></path></svg>';

/**
 * "64 items · 1.2 GB" for a folder, from the sizes Files' list asks for: an answer it has, else one
 * asked now (the server says "asleep" for a sleeping drive and counts nothing there); '' until then.
 * @param {string} path
 * @param {() => void} [onChange] called once a size arrives
 */
export function folderFacts(path, onChange) {
  const known = folderSize(path);
  if (!known) {
    if (onChange) wantFolderSizes([path], onChange);
    return '';
  }
  if (known.state !== 'ok') return '';
  const items = t('fmprop.items', '{n, plural, one {# item} other {# items}}', { n: Number(known.items) || 0 });
  return `${items} · ${formatBytes(known.bytes || 0)}`;
}

/** The line under the title: what it is, where, and its size when known ("Folder in My files · 64 items · 1.2 GB"). */
function itemLine(items, fmInst, onSize) {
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
  if (known.is_dir) {
    const facts = folderFacts(it.path, onSize);
    return facts ? `${line} · ${facts}` : line;
  }
  return Number(known.size) >= 0 && known.size !== undefined ? `${line} · ${formatBytes(known.size)}` : line;
}

const SHEET_W = 620;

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
  const w = Math.min(SHEET_W, box.width - 2 * m);
  const top = Math.max(8, box.top + 52);
  // the board's room at the right in a wide window; the edge's own margin in a narrow one
  const right = box.width >= SHEET_W + 480 ? 60 : m;
  pop.style.width = `${Math.round(w)}px`;
  pop.style.left = `${Math.round(Math.max(8, box.right - w - right))}px`;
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
  const sized = () => {
    const out = modal.querySelector('#fm-share-item-line');
    if (out && modal.style.display !== 'none') out.textContent = itemLine(items, fmInst);
  };
  modal.innerHTML = sheetHtml(asking ? items[0].name : title, itemLine(items, fmInst, sized), icon, asking, links);
  // focus goes back to what opened the sheet (Share), as Calendar's and Photos' sheets do (A11-UX-24)
  const opener = /** @type {HTMLElement | null} */ (document.activeElement);
  const close = () => {
    const wasIn = modal.contains(document.activeElement);
    modal.style.display = 'none';
    modal.classList.remove('open');
    if (wasIn && opener?.isConnected && opener !== document.body) opener.focus();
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
    if (!many) {
      let shown = null;
      // the newest link that still works is the sheet's own (on, with its choices); older ones are listed
      const keep = (list) => {
        const cur = shown || list.find((l) => l.kind !== 'album') || null;
        if (
          cur &&
          !shown &&
          modal.isConnected &&
          modal.querySelector('#fm-share-made-actions')?.hasAttribute('hidden')
        ) {
          shown = cur;
          showExisting(modal, cur, items[0].name, close);
          place();
        }
        return shown;
      };
      showLinkList(
        /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-links')),
        paths[0],
        asking ? null : keep
      ).catch((err) => console.warn('Share links unavailable:', err));
    }
  }
  modal.style.display = 'flex';
  modal.classList.add('open');
  place();
  /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-expires, #fm-share-close'))?.focus();
}
