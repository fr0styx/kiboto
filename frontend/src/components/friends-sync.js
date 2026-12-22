/**
 * Keep a friend's folder in step here (Friends' Kiboto F7, ADR 0028), inside each friend's folder in the
 * Shared folders with friends section (friends-folders.js): where the copy lives here, how often, the most a
 * run may delete and its speed; the dry run first (what would be copied each way, deleted, and kept twice
 * under the friend's box's name), then Start; each run is a job in Jobs. Stopping the share, read only,
 * unpairing and blocking stop it and say why here. Its words are a part of their own ("fedsync").
 */
import { api } from '../api.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showDangerConfirm, showToast } from '../toast.js';

await loadTexts('fedsync');

const BASE = '/api/federation/folders/in';
const OFTEN = [1, 6, 24, 168];
const DELETES = [10, 25, 50];
const SPEEDS = [0, 1, 5, 10, 50];
const SHOWN_KEPT = 5;

function warn(text) {
  return html`<div class="fedbk-warn" role="status">${text}</div>`;
}

function muted(text) {
  return html`<div class="nsv-xs-muted-2">${text}</div>`;
}

/** "Photos › Holiday (cellar)": the folder here. */
export function placeText(s) {
  return s.sub ? `${s.target} › ${s.sub}` : String(s.target || '');
}

function oftenText(hours) {
  if (hours === 24) return t('fedsync.often_day', 'Once a day');
  if (hours === 168) return t('fedsync.often_week', 'Once a week');
  return t('fedsync.often', '{n, plural, one {Every hour} other {Every # hours}}', { n: hours });
}

/** Where it is kept in step and how often, in one line. */
export function syncLine(s) {
  const how =
    s.direction === 'pull'
      ? t('fedsync.place_pull', 'Copied one way into {place}', { place: placeText(s) })
      : t('fedsync.place_two', 'Kept in step both ways with {place}', { place: placeText(s) });
  return `${how} · ${oftenText(Number(s.every_hours) || 6)}`;
}

/** Why it stopped (the friend's box, unpairing, blocking): said in the card at once. */
export function stoppedText(s) {
  const v = { box: s.box, place: placeText(s) };
  if (s.stopped === 'read_only')
    return t(
      'fedsync.stop_read_only',
      'Stopped: {box} now shares this folder only to read. Set it up again to copy it one way.',
      v
    );
  if (s.stopped === 'unpaired')
    return t('fedsync.stop_unpaired', '{box} was unpaired, so this stopped. The copy in {place} stays here.', v);
  if (s.stopped === 'blocked')
    return t('fedsync.stop_blocked', '{box} was blocked, so this stopped. The copy in {place} stays here.', v);
  if (s.stopped === 'moved')
    return t(
      'fedsync.stop_moved',
      'Stopped: the folder {place} was moved, replaced or made a link. Set it up again.',
      v
    );
  return t('fedsync.stop_unshared', 'Stopped: {box} no longer shares this folder. The copy in {place} stays here.', v);
}

/** Where what a sync deletes or replaces here goes: the shared folder's Recycle Bin. */
export function binText() {
  return t('fedsync.bin_here', 'What it deletes or replaces here goes to the shared folder’s Recycle Bin.');
}

/** Why it waits now ("" when it doesn't). */
export function waitText(s) {
  if (s.waits === 'off') return t('fedsync.wait_off', "It waits while Friends' Kiboto is off.");
  if (s.waits === 'away')
    return t('fedsync.wait_away', 'It waits until {box} answers again; the copy here stays usable.', { box: s.box });
  return '';
}

/** What a dry run (or the last run) would do or did: counts, then the files kept twice. */
export function resultHtml(p, s) {
  const box = s.box;
  const lines = [];
  const count = (n, key, fallback) => {
    if (n) lines.push(html`<li>${t(key, fallback, { n, box })}</li>`);
  };
  count(p.to_local, 'fedsync.to_here', '{n, plural, one {# file to copy here} other {# files to copy here}}');
  count(p.to_remote, 'fedsync.to_there', '{n, plural, one {# file to send to {box}} other {# files to send to {box}}}');
  count(p.delete_local, 'fedsync.del_here', '{n, plural, one {# file to delete here} other {# files to delete here}}');
  count(
    p.delete_remote,
    'fedsync.del_there',
    '{n, plural, one {# file to delete on {box} (to its Recycle Bin)} other {# files to delete on {box} (to its Recycle Bin)}}'
  );
  if (!lines.length && p.ok)
    lines.push(html`<li>${t('fedsync.nothing', 'Nothing to copy or delete: both are the same.')}</li>`);
  const kept = (p.kept_both || []).slice(0, SHOWN_KEPT).map(
    (k) =>
      html`<li class="fedsync-kept">${t(
        'fedsync.kept_line',
        '{file} changed on both boxes: both are kept, {box}’s version as {copy}',
        {
          file: k.path,
          box,
          copy: k.copy,
        }
      )}</li>`
  );
  const more = Math.max(0, Number(p.conflicts || 0) - kept.length);
  if (more)
    kept.push(
      html`<li>${t('fedsync.kept_more', '{n, plural, one {and # more file} other {and # more files}} changed on both boxes', { n: more })}</li>`
    );
  const out = [html`<ul class="fedsync-list">${lines}${kept}</ul>`];
  if (p.first_run && s.direction !== 'pull' && p.ok)
    out.push(
      muted(
        t('fedsync.first', 'First run: a file with the same name and size on both boxes is taken as the same file.')
      )
    );
  if (p.too_many_deletes)
    out.push(
      warn(
        t(
          'fedsync.too_many',
          'More than {value}% of the files would be deleted, so it stops here. Check both folders, then run the dry run again.',
          {
            value: s.max_delete,
          }
        )
      )
    );
  else if (!p.ok && p.error) out.push(warn(t('fedsync.failed', 'It did not work: {error}', { error: p.error })));
  return out;
}

function lastHtml(s) {
  if (!s.last_run) return html``;
  const when = formatDateTime(s.last_run * 1000);
  if (s.last_result === 'ok') {
    const n = (s.last?.kept_both || []).length;
    const kept = n
      ? ` ${t('fedsync.last_kept', '{n, plural, one {# file was kept twice.} other {# files were kept twice.}}', { n })}`
      : '';
    return muted(`${t('fedsync.last_ok', 'Last run {when}: done.', { when })}${kept}`);
  }
  if (s.last_result === 'stopped') return muted(t('fedsync.last_stopped', 'Last run {when}: stopped.', { when }));
  return warn(t('fedsync.last_failed', 'Last run {when}: {error}', { when, error: s.last_result }));
}

function button(label, attr, id, kind = '') {
  return html`<button type="button" class="btn-pill-toggle is-small${kind}" data-fedsync-${attr}="${id}">${label}</button>`;
}

/** The button that starts setting it up. */
export function setupButton(id) {
  return button(t('fedsync.keep', 'Keep it in step here…'), 'setup', id);
}

/** Where its form opens. */
export function panelHtml(id) {
  return html`<div class="fedfold-panel" data-fedsync-panel="${id}" hidden></div>`;
}

/** The part of a friend's folder that keeps it in step here (or the button that starts setting it up). */
export function syncHtml(f, s) {
  const id = f.id;
  if (!s) return html`<div class="ddns-actions">${setupButton(id)}</div>${panelHtml(id)}`;
  const parts = [html`<div class="fedbk-sub">${t('fedsync.title', 'Kept in step here')}</div>`, muted(syncLine(s))];
  const actions = [];
  if (s.stopped) {
    parts.push(warn(stoppedText(s)));
    actions.push(
      button(t('fedsync.again', 'Set it up again…'), 'setup', id),
      button(t('fedsync.remove', 'Remove'), 'stop', id, ' is-danger')
    );
  } else {
    parts.push(muted(binText()));
    if (s.waits) parts.push(warn(waitText(s)));
    if (s.can_two_way)
      parts.push(
        muted(
          t('fedsync.can_two', '{box} now lets this box change it: set it up again to keep it in step both ways.', {
            box: s.box,
          })
        )
      );
    if (s.running) parts.push(muted(t('fedsync.running', 'Running now; follow it in Jobs.')));
    if (s.state === 'active') {
      parts.push(lastHtml(s));
      actions.push(
        button(t('fedsync.run', 'Run now'), 'run', id, ' is-primary'),
        button(t('fedsync.dry', 'Dry run'), 'dry', id)
      );
    } else if (s.state === 'previewed' && s.preview) {
      parts.push(html`<div class="fedsync-result" data-fedsync-result="${id}">
        <div class="nsv-fs13-bold-strong">${t('fedsync.dry_title', 'Dry run, {when}', { when: formatDateTime((s.preview.at || 0) * 1000) })}</div>
        ${resultHtml(s.preview, s)}</div>`);
      if (s.preview.ok)
        actions.push(button(t('fedsync.start', 'Start keeping it in step'), 'start', id, ' is-primary'));
      actions.push(button(t('fedsync.dry_again', 'Run the dry run again'), 'dry', id));
    } else {
      if (s.preview && !s.preview.ok) parts.push(html`<div class="fedsync-result">${resultHtml(s.preview, s)}</div>`);
      parts.push(muted(t('fedsync.new', 'Run the dry run to see what it would do. Nothing runs before you start it.')));
      actions.push(button(t('fedsync.dry', 'Dry run'), 'dry', id, ' is-primary'));
    }
    actions.push(
      button(t('fedsync.change', 'Change…'), 'setup', id),
      button(t('fedsync.stop', 'Stop keeping it in step…'), 'stop', id, ' is-danger')
    );
  }
  return html`<div class="fedsync-box">${parts}<div class="ddns-actions">${actions}</div></div>
    <div class="fedfold-panel" data-fedsync-panel="${id}" hidden></div>`;
}

/** A folder kept in step that its friend's box no longer shares (or that box was unpaired or blocked). */
export function goneHtml(s) {
  return html`<div class="nsv-col-box" data-fedsync-gone="${s.share}">
    <div class="nsv-row-3 fedbk-head"><div class="nsv-fs13-bold-strong">${t(
      'fedsync.gone_title',
      '{folder} from {box}',
      {
        folder: s.name,
        box: s.box,
      }
    )}</div></div>
    ${muted(syncLine(s))}${warn(stoppedText(s))}
    <div class="ddns-actions">${button(t('fedsync.remove', 'Remove'), 'stop', s.share, ' is-danger')}</div>
  </div>`;
}

function choice(name, value, options) {
  return html`<select class="tz-select-input" data-fedsync-field="${name}">${options.map(
    ([v, label]) => html`<option value="${v}"${String(v) === String(value) ? html` selected` : ''}>${label}</option>`
  )}</select>`;
}

/** The form: the shared folder here and a folder inside it, how often, the most a run deletes, its speed. */
export function formHtml(f, s, targets) {
  const now = s && !s.stopped ? s : null;
  const sub = now ? now.sub : `${f.name} (${f.box})`;
  const pull = f.level !== 'write';
  const target = now?.target || targets[0]?.name || '';
  const day = new Date().toISOString().slice(0, 10);
  return html`<div class="nsv-fs13-bold-strong">${t('fedsync.form_title', 'Keep {folder} in step here', { folder: f.name })}</div>
    ${muted(
      pull
        ? t(
            'fedsync.pull_hint',
            '{box} shares it to read: the copy here follows its folder, and what is deleted there is deleted here too.',
            { box: f.box }
          )
        : t(
            'fedsync.two_hint',
            'Both ways. A file changed on both boxes is kept twice: {box}’s version gets the box’s name, like report ({box}, {day}).odt.',
            { box: f.box, day }
          )
    )}
    ${muted(binText())}
    <div class="fedbk-row">
      <label class="ddns-field">${t('fedsync.target', 'Keep it in')}${choice(
        'target',
        target,
        targets.map((x) => [x.name, x.name])
      )}</label>
      <label class="ddns-field">${t('fedsync.sub', 'Folder inside it')}<input type="text" class="tz-select-input" data-fedsync-field="sub" maxlength="200" value="${sub}"></label>
      <label class="ddns-field">${t('fedsync.every', 'How often')}${choice(
        'every_hours',
        now?.every_hours || 6,
        OFTEN.map((h) => [h, oftenText(h)])
      )}</label>
      <label class="ddns-field">${t('fedsync.max_delete', 'Stop when a run would delete more than')}${choice(
        'max_delete',
        now?.max_delete || 25,
        DELETES.map((v) => [v, t('fedsync.pct', '{value}% of the files', { value: v })])
      )}</label>
      <label class="ddns-field">${t('fedsync.limit', 'Speed limit')}${choice(
        'limit_mb_s',
        now?.limit_mb_s || 0,
        SPEEDS.map((v) => [
          v,
          v ? t('fedsync.mb', '{value} MB/s', { value: v }) : t('fedsync.limit_hub', 'Sync Hub’s limit only'),
        ])
      )}</label>
    </div>
    ${warn(t('fedsync.who_hint', 'Everyone who can open the folder here can see these files, whoever {box} lets open it.', { box: f.box }))}
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-fedsync-save="${f.id}">${t('fedsync.save', 'Save and run the dry run')}</button>
      <button type="button" class="btn-pill-toggle" data-fedsync-cancel="${f.id}">${t('fedsync.cancel', 'Cancel')}</button>
    </div>`;
}

/** The form's values, as the route takes them. */
export function formValues(el) {
  const v = (k) =>
    /** @type {HTMLInputElement | null} */ (el.querySelector(`[data-fedsync-field="${k}"]`))?.value || '';
  return {
    target: v('target'),
    sub: v('sub').trim(),
    every_hours: Number(v('every_hours')) || 6,
    max_delete: Number(v('max_delete')) || 25,
    limit_mb_s: Number(v('limit_mb_s')) || 0,
  };
}

/** Draws each friend's folder's part, and the stopped ones whose folder is gone, then wires them. */
export function drawSync(box, st, again, fail) {
  const syncs = st.syncs || [];
  const here = new Set();
  for (const f of st.incoming || []) {
    const el = box.querySelector(`[data-fedfold-in="${CSS.escape(f.id)}"]`);
    if (!el) continue;
    here.add(f.id);
    const s = syncs.find((x) => x.share === f.id);
    const acts = s ? null : el.querySelector(':scope > .ddns-actions');
    if (acts) {
      // not kept in step: its button beside Who can open it…, its form below
      acts.insertAdjacentHTML('beforeend', String(setupButton(f.id)));
      el.insertAdjacentHTML('beforeend', String(panelHtml(f.id)));
    } else el.insertAdjacentHTML('beforeend', String(syncHtml(f, s)));
  }
  const gone = syncs.filter((s) => !here.has(s.share)).map(goneHtml);
  const check = box.querySelector('[data-fedfold-sync]')?.parentElement;
  if (gone.length && check) check.insertAdjacentHTML('beforebegin', gone.join(''));
  wireSync(box, st, again, fail);
}

/** Wires the buttons inside the section; `again` draws it anew, `fail` shows an error. */
export function wireSync(box, st, again, fail) {
  const syncs = st.syncs || [];
  const of = (id) => syncs.find((s) => s.share === id);
  const folder = (id) => (st.incoming || []).find((f) => f.id === id);
  const run = async (fn, done = '') => {
    try {
      await fn();
      if (done) showToast(done, 'success');
      await again();
    } catch (e) {
      fail(e);
      await again();
    }
  };
  const on = (attr, fn) =>
    box.querySelectorAll(`[data-fedsync-${attr}]`).forEach((b) =>
      b.addEventListener('click', (e) => {
        const el = /** @type {HTMLElement} */ (e.currentTarget);
        fn(el.getAttribute(`data-fedsync-${attr}`) || '', el);
      })
    );
  on('setup', (id) => {
    const el = /** @type {HTMLElement | null} */ (box.querySelector(`[data-fedsync-panel="${CSS.escape(id)}"]`));
    const f = folder(id);
    if (!el || !f) return;
    el.innerHTML = formHtml(f, of(id), st.shareable || []);
    el.hidden = false;
    el.querySelector('[data-fedsync-cancel]')?.addEventListener('click', () => {
      el.hidden = true;
      el.innerHTML = '';
    });
    el.querySelector('[data-fedsync-save]')?.addEventListener('click', (e) => {
      /** @type {HTMLButtonElement} */ (e.currentTarget).disabled = true;
      run(
        async () => {
          await api.put(`${BASE}/${id}/sync`, formValues(el));
          await api.post(`${BASE}/${id}/sync/preview`, {});
        },
        t('fedsync.dry_done', 'Dry run done. Check it, then start.')
      );
    });
  });
  on('dry', (id, b) => {
    /** @type {HTMLButtonElement} */ (b).disabled = true;
    run(() => api.post(`${BASE}/${id}/sync/preview`, {}), t('fedsync.dry_done', 'Dry run done. Check it, then start.'));
  });
  on('start', (id) =>
    run(() => api.post(`${BASE}/${id}/sync/start`, {}), t('fedsync.started', 'Kept in step from now on.'))
  );
  on('run', (id) =>
    run(() => api.post(`${BASE}/${id}/sync/run`, {}), t('fedsync.run_started', 'Running. Follow it in Jobs.'))
  );
  on('stop', (id) => {
    const s = of(id) || { name: '', target: '', sub: '' };
    showDangerConfirm(
      t('fedsync.stop', 'Stop keeping it in step…'),
      t('fedsync.stop_msg', '{folder} is no longer kept in step with {place}. The copy here stays.', {
        folder: s.name,
        place: placeText(s),
      }),
      () => run(() => api.delete(`${BASE}/${id}/sync`), t('fedsync.stopped_ok', 'No longer kept in step.'))
    );
  });
}
