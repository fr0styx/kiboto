/**
 * App Center → Updates (appcv-a): its own place in the sidebar and the phone's bar. The apps with a
 * new version, each with Update, and "Update all"; "Check now" looks again. Only someone who installs
 * apps sees the buttons (the server refuses the others). What the check knows is said: when it last
 * looked, and that each app is backed up before it is updated.
 */
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { formatDate } from '../format.js';
import { appIconHtml } from './docker-table.js';

/** The panel's frame; the list is drawn by renderUpdates. */
export function updatesHtml() {
  return html`<div class="aps-upd-body" data-scrollable="true">
    <header class="aps-upd-head">
      <div class="aps-upd-words"><h2 class="aps-upd-h" id="aps-upd-h">${t('mgmt.docker_filter_updates', 'Updates')}</h2>
        <p class="aps-upd-said" id="aps-upd-said" role="status"></p></div>
      <div class="aps-upd-acts" data-aps-manage>
        <button type="button" class="aps-pill" data-upd-check>${t('acv.check_now', 'Check now')}</button>
        <button type="button" class="aps-pill aps-pill-warn" data-upd-all hidden></button>
      </div>
    </header>
    <ul class="aps-upd-list" id="aps-upd-list" aria-labelledby="aps-upd-h"></ul>
  </div>`;
}

/** What one app's row says about its new version. */
export function updateLine(info) {
  if (info && info.database_upgrade)
    return t('acv.upd_db', 'A new major version of its database is waiting: back it up, then update it.');
  return t('acv.upd_ready', 'A new version is ready. Kiboto backs up its data first.');
}

/** The sentence under the title: how many, and when Kiboto last looked. */
export function updatesSaid(count, checkedAt) {
  const when = checkedAt
    ? t('acv.upd_checked', 'Last looked {when}.', { when: formatDate(checkedAt * 1000) })
    : t('acv.upd_never', 'Kiboto has not looked yet.');
  const what = count
    ? t('acv.upd_count', '{count, plural, one {# app has} other {# apps have}} a new version.', { count })
    : t('acv.upd_none', 'Every app is up to date.');
  return `${what} ${when}`;
}

/** Reuse the button, live region and progress tracks across status refreshes. */
function makeRow(c, manage) {
  const row = document.createElement('li');
  row.className = 'aps-upd-row';
  row.dataset.key = c.name;
  const labels = [
    t('uf.backup', 'Back up'),
    t('uf.get', 'Download'),
    t('uf.restart', 'Restart'),
    t('uf.check', 'Check'),
  ];
  row.innerHTML = html`${raw(appIconHtml(c))}
    <span class="aps-upd-text">
      <span class="aps-upd-name" tabindex="-1">${c.name}</span>
      <span class="aps-upd-line" role="status" aria-atomic="true"></span>
    </span>
    <span class="aps-upd-tag"></span>
    ${manage ? html`<button type="button" class="aps-pill aps-pill-warn" data-upd-one="${c.id}" aria-label="${t('aps.update_named', 'Update {name}', { name: c.name })}">${t('dkt.update_badge', 'Update')}</button>` : ''}
    <div class="aps-progress"><div class="aps-progress-body">
      <div class="aps-stages" aria-hidden="true">${labels.map((label) => html`<div><span><i></i></span>${label}</div>`)}</div>
      <div class="aps-progress-note"></div>
    </div></div>`;
  return row;
}

function patchRow(row, c, item, active, info) {
  const get = (selector) => row.querySelector(selector);
  const phase = item?.phase || 0;
  const status = item?.status || 'ready';
  row.dataset.updId = c.id;
  row.dataset.status = status;
  const button = get('[data-upd-one]');
  if (button) {
    button.dataset.updOne = c.id;
    button.hidden = !!item;
    button.disabled = active || !!item;
  }
  put(get('.aps-upd-line'), item?.text || updateLine(info));
  const tag = get('.aps-upd-tag');
  let word = phase ? t('uf.step', 'Step {n} of 4', { n: phase }) : '';
  if (status === 'updated') word = t('uf.updated', 'Updated');
  if (status === 'skipped') word = t('uf.skip', 'Skipped');
  if (status === 'failed' || status === 'rolled_back') word = t('uf.not', 'Not updated');
  put(tag, word);
  tag.hidden = !word;
  const track = get('.aps-progress');
  track.classList.toggle('shown', phase > 0);
  track.setAttribute('aria-hidden', String(!phase));
  if (!phase) return;
  put(get('.aps-progress-note'), item.note || '');
  get('.aps-stages')
    .querySelectorAll('div')
    .forEach((step, i) => {
      const current = phase === i + 1;
      step.classList.toggle('finished', phase > i + 1);
      step.classList.toggle('current', current);
      step.classList.toggle('indefinite', current && item.fraction == null);
      const bar = step.querySelector('i');
      if (current && item.fraction != null) bar.style.setProperty('--copied', String(item.fraction));
      else bar.style.removeProperty('--copied');
    });
}

function put(el, value) {
  if (el && el.textContent !== value) el.textContent = value;
}

/**
 * @param {HTMLElement} panel
 * @param {any[]} rows
 * @param {{canManage:boolean,checkedAt:number,info:(c:any)=>any,run?:import('./apps-progress.js').AppUpdateRun|null}} ctx
 */
export function renderUpdates(panel, rows, ctx) {
  if (!panel) return;
  const list = panel.querySelector('#aps-upd-list');
  if (!list) return;
  const run = ctx.canManage ? ctx.run : null;
  const busy = !!run?.active;
  const items = run?.items || new Map();
  const live = new Map(rows.map((c) => [c.name, c]));
  const total = items.size;
  const finished = [...items.values()].filter((i) => !['waiting', 'running'].includes(i.status)).length;
  const needsAttention = [...items.values()].some((i) => i.status !== 'updated');
  const said = busy
    ? total > 1
      ? t('uf.count', '{n} of {total} finished.', { n: finished, total })
      : t('uf.continue', 'You can keep using Kiboto.')
    : needsAttention
      ? t('uf.review', 'Review the results below. Check again before retrying.')
      : updatesSaid(rows.length, ctx.checkedAt);
  put(panel.querySelector('#aps-upd-said'), said);
  const check = /** @type {HTMLButtonElement|null} */ (panel.querySelector('[data-upd-check]'));
  if (check && (busy || check.hasAttribute('data-in-progress'))) {
    check.toggleAttribute('data-in-progress', busy);
    check.disabled = busy;
  }
  const all = /** @type {HTMLButtonElement|null} */ (panel.querySelector('[data-upd-all]'));
  if (all) {
    const count = busy ? run.order.length : rows.length;
    all.hidden = !ctx.canManage || count < 2 || (!busy && needsAttention);
    all.disabled = busy;
    put(all, t('acv.update_all_n', 'Update all {count}', { count }));
  }
  const shown = run && total ? run.visibleRows(rows) : rows;
  if (!shown.length) {
    if (!list.querySelector('.aps-upd-empty'))
      list.innerHTML = html`<li class="aps-upd-empty">${t('acv.upd_empty', 'Nothing to update right now.')}</li>`;
    return;
  }
  const old = new Map([...list.children].map((el) => [/** @type {HTMLElement} */ (el).dataset.key, el]));
  shown.forEach((c, index) => {
    let row = old.get(c.name);
    if (row && !!row.querySelector('[data-upd-one]') !== ctx.canManage) {
      row.remove();
      row = undefined;
    }
    if (!row) row = makeRow(c, ctx.canManage);
    old.delete(c.name);
    patchRow(row, live.get(c.name) || c, items.get(c.name), busy, ctx.info(c));
    if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
  });
  old.forEach((el) => el.remove());
}
