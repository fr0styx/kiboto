/**
 * Drive Health, "All readings": one card per reading in plain words. What the reading is, what
 * is normal, what this drive's value means and what to do about it. Built from the stored values
 * (/api/drives/attributes, latest of each) and, before those load, the live reading's metrics.
 * The raw table and "Every value" stay below the cards for whoever wants the numbers.
 *
 * The rules follow the same sources as the verdict (backend/drive_health.py): the counters
 * Backblaze found to predict failure (5, 187, 188, 197, 198), plus the NVMe health log.
 */
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { formatNumber } from '../format.js';
import { unitText } from './drive-health-prefs.js';

const OK = 'ok';
const WATCH = 'watch';
const BAD = 'soon';

const n = (v) => formatNumber(v);

/** The latest raw (or normalized, for SSD life) value of each reading this drive has. */
export function latestValues(attrs, metrics = {}, temp = null) {
  /** @type {Record<string, {raw: number, value?: number, thresh?: number}>} */
  const out = {};
  for (const [id, a] of Object.entries(attrs || {})) {
    out[id] = { raw: a.raw, value: a.value, thresh: a.thresh };
  }
  // before the stored values arrive (or for a drive never read awake): the live reading's metrics
  const fromMetrics = {
    5: metrics.realloc,
    197: metrics.pending,
    198: metrics.offline,
    199: metrics.crc,
    'nvme.percentage_used': metrics.nvme_used,
    'nvme.available_spare': metrics.nvme_spare,
    'nvme.available_spare_threshold': metrics.nvme_spare_thresh,
    'nvme.media_errors': metrics.nvme_media_err,
  };
  for (const [id, v] of Object.entries(fromMetrics)) {
    if (!(id in out) && v != null) out[id] = { raw: Number(v) };
  }
  if (!('nvme.critical_warning' in out) && metrics.critical_warning != null) {
    out['nvme.critical_warning'] = { raw: parseInt(String(metrics.critical_warning), 16) || 0 };
  }
  if (!('194' in out) && !('190' in out) && temp != null) out['194'] = { raw: Number(temp) };
  return out;
}

/** A counter that should stay at zero: what a value above it means, and what to do. */
function zeroCounter(id, name, what, bad, todo, level = WATCH) {
  return {
    ids: [id],
    name,
    what,
    normal: () => t('dhr.normal_zero', '0. Most healthy drives never count any.'),
    judge: (v) => (v.raw > 0 ? level : OK),
    meaning: (v) => (v.raw > 0 ? bad(v.raw) : t('dhr.zero_now', 'None so far.')),
    todo: (lvl) => (lvl === OK ? t('dhr.todo_nothing', 'Nothing.') : todo()),
  };
}

const SECTORS_TODO = () =>
  t(
    'dhr.todo_sectors',
    'Keep your backup current and run a long self-test. If the number keeps rising, plan to replace the drive.'
  );

// The cards, in the order they are shown. Each has the ids it covers (the first one present is used).
const CARDS = () => [
  zeroCounter(
    '5',
    () => t('dhr.realloc_name', 'Replaced sectors (5)'),
    () =>
      t(
        'dhr.realloc_what',
        'Spots on the disk that went bad and were swapped for spare ones. The data was moved; nothing is lost yet.'
      ),
    (v) =>
      t(
        'dhr.realloc_bad',
        '{n, plural, one {# sector was} other {# sectors were}} replaced. A few that stay put are common; a number that grows means the surface is wearing.',
        { n: v }
      ),
    SECTORS_TODO
  ),
  {
    ids: ['9'],
    name: () => t('dhr.hours_name', 'Hours powered on (9)'),
    what: () => t('dhr.hours_what', 'How long the drive has been running in all.'),
    normal: () => t('dhr.hours_normal', 'Hard drives are built for about five years (43,800 hours) of running.'),
    judge: () => OK,
    meaning: (v) =>
      t('dhr.hours_now', '{h} hours, about {y, plural, one {# year} other {# years}}.', {
        h: n(v.raw),
        y: Math.round((v.raw / 8766) * 10) / 10,
      }),
    todo: () => t('dhr.todo_age', 'Nothing on its own. An older drive is a reason to keep its backup current.'),
  },
  zeroCounter(
    '10',
    () => t('dhr.spin_name', 'Spin-up retries (10)'),
    () => t('dhr.spin_what', 'Times the motor needed more than one try to bring the platters up to speed.'),
    (v) =>
      t('dhr.spin_bad', '{n, plural, one {# retry} other {# retries}}: the motor or its power had trouble.', { n: v }),
    () => t('dhr.todo_spin', 'Check the power cable and the power supply. If it keeps counting, replace the drive.')
  ),
  {
    ids: ['12'],
    name: () => t('dhr.cycles_name', 'Times switched on (12)'),
    what: () => t('dhr.cycles_what', 'How often the drive was powered up.'),
    normal: () => t('dhr.cycles_normal', 'Any number; a drive in a NAS that runs all day counts few.'),
    judge: () => OK,
    meaning: (v) => t('dhr.cycles_now', '{n, plural, one {# time} other {# times}}.', { n: v.raw }),
    todo: () => t('dhr.todo_nothing', 'Nothing.'),
  },
  zeroCounter(
    '184',
    () => t('dhr.e2e_name', 'Errors inside the drive (184)'),
    () => t('dhr.e2e_what', "Data that changed on its way through the drive's own memory."),
    (v) =>
      t('dhr.e2e_bad', '{n, plural, one {# time} other {# times}} the drive caught its own data going wrong.', {
        n: v,
      }),
    () => t('dhr.todo_replace', 'Copy what matters to another drive and replace this one.'),
    BAD
  ),
  zeroCounter(
    '187',
    () => t('dhr.uncorr_name', 'Reads it could not fix (187)'),
    () => t('dhr.uncorr_what', 'Reads the drive could not correct, even with its error correction.'),
    (v) =>
      t('dhr.uncorr_bad', '{n, plural, one {# read} other {# reads}} failed. Files in those spots may be damaged.', {
        n: v,
      }),
    SECTORS_TODO,
    BAD
  ),
  {
    ...zeroCounter(
      '188',
      () => t('dhr.timeout_name', 'Command timeouts (188)'),
      () => t('dhr.timeout_what', 'Requests the drive did not answer in time.'),
      (v) =>
        t(
          'dhr.timeout_bad',
          '{n, plural, one {# timeout} other {# timeouts}}. Often a loose cable or weak power, sometimes the drive.',
          { n: v }
        ),
      () =>
        t('dhr.todo_cable', 'Reseat or replace the cable and check the power supply. Watch whether it keeps counting.')
    ),
    normal: () =>
      t('dhr.timeout_normal', '0, or a few from long ago. Some makers pack several counters into this one number.'),
  },
  {
    ids: ['194', '190'],
    name: () => t('dhr.temp_name', 'Temperature'),
    what: () => t('dhr.temp_what', 'How warm the drive is now.'),
    normal: () => unitText(t('dhr.temp_normal', 'Hard drives: 25 to 45 °C. NVMe drives: up to about 70 °C.')),
    judge: (v, ctx) => (v.raw >= ctx.hot ? BAD : v.raw >= ctx.warm ? WATCH : OK),
    meaning: (v) => unitText(t('dhr.temp_now', '{n} °C now.', { n: n(v.raw) })),
    todo: (lvl) =>
      lvl === OK
        ? t('dhr.todo_nothing', 'Nothing.')
        : t('dhr.todo_cool', 'Check the fans and that air can reach the drive. Heat wears drives faster.'),
  },
  zeroCounter(
    '196',
    () => t('dhr.events_name', 'Replacement events (196)'),
    () => t('dhr.events_what', 'How many times the drive tried to swap a bad spot for a spare.'),
    (v) =>
      t('dhr.events_bad', '{n, plural, one {# attempt} other {# attempts}}. Read it together with replaced sectors.', {
        n: v,
      }),
    SECTORS_TODO
  ),
  zeroCounter(
    '197',
    () => t('dhr.pending_name', 'Sectors waiting to be replaced (197)'),
    () =>
      t(
        'dhr.pending_what',
        'Spots the drive could not read. They are swapped for spares the next time they are written.'
      ),
    (v) =>
      t(
        'dhr.pending_bad',
        '{n, plural, one {# sector} other {# sectors}} could not be read. Files there may be damaged.',
        { n: v }
      ),
    SECTORS_TODO,
    BAD
  ),
  zeroCounter(
    '198',
    () => t('dhr.offline_name', 'Unreadable sectors (198)'),
    () => t('dhr.offline_what', "Spots the drive's own surface scan could not read."),
    (v) => t('dhr.offline_bad', '{n, plural, one {# sector} other {# sectors}} failed the scan.', { n: v }),
    SECTORS_TODO,
    BAD
  ),
  {
    ...zeroCounter(
      '199',
      () => t('dhr.crc_name', 'Cable transfer errors (199)'),
      () =>
        t(
          'dhr.crc_what',
          'Data that arrived damaged over the cable and was sent again. Not a fault of the disk itself.'
        ),
      (v) =>
        t(
          'dhr.crc_bad',
          '{n, plural, one {# error} other {# errors}} over the cable. This number never goes back down.',
          { n: v }
        ),
      () => t('dhr.todo_crc', 'Reseat or replace the data cable, or try another bay. Worry only if it keeps rising.')
    ),
  },
  {
    ids: ['231', '233', '177'],
    name: () => t('dhr.life_name', 'SSD life left (231, 233, 177)'),
    what: () => t('dhr.life_what', 'How much of its rated writing the SSD has left, as the maker counts it.'),
    normal: () => t('dhr.life_normal', 'Starts at 100 and goes down slowly over years.'),
    judge: (v) => (v.value != null && v.value <= 10 ? BAD : v.value != null && v.value <= 30 ? WATCH : OK),
    meaning: (v) =>
      v.value != null
        ? t('dhr.life_now', 'About {p}% left.', { p: n(v.value) })
        : t('dhr.life_raw', 'The drive reports {n}.', { n: n(v.raw) }),
    todo: (lvl) =>
      lvl === OK
        ? t('dhr.todo_nothing', 'Nothing.')
        : t('dhr.todo_wear', 'Plan to replace the SSD before it runs out.'),
  },
  {
    ids: ['nvme.critical_warning'],
    name: () => t('dhr.cw_name', 'Warnings from the drive'),
    what: () => t('dhr.cw_what', 'Alarms an NVMe drive raises itself: spare space low, too hot, worn, read-only.'),
    normal: () => t('dhr.cw_normal', 'None.'),
    judge: (v) => (v.raw & 0b11101 ? BAD : v.raw ? WATCH : OK),
    meaning: (v) => (v.raw ? warningBits(v.raw) : t('dhr.cw_none', 'No warning raised.')),
    todo: (lvl) =>
      lvl === OK
        ? t('dhr.todo_nothing', 'Nothing.')
        : t('dhr.todo_cw', 'Copy what matters to another drive. Unless only the heat warning is set, replace it.'),
  },
  {
    ids: ['nvme.available_spare'],
    name: () => t('dhr.spare_name', 'Spare space left'),
    what: () => t('dhr.spare_what', 'Reserve blocks the NVMe drive swaps in for worn ones.'),
    normal: () => t('dhr.spare_normal', '100%. It only drops when blocks wear out.'),
    judge: (v, ctx) => (v.raw <= (ctx.spareThresh ?? 10) ? BAD : v.raw < 50 ? WATCH : OK),
    meaning: (v, ctx) =>
      ctx.spareThresh != null
        ? t('dhr.spare_now_limit', '{p}% left; the drive calls it failing below {limit}%.', {
            p: n(v.raw),
            limit: n(ctx.spareThresh),
          })
        : t('dhr.spare_now', '{p}% left.', { p: n(v.raw) }),
    todo: (lvl) =>
      lvl === OK
        ? t('dhr.todo_nothing', 'Nothing.')
        : t('dhr.todo_wear', 'Plan to replace the SSD before it runs out.'),
  },
  {
    ids: ['nvme.percentage_used'],
    name: () => t('dhr.used_name', 'Rated writes used'),
    what: () => t('dhr.used_what', 'How much of the writing the maker rates the drive for has been done.'),
    normal: () =>
      t('dhr.used_normal', 'Low numbers for years. 100% is the rating, not the end: many drives run well past it.'),
    judge: (v) => (v.raw >= 100 ? BAD : v.raw >= 80 ? WATCH : OK),
    meaning: (v) => t('dhr.used_now', '{p}% used.', { p: n(v.raw) }),
    todo: (lvl) =>
      lvl === OK
        ? t('dhr.todo_nothing', 'Nothing.')
        : t('dhr.todo_wear', 'Plan to replace the SSD before it runs out.'),
  },
  zeroCounter(
    'nvme.media_errors',
    () => t('dhr.media_name', 'Media errors'),
    () => t('dhr.media_what', 'Data the NVMe drive could not read back correctly from its flash.'),
    (v) => t('dhr.media_bad', '{n, plural, one {# error} other {# errors}}. Files may be damaged.', { n: v }),
    SECTORS_TODO,
    BAD
  ),
  {
    ids: ['nvme.unsafe_shutdowns'],
    name: () => t('dhr.unsafe_name', 'Power lost while running'),
    what: () => t('dhr.unsafe_what', 'Times the power went off before the drive was told to stop.'),
    normal: () => t('dhr.unsafe_normal', 'A few over the years. Every power cut adds one.'),
    judge: () => OK,
    meaning: (v) => t('dhr.unsafe_now', '{n, plural, one {# time} other {# times}}.', { n: v.raw }),
    todo: () => t('dhr.todo_ups', 'Nothing on its own. If it grows often, a UPS protects the drive from power cuts.'),
  },
];

/** The NVMe critical warning bits in words, comma-joined. */
export function warningBits(bits) {
  const names = [
    t('dhr.cw_spare', 'spare space below its limit'),
    t('dhr.cw_temp', 'temperature out of range'),
    t('dhr.cw_reliability', 'reliability degraded'),
    t('dhr.cw_readonly', 'switched to read-only'),
    t('dhr.cw_backup', 'backup memory failed'),
  ];
  return names.filter((_, i) => bits & (1 << i)).join(', ') || t('dhr.cw_other', 'code {n}', { n: bits });
}

/** The cards this drive has readings for: [{name, what, normal, meaning, todo, level, id}]. */
export function readingCards(values, ctx = {}) {
  /** @type {{warm: number, hot: number, spareThresh?: number}} */
  const c = { warm: 50, hot: 55, ...ctx };
  if (c.spareThresh == null && values['nvme.available_spare_threshold'])
    c.spareThresh = values['nvme.available_spare_threshold'].raw;
  const out = [];
  for (const card of CARDS()) {
    const id = card.ids.find((i) => values[i] && values[i].raw != null);
    if (!id) continue;
    const v = values[id];
    const level = card.judge(v, c);
    out.push({
      id,
      level,
      name: card.name(),
      what: card.what(),
      normal: card.normal(),
      meaning: card.meaning(v, c),
      todo: card.todo(level),
    });
  }
  return out;
}

/** The cards as HTML (a list; a card that needs a look is marked and says so in words too). */
export function readingCardsHtml(cards) {
  if (!cards.length) return '';
  const row = (k, v) => `<div><dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd></div>`;
  const flag = {
    watch: t('dhr.flag_watch', 'Worth a look'),
    soon: t('dhr.flag_bad', 'Needs attention'),
  };
  return `<ul class="dhr-cards">${cards
    .map(
      (c) => `<li class="dhr-card is-${c.level}" data-dhr="${escapeHtml(c.id)}">
        <h5>${escapeHtml(c.name)}${flag[c.level] ? ` <span class="dh-pill is-${c.level}">${escapeHtml(flag[c.level])}</span>` : ''}</h5>
        <dl>${row(t('dhr.what', 'What it is'), c.what)}${row(t('dhr.normal', 'Normal'), c.normal)}${row(t('dhr.this', 'This drive'), c.meaning)}${row(t('dhr.todo', 'What to do'), c.todo)}</dl>
      </li>`
    )
    .join('')}</ul>`;
}

/**
 * Scrutiny-style Critical-5 failure predictor items from cached SMART attributes (0 extra wakes):
 * Reallocated Sectors (5), Current Pending (197), Offline Uncorrectable (198),
 * Reported Uncorrect (187), and NVMe Media Errors / Wear.
 */
export function critical5Items(values = {}, isNvme = false) {
  const v = values || {};
  const countItem = (key, smartId, label, warnLevel = WATCH, badLevel = BAD) => {
    const entry = v[smartId];
    if (!entry || entry.raw == null || !Number.isFinite(Number(entry.raw))) {
      return { key, id: smartId, label, value: '—', level: 'na', raw: null };
    }
    const num = Number(entry.raw);
    const level = num === 0 ? OK : smartId === '5' ? (num >= 10 ? badLevel : warnLevel) : badLevel;
    return { key, id: smartId, label, value: n(num), level, raw: num };
  };

  const nvmeMedia = v['nvme.media_errors'];
  const nvmeUsed = v['nvme.percentage_used'];
  let fifth;
  if (isNvme || nvmeMedia?.raw != null || nvmeUsed?.raw != null) {
    const m = nvmeMedia?.raw != null ? Number(nvmeMedia.raw) : null;
    const u = nvmeUsed?.raw != null ? Number(nvmeUsed.raw) : null;
    const bits = [];
    if (m != null && Number.isFinite(m)) bits.push(t('dhr.crit_media_val', '{n} err', { n: n(m) }));
    if (u != null && Number.isFinite(u)) bits.push(t('dhr.crit_wear_val', '{p}% wear', { p: n(u) }));
    const level =
      (m != null && m > 0) || (u != null && u >= 100) ? BAD : u != null && u >= 80 ? WATCH : bits.length ? OK : 'na';
    fifth = {
      key: 'nvme',
      id: 'nvme.media_errors',
      label: t('dhr.crit_nvme', 'NVMe media / wear'),
      value: bits.length ? bits.join(' · ') : '—',
      level,
      raw: m ?? u,
    };
  } else {
    fifth = {
      key: 'nvme',
      id: 'nvme.media_errors',
      label: t('dhr.crit_nvme', 'NVMe media / wear'),
      value: '—',
      level: 'na',
      raw: null,
    };
  }

  return [
    countItem('realloc', '5', t('dhr.crit_realloc', 'Reallocated sectors')),
    countItem('pending', '197', t('dhr.crit_pending', 'Current pending')),
    countItem('offline', '198', t('dhr.crit_offline', 'Offline uncorrectable')),
    countItem('uncorrect', '187', t('dhr.crit_uncorrect', 'Reported uncorrect')),
    fifth,
  ];
}

/** 5-tile Critical-5 predictor strip rendered above the folded raw SMART table. */
export function critical5StripHtml(values = {}, isNvme = false) {
  const items = critical5Items(values, isNvme);
  const statusWord = {
    ok: t('dhr.crit_ok', 'OK'),
    watch: t('dhr.flag_watch', 'Worth a look'),
    soon: t('dhr.flag_bad', 'Needs attention'),
    na: t('dhr.crit_na', 'Not reported'),
  };
  return `<section class="dh-crit5" aria-label="${escapeHtml(t('dhr.crit_title', 'Key failure predictors'))}">
    <div class="dh-crit5-head">
      <h4 class="dh-crit5-title">${escapeHtml(t('dhr.crit_title', 'Key failure predictors'))}</h4>
      <span class="dh-crit5-sub">${escapeHtml(t('dhr.crit_sub', 'Critical SMART counters from cached readings'))}</span>
    </div>
    <ul class="dh-crit5-grid">${items
      .map(
        (item) => `<li class="dh-crit5-tile is-${item.level}" data-crit5="${escapeHtml(item.key)}">
          <span class="dh-crit5-label">${escapeHtml(item.label)}</span>
          <span class="dh-crit5-val">${escapeHtml(item.value)}</span>
          <span class="dh-crit5-state">${escapeHtml(statusWord[item.level] || '')}</span>
        </li>`
      )
      .join('')}</ul>
  </section>`;
}
