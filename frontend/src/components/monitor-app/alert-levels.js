/**
 * Monitor › Alert levels (later-monitor): an administrator's own warning and critical levels per
 * reading, how many minutes a reading must stay past one before the administrators hear of it, and
 * a switch per reading. Every reading starts off with Kiboto's own levels, so nothing changes until
 * someone turns one on. Also the marker lines the History charts draw for the readings that are on.
 *
 * Its own words (part monalert) and sheet: the Monitor opens it with import() when it needs it.
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { uiButton } from '../../ui/primitives.js';
import '../../styles/monitor-alerts-lazy.css';

await loadTexts('monalert');

export const URL = '/api/monitor/alert-levels';

const NAMES = {
  cpu_temp: () => t('monal.cpu_temp', 'CPU temperature'),
  drive_temp: () => t('monal.drive_temp', 'Drive temperature'),
  cpu_load: () => t('monal.cpu_load', 'CPU load'),
  memory: () => t('monal.memory', 'Memory'),
  pool_full: () => t('monal.pool_full', 'Pool fullness'),
  fan: () => t('monal.fan', 'Fan speed'),
};

/** A reading's name in the reader's language. */
export const readingName = (id) => (NAMES[id] ? NAMES[id]() : String(id));

const num = (v) => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));
const shown = (v) => formatNumber(Number(v), { maximumFractionDigits: 1 });
const withUnit = (v, unit) => `${shown(v)} ${unit}`;

// what Kiboto tells by itself while a reading is off here
const BUILT_IN = ['cpu_temp', 'drive_temp', 'pool_full'];

/** The line under a reading's name: Kiboto's own levels, or what the reading is about; for one that is off here,
 *  that Kiboto's own alert about it tells all the same. */
function aboutLine(r) {
  const about = aboutWords(r);
  return !r.on && !r.off && !r.history && BUILT_IN.includes(r.id)
    ? `${about} · ${t('monal.kiboto_tells', 'Kiboto still tells you')}`
    : about;
}

function aboutWords(r) {
  if (r.off) return t('monal.turned_off', 'Turned off in Notifications › Alerts');
  if (r.on && r.history) return t('monal.history_only', 'Only written in History (Notifications › Alerts)');
  if (r.id === 'drive_temp') return t('monal.drive_sub', 'Each drive has its own levels');
  if (r.id === 'fan')
    return t('monal.fan_sub', 'Alerts when a fan turns slower. A stopped fan is always told at once.');
  const k = r.kiboto || {};
  if (num(k.warn) === null || num(k.crit) === null) return '';
  const words = { warn: shown(k.warn), crit: withUnit(k.crit, r.unit) };
  return r.id === 'pool_full'
    ? t('monal.kiboto_pool', "Kiboto's levels: {warn} and {crit}, each pool", words)
    : t('monal.kiboto', "Kiboto's levels: {warn} and {crit}", words);
}

/** One number field with its unit; empty is "no level". */
function field(kind, value, unit, attrs, label) {
  const lab = {
    warn: t('monal.warn', 'Warning'),
    crit: t('monal.crit', 'Critical'),
    min: t('monal.for', 'For at least'),
  }[kind];
  const cls = kind === 'min' ? '' : ` is-${kind}`;
  const targetAttr = attrs.drive ? html`data-mal-d="${attrs.id}"` : html`data-mal-r="${attrs.id}"`;
  return html`<label class="mal-cell mal-${kind}">
    <span class="mal-lab${cls}">${lab}</span>
    <span class="mal-field${cls}">
      <input
        type="number"
        inputmode="decimal"
        min="${Number(attrs.min)}"
        max="${Number(attrs.max)}"
        step="1"
        ${targetAttr}
        data-mal-k="${attrs.key}"
        value="${value === null ? '' : String(value)}"
        placeholder="—"
        aria-label="${label}: ${lab}"
      />
      <small aria-hidden="true">${unit}</small>
    </span>
  </label>`;
}

function readingRow(r) {
  const name = readingName(r.id);
  const lv = (kind) =>
    field(kind, num(r[kind]), r.unit, { min: r.lo, max: r.hi, id: r.id, key: kind, drive: false }, name);
  const levels =
    r.id === 'drive_temp'
      ? html`<span class="mal-note mon-hint">${t('monal.drive_below', 'Set for each drive below')}</span>`
      : html`${lv('warn')}${lv('crit')}`;
  return html`<div class="mal-row" role="group" aria-label="${name}" data-mal-row="${r.id}">
    <span class="mal-name"><b>${name}</b><span class="mon-hint">${aboutLine(r)}</span></span>
    ${levels}
    ${field('min', r.minutes, t('monal.min', 'min'), { min: 1, max: 120, id: r.id, key: 'minutes', drive: false }, name)}
    <label class="mal-on">
      <input
        type="checkbox"
        role="switch"
        class="mal-switch"
        data-mal-on="${r.id}"
        aria-label="${t('monal.on_label', 'Alerts for {name}', { name })}"
        ${r.on ? 'checked' : ''}
      />
    </label>
  </div>`;
}

function driveRow(d, r) {
  const label = d.name || d.dev;
  const lv = (kind) =>
    field(kind, num(d[kind]), r.unit, { min: r.lo, max: r.hi, id: d.id, key: kind, drive: true }, label);
  return html`<div class="mal-row mal-drive" role="group" aria-label="${label}" data-mal-drive="${d.id}">
    <span class="mal-name"
      ><span class="mal-dev">${label}</span>${
        d.asleep ? html` <span class="mon-hint">· ${t('monal.asleep', 'asleep')}</span>` : ''
      }</span
    >
    ${lv('warn')}${lv('crit')}
  </div>`;
}

/** The view's markup for what GET /api/monitor/alert-levels answered. */
export function viewHtml(data, error = '') {
  const readings = Array.isArray(data?.readings) ? data.readings : [];
  const drives = Array.isArray(data?.drives) ? data.drives : [];
  // narrow windows: one header over the drives' fields instead of the labels on each
  const driveCols = html`<div class="mal-row mal-drive mal-drive-cols" aria-hidden="true">
    <span>${t('monal.drive', 'Drive')}</span><span class="is-warn">${t('monal.warn', 'Warning')}</span
    ><span class="is-crit">${t('monal.crit', 'Critical')}</span>
  </div>`;
  const rows = readings.map((r) =>
    r.id === 'drive_temp'
      ? html`${readingRow(r)}${drives.length ? driveCols : ''}${drives.map((d) => driveRow(d, r))}`
      : readingRow(r)
  );
  return html`<section class="mon-panel mal" aria-labelledby="mal-h">
    <div class="mal-head">
      <div>
        <h2 id="mal-h">${t('monal.title', 'Alert levels')}</h2>
        <p class="mon-muted">
          ${t(
            'monal.intro',
            "Monitor tells the administrators when a reading stays past a level for as long as you set. Every reading starts off, with Kiboto's own levels."
          )}
        </p>
      </div>
      <span class="mal-reset-head"
        >${raw(uiButton({ label: t('monal.reset', 'Back to defaults'), extra: { 'data-mal-act': 'reset' } }))}</span
      >
      <button type="button" class="mal-close" data-mal-act="close" aria-label="${t('monal.close', 'Close alert levels')}">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>
      </button>
    </div>
    <div class="mal-table">
      <div class="mal-row mal-cols" aria-hidden="true">
        <span>${t('monal.reading', 'Reading')}</span><span class="is-warn">${t('monal.warn', 'Warning')}</span
        ><span class="is-crit">${t('monal.crit', 'Critical')}</span><span>${t('monal.for', 'For at least')}</span
        ><span>${t('monal.on', 'On')}</span>
      </div>
      ${rows}
    </div>
    ${
      data?.can_change !== false && Array.isArray(data?.channels)
        ? html`<div class="mal-channels" aria-label="${t('monal.channels_label', 'Alerts go via')}">
            ${
              data.channels.length
                ? html`<span class="mon-hint">${t('monal.channels_label', 'Alerts go via')}:</span>
                    <span class="mal-channel-pills">
                      ${data.channels.map((ch) => html`<span class="mon-pill">${String(ch)}</span>`)}
                    </span>`
                : html`<span class="mon-hint">${t('monal.channels_none', 'No notification channels configured yet.')}</span>
                    <button type="button" class="mon-link" data-mal-act="notifications">
                      ${t('monal.channels_setup', 'Configure notifications')} →
                    </button>`
            }
          </div>`
        : ''
    }
    <div class="mal-foot">
      <p class="mon-hint mal-note-foot" ${error ? 'hidden' : ''}>
        ${t(
          'monal.foot',
          'Alerts go to the administrators through Notifications. While a reading is on, its built-in alert leaves it to these levels.'
        )}
        ${
          data?.can_change !== false
            ? html`<button type="button" class="mon-link" data-mal-act="alerts">
                ${t('monal.all_alerts', 'All alerts')} →
              </button>`
            : ''
        }
      </p>
      <p class="mal-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="mal-foot-acts">
        <span class="mal-reset-foot">${raw(uiButton({ label: t('monal.reset', 'Back to defaults'), extra: { 'data-mal-act': 'reset' } }))}</span>
        ${
          data?.can_change !== false
            ? raw(uiButton({ label: t('monal.test', 'Send test alert'), extra: { 'data-mal-act': 'test' } }))
            : ''
        }
        ${raw(uiButton({ label: t('monal.save', 'Save'), variant: 'primary', extra: { 'data-mal-act': 'save' } }))}
      </div>
    </div>
  </section>`;
}

/** What the form says, as PUT /api/monitor/alert-levels takes it, or an error in the reader's words. */
export function readForm(host, data) {
  const readings = {};
  const val = (el) => (el instanceof HTMLInputElement ? num(el.value.trim()) : null);
  for (const r of data?.readings || []) {
    const escId = CSS.escape(String(r.id));
    const get = (k) => val(host.querySelector(`[data-mal-r="${escId}"][data-mal-k="${k}"]`));
    const on = Boolean(
      /** @type {HTMLInputElement | null} */ (host.querySelector(`[data-mal-on="${escId}"]`))?.checked
    );
    const out = {
      on,
      warn: r.id === 'drive_temp' ? null : get('warn'),
      crit: r.id === 'drive_temp' ? null : get('crit'),
      minutes: get('minutes'),
    };
    const name = readingName(r.id);
    const bad = check(r, out.warn, out.crit, name);
    if (bad) return { error: bad };
    if (out.minutes === null || !Number.isInteger(out.minutes) || out.minutes < 1 || out.minutes > 120)
      return { error: t('monal.bad_minutes', '{name}: give 1 to 120 minutes.', { name }) };
    if (on && r.id !== 'drive_temp' && out.warn === null && out.crit === null)
      return {
        error: t('monal.bad_empty', '{name}: give it a warning or a critical level before turning it on.', { name }),
      };
    readings[r.id] = out;
  }
  const drives = {};
  const driveSpec = (data?.readings || []).find((r) => r.id === 'drive_temp') || { lo: 20, hi: 100 };
  for (const d of data?.drives || []) {
    const get = (k) => val(host.querySelector(`[data-mal-d="${CSS.escape(d.id)}"][data-mal-k="${k}"]`));
    const warn = get('warn');
    const crit = get('crit');
    const bad = check(driveSpec, warn, crit, d.name || d.dev);
    if (bad) return { error: bad };
    if (warn !== num(d.warn) || crit !== num(d.crit)) drives[d.id] = { warn, crit };
  }
  return { body: { readings, drives } };
}

/** A pair of levels against a reading's range and order, or '' when they are fine. */
function check(r, warn, crit, name) {
  for (const v of [warn, crit])
    if (v !== null && (v < Number(r.lo) || v > Number(r.hi)))
      return t('monal.bad_range', '{name}: a level must be from {lo} to {hi}.', { name, lo: r.lo, hi: r.hi });
  if (warn !== null && crit !== null && (r.below ? warn < crit : warn > crit))
    return r.below
      ? t('monal.bad_below', '{name}: the warning speed must be over the critical one.', { name })
      : t('monal.bad_order', '{name}: the warning level must be under the critical one.', { name });
  return '';
}

/**
 * Draws the view into `host` and handles it: Save, Back to defaults and Close.
 * @param {HTMLElement} host
 * @param {any} data what GET answered
 * @param {{ onSaved?: (data: any) => void, onClose?: () => void }} [hooks]
 */
export function mountView(host, data, hooks = {}) {
  let current = data;
  let busy = false;
  const alive = () => Boolean(host && host.isConnected && !host.hidden);
  const setBusy = (next) => {
    busy = next;
    for (const btn of host.querySelectorAll('[data-mal-act="save"], [data-mal-act="reset"], [data-mal-act="test"]')) {
      if (btn instanceof HTMLButtonElement) btn.disabled = next;
    }
  };
  const draw = (error = '') => {
    host.innerHTML = viewHtml(current, error);
    if (busy) setBusy(true);
  };
  // a refusal is said under the form, which keeps what was typed so it can be put right
  const refuse = (error) => {
    if (!alive()) return;
    const box = host.querySelector('.mal-error');
    const note = host.querySelector('.mal-note-foot');
    if (!(box instanceof HTMLElement)) return draw(error);
    box.textContent = error;
    box.hidden = false;
    if (note instanceof HTMLElement) note.hidden = true;
  };
  const saved = (next) => {
    if (!alive()) return;
    current = next;
    draw();
    hooks.onSaved?.(next);
  };
  draw();
  host.onclick = async (e) => {
    const act = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-mal-act]'))
      ?.dataset.malAct;
    if (!act) return;
    if (act === 'close') {
      hooks.onClose?.();
      return;
    }
    if (act === 'notifications') {
      const w = /** @type {any} */ (window);
      if (typeof w.openManagementSection === 'function') {
        w.openManagementSection('mgmt-sec-system-group', 'mgmt-pane-notifications');
      } else {
        KibotoEventBus.emit('app:open', { id: 'notifications' });
      }
      return;
    }
    if (act === 'alerts') {
      import('../notif-center/settings.js').then((m) => m.openNotifSettings('alerts')).catch(() => {});
      return;
    }
    if (busy || !alive()) return;
    if (act === 'save') {
      const { body, error } = readForm(host, current);
      if (error) return refuse(error);
      setBusy(true);
      try {
        const next = await api.put(URL, body);
        if (!alive()) return;
        saved(next);
        showToast(t('monal.saved', 'Alert levels saved.'), 'success');
      } catch (err) {
        refuse(err?.message || String(err));
      } finally {
        busy = false;
        if (alive()) setBusy(false);
      }
    } else if (act === 'reset') {
      showConfirmToast(
        t('monal.reset_title', 'Back to defaults?'),
        t('monal.reset_msg', "Every reading goes off again, with Kiboto's own levels. Your own alerts stay."),
        async () => {
          if (busy || !alive()) return;
          setBusy(true);
          try {
            const next = await api.put(URL, { reset: true });
            if (!alive()) return;
            saved(next);
          } catch (err) {
            refuse(err?.message || String(err));
          } finally {
            busy = false;
            if (alive()) setBusy(false);
          }
        }
      );
    } else if (act === 'test') {
      setBusy(true);
      try {
        const res = await api.post('/api/notifications/test', {});
        if (!alive()) return;
        const tested = res && typeof res === 'object' && res.tested_channels ? res.tested_channels : {};
        const keys = Object.keys(tested);
        if (keys.length === 0) {
          showToast(t('monal.test_none', 'No notification channels are enabled yet.'), 'warning');
        } else if (keys.some((k) => Boolean(tested[k]))) {
          showToast(t('monal.test_sent', 'Test alert sent.'), 'success');
        } else {
          showToast(t('monal.test_failed', 'Could not deliver the test alert. Check Notifications settings.'), 'error');
        }
      } catch (err) {
        if (!alive()) return;
        showToast(
          err?.message || t('monal.test_failed', 'Could not deliver the test alert. Check Notifications settings.'),
          'error'
        );
      } finally {
        busy = false;
        if (alive()) setBusy(false);
      }
    }
  };
  return { redraw: draw };
}

/** The levels a History chart marks: [{ value, level, label }] for the readings that are on. */
export function marksFor(data, chart) {
  const byId = Object.fromEntries((data?.readings || []).map((r) => [r.id, r]));
  const pair = (r, prefix, warn = r?.warn, crit = r?.crit) => {
    if (!r?.on) return [];
    const out = [];
    for (const [level, v] of [
      ['warn', warn],
      ['crit', crit],
    ]) {
      if (num(v) === null) continue;
      const value = withUnit(v, r.unit);
      const label = prefix
        ? level === 'warn'
          ? t('monal.mark_warn_of', '{name} warning {value}', { name: prefix, value })
          : t('monal.mark_crit_of', '{name} critical {value}', { name: prefix, value })
        : level === 'warn'
          ? t('monal.mark_warn', 'Warning {value}', { value })
          : t('monal.mark_crit', 'Critical {value}', { value });
      out.push({ value: Number(v), level, label });
    }
    return out;
  };
  if (chart === 'cpu-mem')
    return [...pair(byId.cpu_load, readingName('cpu_load')), ...pair(byId.memory, readingName('memory'))];
  if (chart === 'cpu-temp') return pair(byId.cpu_temp, '');
  if (chart === 'fans') return pair(byId.fan, '');
  if (chart === 'drive-temps') {
    // the lowest of the drives' levels: the first line a drive would cross
    const lowest = (k) => {
      const vals = (data?.drives || []).map((d) => num(d[k])).filter((v) => v !== null);
      return vals.length ? Math.min(...vals) : null;
    };
    return pair(byId.drive_temp, '', lowest('warn'), lowest('crit'));
  }
  return [];
}

/** Loads the levels; null when they can't be read (the charts then draw no lines). */
export async function loadLevels() {
  try {
    return await api.get(URL);
  } catch {
    return null;
  }
}
