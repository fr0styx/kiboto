/**
 * OpenZFS pool command history (`zpool history`) and kernel event log (`zpool events`) dialog.
 * Loaded on demand from any unlocked ZFS pool card in Storage.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

/** Filters history commands or events by a case-insensitive query string. */
export function filterHistoryRows(rows, query, field) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows;
  return rows.filter(
    (r) =>
      String(r[field] || '')
        .toLowerCase()
        .includes(q) ||
      String(r.timestamp || '')
        .toLowerCase()
        .includes(q)
  );
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
}

function closeDialog(dlg) {
  if (typeof dlg.close === 'function' && dlg.open) dlg.close();
  dlg.remove();
}

/**
 * Opens the ZFS pool history & kernel events dialog.
 * @param {string} poolId
 * @param {string} [poolName]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openZfsHistoryDialog(poolId, poolName = '') {
  document.getElementById('pool-zfs-history-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-zfs-history-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'zh-title');
  const label = poolName || poolId;
  const url = `/api/storage/pools/${encodeURIComponent(poolId)}/zfs-history?limit=80`;

  const close = () => closeDialog(dlg);
  let activeTab = 'commands';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get(url);
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const cmds = Array.isArray(data?.commands) ? data.commands : [];
    const events = Array.isArray(data?.events) ? data.events : [];
    const filteredCmds = filterHistoryRows(cmds, query, 'command');
    const filteredEvents = filterHistoryRows(events, query, 'event_class');
    const warns = Number(data?.error_event_count || 0);

    const listHtml =
      activeTab === 'commands'
        ? filteredCmds.length
          ? filteredCmds.map(
              (c) => html`<div class="cpool-box">
                <p class="cpool-xs-bold-muted">${c.timestamp}</p>
                <p><code>${c.command}</code></p>
              </div>`
            )
          : html`<p class="dr-intro">${t('zh.no_commands', 'No matching ZFS pool commands found.')}</p>`
        : filteredEvents.length
          ? filteredEvents.map(
              (ev) => html`<div class="cpool-box">
                <p class="cpool-xs-bold-muted">
                  ${ev.timestamp}${ev.severity === 'warning' ? ` · ${t('zh.warning_tag', 'Attention')}` : ''}
                </p>
                <p><code>${ev.event_class}</code></p>
              </div>`
            )
          : html`<p class="dr-intro">${t('zh.no_events', 'No matching ZFS kernel events found.')}</p>`;

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('zh.summary_label', 'Recent activity:')}</strong>
              ${t(
                'zh.summary_values',
                '{cmds, plural, one {# command} other {# commands}} · {events, plural, one {# kernel event} other {# kernel events}}',
                {
                  cmds: data.command_count || 0,
                  events: data.event_count || 0,
                }
              )}
              ${
                warns > 0
                  ? ` · ${t(
                      'zh.warn_count',
                      '{count, plural, one {# error/fault event} other {# error/fault events}}',
                      {
                        count: warns,
                      }
                    )}`
                  : ''
              }
            </p>
          </div>
          <div class="drive-guide-actions">
            <button
              type="button"
              class="btn-pill-toggle is-small${activeTab === 'commands' ? ' is-primary' : ''}"
              data-zh-tab="commands"
            >
              ${t('zh.tab_commands', 'Pool commands')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${activeTab === 'events' ? ' is-primary' : ''}"
              data-zh-tab="events"
            >
              ${t('zh.tab_events', 'Kernel events')}
            </button>
          </div>
          <div class="cpool-box">
            <label class="cpool-xs-bold-muted" for="zh-filter">${t('zh.filter_label', 'Filter')}</label>
            <input
              id="zh-filter"
              type="search"
              class="tz-select-input cpool-xs-strong-box"
              value="${query}"
              placeholder="${t('zh.filter_placeholder', 'Search commands, datasets, or events…')}"
            />
          </div>
          <div id="zh-list">${listHtml}</div>
          <p class="fw-error" id="zh-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-small" id="zh-refresh">${t('zh.refresh', 'Refresh')}</button>
            <button type="button" class="btn-pill-toggle is-primary" data-zh-close>${t('dg.close', 'Close')}</button>
          </div>`
      : html`<p class="fw-error" id="zh-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-zh-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="zh-title" class="drive-guide-title">
        ${t('zh.title', 'ZFS history for {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${t('zh.intro', 'Inspect recent OpenZFS pool commands and kernel events for auditing and troubleshooting.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-zh-close]')?.addEventListener('click', close);
    dlg.querySelector('#zh-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-zh-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeTab = /** @type {HTMLElement} */ (btn).dataset.zhTab || 'commands';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#zh-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#zh-list');
      if (!listEl || !state) return;
      const nextCmds = filterHistoryRows(state.commands || [], query, 'command');
      const nextEvents = filterHistoryRows(state.events || [], query, 'event_class');
      listEl.innerHTML =
        activeTab === 'commands'
          ? nextCmds.length
            ? html`${nextCmds.map(
                (c) => html`<div class="cpool-box">
                  <p class="cpool-xs-bold-muted">${c.timestamp}</p>
                  <p><code>${c.command}</code></p>
                </div>`
              )}`
            : html`<p class="dr-intro">${t('zh.no_commands', 'No matching ZFS pool commands found.')}</p>`
          : nextEvents.length
            ? html`${nextEvents.map(
                (ev) => html`<div class="cpool-box">
                  <p class="cpool-xs-bold-muted">
                    ${ev.timestamp}${ev.severity === 'warning' ? ` · ${t('zh.warning_tag', 'Attention')}` : ''}
                  </p>
                  <p><code>${ev.event_class}</code></p>
                </div>`
              )}`
            : html`<p class="dr-intro">${t('zh.no_events', 'No matching ZFS kernel events found.')}</p>`;
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
