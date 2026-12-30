/**
 * Friends' Kiboto (ADR 0028, F2) on Away from home: the household switch, this box's fingerprint,
 * inviting a friend's box (text and QR, works once for 24 hours), taking a friend's invite (pasted,
 * or scanned with the browser's own BarcodeDetector where it has one), the check numbers both
 * owners read to each other on a call, and each friend's box: what it may do here, renew the link,
 * unpair, block. Making an invite, giving more trust and a new box key ask for the superadmin's
 * password. Its words are a part of their own (locale-parts.mjs "friends"). Friends on another network
 * (F3: the invite's way, their nodes and tunnels) are friends-tunnel.js, with words of their own; friends'
 * backups (F4) friends-backup.js, the friend backup code and restoring from a friend (F5) friends-restore.js.
 */
import { api } from '../api.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showDangerConfirm, showPromptToast, showToast } from '../toast.js';
import { inviteWay, renderTunnels } from './friends-tunnel.js';

await loadTexts('friends');

const BASE = '/api/federation';
const GRANTS = ['backups', 'sharing', 'household'];

/** The words of one thing a friend's box may do here. */
export function grantLabel(g) {
  if (g === 'backups') return t('friends.g_backups', 'Keep its encrypted backups here');
  if (g === 'sharing') return t('friends.g_sharing', 'See what is shared with it');
  return t('friends.g_household', 'Household: sizes and backup results too');
}

/** One line on how a friend's box is doing. */
export function friendLine(f) {
  if (f.both === false)
    return t('friends.wait_other', 'Waiting for {name} to confirm the check numbers.', { name: f.name });
  if (f.new_key_waiting) return t('friends.key_waiting', "Not told of this box's new key yet: it is away.");
  if (f.reachable === false) return t('friends.away', 'Did not answer at the last try.');
  if (f.last_contact) return t('friends.seen', 'Last talked {when}.', { when: formatDateTime(f.last_contact * 1000) });
  return t('friends.paired', 'Paired.');
}

function waitingHtml(w) {
  return html`<div class="nsv-col-box" data-friends-waiting="${w.id}">
    <div class="nsv-fs13-bold-strong">${t('friends.check_title', 'Check numbers with {name}', { name: w.name })}</div>
    <div class="nsv-xs-muted-2">${t(
      'friends.check_help',
      'Call the owner of {name} and read these numbers to each other. Press They match only when both screens show the same numbers.',
      { name: w.name }
    )}</div>
    <div class="away-addr"><code class="nsv-fs18" data-friends-numbers>${w.numbers}</code></div>
    <div class="nsv-xs-muted">${t('friends.their_key', 'Their box: {fp}', { fp: w.fingerprint })}</div>
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-friends-match="${w.id}">${t('friends.match', 'They match')}</button>
      <button type="button" class="btn-pill-toggle is-danger" data-friends-nomatch="${w.id}">${t('friends.no_match', "They don't match")}</button>
    </div>
  </div>`;
}

function friendHtml(f) {
  const boxes = GRANTS.map(
    (g) =>
      html`<label class="fedbk-check fedk-grant"><input type="checkbox" data-friends-grant="${g}" data-friend="${f.id}"${
        (f.grants || []).includes(g) ? html` checked` : ''
      }> ${grantLabel(g)}</label>`
  );
  return html`<div class="nsv-col-box" data-friends-friend="${f.id}">
    <div class="fedk-friend-head">
      <span class="nsv-fs13-bold-strong">${f.name}</span>
      <code class="fedk-fp">${f.fingerprint}</code>
      <span class="nsv-xs-muted fedk-line">${friendLine(f)}</span>
    </div>
    <div class="nsv-xs-muted">${t('friends.may', 'It may see that this box is online. It may also:')}</div>
    <div class="fedbk-checks">${boxes}</div>
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle is-small" data-friends-renew="${f.id}">${t('friends.renew', 'Renew the link')}</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-friends-unpair="${f.id}">${t('friends.unpair', 'Unpair this box')}</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-friends-block="${f.id}">${t('friends.block', 'Block this box')}</button>
    </div>
  </div>`;
}

function invitesHtml(st) {
  if (!(st.invites || []).length) return '';
  return html`<div class="nsv-xs-muted">${t('friends.open_invites', 'Open invites:')}</div>
    ${st.invites.map(
      (i) => html`<div class="nsv-row-3"><span class="nsv-xs-muted">${t('friends.invite_until', 'Works until {when}', {
        when: formatDateTime(i.expires * 1000),
      })}</span>
      <button type="button" class="btn-pill-toggle is-small" data-friends-withdraw="${i.id}">${t('friends.withdraw', 'Withdraw')}</button></div>`
    )}`;
}

/** "This box: <fingerprint>" under the card's name, the fingerprint in mono wherever the words put it. */
function fingerprintLine(fp) {
  const [before, after = ''] = t('friends.my_key', 'This box: {fp}', { fp: '\u0001' }).split('\u0001');
  return html`<div class="nsv-xs-muted">${before}<code class="fedk-fp">${fp}</code>${after}</div>`;
}

/** The card's body for the status the server gave. */
export function cardHtml(st) {
  const on = !!st.enabled;
  const fp = on && st.fingerprint ? fingerprintLine(st.fingerprint) : '';
  const head = html`<div class="nsv-row-3 fedk-head">
      <div class="nsv-row-4">
        <span class="fedk-tile" aria-hidden="true"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-users"></use></svg></span>
        <div>
          <div class="nsv-fs13-bold-strong" id="friends-title">${t('friends.title', "Friends' Kiboto")} <span class="kb-tag kb-tag--info">${t('friends.preview', 'Preview')}</span></div>
          ${fp}
        </div>
      </div>
      <input type="checkbox" role="switch" class="sth-switch" id="friends-toggle" aria-label="${t('friends.title', "Friends' Kiboto")}"${on ? html` checked` : ''}>
    </div>
    <div class="nsv-xs-muted-2">${t(
      'friends.desc',
      "Pair this box with the Kiboto of family or friends you trust, over your tailnet only. Later each box can keep the other's encrypted backup and share folders, calendars and albums. Nothing is shared until you allow it for that box."
    )}</div>`;
  if (!on) return html`${head}<div class="ddns-error" id="friends-error" role="alert" hidden></div>`;
  const friends = st.friends || [];
  return html`${head}
    ${(st.waiting || []).map(waitingHtml)}
    ${
      friends.length
        ? friends.map(friendHtml)
        : html`<div class="nsv-xs-muted">${t('friends.none', "No friend's box is paired with this one yet.")}</div>`
    }
    <div id="friends-tunnel" hidden></div>
    <div class="nsv-col-box" id="friends-backup" hidden></div>
    <div class="nsv-col-box" id="friends-folders" hidden></div>
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle${(st.waiting || []).length ? '' : ' is-primary'}" id="friends-invite">${t('friends.invite', "Invite a friend's box")}</button>
      <button type="button" class="btn-pill-toggle" id="friends-newkey">${t('friends.new_key', 'Make a new box key')}</button>
    </div>
    <div id="friends-made" hidden></div>
    ${invitesHtml(st)}
    <label class="nsv-xs-muted" for="friends-paste">${t('friends.paste', 'Got an invite from a friend? Paste it here:')}</label>
    <textarea id="friends-paste" class="tz-select-input" rows="2" spellcheck="false" autocomplete="off"></textarea>
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle" id="friends-join">${t('friends.join', 'Pair with that box')}</button>
      ${
        'BarcodeDetector' in globalThis
          ? html`<button type="button" class="btn-pill-toggle" id="friends-scan">${t('friends.scan', 'Scan its QR code')}</button>`
          : ''
      }
    </div>
    ${
      (st.blocked || []).length
        ? html`<div class="nsv-xs-muted">${t('friends.blocked', 'Blocked here for good: {names}', {
            names: st.blocked.map((b) => `${b.name} (${b.fingerprint})`).join(', '),
          })}</div>`
        : ''
    }
    <div class="ddns-error" id="friends-error" role="alert" hidden></div>`;
}

/** Asks for the superadmin's own password; null when cancelled. */
function askPassword(title) {
  return new Promise((resolve) => {
    showPromptToast(
      title,
      t('friends.pw_msg', 'Type your own password: the one you use to sign in.'),
      '',
      (pw) => resolve(pw),
      () => resolve(null),
      { inputType: 'password', okText: t('friends.pw_ok', 'Check and go on') }
    );
  });
}

async function showMade(mount, made) {
  const box = /** @type {HTMLElement | null} */ (mount.querySelector('#friends-made'));
  if (!box) return;
  box.innerHTML = html`<div class="nsv-col-box">
    <div class="nsv-fs13-bold-strong">${t('friends.made_title', 'Your invite')}</div>
    <div class="nsv-xs-muted-2">${t(
      'friends.made_help',
      'Send it privately (Signal, or show the QR code in person). It works once, until {when}. Then call your friend to compare the check numbers.',
      { when: formatDateTime(made.expires * 1000) }
    )}</div>
    <textarea class="tz-select-input" rows="3" readonly aria-label="${t('friends.made_title', 'Your invite')}" data-friends-text>${made.invite}</textarea>
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle" data-friends-copy>${t('friends.copy', 'Copy')}</button></div>
    <div class="remote-qr" role="img" aria-label="${t('friends.qr', 'The invite as a QR code')}" data-friends-qr></div>
  </div>`;
  box.hidden = false;
  box.querySelector('[data-friends-copy]')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(made.invite);
      showToast(t('friends.copied', 'Invite copied.'), 'success');
    } catch {
      /** @type {HTMLTextAreaElement | null} */ (box.querySelector('[data-friends-text]'))?.select();
    }
  });
  const qr = box.querySelector('[data-friends-qr]');
  if (qr) qr.innerHTML = await (await import('./remote-access.js')).qrSvg(made.invite); // SVG the qrcode library drew
}

/** Reads a QR code with the browser's own BarcodeDetector from the camera; '' when none was seen. */
export async function scanInvite(shown = null, win = globalThis, tries = 120) {
  const Detector = /** @type {any} */ (win).BarcodeDetector;
  if (!Detector || !win.navigator?.mediaDevices?.getUserMedia) return '';
  const stream = await win.navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
  const video = win.document.createElement('video');
  video.muted = true;
  video.playsInline = true;
  video.srcObject = stream;
  video.className = 'remote-qr';
  video.setAttribute('aria-label', t('friends.scanning', "Hold the invite's QR code in front of the camera."));
  if (shown) {
    shown.replaceChildren(video);
    shown.hidden = false;
  }
  try {
    await video.play();
    const detector = new Detector({ formats: ['qr_code'] });
    for (let i = 0; i < tries; i++) {
      const found = (await detector.detect(video)).find((c) => /^kbinv1:/i.test(c.rawValue || ''));
      if (found) return found.rawValue;
      await new Promise((r) => setTimeout(r, 250));
    }
    return '';
  } finally {
    stream.getTracks().forEach((track) => track.stop());
    video.remove();
  }
}

/** Draws the card into its mount on Away from home, and wires its buttons. */
/** The F5 part (friends-restore.js) sits under the page's two columns, at full width, not inside this card. */
function restoreRoot(mount) {
  return /** @type {HTMLElement} */ (mount.closest('.bxv-friends-panel, .mgmt-tab-pane') || mount.ownerDocument.body);
}

export async function renderFriendsCard(mount = document.getElementById('friends-kiboto-mount')) {
  if (!mount) return null;
  const restore = /** @type {HTMLElement | null} */ (
    restoreRoot(mount).querySelector('[data-friends-restore], #friends-restore')
  );
  let st;
  try {
    st = await api.get(BASE);
  } catch {
    mount.hidden = true;
    if (restore) restore.hidden = true;
    return null;
  }
  if (restore && !st.enabled) restore.hidden = true;
  mount.innerHTML = html`<div class="nsv-col-box" id="friends-card">${cardHtml(st)}</div>`;
  mount.hidden = false;
  const again = () => renderFriendsCard(mount);
  const fail = (e) => {
    const err = /** @type {HTMLElement | null} */ (mount.querySelector('#friends-error'));
    if (!err) return;
    err.textContent = e instanceof Error ? e.message : String(e);
    err.hidden = false;
  };
  const run = async (fn) => {
    try {
      await fn();
      await again();
    } catch (e) {
      fail(e);
    }
  };
  const on = (sel, fn) =>
    mount
      .querySelectorAll(sel)
      .forEach((b) => b.addEventListener('click', (e) => fn(/** @type {HTMLElement} */ (e.currentTarget))));
  const sw = /** @type {HTMLInputElement | null} */ (mount.querySelector('#friends-toggle'));
  sw?.addEventListener('change', async () => {
    try {
      await api.put(BASE, { enabled: !st.enabled });
      await again();
    } catch (e) {
      sw.checked = !!st.enabled; // the switch shows what is still true
      fail(e);
    }
  });
  on('#friends-invite', async () => {
    const pw = await askPassword(t('friends.invite', "Invite a friend's box"));
    if (pw === null) return;
    try {
      const how = inviteWay(mount);
      const made = await api.post(`${BASE}/invites`, how ? { current_password: pw, how } : { current_password: pw });
      await again();
      await showMade(mount, made);
    } catch (e) {
      fail(e);
    }
  });
  on('#friends-newkey', () =>
    showDangerConfirm(
      t('friends.new_key', 'Make a new box key'),
      t(
        'friends.new_key_msg',
        "Every friend's box is told, signed with the old key. Its fingerprint changes: tell your friends, so they can check it."
      ),
      async () => {
        const pw = await askPassword(t('friends.new_key', 'Make a new box key'));
        if (pw !== null) run(() => api.post(`${BASE}/box-key`, { current_password: pw }));
      }
    )
  );
  on('[data-friends-withdraw]', (b) => run(() => api.delete(`${BASE}/invites/${b.dataset.friendsWithdraw}`)));
  on('#friends-join', () => {
    const text = /** @type {HTMLTextAreaElement | null} */ (mount.querySelector('#friends-paste'))?.value || '';
    if (text.trim()) run(() => api.post(`${BASE}/join`, { invite: text.trim() }));
  });
  on('#friends-scan', async () => {
    try {
      const text = await scanInvite(/** @type {HTMLElement | null} */ (mount.querySelector('#friends-made')));
      if (text) await run(() => api.post(`${BASE}/join`, { invite: text }));
      else fail(t('friends.scan_none', 'No invite was seen. Paste it instead.'));
    } catch (e) {
      fail(e);
    }
  });
  on('[data-friends-match]', (b) => run(() => api.post(`${BASE}/waiting/${b.dataset.friendsMatch}`, { match: true })));
  on('[data-friends-nomatch]', (b) =>
    run(() => api.post(`${BASE}/waiting/${b.dataset.friendsNomatch}`, { match: false }))
  );
  on('[data-friends-renew]', (b) => run(() => api.post(`${BASE}/friends/${b.dataset.friendsRenew}/renew`, {})));
  on('[data-friends-unpair]', (b) =>
    showDangerConfirm(
      t('friends.unpair', 'Unpair this box'),
      t(
        'friends.unpair_msg',
        'The two boxes stop talking to each other. The other box is told when it can be reached.'
      ),
      () => run(() => api.delete(`${BASE}/friends/${b.dataset.friendsUnpair}`))
    )
  );
  on('[data-friends-block]', (b) =>
    showDangerConfirm(
      t('friends.block', 'Block this box'),
      t(
        'friends.block_msg',
        'For a stolen or misbehaving box: it is unpaired at once without being told, and its key can never pair with this box again.'
      ),
      () => run(() => api.post(`${BASE}/friends/${b.dataset.friendsBlock}/block`, {}))
    )
  );
  if (st.enabled) await import('./friends-folders.js').then((m) => m.renderFolders(mount, fail)).catch(fail); // F6
  if (st.enabled) await renderTunnels(mount, fail);
  if (st.enabled) await import('./friends-backup.js').then((m) => m.renderBackups(mount, fail)).catch(fail); // F4
  if (st.enabled)
    await import('./friends-restore.js') // F5: the friend backup code, restoring from a friend's box
      .then((m) => m.renderRestore(restoreRoot(mount), { ask: askPassword, redraw: again }))
      .catch(fail);
  mount.querySelectorAll('[data-friends-grant]').forEach((box) =>
    box.addEventListener('change', async () => {
      const id = /** @type {HTMLElement} */ (box).dataset.friend || '';
      const grants = [...mount.querySelectorAll(`[data-friends-grant][data-friend="${id}"]`)]
        .filter((c) => /** @type {HTMLInputElement} */ (c).checked)
        .map((c) => /** @type {HTMLElement} */ (c).dataset.friendsGrant);
      const had = (st.friends || []).find((f) => f.id === id)?.grants || [];
      const more = grants.some((g) => !had.includes(g));
      const pw = more ? await askPassword(t('friends.more_title', 'Allow more to this box')) : '';
      if (pw === null) return again();
      return run(() => api.put(`${BASE}/friends/${id}/trust`, { grants, current_password: pw }));
    })
  );
  return st;
}
