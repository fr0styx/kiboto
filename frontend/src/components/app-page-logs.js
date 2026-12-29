/**
 * The Logs tab of an app's page (appcv-e; board AppsInspectorPhone): every part's log at once ("All
 * parts", newest at the bottom, each line with its part) or one part's; a time range or a number of
 * lines; Live, which follows each part's log as it is written; "Find in the log"; Copy and Download.
 * Each entry is two lines: the time, the part and a Warning or Error mark, then the message wrapped,
 * so nothing scrolls sideways. The lines are the server's (GET …/logs and …/logs/stream), read with
 * the rights the person has (containers:read); nothing is kept after the tab closes.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { signedUrl } from '../signed-url.js';
import { showToast } from '../toast.js';
import { copyText } from '../utils.js';
import { formatTime } from '../format.js';
import { iconSvg } from './apps-icons.js';

/**
 * The ranges: [value, the lines asked for, how far back in ms (0: no limit)].
 * @type {Array<[string, number, number]>}
 */
export const RANGES = [
  ['hour', 2000, 3600e3],
  ['day', 2000, 86400e3],
  ['200', 200, 0],
  ['1000', 1000, 0],
];
const KEEP = 4000; // lines kept on the page while live

const rangeName = (id) =>
  ({
    hour: t('mgmt.range_1h', 'Last hour'),
    day: t('mgmt.range_24h', 'Last 24 hours'),
    200: t('apcv.range_200', 'Last 200 lines'),
    1000: t('apcv.range_1000', 'Last 1000 lines'),
  })[id] || id;

/** A line's level, read from its words: 'error', 'warn' or ''. */
export function levelOf(msg) {
  const s = String(msg || '');
  if (/\b(error|err|fatal|critical|panic|exception|traceback)\b/i.test(s)) return 'error';
  if (/\b(warn|warning)\b/i.test(s)) return 'warn';
  return '';
}

/** Whether a line is within the range (a line without a time is always kept). */
export function inRange(line, range, now = Date.now()) {
  const span = (RANGES.find((r) => r[0] === range) || RANGES[0])[2];
  if (!span || !line.ts) return true;
  const at = Date.parse(line.ts);
  return Number.isNaN(at) || at >= now - span;
}

/** The parts' lines as one log, oldest first; each line carries its part. */
export function mergeLines(lists) {
  const all = [];
  for (const { part, lines } of lists) for (const l of lines || []) all.push({ ...l, part });
  return all
    .map((l, i) => ({ l, i }))
    .sort((a, b) => String(a.l.ts).localeCompare(String(b.l.ts)) || a.i - b.i)
    .map((x) => x.l);
}

/** The log as text, for Copy and Download: time, part and message, one line each. */
export function logText(lines, many) {
  return lines.map((l) => [l.ts, many ? `[${l.part}]` : '', l.msg].filter(Boolean).join(' ')).join('\n');
}

/** The time as the reader's clock says it (the line's own text when it is not a time). */
function timeOf(ts) {
  const at = Date.parse(ts || '');
  return Number.isNaN(at) ? '' : formatTime(new Date(at), { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

/** One entry: time, part and level, then the message. */
export function entryHtml(l, many) {
  const level = levelOf(l.msg);
  const word = level === 'error' ? t('ui.error', 'Error') : level === 'warn' ? t('toast.warning', 'Warning') : '';
  return html`<li class="apl-entry" data-level="${level}"><span class="apl-meta"><time class="apl-time">${timeOf(l.ts)}</time>${many ? html`<span class="apl-part">${l.part}</span>` : ''}${word ? html`<span class="apl-level">${word}</span>` : ''}</span><span class="apl-msg">${l.msg}</span></li>`;
}

function toolsHtml(parts) {
  return html`<div class="apl-tools">
    <label class="apg-pick"><span class="sr-only">${t('fmcfg.parts', 'Part')}</span>
      <select class="apg-select" data-apl-part>${parts.length > 1 ? html`<option value="">${t('apcv.all_parts', 'All parts')}</option>` : ''}${parts.map((p) => html`<option value="${p.id}">${p.service || p.name}</option>`)}</select></label>
    <label class="apg-pick"><span class="sr-only">${t('apcv.range', 'How far back')}</span>
      <select class="apg-select" data-apl-range>${RANGES.map(([id]) => html`<option value="${id}">${rangeName(id)}</option>`)}</select></label>
    <label class="apl-live"><span id="apl-live-l">${t('vcon.st_live', 'Live')}</span><input type="checkbox" role="switch" class="aps-switch" data-apl-live aria-labelledby="apl-live-l"></label>
  </div>
  <div class="apl-search-row">
    <label class="apl-find">${iconSvg('search', 'aps-ic')}<input type="search" data-apl-find placeholder="${t('apcv.find', 'Find in the log')}" aria-label="${t('apcv.find', 'Find in the log')}" data-i18n-aria-label="apcv.find"></label>
    <div class="apl-sev-bar" role="group" aria-label="${t('apcv.sev_group', 'Filter by severity')}" data-apl-sev-bar>
      <button type="button" class="apl-sev-chip is-active" data-apl-sev="all" aria-pressed="true">${t('apcv.sev_all', 'All')}</button>
      <button type="button" class="apl-sev-chip is-error" data-apl-sev="error" aria-pressed="false">${t('apcv.sev_errors', 'Errors')} <span class="apl-sev-n" data-apl-sev-n="error">0</span></button>
      <button type="button" class="apl-sev-chip is-warn" data-apl-sev="warn" aria-pressed="false">${t('apcv.sev_warnings', 'Warnings')} <span class="apl-sev-n" data-apl-sev-n="warn">0</span></button>
    </div>
  </div>`;
}

/**
 * Fills the Logs tab.
 * @param {HTMLElement} panel
 * @param {Array<any>} parts the app's containers
 * @param {{ phone?: boolean, fetchLines?: (part: any, tail: number) => Promise<any>, source?: (url: string) => any, now?: () => number }} [opts]
 */
export function mountLogs(panel, parts, opts = {}) {
  const now = opts.now || (() => Date.now());
  const read =
    opts.fetchLines || ((p, tail) => api.get(`/api/docker/containers/${encodeURIComponent(p.id)}/logs?tail=${tail}`));
  const open = opts.source || ((url) => new EventSource(signedUrl(url)));
  panel.innerHTML = html`<div class="apl">
    ${toolsHtml(parts)}
    <ol class="apl-list" aria-live="off" data-apl-list tabindex="0" aria-label="${t('acv.logs', 'Logs')}" data-i18n-aria-label="acv.logs"></ol>
    <div class="apl-foot"><p class="apl-count" data-apl-count role="status"></p>
      <button type="button" class="aps-pill" data-apl-copy>${t('appaccess.copy', 'Copy')}</button>
      <button type="button" class="aps-pill apl-dl" data-apl-download aria-label="${t('preview.download', 'Download')}" data-i18n-aria-label="preview.download">${iconSvg('M12 4v11 M7 10l5 5 5-5 M5 20h14', 'aps-ic')}<span class="apl-dl-word">${t('preview.download', 'Download')}</span></button>
    </div>
  </div>`;
  const $ = (sel) => /** @type {any} */ (panel.querySelector(sel));
  const list = $('[data-apl-list]');
  /** @type {Array<any>} */
  let lines = [];
  /** @type {Array<any>} */
  let sources = [];
  let reading = 0;
  /** @type {'all' | 'error' | 'warn'} */
  let sevFilter = 'all';
  /** @type {ReturnType<typeof setTimeout> | null} */
  let findTimer = null;
  const clearFindTimer = () => {
    if (findTimer !== null) {
      clearTimeout(findTimer);
      findTimer = null;
    }
  };
  const chosen = () => {
    const id = $('[data-apl-part]').value;
    return id ? parts.filter((p) => p.id === id) : parts;
  };
  const many = () => chosen().length > 1;
  const baseLines = () => {
    const q = String($('[data-apl-find]').value || '').toLowerCase();
    const range = $('[data-apl-range]').value;
    return lines.filter((l) => inRange(l, range, now()) && (!q || String(l.msg).toLowerCase().includes(q)));
  };
  const shown = () => {
    const base = baseLines();
    if (sevFilter === 'all') return base;
    return base.filter((l) => levelOf(l.msg) === sevFilter);
  };
  const draw = () => {
    const atEnd = list.scrollTop + list.clientHeight >= list.scrollHeight - 24;
    const base = baseLines();
    let errN = 0;
    let warnN = 0;
    for (const l of base) {
      const lv = levelOf(l.msg);
      if (lv === 'error') errN += 1;
      else if (lv === 'warn') warnN += 1;
    }
    const errEl = $('[data-apl-sev-n="error"]');
    if (errEl) errEl.textContent = String(errN);
    const warnEl = $('[data-apl-sev-n="warn"]');
    if (warnEl) warnEl.textContent = String(warnN);
    const rows = sevFilter === 'all' ? base : base.filter((l) => levelOf(l.msg) === sevFilter);
    list.innerHTML = String(html`${rows.map((l) => entryHtml(l, many()))}`);
    $('[data-apl-count]').textContent = rows.length
      ? t('apcv.count', 'Newest at the bottom · Lines: {count}', { count: rows.length })
      : t('apcv.no_lines', 'No lines in this range.');
    if (atEnd || !list.dataset.drawn) list.scrollTop = list.scrollHeight; // stays at the newest unless scrolled up
    list.dataset.drawn = '1';
  };
  const stop = () => {
    clearFindTimer();
    for (const s of sources) {
      try {
        s.close();
      } catch (_) {}
    }
    sources = [];
  };
  const follow = () => {
    stop();
    for (const p of chosen()) {
      const s = open(`/api/docker/containers/${encodeURIComponent(p.id)}/logs/stream?tail=1&follow=1`);
      s.onmessage = (e) => {
        try {
          const item = JSON.parse(e.data);
          if (!item || item.msg === undefined) return;
          const part = p.service || p.name;
          // the stream starts with the last line already read: it is not shown twice
          if (lines.slice(-20).some((l) => l.part === part && l.ts === item.ts && l.msg === item.msg)) return;
          lines.push({ ...item, part });
          if (lines.length > KEEP) lines.splice(0, lines.length - KEEP);
          draw();
        } catch (_) {}
      };
      s.addEventListener?.('done', () => s.close());
      sources.push(s);
    }
  };
  const load = async () => {
    const mine = ++reading;
    const tail = (RANGES.find((r) => r[0] === $('[data-apl-range]').value) || RANGES[0])[1];
    $('[data-apl-count]').textContent = t('ci.fetching_logs', 'Fetching logs…');
    const got = await Promise.all(
      chosen().map((p) =>
        read(p, tail)
          .then((res) => ({ part: p.service || p.name, lines: res?.lines || [] }))
          .catch(() => ({ part: p.service || p.name, lines: [] }))
      )
    );
    if (mine !== reading) return; // another choice was made meanwhile
    lines = mergeLines(got).filter((l) => typeof l === 'object' && l.msg !== undefined);
    draw();
    if ($('[data-apl-live]').checked) follow();
  };
  panel.addEventListener('change', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.matches('[data-apl-live]')) return /** @type {HTMLInputElement} */ (el).checked ? follow() : stop();
    if (el.matches('[data-apl-part], [data-apl-range]')) {
      stop();
      load();
    }
  });
  panel.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!el.matches('[data-apl-find]')) return;
    clearFindTimer();
    if (!el.value) {
      draw();
    } else {
      findTimer = setTimeout(() => {
        findTimer = null;
        draw();
      }, 100);
    }
  });
  panel.addEventListener('click', (e) => {
    const sevBtn = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (e.target)?.closest?.('[data-apl-sev]')
    );
    if (sevBtn) {
      const next = /** @type {'all' | 'error' | 'warn'} */ (sevBtn.dataset.aplSev || 'all');
      sevFilter = next;
      panel.querySelectorAll('[data-apl-sev]').forEach((b) => {
        const active = /** @type {HTMLElement} */ (b).dataset.aplSev === sevFilter;
        b.classList.toggle('is-active', active);
        b.setAttribute('aria-pressed', String(active));
      });
      draw();
      return;
    }
    const el = e.target instanceof Element ? e.target : null;
    if (el?.closest('[data-apl-copy]'))
      copyText(logText(shown(), many())).then(() =>
        showToast(t('toast.container_logs_copied_to_clipboard', 'Container logs copied to clipboard.'), 'success')
      );
    if (el?.closest('[data-apl-download]')) download(logText(shown(), many()), parts);
  });
  load();
  return { dispose: stop, reload: load };
}

/** Saves the log shown as a text file named after the app. */
function download(text, parts) {
  const name = String(parts[0]?.stack || parts[0]?.name || 'app').replace(/[^\w.-]+/g, '-');
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = `${name}.log`;
  a.click();
  URL.revokeObjectURL(url);
}
