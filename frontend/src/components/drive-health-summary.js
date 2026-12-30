/**
 * Drive Health: how a drive compares, for its technical details (the verdict and what to do lead
 * the page itself). The 0-100 score with why it is not 100, how its risk compares with drives in large fleets, what its model
 * is known for, how long an SSD's rated writes last, and its warranty.
 *
 * Every part is drawn only when the server sends it (score, risk, model_note, forecast, signals,
 * warranty.ends): an older server, or a drive with too little history, shows the verdict alone.
 */
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { formatDate, formatNumber } from '../format.js';
import { inUnit, myDrivePrefs, unitText } from './drive-health-prefs.js';

const SEVERITY = { now: 3, soon: 2, watch: 1, ok: 0 };

/** "It runs 6 °C warmer" in °F: the difference grows by 9/5 and the averages are converted. */
function warmerParams(p) {
  if (myDrivePrefs().unit !== 'f') return p;
  const n = (v) => Number(String(v).replace(',', '.'));
  return {
    ...p,
    d: Math.round((n(p.d) * 9) / 5),
    from: Math.round(inUnit(n(p.from))),
    to: Math.round(inUnit(n(p.to))),
  };
}

/** A reason the server sends ({text, text_key, params}) in the reader's language; its temperatures
 *  in the person's unit (°C or °F). */
export function reasonText(r) {
  if (!r) return '';
  if (!r.text_key || !String(r.text_key).includes('.')) return r.text || '';
  const warmer = r.text_key === 'dh.tr.temp';
  const said = t(r.text_key, r.text || '', warmer ? warmerParams(r.params || {}) : r.params || {});
  // a key this page does not know, sent without English words, says nothing (not the key itself)
  if (said === r.text_key) return r.text || '';
  if (warmer) return said.replace(/°C/g, myDrivePrefs().unit === 'f' ? '°F' : '°C');
  return r.text_key === 'dh.tl.hot' ? unitText(said) : said; // "Reached 48 °C (warm from 45 °C)"
}

/** The finding that leads: the most severe one still counted (not acknowledged). */
export function leadFinding(health) {
  const open = (health.findings || []).filter((f) => !f.acknowledged && f.severity && f.severity !== 'ok');
  return open.sort((a, b) => (SEVERITY[b.severity] || 0) - (SEVERITY[a.severity] || 0))[0] || null;
}

/** The 0-100 score with "Why not 100?" (the points each reason took off), or '' without one. */
export function scoreHtml(health) {
  const score = Number(health.score);
  if (!Number.isFinite(score) || health.score === null) return '';
  const reasons = (health.score_reasons || []).filter((r) => r && reasonText(r));
  const why = reasons.length
    ? `<details class="dh-score-why"><summary>${escapeHtml(t('dhp.score_why', 'Why not 100?'))}</summary><ul>${reasons
        .map(
          (r) =>
            `<li><span class="dh-score-pts">${escapeHtml(t('dhp.score_pts', '−{n}', { n: Math.abs(Number(r.points) || 0) }))}</span> ${escapeHtml(reasonText(r))}</li>`
        )
        .join('')}</ul></details>`
    : score < 100
      ? ''
      : `<p class="dh-hint">${escapeHtml(t('dhp.score_full', 'Nothing takes points off.'))}</p>`;
  const band = score > 85 ? 'ok' : score > 60 ? 'watch' : score > 30 ? 'soon' : 'now';
  return `<div class="dh-score is-${band}">
    <p class="dh-score-num" aria-label="${escapeHtml(t('dhp.score_label', 'Health score {n} out of 100', { n: Math.round(score) }))}"><span class="dh-score-value" aria-hidden="true">${escapeHtml(String(Math.round(score)))}</span><span class="dh-score-of" aria-hidden="true">/100</span></p>
    ${why}
  </div>`;
}

/** "About 3× the usual risk: …", or the usual-risk line; '' without a risk from the server. */
export function riskLine(risk) {
  if (!risk || !risk.band) return '';
  const reasons = (risk.reasons || []).map(reasonText).filter(Boolean).join('; ');
  const times = formatNumber(Number(risk.times) || 1, { maximumFractionDigits: 1 });
  if (risk.band === 'typical')
    return t('dhp.risk_typical', 'About the usual risk for a drive: nothing in its readings raises it.');
  return reasons
    ? t('dhp.risk_times', 'About {x}× the usual risk: {why}.', { x: times, why: reasons })
    : t('dhp.risk_times_plain', 'About {x}× the usual risk.', { x: times });
}

/** "This model: about 1.2% a year fail in large fleets (Backblaze, 2025)", or '' when unknown. */
export function modelNoteHtml(note) {
  if (!note || note.afr_pct == null) return '';
  const text = t('dhp.model_note', 'This model: about {p}% a year fail in large fleets (Backblaze, {period}).', {
    p: formatNumber(note.afr_pct, { maximumFractionDigits: 2 }),
    period: note.period || '',
  });
  const link = /^https:\/\//.test(String(note.source_url || ''))
    ? ` <a href="${escapeHtml(note.source_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(t('dhp.model_source', 'Source'))}</a>`
    : '';
  return `${escapeHtml(text)}${link}`;
}

/** "March 2031" from "2031-03". */
export function monthText(ym) {
  const m = /^(\d{4})-(\d{2})/.exec(String(ym || ''));
  return m ? formatDate(new Date(Number(m[1]), Number(m[2]) - 1, 1), { year: 'numeric', month: 'long' }, '') : '';
}

/** How long an SSD's rated writes last at its pace, or '' without a forecast. */
export function forecastLine(f) {
  if (!f) return '';
  const pctLeft =
    f.life_remaining_pct != null ? Math.max(0, Math.min(100, Math.round(Number(f.life_remaining_pct)))) : null;
  if (f.years_left == null) {
    if (pctLeft != null) {
      return t('dhp.forecast_life_pct', '{pct}% rated life remaining.', { pct: pctLeft });
    }
    return '';
  }
  if ((f.basis === 'wear_rate' || f.basis === 'writes') && pctLeft != null) {
    const y = Math.round(Number(f.years_left) * 10) / 10;
    return t(
      'dhp.forecast_rate_pct',
      '~{y, plural, one {# year} other {# years}} left at current rate ({pct}% life remaining).',
      { y, pct: pctLeft }
    );
  }
  const params = { y: Math.round(Number(f.years_left) * 10) / 10, month: monthText(f.replace_by) };
  if (f.capped)
    return t(
      'dhp.forecast_capped',
      'More than {y, plural, one {# year} other {# years}} of rated writes left at this pace.',
      params
    );
  if (!params.month)
    return t(
      'dhp.forecast_short',
      'About {y, plural, one {# year} other {# years}} of rated writes left at this pace.',
      params
    );
  return f.basis === 'tbw'
    ? t(
        'dhp.forecast_tbw',
        "By the maker's write rating: about {y, plural, one {# year} other {# years}} left, until around {month}.",
        params
      )
    : t(
        'dhp.forecast_wear',
        'At the pace of its wear so far: about {y, plural, one {# year} other {# years}} left, until around {month}.',
        params
      );
}

/** The warranty end and the days left, from the server or from the owner's details. */
export function warrantyInfo(health, notes, now = new Date()) {
  const w = health && health.warranty;
  if (w && w.ends) return { ends: w.ends, days: Number(w.days_left) };
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String((notes && notes.warranty_until) || ''));
  if (!m) return null;
  const end = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return { ends: notes.warranty_until, days: Math.round((end.getTime() - today.getTime()) / 86400000) };
}

/** The warranty badge: "Warranty until …", "Warranty ends in 12 days" or "Warranty ended …". */
export function warrantyBadge(info) {
  if (!info || !info.ends) return '';
  const date = formatDate(`${info.ends}T12:00:00`, { dateStyle: 'medium' }, info.ends);
  let text;
  let cls = 'is-ok';
  if (info.days < 0) {
    text = t('dhp.warranty_ended', 'Warranty ended {date}', { date });
    cls = 'is-unknown';
  } else if (info.days <= 60) {
    text = t('dhp.warranty_soon', 'Warranty ends in {n, plural, one {# day} other {# days}}', { n: info.days });
    cls = 'is-watch';
  } else {
    text = t('dhp.warranty_until', 'Warranty until {date}', { date });
  }
  return `<span class="dh-badge ${cls}">${escapeHtml(text)}</span>`;
}

/** "Getting worse: …" for each trend the server found in the stored history (no failure date). */
export function trendLines(trends) {
  return (trends || [])
    .map(reasonText)
    .filter(Boolean)
    .map((why) => t('dhp.trend', 'Getting worse: {why}.', { why }));
}

/** What else points at trouble, beyond the drive's own readings, or '' when not sent. */
export function signalsLine(s) {
  return signalLines(s).join(' ');
}

/**
 * The same as lines: the server's own sentences when it sends them (they say more: how slow), else
 * the counts in one line, else that there is nothing; [] when the server sends no signals.
 */
export function signalLines(s) {
  if (!s) return [];
  const notes = (s.notes || []).map(reasonText).filter(Boolean);
  if (notes.length) return notes;
  const bits = [];
  if (s.kernel_io_errors > 0)
    bits.push(
      t('dhp.sig_io', '{n, plural, one {# read or write error} other {# read or write errors}} in the system log', {
        n: s.kernel_io_errors,
      })
    );
  if (s.pool_checksum_errors > 0)
    bits.push(
      t('dhp.sig_pool', '{n, plural, one {# checksum error} other {# checksum errors}} in its pool', {
        n: s.pool_checksum_errors,
      })
    );
  if (s.slow) bits.push(t('dhp.sig_slow', 'slow to answer'));
  return [
    bits.length
      ? t('dhp.sig_some', 'Beyond its own readings: {list}.', { list: bits.join('; ') })
      : t('dhp.sig_none', 'Beyond its own readings: no errors in the system log or its pool.'),
  ];
}

/** HDD spin-cycle churn advisor line (from cached Start_Stop_Count / Load_Cycle_Count history). */
export function spinChurnHtml(churn) {
  if (!churn || typeof churn !== 'object') return '';
  const ss = churn.start_stop_per_day != null ? Number(churn.start_stop_per_day) : null;
  const lc = churn.load_cycle_per_day != null ? Number(churn.load_cycle_per_day) : null;
  if (churn.high_churn) {
    const msg =
      ss != null && ss > 10
        ? t(
            'dhp.spin_churn_high',
            'Waking about {n, plural, one {# time} other {# times}}/day — frequent spin-ups wear mechanical drives faster.',
            {
              n: Math.round(ss * 10) / 10,
            }
          )
        : t('dhp.spin_load_high', 'Head load cycles averaging ~{n}/day — check spindown and APM settings.', {
            n: formatNumber(lc || 0, { maximumFractionDigits: 1 }),
          });
    const btn = `<button type="button" class="dh-link dh-churn-link" data-dh-open="wake-log">${escapeHtml(
      t('dhp.open_wake_log', 'Check Drive Wake Log')
    )}</button>`;
    return `<span class="dh-churn-warn">${escapeHtml(msg)}</span> ${btn}`;
  }
  if (ss != null) {
    return escapeHtml(
      t('dhp.spin_churn_ok', 'Spin-ups: ~{n}/day (calm).', {
        n: Math.round(ss * 10) / 10,
      })
    );
  }
  return '';
}

/** NVMe PCIe link negotiation check line (flags slot/riser speed or lane width downgrades). */
export function pcieLinkHtml(link) {
  if (!link || typeof link !== 'object') return '';
  const curW = Number(link.current_width || 0);
  const maxW = Number(link.max_width || 0);
  const curS = String(link.current_speed || '').trim();
  const maxS = String(link.max_speed || '').trim();
  if (link.downgraded) {
    const curDesc = [curW ? `x${curW}` : '', curS].filter(Boolean).join(' · ');
    const maxDesc = [maxW ? `x${maxW}` : '', maxS].filter(Boolean).join(' · ');
    return `<span class="dh-pcie-warn">${escapeHtml(
      t('dhp.pcie_downgraded', 'PCIe link downgraded: running at {cur} instead of rated {max}.', {
        cur: curDesc || '—',
        max: maxDesc || '—',
      })
    )}</span>`;
  }
  if (curW > 0 && curS) {
    return escapeHtml(t('dhp.pcie_ok', 'PCIe link: x{w} · {speed}.', { w: curW, speed: curS }));
  }
  return '';
}

/** The lines under a verdict that apply (risk, model, forecast, spin_churn, pcie_link, trends, signals). */
function outlookLines(health) {
  return [
    ['risk', escapeHtml(riskLine(health.risk))],
    ['model', modelNoteHtml(health.model_note)],
    ['forecast', escapeHtml(forecastLine(health.forecast))],
    ['spin_churn', spinChurnHtml(health.spin_churn)],
    ['pcie_link', pcieLinkHtml(health.pcie_link)],
    ...trendLines(health.trends).map((line) => ['trend', escapeHtml(line)]),
    ...signalLines(health.signals).map((line) => ['signals', escapeHtml(line)]),
  ].filter(([, html]) => html);
}

/**
 * How the drive compares, for "Technical details": the score with why it is not 100, its risk, its
 * model, its forecast, the trends and signals, and the warranty badge; '' when none is sent. The
 * verdict itself and what to do lead the page (the verdict card), so they are not repeated here.
 */

/**
 * Fault tolerance (number of drive failures tolerated without data loss) computed purely from
 * cached pool metadata (/api/storage/pools) — zero extra disk wakes.
 * Returns null when the drive is not in a known pool.
 */
export function poolFaultTolerance(pool) {
  if (!pool || !pool.name) return null;
  const meta = pool.toleranceMeta || pool;
  const type = String(meta.poolType || pool.poolType || pool.pool_type || '').toLowerCase();
  const rawProf = String(meta.fsProfile || pool.fsProfile || pool.fs_profile || '').toLowerCase();
  const parts = rawProf.split(/[+,/\s]+/).filter(Boolean);
  const count = Number(
    meta.memberCount || pool.memberCount || (Array.isArray(pool.others) ? pool.others.length + 1 : 0)
  );
  const parityDrives = meta.parityDrives ?? pool.parityDrives;

  if (typeof parityDrives === 'number' && parityDrives > 0) return parityDrives;
  if (parts.some((p) => p === 'raidz3' || p === 'raid1c4')) return 3;
  if (parts.some((p) => p === 'raidz2' || p === 'raid6' || p === 'raid1c3' || p === 'parity2') || type === 'md_raid6')
    return 2;
  if (
    pool.copies ||
    type === 'md_raid1' ||
    type === 'md_raid5' ||
    type === 'md_raid10' ||
    parts.some((p) => ['mirror', 'raid1', 'raid10', 'raidz', 'raidz1', 'raid5', 'parity1'].includes(p))
  ) {
    if (type === 'md_raid1' && count > 2) return Math.max(1, count - 1);
    return 1;
  }
  return 0;
}

/**
 * Pool fault-tolerance & blast-radius pill HTML (e.g. "Media · 1-drive fault tolerance" or
 * "Scratch · No redundancy — back up first"). Empty string when the drive is not in a pool.
 */
export function poolTolerancePillHtml(pool, opts = {}) {
  const tol = poolFaultTolerance(pool);
  if (tol === null) return '';
  const compact = Boolean(opts.compact);
  const full =
    tol > 0
      ? t('dhp.pool_tolerance', '{pool} · {n, plural, one {#-drive fault tolerance} other {#-drive fault tolerance}}', {
          pool: pool.name,
          n: tol,
        })
      : t('dhp.pool_no_redundancy', '{pool} · No redundancy — back up first', { pool: pool.name });
  const label = compact
    ? tol > 0
      ? t('dhp.pool_tolerance_short', '{n, plural, one {#-drive tolerance} other {#-drive tolerance}}', { n: tol })
      : t('dhp.pool_no_redundancy_short', 'No redundancy')
    : full;
  const cls = tol > 0 ? 'is-ok' : 'is-warn';
  return `<span class="dh-pool-pill ${cls}${compact ? ' is-compact' : ''}" data-dh-pool-tolerance="${tol}" title="${escapeHtml(full)}">${escapeHtml(label)}</span>`;
}

export function summaryCardHtml(health, notes, pool = null) {
  const lines = outlookLines(health);
  const badge = warrantyBadge(warrantyInfo(health, notes));
  const poolPill = poolTolerancePillHtml(pool);
  const badges = [poolPill, badge].filter(Boolean).join(' ');
  const score = scoreHtml(health);
  if (!lines.length && !badges && !score) return '';
  return `<div class="dh-summary">
    <div class="dh-summary-main">
      ${lines.length ? `<ul class="dh-lines">${lines.map(([k, html]) => `<li data-dh-line="${k}">${html}</li>`).join('')}</ul>` : ''}
      ${badges ? `<div class="dh-badges">${badges}</div>` : ''}
    </div>
    ${score}
  </div>`;
}
