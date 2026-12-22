/**
 * The friend backup code and restoring from a friend's box (Friends' Kiboto F5, ADR 0028), on Away from
 * home under the page's two columns while Friends' Kiboto is on (#friends-restore): making the code (a superadmin's password; shown once, to print or
 * write down, then "I wrote it down"), where it is set up; for a friend whose backup is kept here, a restore
 * invite when their box is lost; and on a new box, pairing with a restore invite, typing the code, then
 * bringing back the whole box (the existing whole-box restore, which asks the restore permit's password)
 * or some folders (into a new folder by default, or back where they were without replacing a file). Its
 * words are a part of their own (locale-parts.mjs "fedcode").
 */
import { api } from '../api.js';
import { formatDate, formatDateTime } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { showDangerConfirm, showToast } from '../toast.js';

await loadTexts('fedcode');

const BASE = '/api/federation';

function warn(text) {
  return html`<div class="fedbk-warn" role="status">${text}</div>`;
}

/** The code's part: make it, whether it is written down, where it is set up. '' while there is nothing to make it for. */
export function codeHtml(code) {
  if (!code || (!code.made && !code.can_make)) return '';
  const lines = [];
  if (!code.made)
    lines.push(
      html`<div class="ddns-actions"><button type="button" class="btn-pill-toggle is-primary" data-fedcode-make>${t(
        'fedcode.make',
        'Make the friend backup code…'
      )}</button></div>`
    );
  else {
    lines.push(
      code.written
        ? html`<div class="nsv-xs-muted">${t('fedcode.made_on', 'Made {when} and written down.', {
            when: formatDate((code.made_at || 0) * 1000),
          })}</div>`
        : warn(
            t(
              'fedcode.not_written',
              "The code is not written down yet. Without it, a backup on a friend's box can't be brought back on a new box."
            )
          )
    );
    for (const f of code.friends || [])
      lines.push(
        html`<div class="nsv-xs-muted">${
          f.ready
            ? t('fedcode.ready', 'Set up at {box}.', { box: f.name })
            : t('fedcode.not_ready', 'Not set up at {box} yet: tried again every hour.', { box: f.name })
        }</div>`
      );
    lines.push(
      html`<div class="ddns-actions"><button type="button" class="btn-pill-toggle is-small" data-fedcode-renew>${t(
        'fedcode.renew',
        'Make a new code…'
      )}</button></div>`
    );
  }
  return html`<div class="fedbk-sub">${t('fedcode.title', 'Friend backup code')}</div>
    <div class="nsv-xs-muted-2">${t(
      'fedcode.desc',
      "If this box is lost, this code and a friend's help bring back its backups on friends' boxes on a new box. It is shown once: print it or write it down, and keep it away from this box."
    )}</div>
    ${lines}
    <div data-fedcode-panel="made" hidden></div>`;
}

/** The code, shown this once, with the sheet's other lines. */
export function madeHtml(made) {
  const friends = (made.friends || []).map(
    (f) =>
      html`<div class="nsv-xs-muted">${t('fedcode.kept_on', 'Kept on {box} ({fp})', { box: f.name, fp: f.fingerprint })}</div>`
  );
  return html`<div class="nsv-col-box fedcode-made">
    <div class="nsv-fs13-bold-strong">${t('fedcode.made_title', 'Your friend backup code')}</div>
    <div class="fedbk-warn" role="status">${t(
      'fedcode.made_once',
      'Print it or write it down now: it is not shown again.'
    )}</div>
    <div class="away-addr"><code class="fedcode-code" data-fedcode-text>${made.code}</code></div>
    <div class="nsv-xs-muted">${t('fedcode.this_box', 'This box: {box} ({fp})', { box: made.box, fp: made.fingerprint })}</div>
    ${friends}
    <div class="nsv-xs-muted-2">${t(
      'fedcode.how',
      "To restore: on a new Kiboto, turn on Friends' Kiboto, ask your friend for a restore invite, then type this code."
    )}</div>
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle" data-fedcode-print>${t('fedcode.print', 'Print')}</button>
      <button type="button" class="btn-pill-toggle is-primary" data-fedcode-written>${t('fedcode.written', 'I wrote it down')}</button>
    </div>
  </div>`;
}

/** The printed sheet (a page of its own): the code, this box, the friends' boxes and what to do. */
export function sheetHtml(made) {
  const e = escapeHtml;
  const friends = (made.friends || []).map((f) => `<li>${e(f.name)} <small>${e(f.fingerprint)}</small></li>`).join('');
  return `<html><head><meta charset="utf-8"><title>${e(t('fedcode.made_title', 'Your friend backup code'))}</title>
<style>body{font:14px/1.5 sans-serif;margin:2cm}code{font:22px/1.6 monospace;letter-spacing:1px;word-break:break-all}small{opacity:.7}</style></head>
<body><h1>${e(t('fedcode.made_title', 'Your friend backup code'))}</h1><p><code>${e(made.code)}</code></p>
<p>${e(t('fedcode.this_box', 'This box: {box} ({fp})', { box: made.box, fp: made.fingerprint }))}</p>
<p>${e(t('fedcode.sheet_friends', 'Your backups are kept on:'))}</p><ul>${friends}</ul>
<p>${e(t('fedcode.how', "To restore: on a new Kiboto, turn on Friends' Kiboto, ask your friend for a restore invite, then type this code."))}</p>
<p>${e(t('fedcode.sheet_keep', "Keep this sheet away from the box. Anyone with it and a friend's help could open these backups."))}</p>
<p><small>${e(formatDateTime(Date.now()))}</small></p></body></html>`;
}

/** Prints the sheet from a frame of its own, then takes the frame away again. */
export function printSheet(made, doc = document) {
  const frame = doc.createElement('iframe');
  frame.className = 'fedcode-print';
  frame.setAttribute('aria-hidden', 'true');
  frame.srcdoc = sheetHtml(made);
  frame.addEventListener('load', () => {
    try {
      frame.contentWindow?.print();
    } finally {
      setTimeout(() => frame.remove(), 60_000);
    }
  });
  doc.body.appendChild(frame);
  return frame;
}

/** For each friend whose backup is kept here: a restore invite for when their box is lost. */
export function hostHtml(given) {
  const rows = Object.entries(given || {});
  if (!rows.length) return '';
  return html`<div class="fedbk-sub">${t('fedcode.host_title', "When a friend's box is lost")}</div>
    ${rows.map(([peer, g]) =>
      g.code
        ? html`<div class="nsv-row-3 fedbk-head fedcode-row"><span class="nsv-xs-muted">${t(
            'fedcode.host_code',
            '{box} set up a friend backup code here.',
            { box: g.name }
          )}</span><button type="button" class="btn-pill-toggle is-small" data-fedcode-invite="${peer}">${t(
            'fedcode.invite',
            'Make a restore invite…'
          )}</button></div><div data-fedcode-panel="inv-${peer}" hidden></div>`
        : html`<div class="nsv-xs-muted">${t('fedcode.host_none', '{box} has no friend backup code here yet.', {
            box: g.name,
          })}</div>`
    )}`;
}

/** The restore invite to send privately to the friend whose box was lost. */
export function inviteHtml(made) {
  return html`<div class="nsv-col-box">
    <div class="nsv-xs-muted-2">${t(
      'fedcode.invite_help',
      "Send it to {box}'s owner privately. It works once, until {when}, and only with their friend backup code. Then call them to compare the check numbers.",
      { box: made.for, when: formatDateTime(made.expires * 1000) }
    )}</div>
    <textarea class="tz-select-input" rows="3" readonly aria-label="${t('fedcode.invite_label', 'Restore invite')}" data-fedcode-invitetext>${made.invite}</textarea>
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle" data-fedcode-copy>${t('fedcode.copy', 'Copy')}</button></div>
  </div>`;
}

/** On a new box: pair with a restore invite, type the code, then bring back what was found. */
export function restoreHtml(st) {
  const waiting = (st.waiting || []).map(
    (w) => html`<div class="nsv-col-box" data-fedcode-waiting="${w.peer}">
      <div class="nsv-fs13-bold-strong">${t('fedcode.paired', 'Paired with {box} to restore', { box: w.name })}</div>
      ${w.both ? '' : html`<div class="nsv-xs-muted">${t('fedcode.wait_both', 'Waiting for {box} to confirm the check numbers.', { box: w.name })}</div>`}
      <label class="ddns-field">${t('fedcode.code_label', 'Friend backup code')}<input type="text" class="tz-select-input fedcode-input" data-fedcode-code="${w.peer}" autocomplete="off" spellcheck="false" autocapitalize="characters" maxlength="80"></label>
      <div class="ddns-actions"><button type="button" class="btn-pill-toggle is-primary" data-fedcode-claim="${w.peer}">${t('fedcode.claim', 'Open the backup')}</button></div>
    </div>`
  );
  const found = (st.found || []).map(
    (f) => html`<div class="nsv-col-box" data-fedcode-found="${f.peer}">
      <div class="nsv-fs13-bold-strong">${t('fedcode.found', 'Your backup on {box} is connected', { box: f.name })}</div>
      <div class="nsv-xs-muted-2">${t(
        'fedcode.found_help',
        'Bring back the whole box (the settings first: Kiboto restarts, then the files), or only some folders.'
      )}</div>
      <div class="ddns-actions">
        <button type="button" class="btn-pill-toggle is-primary" data-fedcode-whole="${f.repo}">${t('fedcode.whole', 'Bring back the whole box…')}</button>
        <button type="button" class="btn-pill-toggle" data-fedcode-folders="${f.peer}">${t('fedcode.folders', 'Bring back folders…')}</button>
      </div>
      <div data-fedcode-panel="f-${f.peer}" hidden></div>
    </div>`
  );
  return html`<div class="fedbk-sub">${t('fedcode.restore_title', "Restore from a friend's box")}</div>
    <div class="nsv-xs-muted-2">${t(
      'fedcode.restore_help',
      'Lost your box? Ask the friend who keeps your backup for a restore invite, paste it here, compare the check numbers on a call, then type your friend backup code.'
    )}</div>
    ${waiting}${found}
    <label class="nsv-xs-muted" for="fedcode-paste">${t('fedcode.paste', 'Restore invite:')}</label>
    <textarea id="fedcode-paste" class="tz-select-input" rows="2" spellcheck="false" autocomplete="off"></textarea>
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle" data-fedcode-join>${t('fedcode.join', 'Pair to restore')}</button></div>`;
}

/** Picking a version, its folders and where they go. */
export function foldersHtml(got, pick = 0) {
  const versions = got.versions || [];
  if (!versions.length)
    return html`<div class="nsv-xs-muted">${t('fedcode.no_versions', 'This backup has no versions yet.')}</div>`;
  const v = versions[Math.min(pick, versions.length - 1)];
  const shares = got.shares || [];
  return html`<div class="fedbk-checks">
    <label class="ddns-field">${t('fedcode.version', 'Backed up on')}<select class="tz-select-input" data-fedcode-field="snap">${versions.map(
      (x, i) => html`<option value="${i}"${i === pick ? html` selected` : ''}>${formatDateTime(x.time)}</option>`
    )}</select></label>
    <div class="fedbk-legend">${t('fedcode.which', 'Folders')}</div>
    ${(v.paths || []).map(
      (p) => html`<label class="fedbk-check"><input type="checkbox" data-fedcode-path="${p}" checked> ${p}</label>`
    )}
    <div class="fedbk-legend">${t('fedcode.where', 'Where they go')}</div>
    <label class="fedbk-check"><input type="radio" name="fedcode-place" value="new" checked> ${t(
      'fedcode.place_new',
      'Into a new folder (nothing is replaced)'
    )}</label>
    ${
      shares.length
        ? html`<label class="ddns-field">${t('fedcode.into', 'Inside the shared folder')}<select class="tz-select-input" data-fedcode-field="into">${shares.map(
            (s) => html`<option value="${s.path}">${s.name}</option>`
          )}</select></label>`
        : html`<div class="nsv-xs-muted">${t('fedcode.no_shares', 'Make a shared folder first, to restore into.')}</div>`
    }
    <label class="fedbk-check"><input type="radio" name="fedcode-place" value="back"> ${t(
      'fedcode.place_back',
      'Back where they were (only missing files)'
    )}</label>
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle is-primary" data-fedcode-go>${t('fedcode.go', 'Bring back')}</button></div>
  </div>`;
}

/** What the folder form says. */
export function pickValues(el, got) {
  const pick = Number(
    /** @type {HTMLSelectElement | null} */ (el.querySelector('[data-fedcode-field="snap"]'))?.value || 0
  );
  const v = (got.versions || [])[pick] || {};
  return {
    snapshot: v.full_id || v.id || '',
    folders: [...el.querySelectorAll('[data-fedcode-path]')]
      .filter((c) => /** @type {HTMLInputElement} */ (c).checked)
      .map((c) => /** @type {HTMLElement} */ (c).dataset.fedcodePath || ''),
    place:
      /** @type {HTMLInputElement | null} */ (el.querySelector('input[name="fedcode-place"]:checked'))?.value || 'new',
    into: /** @type {HTMLSelectElement | null} */ (el.querySelector('[data-fedcode-field="into"]'))?.value || '',
  };
}

/**
 * Draws the section into the card's #friends-restore and wires its buttons. `ask` asks for the superadmin's
 * password; `redraw` draws the whole card again (a restore pairing's check numbers show with its others).
 */
export async function renderRestore(mount, { fail = null, ask = async (_title) => null, redraw = null } = {}) {
  const box = /** @type {HTMLElement | null} */ (mount.querySelector('#friends-restore'));
  if (!box) return null;
  let st;
  try {
    st = await api.get(`${BASE}/restore`);
  } catch {
    box.hidden = true;
    return null;
  }
  if (!st.on) {
    box.hidden = true;
    return st;
  }
  // Two cards side by side on a wide page (the code; a friend's lost box and restoring here), one column on
  // narrower ones; on a phone the cards lose their edges and the boxes inside them are the cards.
  const code = codeHtml(st.code);
  const right = html`<div class="nsv-col-box fedcode-card">${hostHtml(st.given)}${restoreHtml(st)}</div>`;
  box.innerHTML = html`<div class="ddns-error fedcode-error" role="alert" data-fedcode-error hidden></div>${
    code ? html`<div class="nsv-col-box fedcode-card">${code}</div>` : ''
  }${right}`;
  box.classList.toggle('is-two', !!code);
  box.hidden = false;
  const own = (e) => {
    const el = /** @type {HTMLElement | null} */ (box.querySelector('[data-fedcode-error]'));
    if (!el) return;
    el.textContent = e instanceof Error ? e.message : String(e);
    el.hidden = false;
  };
  const shown = fail || own;
  const again = () => renderRestore(mount, { fail, ask, redraw });
  const run = async (fn, done = '', whole = false) => {
    try {
      await fn();
      if (done) showToast(done, 'success');
      await (whole && redraw ? redraw() : again());
    } catch (e) {
      shown(e);
    }
  };
  const panel = (key, body) => {
    const el = /** @type {HTMLElement | null} */ (box.querySelector(`[data-fedcode-panel="${key}"]`));
    if (!el) return null;
    el.innerHTML = body;
    el.hidden = false;
    return el;
  };
  const on = (sel, fn) =>
    box
      .querySelectorAll(sel)
      .forEach((b) => b.addEventListener('click', (e) => fn(/** @type {HTMLElement} */ (e.currentTarget))));
  const make = async () => {
    const pw = await ask(t('fedcode.title', 'Friend backup code'));
    if (pw === null) return;
    try {
      const made = await api.post(`${BASE}/code`, { current_password: pw });
      const el = panel('made', madeHtml(made));
      el?.querySelector('[data-fedcode-print]')?.addEventListener('click', () => printSheet(made));
      el?.querySelector('[data-fedcode-written]')?.addEventListener('click', () =>
        run(() => api.post(`${BASE}/code/written`, {}), t('fedcode.thanks', 'Thank you. Keep it safe.'))
      );
    } catch (e) {
      shown(e);
    }
  };
  on('[data-fedcode-make]', make);
  on('[data-fedcode-renew]', () =>
    showDangerConfirm(
      t('fedcode.renew', 'Make a new code…'),
      t(
        'fedcode.renew_msg',
        "The code you have now stops working once the new one is set up at each friend's box. Print or write down the new one."
      ),
      make
    )
  );
  on('[data-fedcode-invite]', async (b) => {
    const peer = b.dataset.fedcodeInvite || '';
    const pw = await ask(t('fedcode.invite', 'Make a restore invite…'));
    if (pw === null) return;
    try {
      const made = await api.post(`${BASE}/restore/invites/${peer}`, { current_password: pw });
      const el = panel(`inv-${peer}`, inviteHtml(made));
      el?.querySelector('[data-fedcode-copy]')?.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(made.invite);
          showToast(t('fedcode.copied', 'Invite copied.'), 'success');
        } catch {
          /** @type {HTMLTextAreaElement | null} */ (el.querySelector('[data-fedcode-invitetext]'))?.select();
        }
      });
    } catch (e) {
      shown(e);
    }
  });
  on('[data-fedcode-join]', () => {
    const text = /** @type {HTMLTextAreaElement | null} */ (box.querySelector('#fedcode-paste'))?.value.trim() || '';
    if (text) run(() => api.post(`${BASE}/restore/join`, { invite: text }), '', true);
  });
  on('[data-fedcode-claim]', (b) => {
    const peer = b.dataset.fedcodeClaim || '';
    const code =
      /** @type {HTMLInputElement | null} */ (box.querySelector(`[data-fedcode-code="${peer}"]`))?.value || '';
    if (code.trim())
      run(
        () => api.post(`${BASE}/restore/${peer}/claim`, { code: code.trim() }),
        t('fedcode.opened', 'Your backup is connected.'),
        true
      );
  });
  on('[data-fedcode-whole]', async (b) => {
    const { openRestoreBox } = await import('./restore-box.js');
    await openRestoreBox(b.dataset.fedcodeWhole || '');
  });
  on('[data-fedcode-folders]', async (b) => {
    const peer = b.dataset.fedcodeFolders || '';
    try {
      const got = await api.get(`${BASE}/restore/${peer}`);
      const draw = (pick) => {
        const el = panel(`f-${peer}`, foldersHtml(got, pick));
        el?.querySelector('[data-fedcode-field="snap"]')?.addEventListener('change', (e) =>
          draw(Number(/** @type {HTMLSelectElement} */ (e.currentTarget).value))
        );
        el?.querySelector('[data-fedcode-go]')?.addEventListener('click', () => {
          const v = pickValues(el, got);
          const go = () =>
            run(
              () => api.post(`${BASE}/restore/${peer}/files`, v),
              t('fedcode.started', 'Bringing the folders back: see Jobs.')
            );
          if (v.place !== 'back') return go();
          return showDangerConfirm(
            t('fedcode.place_back', 'Back where they were (only missing files)'),
            t(
              'fedcode.back_msg',
              'The folders come back where they were on this box. Files already there stay as they are; only missing ones come back.'
            ),
            go
          );
        });
      };
      draw(0);
    } catch (e) {
      shown(e);
    }
  });
  return st;
}
