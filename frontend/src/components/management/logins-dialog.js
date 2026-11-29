/**
 * Active host login sessions (`who`) and recent SSH authentication audit dialog.
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters SSH authentication audit events by outcome ('all' | 'failed' | 'accepted') and query. */
export function filterLoginEvents(events, outcomeFilter, query) {
  const f = String(outcomeFilter || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (events || []).filter((ev) => {
    const oc = String(ev.outcome || '').toLowerCase();
    if (f === 'failed' && oc === 'accepted') return false;
    if (f === 'accepted' && oc !== 'accepted') return false;
    if (!q) return true;
    return (
      String(ev.user || '')
        .toLowerCase()
        .includes(q) ||
      String(ev.source || '')
        .toLowerCase()
        .includes(q) ||
      String(ev.method || '')
        .toLowerCase()
        .includes(q) ||
      oc.includes(q)
    );
  });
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

function outcomeLabel(outcome) {
  const o = String(outcome || '').toLowerCase();
  if (o === 'accepted') return t('hlg.outcome_accepted', 'Accepted');
  if (o === 'invalid_user') return t('hlg.outcome_invalid', 'Invalid user');
  return t('hlg.outcome_failed', 'Failed');
}

function renderActive(sessions) {
  if (!sessions.length) {
    return html`<p class="dr-intro">${t('hlg.no_active', 'No active terminal or SSH login sessions right now.')}</p>`;
  }
  return sessions.map(
    (s) => html`<div class="cpool-box">
      <p>
        <strong>${s.user}</strong> · <code>${s.terminal}</code> · ${s.source}
      </p>
      <p class="cpool-xs-bold-muted">${t('hlg.since_label', 'Since {when}', { when: s.since })}</p>
    </div>`
  );
}

function renderEvents(events) {
  if (!events.length) {
    return html`<p class="dr-intro">${t('hlg.no_events', 'No matching SSH authentication events found.')}</p>`;
  }
  return events.map(
    (ev) => html`<div class="cpool-box">
      <p>
        <strong>${outcomeLabel(ev.outcome)}</strong> · <code>${ev.user}</code> · ${ev.source}
      </p>
      <p class="cpool-xs-bold-muted">${ev.timestamp} · ${ev.method}</p>
    </div>`
  );
}

/**
 * Opens the active host logins & SSH audit dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openLoginsDialog() {
  document.getElementById('machine-logins-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-logins-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'hlg-title');

  const close = () => closeDialog(dlg);
  let tab = 'events';
  let outcomeFilter = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/logins?limit=50');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const active = Array.isArray(data?.active_sessions) ? data.active_sessions : [];
    const events = Array.isArray(data?.recent_events) ? data.recent_events : [];
    const filteredEvents = filterLoginEvents(events, outcomeFilter, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hlg.unavailable', 'Host login session auditing is not available on this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hlg-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hlg.summary_label', 'Host access:')}</strong>
                ${t(
                  'hlg.summary_counts',
                  '{active, plural, one {# active session} other {# active sessions}} · {events, plural, one {# recent SSH event} other {# recent SSH events}} · {failed, plural, one {# failed attempt} other {# failed attempts}}',
                  {
                    active: Number(data.active_count || 0),
                    events: Number(data.recent_count || 0),
                    failed: Number(data.failed_count || 0),
                  }
                )}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button
                type="button"
                class="btn-pill-toggle is-small${tab === 'events' ? ' is-primary' : ''}"
                data-hlg-tab="events"
              >
                ${t('hlg.tab_events', 'SSH audit')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${tab === 'active' ? ' is-primary' : ''}"
                data-hlg-tab="active"
              >
                ${t('hlg.tab_active', 'Active sessions')}
              </button>
            </div>
            ${
              tab === 'events'
                ? html`<div class="drive-guide-actions">
                      <button
                        type="button"
                        class="btn-pill-toggle is-small${outcomeFilter === 'all' ? ' is-primary' : ''}"
                        data-hlg-outcome="all"
                      >
                        ${t('hlg.filter_all', 'All')}
                      </button>
                      <button
                        type="button"
                        class="btn-pill-toggle is-small${outcomeFilter === 'failed' ? ' is-primary' : ''}"
                        data-hlg-outcome="failed"
                      >
                        ${t('hlg.outcome_failed', 'Failed')}
                      </button>
                      <button
                        type="button"
                        class="btn-pill-toggle is-small${outcomeFilter === 'accepted' ? ' is-primary' : ''}"
                        data-hlg-outcome="accepted"
                      >
                        ${t('hlg.outcome_accepted', 'Accepted')}
                      </button>
                    </div>
                    <div class="cpool-box">
                      <label class="cpool-xs-bold-muted" for="hlg-filter">${t('hlg.filter_label', 'Filter')}</label>
                      <input
                        id="hlg-filter"
                        type="search"
                        class="tz-select-input cpool-xs-strong-box"
                        value="${query}"
                        placeholder="${t('hlg.filter_placeholder', 'Search user, source IP, or auth method...')}"
                      />
                    </div>
                    <div id="hlg-list">${renderEvents(filteredEvents)}</div>`
                : html`<div id="hlg-list">${renderActive(active)}</div>`
            }
            <p class="fw-error" id="hlg-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hlg-refresh">${t('hlg.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hlg-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hlg-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hlg-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hlg-title" class="drive-guide-title">
        ${t('hlg.title', 'Host logins & SSH audit')}
      </h2>
      <p class="dr-intro">
        ${t('hlg.intro', 'Monitor active terminal sessions and review recent accepted or failed SSH sign-in attempts on this machine.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hlg-close]')?.addEventListener('click', close);
    dlg.querySelector('#hlg-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-hlg-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tab = /** @type {HTMLElement} */ (btn).dataset.hlgTab || 'events';
        draw(state);
      });
    });

    dlg.querySelectorAll('[data-hlg-outcome]').forEach((btn) => {
      btn.addEventListener('click', () => {
        outcomeFilter = /** @type {HTMLElement} */ (btn).dataset.hlgOutcome || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hlg-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hlg-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderEvents(filterLoginEvents(state.recent_events || [], outcomeFilter, query))}`;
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
