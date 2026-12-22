/**
 * Friends' backups (Friends' Kiboto F4, ADR 0028), inside the Friends' Kiboto card on Away from home:
 * the space this box gives friends' boxes for their encrypted backups (size, pool, hours, speed, pause,
 * put back, a first copy taken in from a disk, a kept copy out to a disk, stop), and this box's own
 * backups on friends' boxes (folders, hours, speed, first copy on a disk, back up now, tidy now, stop),
 * with what needs a look in the warning colour. Its words are a part of their own (locale-parts.mjs
 * "fedbk").
 */
import { api } from '../api.js';
import { formatBytes, formatDate, formatDateTime, hourLabel } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showDangerConfirm, showToast } from '../toast.js';

await loadTexts('fedbk');

const BASE = '/api/federation/backups';
const GB = 1024 ** 3;
const HOURS = Array.from({ length: 24 }, (_, h) => h);

/** "01:00 to 06:00", or "any time". */
export function hoursText(w) {
  if (!w) return t('fedbk.any_time', 'any time');
  return t('fedbk.hours', '{from} to {to}', { from: hourLabel(w.from), to: hourLabel(w.to) });
}

/** "at most 50 Mbit/s", or "no speed limit". */
export function speedText(mbit) {
  return mbit ? t('fedbk.mbit', 'at most {n} Mbit/s', { n: mbit }) : t('fedbk.no_limit', 'no speed limit');
}

/** The share of the space used, 0–100. */
export function usedPct(used, quota) {
  return quota ? Math.min(100, Math.round((used * 100) / quota)) : 0;
}

/** One line on what needs a look, for a backup on a friend's box. */
export function alertText(kind, box, until) {
  if (kind === 'no_backup') return t('fedbk.a_no_backup', 'No backup reached {box} in 3 days.', { box });
  if (kind === 'away') return t('fedbk.a_away', '{box} has not answered for 7 days. Your backups there wait.', { box });
  if (kind === 'check_failed') return t('fedbk.a_check', 'The weekly check of your backup on {box} failed.', { box });
  if (kind === 'rollback')
    return t('fedbk.a_rollback', 'The newest version this box sent to {box} is not there any more.', { box });
  if (kind === 'space') return t('fedbk.a_space', 'Your backup on {box} uses most of the space it was given.', { box });
  return t('fedbk.a_ended', '{box} keeps your backup until {until}, then deletes it.', { box, until });
}

function bar(used, quota) {
  const pct = usedPct(used, quota);
  return html`<progress class="fedbk-bar${pct >= 80 ? ' is-warn' : ''}" max="100" value="${pct}" aria-label="${t(
    'fedbk.used_label',
    '{pct} % of the space used',
    { pct }
  )}"></progress>`;
}

function hourSelect(name, value, label) {
  return html`<label class="ddns-field">${label}<select class="tz-select-input" data-fedbk-field="${name}">${HOURS.map(
    (h) => html`<option value="${h}"${h === value ? html` selected` : ''}>${hourLabel(h)}</option>`
  )}</select></label>`;
}

function warn(text) {
  return html`<div class="fedbk-warn" role="status">${text}</div>`;
}

/** The space given to one friend's box. */
export function givenHtml(g) {
  const used = html`<div class="nsv-row-3 fedbk-head"><div class="nsv-fs13-bold-strong">${t(
    'fedbk.given_title',
    '{box} keeps its backups here',
    { box: g.name }
  )}</div><span class="nsv-xs-muted">${t('fedbk.used', '{used} of {quota}', {
    used: formatBytes(g.used),
    quota: formatBytes(g.quota),
  })}</span></div>`;
  const lines = [
    html`<div class="nsv-xs-muted-2">${t(
      'fedbk.given_where',
      "On pool {pool}, folder {folder}. Encrypted on {box}'s box: this box can't read it.",
      { pool: g.pool, folder: g.folder, box: g.name }
    )}</div>`,
    html`<div class="nsv-xs-muted">${t('fedbk.taken_in', 'Taken in {hours}, {speed}.', {
      hours: hoursText(g.window),
      speed: speedText(g.mbit),
    })}</div>`,
  ];
  if (g.last_tidy)
    lines.push(
      html`<div class="nsv-xs-muted">${t('fedbk.last_tidy', 'Last tidied {when}.', { when: formatDate(g.last_tidy * 1000) })}</div>`
    );
  if (g.paused) lines.push(warn(t('fedbk.paused', 'Paused: nothing reaches this space until you resume it.')));
  if (g.locked) lines.push(warn(t('fedbk.locked', 'Blocked: nothing opens this backup.')));
  if (g.ends_at)
    lines.push(
      warn(
        t('fedbk.kept_until', 'No new backups. Kept until {when}, then deleted.', {
          when: formatDate(g.ends_at * 1000),
        })
      )
    );
  if (g.copying)
    lines.push(html`<div class="nsv-xs-muted">${t('fedbk.copying', 'A copy is running: see Jobs.')}</div>`);
  if (g.quota && usedPct(g.used, g.quota) >= 80) lines.push(warn(t('fedbk.nearly_full', 'This space is nearly full.')));
  const p = g.peer;
  const actions = g.ends_at
    ? html`<button type="button" class="btn-pill-toggle is-small" data-fedbk-copyout="${p}">${t('fedbk.copy_out', 'Copy to a disk…')}</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-fedbk-delete="${p}">${t('fedbk.delete_now', 'Delete now…')}</button>`
    : html`<button type="button" class="btn-pill-toggle is-small" data-fedbk-change="${p}">${t('fedbk.change', 'Change…')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-fedbk-pause="${p}" data-on="${g.paused ? '0' : '1'}">${
        g.paused ? t('fedbk.resume', 'Resume') : t('fedbk.pause', 'Pause')
      }</button>
      ${g.snapshots ? html`<button type="button" class="btn-pill-toggle is-small" data-fedbk-putback="${p}">${t('fedbk.put_back', 'Put back as it was…')}</button>` : ''}
      ${g.seeded_at ? '' : html`<button type="button" class="btn-pill-toggle is-small" data-fedbk-takein="${p}">${t('fedbk.take_in', 'Take in a disk…')}</button>`}
      <button type="button" class="btn-pill-toggle is-small is-danger" data-fedbk-end="${p}">${t('fedbk.end', 'Stop giving space…')}</button>`;
  return html`<div class="nsv-col-box" data-fedbk-given="${p}">${used}${bar(g.used, g.quota)}${lines}
    <div class="ddns-actions">${actions}</div><div data-fedbk-panel="${p}" hidden></div></div>`;
}

/** The form that gives a friend's box space, or changes what it was given. */
export function giveFormHtml(friend, pools, g = null) {
  const w = g?.window || { from: 1, to: 6 };
  const poolField = g
    ? ''
    : html`<label class="ddns-field">${t('fedbk.pool', 'On pool')}<select class="tz-select-input" data-fedbk-field="pool">${pools.map(
        (p) =>
          html`<option value="${p.id}">${t('fedbk.pool_free', '{name} · {free} free', {
            name: p.name,
            free: formatBytes(p.free_bytes),
          })}</option>`
      )}</select></label>`;
  return html`<div class="ddns-form" data-fedbk-giveform="${friend.id}">
    <div class="nsv-xs-muted-2">${t(
      'fedbk.give_help',
      '{box} keeps its encrypted backups in a folder of its own here. You set the size, the hours and the speed.',
      { box: friend.name }
    )}</div>
    <div class="fedbk-row">
      <label class="ddns-field">${t('fedbk.size', 'Size (GB)')}<input class="tz-select-input" type="number" min="1" inputmode="numeric" data-fedbk-field="gb" value="${g ? Math.round(g.quota / GB) : 500}"></label>
      ${poolField}
    </div>
    <div class="fedbk-row">
      ${hourSelect('from', w.from, t('fedbk.accept_from', 'Accept between'))}
      ${hourSelect('to', w.to, t('fedbk.and', 'and'))}
      <label class="ddns-field">${t('fedbk.speed', 'At most (Mbit/s, 0: no limit)')}<input class="tz-select-input" type="number" min="0" inputmode="numeric" data-fedbk-field="mbit" value="${g ? g.mbit : 0}"></label>
    </div>
    <label class="fedbk-check"><input type="checkbox" data-fedbk-field="untidy"${g?.untidy_ok ? html` checked` : ''}> ${t(
      'fedbk.untidy',
      'Allow tidying without a snapshot'
    )}</label>
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle is-primary" data-fedbk-give="${friend.id}">${
      g ? t('fedbk.save', 'Save') : t('fedbk.give', 'Give space')
    }</button></div>
  </div>`;
}

/** This box's backup on one friend's box. */
export function toHtml(b) {
  const terms = b.terms || {};
  const box = b.name;
  const lines = [];
  if (b.seeding)
    lines.push(
      html`<div class="nsv-xs-muted-2">${t(
        'fedbk.seeding',
        'The first copy goes to the disk at {folder}. Take the disk to {box}; once it is taken in there, the backup moves there by itself.',
        { folder: b.seed_folder, box }
      )}</div>`
    );
  else if (b.last_backup)
    lines.push(
      html`<div class="nsv-xs-muted-2">${t(
        'fedbk.last_backup',
        'Last backup {when}. Encrypted here with this box’s key.',
        {
          when: formatDateTime(b.last_backup * 1000),
        }
      )}</div>`
    );
  else lines.push(html`<div class="nsv-xs-muted-2">${t('fedbk.no_backup_yet', 'No backup yet.')}</div>`);
  lines.push(
    html`<div class="nsv-xs-muted">${t(
      'fedbk.runs',
      'Runs {hours}, {speed} ({box} takes {their_hours}, {their_speed}).',
      {
        hours: hoursText(b.runs_window),
        speed: speedText(b.runs_mbit),
        box,
        their_hours: hoursText(terms.window),
        their_speed: speedText(terms.mbit),
      }
    )}</div>`
  );
  if (b.checked_at)
    lines.push(
      html`<div class="nsv-xs-muted">${t('fedbk.checked', 'Checked {when} (2 % read back).', {
        when: formatDate(b.checked_at * 1000),
      })}</div>`
    );
  const until = b.ended_until ? formatDate(b.ended_until * 1000) : '';
  (b.alerts || []).forEach((k) => lines.push(warn(alertText(k, box, until))));
  if (b.last_result && b.last_result.startsWith('failed')) lines.push(warn(b.last_result));
  const p = b.peer;
  const actions = b.ended_until
    ? ''
    : html`<button type="button" class="btn-pill-toggle is-small is-primary" data-fedbk-now="${p}"${b.running ? html` disabled` : ''}>${
        b.running ? t('fedbk.running', 'Backing up…') : t('fedbk.now', 'Back up now')
      }</button>
      ${b.seeding ? html`<button type="button" class="btn-pill-toggle is-small" data-fedbk-seeded="${p}">${t('fedbk.seeded', 'It was taken in')}</button>` : html`<button type="button" class="btn-pill-toggle is-small" data-fedbk-tidy="${p}">${t('fedbk.tidy', 'Tidy now')}</button>`}
      <button type="button" class="btn-pill-toggle is-small" data-fedbk-edit="${p}">${t('fedbk.change', 'Change…')}</button>`;
  return html`<div class="nsv-col-box" data-fedbk-to="${p}">
    <div class="nsv-row-3 fedbk-head"><div class="nsv-fs13-bold-strong">${t('fedbk.to_title', 'Your backup on {box}', { box })}</div>${
      terms.quota
        ? html`<span class="nsv-xs-muted">${t('fedbk.used', '{used} of {quota}', {
            used: formatBytes(terms.used || 0),
            quota: formatBytes(terms.quota),
          })}</span>`
        : ''
    }</div>
    ${terms.quota ? bar(terms.used || 0, terms.quota) : ''}${lines}
    <div class="ddns-actions">${actions}<button type="button" class="btn-pill-toggle is-small is-danger" data-fedbk-stop="${p}">${t(
      'fedbk.stop',
      'Stop backing up…'
    )}</button></div><div data-fedbk-panel="to-${p}" hidden></div></div>`;
}

/** The form that starts (or changes) this box's backup on a friend's box. */
export function startFormHtml(friend, shares, disks, b = null) {
  const w = b?.window || { from: 1, to: 6 };
  const picked = new Set(b?.paths || []);
  const first = b
    ? ''
    : html`<label class="ddns-field">${t('fedbk.first', 'First copy')}<select class="tz-select-input" data-fedbk-field="seed">
        <option value="">${t('fedbk.first_net', 'Over the internet')}</option>
        ${disks.map((d) => html`<option value="${d.path}">${t('fedbk.first_disk', 'On the USB disk {name}', { name: d.name })}</option>`)}
      </select></label>`;
  return html`<div class="ddns-form" data-fedbk-startform="${friend.id}">
    <div class="nsv-xs-muted-2">${t(
      'fedbk.start_help',
      "restic encrypts here with this box's key: {box} can't read it. Keep the recovery kit: it holds the key.",
      { box: friend.name }
    )}</div>
    <div class="fedbk-checks" role="group" aria-labelledby="fedbk-folders-${friend.id}"><div class="fedbk-legend" id="fedbk-folders-${friend.id}">${t('fedbk.folders', 'Folders to back up')}</div>${shares.map(
      (s) =>
        html`<label class="fedbk-check"><input type="checkbox" data-fedbk-path="${s.path}"${picked.has(s.path) ? html` checked` : ''}> ${s.name}</label>`
    )}<label class="fedbk-check"><input type="checkbox" data-fedbk-field="apps"${b?.apps ? html` checked` : ''}> ${t(
      'fedbk.apps',
      'Apps and their data'
    )}</label></div>
    <div class="fedbk-row">
      ${hourSelect('from', w.from, t('fedbk.run_from', 'Run between'))}
      ${hourSelect('to', w.to, t('fedbk.and', 'and'))}
      <label class="ddns-field">${t('fedbk.speed', 'At most (Mbit/s, 0: no limit)')}<input class="tz-select-input" type="number" min="0" inputmode="numeric" data-fedbk-field="mbit" value="${b ? b.mbit : 0}"></label>
    </div>
    ${first}
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle is-primary" data-fedbk-start="${friend.id}">${
      b ? t('fedbk.save', 'Save') : t('fedbk.start', 'Start backing up')
    }</button></div>
  </div>`;
}

/** The section's body for the status the server gave. */
export function sectionHtml(st) {
  const friends = st.friends || [];
  const givenTo = new Set((st.given || []).map((g) => g.peer));
  const backedTo = new Set((st.to || []).map((b) => b.peer));
  const canGive = friends.filter((f) => f.backups_here && !givenTo.has(f.id));
  const canStart = friends.filter((f) => !backedTo.has(f.id));
  return html`<div class="nsv-fs13-bold-strong">${t('fedbk.title', "Friends' backups")}</div>
    <div class="nsv-xs-muted-2">${t(
      'fedbk.desc',
      "Space you give friends' boxes, and your backups on theirs. Every backup is encrypted on the box it comes from."
    )}</div>
    <div class="fedbk-sub">${t('fedbk.giving', 'Space you give')}</div>
    ${
      (st.given || []).length
        ? st.given.map(givenHtml)
        : html`<div class="nsv-xs-muted">${t('fedbk.none_given', "No friend's box keeps its backups here.")}</div>`
    }
    ${
      canGive.length
        ? html`<div class="ddns-actions">${canGive.map(
            (f) =>
              html`<button type="button" class="btn-pill-toggle is-small" data-fedbk-offer="${f.id}">${t(
                'fedbk.offer',
                'Give {box} space…',
                { box: f.name }
              )}</button>`
          )}</div>`
        : ''
    }
    ${canGive.map((f) => html`<div data-fedbk-panel="give-${f.id}" hidden></div>`)}
    <div class="fedbk-sub">${t('fedbk.backing', "Your backups on friends' boxes")}</div>
    ${
      (st.to || []).length
        ? st.to.map(toHtml)
        : html`<div class="nsv-xs-muted">${t('fedbk.none_to', "This box keeps no backup on a friend's box yet.")}</div>`
    }
    ${
      canStart.length
        ? html`<div class="ddns-actions">${canStart.map(
            (f) =>
              html`<button type="button" class="btn-pill-toggle is-small" data-fedbk-begin="${f.id}">${t(
                'fedbk.begin',
                'Back up to {box}…',
                { box: f.name }
              )}</button>`
          )}</div>`
        : ''
    }
    ${canStart.map((f) => html`<div data-fedbk-panel="start-${f.id}" hidden></div>`)}`;
}

/** The values of a form, read from its fields. */
export function formValues(form) {
  const get = (name) => /** @type {HTMLInputElement | null} */ (form.querySelector(`[data-fedbk-field="${name}"]`));
  const num = (name) => Number(get(name)?.value || 0);
  return {
    gb: num('gb'),
    pool: get('pool')?.value || '',
    window: { from: num('from'), to: num('to') },
    mbit: num('mbit'),
    untidy_ok: !!get('untidy')?.checked,
    apps: !!get('apps')?.checked,
    seed_disk: get('seed')?.value || '',
    paths: [...form.querySelectorAll('[data-fedbk-path]')]
      .filter((c) => /** @type {HTMLInputElement} */ (c).checked)
      .map((c) => /** @type {HTMLElement} */ (c).dataset.fedbkPath || ''),
  };
}

async function folders() {
  const sh = await api.get('/api/storage/shares').catch(() => ({ shares: [] }));
  return (sh.shares || []).filter((s) => s.mountpoint).map((s) => ({ name: s.name, path: s.mountpoint }));
}

function diskPicker(disks, action) {
  if (!disks.length)
    return html`<div class="nsv-xs-muted">${t('fedbk.no_disk', 'Plug in a USB disk first (it shows under USB disks).')}</div>`;
  return html`<div class="fedbk-row"><label class="ddns-field">${t('fedbk.disk', 'USB disk')}<select class="tz-select-input" data-fedbk-field="disk">${disks.map(
    (d) => html`<option value="${d.path}">${d.name}</option>`
  )}</select></label><button type="button" class="btn-pill-toggle is-primary" data-fedbk-diskgo>${action}</button></div>`;
}

function snapPicker(snaps) {
  if (!snaps.length)
    return html`<div class="nsv-xs-muted">${t('fedbk.no_snaps', 'No snapshot of this backup is kept here.')}</div>`;
  return html`<div class="fedbk-row"><label class="ddns-field">${t('fedbk.as_on', 'As it was on')}<select class="tz-select-input" data-fedbk-field="snap">${snaps.map(
    (s) => html`<option value="${s.name}">${formatDateTime((s.at || 0) * 1000)}</option>`
  )}</select></label><button type="button" class="btn-pill-toggle is-primary is-danger" data-fedbk-snapgo>${t('fedbk.put_back_go', 'Put back')}</button></div>`;
}

/** Draws the section into the card's #friends-backup and wires its buttons. */
export async function renderBackups(mount, fail = (_e) => {}) {
  const box = /** @type {HTMLElement | null} */ (mount.querySelector('#friends-backup'));
  if (!box) return null;
  let st;
  try {
    st = await api.get(BASE);
  } catch {
    box.hidden = true;
    return null;
  }
  if (!st.on) {
    box.hidden = true;
    return st;
  }
  box.innerHTML = sectionHtml(st);
  box.hidden = false;
  const again = () => renderBackups(mount, fail);
  const run = async (fn, done = '') => {
    try {
      await fn();
      if (done) showToast(done, 'success');
      await again();
    } catch (e) {
      fail(e);
    }
  };
  const friend = (id) => (st.friends || []).find((f) => f.id === id) || { id, name: '' };
  const given = (id) => (st.given || []).find((g) => g.peer === id);
  const to = (id) => (st.to || []).find((b) => b.peer === id);
  const panel = (key, body) => {
    const el = /** @type {HTMLElement | null} */ (box.querySelector(`[data-fedbk-panel="${key}"]`));
    if (!el) return null;
    el.innerHTML = body;
    el.hidden = false;
    return el;
  };
  const on = (sel, fn) =>
    box
      .querySelectorAll(sel)
      .forEach((b) => b.addEventListener('click', (e) => fn(/** @type {HTMLElement} */ (e.currentTarget))));
  const giveForm = (id, g) => {
    const el = panel(g ? id : `give-${id}`, giveFormHtml(friend(id), st.pools || [], g));
    el?.querySelector('[data-fedbk-give]')?.addEventListener('click', () => {
      const v = formValues(el);
      run(() =>
        api.put(`${BASE}/given/${id}`, {
          gb: v.gb,
          pool: v.pool,
          window: v.window,
          mbit: v.mbit,
          untidy_ok: v.untidy_ok,
        })
      );
    });
  };
  const startForm = async (id, b) => {
    const el = panel(b ? `to-${id}` : `start-${id}`, startFormHtml(friend(id), await folders(), st.disks || [], b));
    el?.querySelector('[data-fedbk-start]')?.addEventListener('click', () => {
      const v = formValues(el);
      run(() =>
        api.put(`${BASE}/to/${id}`, {
          paths: v.paths,
          apps: v.apps,
          window: v.window,
          mbit: v.mbit,
          seed_disk: v.seed_disk,
        })
      );
    });
  };
  const diskAction = (id, key, label, path) => {
    const el = panel(key, diskPicker(st.disks || [], label));
    el?.querySelector('[data-fedbk-diskgo]')?.addEventListener('click', () => {
      const disk = /** @type {HTMLSelectElement | null} */ (el.querySelector('[data-fedbk-field="disk"]'))?.value || '';
      run(
        () => api.post(`${BASE}/given/${id}/${path}`, { path: disk }),
        t('fedbk.copy_started', 'The copy started: see Jobs.')
      );
    });
  };
  on('[data-fedbk-offer]', (b) => giveForm(b.dataset.fedbkOffer || '', null));
  on('[data-fedbk-change]', (b) => giveForm(b.dataset.fedbkChange || '', given(b.dataset.fedbkChange)));
  on('[data-fedbk-pause]', (b) =>
    run(() => api.post(`${BASE}/given/${b.dataset.fedbkPause}/pause`, { on: b.dataset.on === '1' }))
  );
  on('[data-fedbk-takein]', (b) =>
    diskAction(b.dataset.fedbkTakein || '', b.dataset.fedbkTakein, t('fedbk.take_in_go', 'Take it in'), 'take-in')
  );
  on('[data-fedbk-copyout]', (b) =>
    diskAction(b.dataset.fedbkCopyout || '', b.dataset.fedbkCopyout, t('fedbk.copy_go', 'Copy'), 'copy-out')
  );
  on('[data-fedbk-putback]', async (b) => {
    const id = b.dataset.fedbkPutback || '';
    try {
      const { snapshots } = await api.get(`${BASE}/given/${id}/snapshots`);
      const el = panel(id, snapPicker(snapshots || []));
      el?.querySelector('[data-fedbk-snapgo]')?.addEventListener('click', () => {
        const snapshot =
          /** @type {HTMLSelectElement | null} */ (el.querySelector('[data-fedbk-field="snap"]'))?.value || '';
        showDangerConfirm(
          t('fedbk.put_back', 'Put back as it was…'),
          t('fedbk.put_back_msg', "{box}'s backup goes back to that snapshot. What it sent since is gone here.", {
            box: friend(id).name,
          }),
          () =>
            run(
              () => api.post(`${BASE}/given/${id}/put-back`, { snapshot }),
              t('fedbk.put_back_started', 'Putting it back: see Jobs.')
            )
        );
      });
    } catch (e) {
      fail(e);
    }
  });
  on('[data-fedbk-end]', (b) =>
    showDangerConfirm(
      t('fedbk.end', 'Stop giving space…'),
      t(
        'fedbk.end_msg',
        "{box} can't add backups any more. What it keeps here stays 30 days, read only, then it is deleted.",
        {
          box: friend(b.dataset.fedbkEnd || '').name,
        }
      ),
      () => run(() => api.delete(`${BASE}/given/${b.dataset.fedbkEnd}`))
    )
  );
  on('[data-fedbk-delete]', (b) =>
    showDangerConfirm(
      t('fedbk.delete_now', 'Delete now…'),
      t('fedbk.delete_msg', "{box}'s backup is deleted from this box now. This can't be undone.", {
        box: friend(b.dataset.fedbkDelete || '').name,
      }),
      () => run(() => api.post(`${BASE}/given/${b.dataset.fedbkDelete}/delete`, {}))
    )
  );
  on('[data-fedbk-begin]', (b) => startForm(b.dataset.fedbkBegin || '', null));
  on('[data-fedbk-edit]', (b) => startForm(b.dataset.fedbkEdit || '', to(b.dataset.fedbkEdit)));
  on('[data-fedbk-now]', (b) =>
    run(() => api.post(`${BASE}/to/${b.dataset.fedbkNow}/now`, {}), t('fedbk.started', 'The backup started: see Jobs.'))
  );
  on('[data-fedbk-tidy]', (b) =>
    run(() => api.post(`${BASE}/to/${b.dataset.fedbkTidy}/tidy`, {}), t('fedbk.tidied', 'Old versions were dropped.'))
  );
  on('[data-fedbk-seeded]', (b) => run(() => api.post(`${BASE}/to/${b.dataset.fedbkSeeded}/seeded`, {})));
  on('[data-fedbk-stop]', (b) =>
    showDangerConfirm(
      t('fedbk.stop', 'Stop backing up…'),
      t(
        'fedbk.stop_msg',
        'No more backups go to {box}. What it keeps stays until its owner ends the space; the recovery kit still opens it.',
        {
          box: friend(b.dataset.fedbkStop || '').name,
        }
      ),
      () => run(() => api.delete(`${BASE}/to/${b.dataset.fedbkStop}`))
    )
  );
  return st;
}
