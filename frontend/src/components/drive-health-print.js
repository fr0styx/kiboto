/**
 * Drive Health: one drive's health report as a page to print, or to keep as a PDF ("Save as PDF"
 * in the browser's print dialog). It holds what the text report has (findings, self-tests, history,
 * the full S.M.A.R.T. output) plus the score, the risk lines, what changed and every reading in
 * words. It is printed from a hidden frame: nothing opens in a new tab and no pop-up is blocked.
 */
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { formatBytes, formatDateTime } from '../format.js';
import { findingText, labelText, warrantyText } from './drive-health-report.js';
import { forecastLine, riskLine, signalLines, reasonText, warrantyInfo, leadFinding } from './drive-health-summary.js';
import { groupByDay } from './drive-health-timeline.js';
import { mergeTests, reportHtml } from './drive-health-tests.js';
import { degrees, unitText } from './drive-health-prefs.js';

// Print colours: named ones only (the page is printed on paper, not themed)
const STYLE = `
  body { font: 11pt/1.45 system-ui, sans-serif; color: black; margin: 24px; }
  h1 { font-size: 18pt; margin: 0 0 4px; } h2 { font-size: 13pt; margin: 20px 0 6px; border-bottom: 1px solid silver; padding-bottom: 2px; }
  h3 { font-size: 11pt; margin: 10px 0 2px; } p { margin: 4px 0; } .muted { color: dimgray; }
  table { border-collapse: collapse; width: 100%; } th, td { text-align: left; padding: 3px 8px 3px 0; vertical-align: top; border-bottom: 1px solid gainsboro; }
  th { font-weight: 600; } .verdict { font-size: 14pt; font-weight: 700; } .score { font-size: 24pt; font-weight: 800; }
  ul { margin: 4px 0; padding-left: 18px; } pre { white-space: pre-wrap; font-size: 8pt; border: 1px solid silver; padding: 8px; }
  .report { font-size: 9pt; margin: 0 0 6px 12px; } .report h5 { font-size: 9pt; margin: 6px 0 2px; }
  section { break-inside: avoid-page; } .card { break-inside: avoid; margin-bottom: 8px; }
  @page { margin: 16mm; }
`;

const DOCTYPE = '<!DOCTYPE html>'; // standards mode in the frame
const esc = (v) => escapeHtml(String(v ?? ''));
const when = (ts) => (ts ? formatDateTime(ts, undefined, '') : '');
const rows = (pairs) =>
  `<table>${pairs
    .filter(([, v]) => v !== null && v !== undefined && v !== '')
    .map(([k, v]) => `<tr><th scope="row">${esc(k)}</th><td>${esc(v)}</td></tr>`)
    .join('')}</table>`;

function identitySection(d, detail, health, notes) {
  const id = health.identity || {};
  const w = warrantyInfo(health, notes);
  return rows([
    [t('dh.r_model', 'Model'), d.model || detail?.model],
    [t('dh.r_serial', 'Serial number'), d.serial || detail?.serial],
    [t('dh.a_firmware', 'Firmware'), id.firmware],
    [
      t('dh.a_size', 'Size'),
      id.capacity_bytes || d.capacity_bytes ? formatBytes(id.capacity_bytes || d.capacity_bytes, { si: true }) : '',
    ],
    [t('dh.rep_device', 'Device'), [d.dev, d.role].filter(Boolean).join(', ')],
    [t('dh.r_hours', 'Hours powered on'), detail?.power_on_hours ?? d.power_on_hours],
    [t('dh.r_temp', 'Temperature'), d.temp != null ? degrees(d.temp) : ''],
    [t('dh.n_bought', 'Bought'), notes?.bought],
    [t('dh.n_warranty', 'Warranty'), w ? warrantyText(w.ends) : ''],
    [t('dh.n_note', 'Note'), notes?.note],
  ]);
}

function verdictSection(health) {
  const lead = leadFinding(health);
  const score =
    health.score != null
      ? `<p><span class="score">${esc(Math.round(health.score))}</span><span class="muted">/100</span></p>${
          (health.score_reasons || []).length
            ? `<ul>${health.score_reasons.map((r) => `<li>${esc(t('dhp.score_pts', '−{n}', { n: Math.abs(Number(r.points) || 0) }))} ${esc(reasonText(r))}</li>`).join('')}</ul>`
            : ''
        }`
      : '';
  const lines = [riskLine(health.risk), forecastLine(health.forecast), ...signalLines(health.signals)].filter(Boolean);
  const model =
    health.model_note && health.model_note.afr_pct != null
      ? t('dhp.model_note', 'This model: about {p}% a year fail in large fleets (Backblaze, {period}).', {
          p: health.model_note.afr_pct,
          period: health.model_note.period || '',
        })
      : '';
  const findings = (health.findings || []).filter((f) => f.severity !== 'ok');
  return `<p class="verdict">${esc(labelText(health))}</p>
    ${lead ? `<p><strong>${esc(t('dh.what_to_do', 'What to do:'))}</strong> ${esc(findingText(lead, 'action'))}</p>` : ''}
    ${score}${[...lines, model]
      .filter(Boolean)
      .map((l) => `<p>${esc(l)}</p>`)
      .join('')}
    ${
      findings.length
        ? findings
            .map(
              (f) =>
                `<div class="card"><h3>${esc(findingText(f, 'title'))}</h3><p>${esc(findingText(f, 'detail'))}</p><p><strong>${esc(t('dh.what_to_do', 'What to do:'))}</strong> ${esc(findingText(f, 'action'))}</p></div>`
            )
            .join('')
        : `<p>${esc(t('dh.all_good', 'No sign of trouble. Nothing to do.'))}</p>`
    }`;
}

function timelineSection(events) {
  const groups = groupByDay(events);
  if (!groups.length)
    return `<p class="muted">${esc(t('dhp.tl_none', 'Nothing has changed in the last 90 days.'))}</p>`;
  return groups
    .map(
      (g) =>
        `<h3>${esc(formatDateTime(g.ts, { dateStyle: 'medium' }, g.day))}</h3><ul>${g.events.map((e) => `<li>${esc(reasonText(e))}</li>`).join('')}</ul>`
    )
    .join('');
}

function testsSection(tests, detail) {
  const runs = mergeTests(tests && tests.history, detail && detail.self_test_log);
  if (!runs.length)
    return `<p class="muted">${esc(t('dh.no_tests', 'No self-test has been run from Kiboto yet.'))}</p>`;
  return `<table><tbody>${runs
    .map(
      (r) =>
        `<tr><td>${esc(r.long ? t('dh.test_long', 'Long test') : t('dh.test_short', 'Short test'))}</td><td>${esc(r.passed ? t('dh.test_passed', 'Passed') : r.status || t('dh.test_failed', 'Failed'))}</td><td>${esc(r.ts ? when(r.ts) : r.hours ? t('dhp.test_at_hours', 'at {h} hours on', { h: r.hours }) : '')}</td></tr>${
          r.report ? `<tr><td colspan="3"><div class="report">${reportHtml(r.report)}</div></td></tr>` : ''
        }`
    )
    .join('')}</tbody></table>`;
}

function readingsSection(cards) {
  if (!cards || !cards.length) return '';
  return cards
    .map(
      (c) =>
        `<div class="card"><h3>${esc(c.name)}</h3><p>${esc(c.meaning)}</p><p class="muted">${esc(t('dhr.normal', 'Normal'))}: ${esc(c.normal)} · ${esc(t('dhr.todo', 'What to do'))}: ${esc(c.todo)}</p></div>`
    )
    .join('');
}

function historySection(history, counterName) {
  if (!history || !history.samples) return '';
  const lines = [];
  if (history.temp)
    lines.push(
      unitText(
        t('dh.h_temp', 'Temperature: {min}–{max} °C, average {avg} °C', {
          min: Math.round(history.temp.min),
          max: Math.round(history.temp.max),
          avg: history.temp.avg,
        })
      )
    );
  for (const [key, c] of Object.entries(history.counters || {}))
    lines.push(`${counterName(key)}: ${c.first} → ${c.last}`);
  return `<ul>${lines.map((l) => `<li>${esc(l)}</li>`).join('')}</ul>`;
}

/** The report as a whole HTML page. */
export function reportPageHtml(ctx) {
  const { drive, detail, tests, history, notes, timeline, cards, now = new Date(), counterName = (k) => k } = ctx;
  const d = drive || {};
  const health = (detail && detail.drive_health) || d;
  const name = d.model || d.dev || '';
  const section = (title, body) => (body ? `<section><h2>${esc(title)}</h2>${body}</section>` : '');
  return `${DOCTYPE}<html lang="${esc(document.documentElement.lang || 'en')}"><head><meta charset="utf-8"><title>${esc(t('dh.rep_title', 'Drive Health report: {name}', { name }))}</title><style>${STYLE}</style></head><body>
    <h1>${esc(t('dh.rep_title', 'Drive Health report: {name}', { name }))}</h1>
    <p class="muted">${esc(t('dh.rep_made', 'Made by Kiboto on {date}', { date: formatDateTime(now.getTime(), undefined, '') }))}</p>
    ${section(t('dh.about', 'About this drive'), identitySection(d, detail, health, notes))}
    ${section(t('dh.verdict', 'What we found'), verdictSection(health))}
    ${timeline ? section(t('dhp.tl_title', 'What changed'), timelineSection(timeline)) : ''}
    ${section(t('dh.self_tests', 'Self-tests'), testsSection(tests, detail))}
    ${section(t('dh.all_readings', 'All readings'), readingsSection(cards))}
    ${section(t('dh.history', 'History (30 days)'), historySection(history, counterName))}
    ${detail && detail.raw ? section(t('dh.rep_raw', 'Full S.M.A.R.T. output'), `<pre>${esc(String(detail.raw).trimEnd())}</pre>`) : ''}
  </body></html>`;
}

/** Prints the report from a hidden frame (the print dialog offers "Save as PDF"). */
export function printReport(ctx, doc = document) {
  doc.getElementById('dh-print-frame')?.remove();
  const frame = doc.createElement('iframe');
  frame.id = 'dh-print-frame';
  frame.className = 'dh-print-frame';
  frame.title = t('dhp.print_title', 'Health report to print');
  frame.setAttribute('aria-hidden', 'true');
  frame.tabIndex = -1;
  frame.addEventListener('load', () => {
    const win = frame.contentWindow;
    if (!win) return;
    win.addEventListener('afterprint', () => frame.remove());
    win.focus();
    win.print();
  });
  frame.srcdoc = reportPageHtml(ctx);
  doc.body.append(frame);
  return frame;
}
