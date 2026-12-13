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

/**
 * Draws the list.
 * @param {HTMLElement} panel #aps-updates
 * @param {any[]} rows the apps with a new version
 * @param {{ canManage: boolean, checkedAt: number, info: (c: any) => any }} ctx
 */
export function renderUpdates(panel, rows, ctx) {
  if (!panel) return;
  const said = panel.querySelector('#aps-upd-said');
  if (said) said.textContent = updatesSaid(rows.length, ctx.checkedAt);
  const all = /** @type {HTMLElement | null} */ (panel.querySelector('[data-upd-all]'));
  if (all) {
    all.hidden = !(ctx.canManage && rows.length);
    all.textContent = t('acv.update_all_n', 'Update all {count}', { count: rows.length });
  }
  const list = panel.querySelector('#aps-upd-list');
  if (!list) return;
  list.innerHTML = String(
    rows.length
      ? html`${rows.map(
          (c) => html`<li class="aps-upd-row" data-upd-id="${c.id}">${raw(appIconHtml(c))}
            <span class="aps-upd-text"><span class="aps-upd-name">${c.name}</span><span class="aps-upd-line">${updateLine(ctx.info(c))}</span></span>
            ${ctx.canManage ? html`<button type="button" class="aps-pill aps-pill-warn" data-upd-one="${c.id}" aria-label="${t('aps.update_named', 'Update {name}', { name: c.name })}">${t('dkt.update_badge', 'Update')}</button>` : ''}
          </li>`
        )}`
      : html`<li class="aps-upd-empty">${t('acv.upd_empty', 'Nothing to update right now.')}</li>`
  );
}
