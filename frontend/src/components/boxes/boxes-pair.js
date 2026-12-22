/**
 * Boxes (ADR 0030, M6): pairing another box of this household, on the home network or over the
 * tailnet, with the ceremony of Friends' Kiboto (ADR 0028): an invite as text or a QR code that works
 * once for 24 hours, then the check numbers read from both screens. Both boxes need Manage several
 * boxes on and a SuperAdmin with their own password. A new pair may do nothing here until a SuperAdmin
 * ticks Show its health there or Manage it from there, so both screens end on that question.
 *
 * The Boxes window opens this as a page of its own (Pair a box); Away from home imports it for Unpair
 * this box on a box paired here. The ceremony is the server's (backend/services/fed_pairing.py with the
 * kind "household"); routes /api/boxes/pairing*. Its words are a locale part of their own ("boxq").
 */
import { api } from '../../api.js';
import { formatDateTime } from '../../format.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { postWithOwnPassword } from '../admin-password.js';

await loadTexts('boxq');

const URL = '/api/boxes/pairing';
const POLL_MS = 5000; // while invites are open or a pairing waits: the other box's side shows soon

/** The words of a refusal the server named (boxes_pair_<reason>); `join`: said of the other box. */
export function refusal(e, join = false) {
  const key = String(/** @type {any} */ (e)?.error || '').replace(/^boxes_(pair_)?/, '');
  const words = {
    off: () =>
      join
        ? t('boxq.e_off_there', 'Manage several boxes is off on the other box. Turn it on there first.')
        : t('boxq.e_off', 'Turn on Manage several boxes first.'),
    no_home: () =>
      t(
        'boxq.e_no_home',
        'This box has no home network address the other box can reach. Open this page at its home network address, or choose Tailscale.'
      ),
    no_tailnet: () => t('boxq.e_no_tailnet', 'This box is not on your tailnet. Choose Home network instead.'),
    friend_invite: () =>
      t('boxq.e_friend_invite', "That is a friend's invite. Take it in Friends' Kiboto on Away from home."),
    expired: () => t('boxq.e_expired', 'That invite ran out. Make a new one on the other box.'),
    bad_invite: () => t('boxq.e_bad_invite', 'That invite does not fit: check that all of it was copied.'),
    no_invite: () =>
      t('boxq.e_no_invite', 'That invite was used, withdrawn or ran out. Make a new one on the other box.'),
    unreachable: () => t('boxq.e_unreachable', 'The other box did not answer: is it on, at home or on the tailnet?'),
    already: () => t('boxq.e_already', 'These two boxes are already paired.'),
    already_friend: () =>
      t(
        'boxq.e_already_friend',
        "These two boxes are already paired as friends' boxes. A friend's box can't also be a box of this household, so the invite was not used."
      ),
    too_many: () => t('boxq.e_too_many', 'As many boxes are paired or invited as a box keeps.'),
    self: () => t('boxq.e_self', "That is this box's own invite: take it on the other box."),
    busy: () => t('boxq.e_busy', 'Too many failed tries. Try again later.'),
    superadmin_only: () => t('boxq.e_superadmin', 'Only a SuperAdmin of this box can pair boxes.'),
  };
  const fn = words[key];
  return fn ? fn() : /** @type {any} */ (e)?.message || String(e);
}

const WHERE = {
  home: () => t('boxq.home', 'Home network'),
  tailnet: () => t('boxq.tailnet', 'Tailscale'),
};

/** The check numbers of one pairing, as the friends' card shows them. */
function waitingHtml(w) {
  return html`<div class="bxq-card" data-bxq-waiting="${w.id}">
    <div class="bxq-title">${t('boxq.check_title', 'Check numbers with {name}', { name: w.name })}</div>
    <div class="bxq-help">${t(
      'boxq.check_help',
      'Look at both screens: {name} shows numbers too. Press They match only when both show the same numbers.',
      { name: w.name }
    )}</div>
    <div class="bxq-numbers"><code data-bxq-numbers>${w.numbers}</code></div>
    <div class="bxq-help">${t('boxq.their_key', 'That box: {fp}', { fp: w.fingerprint })}</div>
    <div class="bxq-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-bxq-match="${w.id}">${t('boxq.match', 'They match')}</button>
      <button type="button" class="btn-pill-toggle is-danger" data-bxq-nomatch="${w.id}">${t('boxq.no_match', "They don't match")}</button>
    </div>
  </div>`;
}

/** The last step on both screens: what the new pair may do here, nothing until ticked. */
export function doneHtml(done, waitingThere) {
  const check = (kind, label) =>
    html`<label class="bxq-check"><input type="checkbox" data-bxq-grant="${kind}" data-box="${done.id}"${
      done[kind] ? html` checked` : ''
    } /> <span>${label}</span></label>`;
  return html`<div class="bxq-card is-done" data-bxq-done="${done.id}">
    <div class="bxq-title">${t('boxq.done_title', 'Paired with {name}', { name: done.name })}</div>
    ${
      waitingThere
        ? html`<div class="bxq-help" role="status">${t('boxq.wait_there', 'Waiting for {name} to confirm the check numbers.', { name: done.name })}</div>`
        : ''
    }
    <div class="bxq-sub">${t('boxq.may_title', 'What may {name} do here?', { name: done.name })}</div>
    <div class="bxq-checks">
      ${check('watch', t('boxq.watch', 'Show its health there'))}
      ${check('manage', t('boxq.manage', 'Manage it from there'))}
    </div>
    <div class="bxq-help">${t(
      'boxq.may_help',
      'Nothing is allowed until you tick it here, with your password. You can change it later in Settings › Away from home.'
    )}</div>
  </div>`;
}

function invitesHtml(st) {
  return (st.invites || []).map(
    (i) => html`<div class="bxq-row" data-bxq-invite="${i.id}">
      <span class="bxq-help">${t('boxq.invite_until', 'Open invite, {where}: works until {when}', {
        where: (WHERE[i.where] || WHERE.home)(),
        when: formatDateTime(i.expires * 1000),
      })}</span>
      <button type="button" class="btn-pill-toggle is-small" data-bxq-withdraw="${i.id}">${t('boxq.withdraw', 'Withdraw')}</button>
    </div>`
  );
}

/** What changes while the page is open: check numbers, the last step, the open invites. */
export function liveHtml(st, done = null) {
  const waiting = (st?.waiting || []).map(waitingHtml);
  const there = done ? (st?.unconfirmed || []).some((u) => u.id === done.id) : false;
  return html`${waiting}${done ? doneHtml(done, there) : ''}${invitesHtml(st || {})}`;
}

/** The page: inviting, taking an invite, and what changes (liveHtml) in its own place. */
export function pageHtml(st, done = null) {
  return html`<button type="button" class="btn-pill-toggle is-ghost" data-bxq-back>${t('boxq.back', 'All boxes')}</button>
    <h3 class="bxv-page-name">${t('boxq.title', 'Pair a box of this household')}</h3>
    <p class="bxq-lead kb-sub">${t(
      'boxq.lead',
      'Pair another Kiboto box of this household, on the home network or over your tailnet. Both boxes need Manage several boxes on, and a SuperAdmin with their own password on each.'
    )}</p>
    <p class="bxq-help">${t('boxq.my_key', 'This box: {fp}', { fp: st?.fingerprint || '' })}</p>
    <div class="bxq-live" data-bxq-live>${liveHtml(st, done)}</div>
    <h4 class="bxv-h">${t('boxq.invite_h', 'Invite another box')}</h4>
    <div class="bxq-field">
      <label class="bxq-help" for="bxq-where">${t('boxq.where', 'How does the other box reach this one?')}</label>
      <select id="bxq-where" class="tz-select-input">
        <option value="home" selected>${WHERE.home()}</option>
        <option value="tailnet">${WHERE.tailnet()}</option>
      </select>
    </div>
    <div class="bxq-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-bxq-invite-new>${t('boxq.invite', 'Invite another box')}</button>
    </div>
    <div data-bxq-made hidden></div>
    <h4 class="bxv-h">${t('boxq.take_h', "Take another box's invite")}</h4>
    <label class="bxq-help" for="bxq-paste">${t('boxq.paste', 'Made an invite on the other box? Paste it here:')}</label>
    <textarea id="bxq-paste" class="tz-select-input bxq-text" rows="2" spellcheck="false" autocomplete="off" placeholder="kbinv1:…"></textarea>
    <div class="bxq-actions">
      <button type="button" class="btn-pill-toggle" data-bxq-join>${t('boxq.join', 'Pair with that box')}</button>
      ${
        'BarcodeDetector' in globalThis
          ? html`<button type="button" class="btn-pill-toggle" data-bxq-scan>${t('boxq.scan', 'Scan its QR code')}</button>`
          : ''
      }
    </div>
    <div data-bxq-camera hidden></div>
    <div class="bxq-friend">
      <span class="bxq-help">${t('boxq.friend', "A friend's box is paired in Friends' Kiboto on Away from home instead.")}</span>
      <button type="button" class="btn-pill-toggle is-small" data-bxv-settings>${t('boxq.open_settings', 'Open Away from home')}</button>
    </div>
    <p class="kb-sub" role="status" data-bxq-note></p>
    <p class="bxv-bad" role="alert" data-bxq-error hidden></p>`;
}

/** The invite just made: its text to copy, and the same as a QR code. */
export function madeHtml(made) {
  return html`<div class="bxq-card">
    <div class="bxq-title">${t('boxq.made_title', 'Your invite')}</div>
    <div class="bxq-help">${t(
      'boxq.made_help',
      'On the other box, open Boxes › Pair a box and paste it, or scan the QR code. It works once, until {when}.',
      { when: formatDateTime(made.expires * 1000) }
    )}</div>
    <div class="bxq-made">
      <div class="bxq-made-text">
        <textarea class="tz-select-input bxq-text" rows="3" readonly aria-label="${t('boxq.made_title', 'Your invite')}" data-bxq-text>${made.invite}</textarea>
        <div class="bxq-actions"><button type="button" class="btn-pill-toggle" data-bxq-copy>${t('boxq.copy', 'Copy')}</button></div>
      </div>
      <div class="remote-qr bxq-qr" role="img" aria-label="${t('boxq.qr', 'The invite as a QR code')}" data-bxq-qr></div>
    </div>
  </div>`;
}

let _mount = null;
let _st = null;
let _done = null; // {id, name, watch, manage}: the pair just made here
let _timer = 0;

function say(note, error = '') {
  const n = _mount?.querySelector('[data-bxq-note]');
  const e = /** @type {HTMLElement | null} */ (_mount?.querySelector('[data-bxq-error]'));
  if (n) n.textContent = note;
  if (e) {
    e.textContent = error;
    e.hidden = !error;
  }
}

function drawLive() {
  const live = _mount?.querySelector('[data-bxq-live]');
  if (!live) return;
  const had = document.activeElement && live.contains(document.activeElement) ? document.activeElement : null;
  const key = had ? ['data-bxq-match', 'data-bxq-withdraw', 'data-bxq-grant'].find((a) => had.hasAttribute(a)) : '';
  const value = key ? had?.getAttribute(key) : '';
  live.innerHTML = liveHtml(_st, _done);
  if (key) /** @type {HTMLElement | null} */ (live.querySelector(`[${key}="${value}"]`))?.focus();
}

async function load() {
  clearTimeout(_timer);
  if (!_mount) return;
  try {
    _st = await api.get(URL);
  } catch (e) {
    return say('', refusal(e));
  }
  drawLive();
  const busy = (_st?.invites || []).length || (_st?.waiting || []).length || (_st?.unconfirmed || []).length;
  if (_mount && busy) _timer = window.setTimeout(load, POLL_MS);
}

async function run(fn, join = false) {
  try {
    await fn();
    say('');
  } catch (e) {
    if (/** @type {any} */ (e)?.error === 'cancelled') return;
    say('', refusal(e, join));
  }
  await load();
}

async function invite() {
  const where = /** @type {HTMLSelectElement | null} */ (_mount?.querySelector('#bxq-where'))?.value || 'home';
  let made = null;
  await run(async () => {
    made = await postWithOwnPassword(`${URL}/invites`, { where });
  });
  const box = /** @type {HTMLElement | null} */ (_mount?.querySelector('[data-bxq-made]'));
  if (!made || !box) return;
  const shown = /** @type {any} */ (made);
  box.innerHTML = madeHtml(shown);
  box.hidden = false;
  /** @type {HTMLElement | null} */ (box.querySelector('[data-bxq-copy]'))?.focus();
  const qr = box.querySelector('[data-bxq-qr]');
  if (qr) qr.innerHTML = await (await import('../remote-access.js')).qrSvg(shown.invite); // SVG the qrcode library drew
}

async function copy() {
  const text = /** @type {HTMLTextAreaElement | null} */ (_mount?.querySelector('[data-bxq-text]'));
  try {
    await navigator.clipboard.writeText(text?.value || '');
    showToast(t('boxq.copied', 'Invite copied.'), 'success');
  } catch {
    text?.select();
  }
}

async function join(text) {
  if (!text.trim()) return;
  await run(async () => {
    if (!(await postWithOwnPassword(`${URL}/join`, { invite: text.trim() }))) return; // cancelled
    const paste = /** @type {HTMLTextAreaElement | null} */ (_mount?.querySelector('#bxq-paste'));
    if (paste) paste.value = '';
  }, true);
  if (_st?.waiting?.length) /** @type {HTMLElement | null} */ (_mount?.querySelector('[data-bxq-match]'))?.focus();
}

async function scan() {
  try {
    const { scanInvite } = await import('../friends-kiboto.js');
    const text = await scanInvite(/** @type {HTMLElement | null} */ (_mount?.querySelector('[data-bxq-camera]')));
    if (text) await join(text);
    else say('', t('boxq.scan_none', 'No invite was seen. Paste it instead.'));
  } catch (e) {
    say('', refusal(e));
  } finally {
    const cam = /** @type {HTMLElement | null} */ (_mount?.querySelector('[data-bxq-camera]'));
    if (cam) cam.hidden = true;
  }
}

async function match(id, yes) {
  const w = (_st?.waiting || []).find((x) => x.id === id);
  await run(async () => {
    await api.post(`${URL}/waiting/${encodeURIComponent(id)}`, { match: yes });
    if (yes && w) _done = { id, name: w.name, watch: false, manage: false };
  });
  if (!yes && !_mount?.querySelector('[data-bxq-error]:not([hidden])'))
    say(t('boxq.dropped', 'Not paired. Make a new invite to try again.'));
  if (yes) /** @type {HTMLElement | null} */ (_mount?.querySelector('[data-bxq-grant]'))?.focus();
}

async function grant(input) {
  if (!_done) return;
  const next = { watch: Boolean(_done.watch), manage: Boolean(_done.manage), paused: false };
  next[input.dataset.bxqGrant] = input.checked;
  try {
    if (await postWithOwnPassword(`/api/boxes/managers/${encodeURIComponent(_done.id)}`, next)) {
      Object.assign(_done, { watch: next.watch, manage: next.manage });
      say(t('boxq.saved', 'Saved.'));
    }
  } catch (e) {
    if (/** @type {any} */ (e)?.error !== 'cancelled') say('', refusal(e));
  }
  drawLive();
}

function onClick(e) {
  const button = /** @type {HTMLButtonElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('button'));
  if (!button || !_mount?.contains(button)) return;
  const d = button.dataset;
  if (d.bxqInviteNew !== undefined) return void invite();
  if (d.bxqCopy !== undefined) return void copy();
  if (d.bxqWithdraw) return void run(() => api.delete(`${URL}/invites/${encodeURIComponent(d.bxqWithdraw || '')}`));
  if (d.bxqJoin !== undefined)
    return void join(/** @type {HTMLTextAreaElement | null} */ (_mount.querySelector('#bxq-paste'))?.value || '');
  if (d.bxqScan !== undefined) return void scan();
  if (d.bxqMatch) return void match(d.bxqMatch, true);
  if (d.bxqNomatch) return void match(d.bxqNomatch, false);
}

function onChange(e) {
  const input = /** @type {HTMLInputElement} */ (e.target);
  if (input?.dataset?.bxqGrant) void grant(input);
}

/** Shows the page in `mount` (the Boxes window's body) and follows it until stopPair(). */
export async function showPair(mount) {
  stopPair();
  _mount = mount;
  _done = null;
  try {
    _st = await api.get(URL);
  } catch (e) {
    _st = null;
    mount.innerHTML = pageHtml(null);
    return void say('', refusal(e));
  }
  mount.innerHTML = pageHtml(_st);
  mount.addEventListener('click', onClick);
  mount.addEventListener('change', onChange);
  /** @type {HTMLElement | null} */ (mount.querySelector('[data-bxq-back]'))?.focus();
  void load();
}

export function stopPair() {
  clearTimeout(_timer);
  _mount?.removeEventListener('click', onClick);
  _mount?.removeEventListener('change', onChange);
  _mount = null;
}

/** Away from home's Unpair this box, for a box paired here as a box of the household. */
export function unpairHtml(box) {
  if (box?.origin !== 'household') return '';
  return html`<div class="ddns-actions"><button type="button" class="btn-pill-toggle is-small is-danger" data-bxq-unpair="${box.id}">${t('boxq.unpair', 'Unpair this box')}</button></div>`;
}

/** Asks, then unpairs; resolves true once unpaired, false when cancelled. */
export function unpair(box) {
  return new Promise((resolve, reject) => {
    showDangerConfirm(
      t('boxq.unpair', 'Unpair this box'),
      t(
        'boxq.unpair_msg',
        '{name} and this box stop talking to each other, and the people linked between them are unlinked. {name} is told when it can be reached.',
        { name: box?.name || '' }
      ),
      () =>
        api
          .delete(`${URL}/boxes/${encodeURIComponent(box.id)}`)
          .then(() => resolve(true))
          .catch(reject),
      () => resolve(false)
    );
  });
}
