/**
 * Drive Health, the home page: one sentence about every drive, the bays as they sit in the box
 * with each drive's verdict word, the temperature now, what changed lately and the automatic
 * checks. Drives are named by their bay ("Bay 2", "M.2 slot 1"), not by sdb or nvme0n1; a drive in
 * no bay goes by its model.
 *
 * The verdict words and how they look: Healthy, Keep an eye on it (an amber outline), Replace soon
 * (a red outline, the drawn front's red light), filled red for a drive that fails now or runs too hot, Asleep (grey, a moon) for a
 * sleeping drive that was fine when last read, and Can't read. A sleeping drive with a known
 * problem keeps its problem word, with the moon and the time of its last reading. Everything here
 * comes from the stored readings and the bay map: no drive is woken to draw it.
 *
 * Also the rights check every action button uses: a button the server would refuse for this
 * person (Viewer, Backup manager) is not drawn.
 */
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { checkWarning } from './damaged-checks.js';
import { formatBytes, formatDate, formatTime } from '../format.js';
import { labelText, summaryText } from './drive-health-report.js';
import { baySlots } from './drive-health-bays.js';
import { poolTolerancePillHtml } from './drive-health-summary.js';
import { degrees } from './drive-health-prefs.js';
import { STATE, VERDICT_ICON, art, icon, lens, moon, stick } from './drive-health-art.js';

// --- who may do what: the scopes the routes check (backend/api/drives.py, system.py, storage.py) ---

export const RIGHTS = {
  test: ['storage:admin'], // POST /api/disk/smart_test
  wake: ['storage:write', 'storage:admin'], // POST /api/disk_wake, GET disk_detail?wake=true
  locate: ['storage:write', 'storage:admin'], // POST /api/disk/locate
  notes: ['storage:write', 'storage:admin'], // PUT /api/drives/notes, acks, forget
  admin: ['storage:admin'], // strictness, the self-test schedule, the new-drive check, replacing
  alerts: ['system:config'], // the notification settings (alerts, monthly report, warning level)
};

/** The server's rule (backend/auth.py has_scope): "*", exact, "area:*", "*:read" for reads. Copied,
 *  not imported: a lazy module that imports route-access.js splits it into the first load. */
function hasScope(scopes, need) {
  const list = scopes || [];
  if (list.includes('*') || list.includes(need)) return true;
  const [area, verb] = need.split(':');
  return list.includes(`${area}:*`) || ((verb === 'read' || verb === 'view') && list.includes('*:read'));
}

/** Whether the signed-in person holds one of `scopes`; yes while the account is not known yet
 *  (the server still refuses, and the page is drawn again once it is). */
export function may(scopes, user = /** @type {any} */ (globalThis).kibotoUser) {
  if (!user || !Array.isArray(user.scopes)) return true;
  return scopes.some((s) => hasScope(user.scopes, s));
}

// --- names, kinds and verdict words ---

const NO_SERIAL = /^(unknown|n\/a\b)/i;
/** A serial number, model or reading worth showing: the hardware layer writes "Unknown" (or
 * "Unknown (Standby)") when it could not read one, and "N/A" for a drive that has none (a virtio
 * disk, a USB stick). */
export const shownSerial = (serial) => (serial && !NO_SERIAL.test(String(serial)) ? serial : '');

/** dev -> {label, slot} from the bay map (/api/chassis/config); empty when no bays are known. */
export function bayIndex(config) {
  const out = new Map();
  for (const s of baySlots(config)) if (s.dev) out.set(s.dev, s);
  return out;
}

/** What a drive goes by: its bay, else its model, else its device name. */
export function driveName(d, bays) {
  return (bays && bays.get(d.dev)?.label) || shownSerial(d.model) || d.dev;
}

/** "8 TB hard drive", "2 TB SSD", "1 TB NVMe drive": the size as the maker labels it. */
export function kindWord(d) {
  const size = Number(d.capacity_bytes) > 0 ? formatBytes(d.capacity_bytes, { si: true, decimals: 0 }) : '';
  const kind = d.kind || (String(d.dev || '').startsWith('nvme') || d.transport === 'nvme' ? 'nvme' : '');
  if (kind === 'hdd') return size ? t('dhh.kind_hdd', '{size} hard drive', { size }) : t('dhh.hdd', 'Hard drive');
  if (kind === 'ssd') return size ? t('dhh.kind_ssd', '{size} SSD', { size }) : t('dhh.ssd', 'SSD');
  if (kind === 'nvme') return size ? t('dhh.kind_nvme', '{size} NVMe drive', { size }) : t('dhh.nvme', 'NVMe drive');
  return size ? t('dhh.kind_drive', '{size} drive', { size }) : '';
}

const tooHot = (d) => (d.findings || []).some((f) => f.code === 'too_hot' && !f.acknowledged);

/** How a drive's verdict is drawn: {cls, word, asleep}. */
export function look(d) {
  const asleep = Boolean(d.asleep);
  if (d.verdict === 'now' || tooHot(d)) return { cls: 'is-now', word: labelText(d), asleep };
  if (d.verdict === 'soon') return { cls: 'is-soon', word: labelText(d), asleep };
  if (d.verdict === 'watch') return { cls: 'is-watch', word: labelText(d), asleep };
  if (asleep) return { cls: 'is-asleep', word: t('dh.asleep', 'Asleep'), asleep };
  if (d.verdict === 'ok') return { cls: 'is-ok', word: labelText(d), asleep };
  if (d.error) return { cls: 'is-unknown', word: t('dhh.cant_read', 'Can’t read'), asleep };
  return { cls: 'is-unknown', word: labelText(d) || t('dhh.cant_read', 'Can’t read'), asleep };
}

const MOON = raw(
  '<svg class="dh-moon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z"/></svg>'
);

/** The verdict pill: the word always, a moon beside it while the drive sleeps. */
export function pillHtml(d) {
  const v = look(d);
  return html`<span class="dh-pill ${v.cls}">${v.asleep ? MOON : ''}${v.word}</span>`;
}

/** "41 °C" (or °F, as the person chose), or "41 °C at 11:25" with a moon for a sleeping drive (its last reading). */
export function tempWords(d) {
  if (d.temp == null) return '';
  const c = degrees(d.temp);
  if (!d.asleep || !d.reading_ts) return c;
  return t('dhh.temp_at', '{temp} at {time}', { temp: c, time: formatTime(d.reading_ts) });
}

/** The temperature words, with a moon for a sleeping drive. */
export function tempHtml(d) {
  const words = tempWords(d);
  if (!words) return '';
  return html`<span class="dh-temp${d.asleep ? ' is-asleep' : ''}">${d.asleep ? MOON : ''}${words}</span>`;
}

/** The one-line reason on a tile or card: the server's summary, or what a sleeping drive's last
 *  reading said. */
export function reasonWords(d) {
  if (d.asleep && d.verdict === 'ok') return t('dhh.fine_last', 'No warning signs when last checked.');
  if (d.verdict === 'ok') return t('dhh.no_signs', 'No warning signs');
  return summaryText(d);
}

// --- the household sentence and the freshness line ---

function listOf(names) {
  try {
    return new Intl.ListFormat(document.documentElement.lang || 'en', { type: 'conjunction' }).format(names);
  } catch {
    return names.join(', ');
  }
}

/** One sentence about every drive, worst first, by bay. */
/** The household sentence, as the boards say it (DrivesFront): a bold lead, "These drives need a look: Bay 4 and
 * M.2 slot 2.", then "Nothing else shows a warning sign." Drives to replace now keep their own explicit words first.
 * A USB disk that can't be read is no warning sign (its case hides the readings), as its chip says. */
export function householdParts(drives, bays) {
  const all = drives || [];
  if (!all.length) return { lead: '', rest: t('dh.no_drives', 'No drives found.') };
  const cls = (d) => look(d).cls;
  const now = byNeed(all.filter((d) => cls(d) === 'is-now'));
  const need = byNeed(
    all.filter((d) => cls(d) === 'is-soon' || cls(d) === 'is-watch' || (cls(d) === 'is-unknown' && !isUsb(d)))
  );
  if (!now.length && !need.length)
    return {
      lead: '',
      rest:
        all.length === 1
          ? t('dhh.s_one_fine', 'The drive shows no warning signs.')
          : t('dhh.s_all_fine', 'No drive shows warning signs.'),
    };
  const names = (list) => listOf(list.map((d) => driveName(d, bays)));
  const parts = [];
  if (now.length) parts.push(t('dhh.s_now', 'Needs attention now: {names}.', { names: names(now) }));
  if (need.length === 1) parts.push(t('dhh.s_look_one', '{name} needs a look.', { name: driveName(need[0], bays) }));
  else if (need.length) parts.push(t('dhh.s_look_n', 'These drives need a look: {names}.', { names: names(need) }));
  const rest =
    all.length > now.length + need.length ? t('dhh.s_nothing_else', 'Nothing else shows a warning sign.') : '';
  return { lead: parts.join(' '), rest };
}

/** The household sentence as one string (the phone's overall line, screen readers). */
export function householdSentence(drives, bays) {
  const p = householdParts(drives, bays);
  return [p.lead, p.rest].filter(Boolean).join(' ');
}

/** The verdict class of the sentence's border: the worst drive's. */
export function householdClass(drives) {
  const order = ['is-now', 'is-soon', 'is-watch', 'is-unknown'];
  const seen = new Set((drives || []).map((d) => look(d).cls));
  return order.find((c) => seen.has(c)) || 'is-ok';
}

/** When the drives were last read: the newest reading of an awake drive, else the answer's time. */
export function lastChecked(data, drives) {
  const awake = (drives || []).filter((d) => !d.asleep && d.reading_ts).map((d) => Number(d.reading_ts));
  if (awake.length) return Math.max(...awake);
  return data && data.checked_at ? Number(data.checked_at) : null;
}

/** "Checked just now", "Checked 10 min ago", "Checked at 09:40", "Checked on 3 Dec". */
export function checkedWords(ts, now = Date.now() / 1000) {
  if (!ts) return '';
  const mins = Math.floor(Math.max(0, now - ts) / 60);
  if (mins < 1) return t('dhh.checked_now', 'Checked just now');
  if (mins < 60) return t('dhh.checked_min', 'Checked {n} min ago', { n: mins });
  if (mins < 20 * 60) return t('dhh.checked_at', 'Checked at {time}', { time: formatTime(ts) });
  return t('dhh.checked_on', 'Checked on {date}', { date: formatDate(ts, { day: 'numeric', month: 'short' }) });
}

/** "2 asleep, left asleep", or ''. */
export function asleepWords(drives) {
  const n = (drives || []).filter((d) => d.asleep).length;
  return n ? t('dhh.left_asleep', '{n} asleep, left asleep', { n }) : '';
}

let _roleText = (r) => r;
/** drive-health.js hands over its role words (data, cache, parity…): no import cycle. */
export function setRoleText(fn) {
  _roleText = fn;
}
const roleText = (r) => _roleText(r);

// --- pools: which pool a drive is in, and whether another drive holds a full copy of it ---

const COPY_LAYOUTS = new Set(['mirror', 'raid1', 'raid1c3', 'raid1c4']);
const WHOLE_DRIVE = /^(nvme\d+n\d+|x?vd[a-z]+|sd[a-z]+)/;

/** dev -> {name, copies, others} from /api/storage/pools: `copies` when every member is a full copy
 *  (a mirror, RAID 1), `others` the pool's other drives. Empty when the pools are not known. */
export function poolIndex(data) {
  const out = new Map();
  for (const p of (data && data.pools) || []) {
    const devs = (p.members || [])
      .map((m) => (WHOLE_DRIVE.exec(String(m.device || '').replace(/^\/dev\//, '')) || [''])[0])
      .filter(Boolean);
    const layout = String(p.fs_profile || '')
      .toLowerCase()
      .split('+')
      .filter(Boolean);
    const copies = p.pool_type === 'md_raid1' || (layout.length > 0 && layout.every((l) => COPY_LAYOUTS.has(l)));
    const parityDrives = (p.members || []).filter((m) => String(m.role || '').toLowerCase() === 'parity').length;
    for (const dev of devs) {
      const entry = { name: p.name, copies, others: devs.filter((o) => o !== dev) };
      Object.defineProperty(entry, 'toleranceMeta', {
        value: {
          poolType: p.pool_type || '',
          fsProfile: p.fs_profile || '',
          memberCount: devs.length,
          parityDrives,
        },
        enumerable: false,
      });
      out.set(dev, entry);
    }
  }
  return out;
}

const byDev = (drives, dev) => (drives || []).find((d) => d.dev === dev) || { dev, model: '' };

/** "Tank · copy of Bay 2" for one half of a two-drive mirror, else the pool's name, else the role. */
export function poolWords(d, ctx) {
  const p = ctx.pools && ctx.pools.get(d.dev);
  if (!p) return d.role ? roleText(d.role) : '';
  if (p.copies && p.others.length === 1)
    return t('dhh.pool_copy', '{pool} · copy of {name}', {
      pool: p.name,
      name: driveName(byDev(ctx.drives, p.others[0]), ctx.bays),
    });
  return p.name;
}

/** The drive that holds a full copy of `d` and shows no warning sign, by name, or ''. */
export function safeCopy(d, ctx) {
  const p = d && ctx.pools && ctx.pools.get(d.dev);
  if (!p || !p.copies || p.others.length !== 1) return '';
  const other = (ctx.drives || []).find((o) => o.dev === p.others[0]);
  return other && ['is-ok', 'is-asleep'].includes(look(other).cls) ? driveName(other, ctx.bays) : '';
}

/** "Your files are safe for now: Bay 1 holds a full copy of Bay 2.", or '' when that is not known. */
export function safeWords(d, ctx) {
  const other = safeCopy(d, ctx);
  return other
    ? t('dhh.safe', 'Your files are safe for now: {other} holds a full copy of {name}.', {
        other,
        name: driveName(d, ctx.bays),
      })
    : '';
}

// --- the home page ---

const ICON = (path) =>
  raw(`<svg class="dh-hbtn-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="${path}"/></svg>`);
export const ICONS = {
  refresh: ICON('M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7'),
  report: ICON('M12 4v11m-5-5 5 5 5-5M5 20h14'),
  gear: ICON(
    'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z'
  ),
  clock: ICON('M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z'),
  warn: ICON('M12 3l10 18H2zM12 10v4M12 17v.5'),
  ok: ICON('M5 12l5 5 9-10'),
  moon: ICON('M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z'),
  back: ICON('M15 18l-6-6 6-6'),
  more: ICON('M5 12h.01M12 12h.01M19 12h.01'),
  sliders: ICON('M4 7h10M18 7h2M4 17h4M12 17h8M16 5v4M10 15v4'),
  light: ICON('M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z'),
};

/** The page's own head: "Drives", when they were checked and how many sleep, and its buttons. */
export function homeHeadHtml(ctx) {
  const fresh = [checkedWords(ctx.checked), asleepWords(ctx.drives)].filter(Boolean).join(' · ');
  const label = t('dhh.refresh', 'Check awake drives');
  const gear = ctx.canSettings
    ? html`<button type="button" class="dh-hbtn dh-ibtn" data-dh-nav="settings" aria-label="${t('dhh.settings', 'Settings')}" data-i18n-aria-label="dhh.settings" title="${t('dhh.settings', 'Settings')}" data-i18n-title="dhh.settings">${ICONS.gear}</button>`
    : '';
  return html`<div class="dh-phead">
    <h3 class="dh-title dh-ptitle" id="dh-detail-title" tabindex="-1">${t('dh.drives', 'Drives')}</h3>
    <span class="dh-phead-fresh">${fresh ? html`${ICONS.clock}${fresh}` : ''}</span>
    <span class="dh-phead-acts">
      <button type="button" class="dh-hbtn dh-refresh" data-dh-act="refresh" title="${t('dhh.refresh_hint', 'Reads the drives that are awake; a sleeping drive is left asleep')}" data-i18n-title="dhh.refresh_hint">${ICONS.refresh}<span class="dh-hbtn-text">${label}</span></button>
      <button type="button" class="dh-hbtn" data-dh-act="export">${ICONS.report}<span class="dh-hbtn-text">${t('dh.export', 'Save a report')}</span></button>
      ${gear}
    </span>
  </div>`;
}

const ORDER = ['is-now', 'is-soon', 'is-watch', 'is-unknown', 'is-asleep', 'is-ok'];
/** The drives, the one that needs a look most first (bay order otherwise kept). */
export function byNeed(drives) {
  return (drives || [])
    .map((d, i) => [d, i])
    .sort(([a, i], [b, j]) => ORDER.indexOf(look(a).cls) - ORDER.indexOf(look(b).cls) || i - j)
    .map(([d]) => d);
}

/** The banner across the top: the household sentence, whether the files are safe, "See Bay 2". */
export function bannerHtml(ctx) {
  const drives = ctx.drives || [];
  const cls = householdClass(drives);
  const worst = byNeed(drives)[0];
  const act = worst && ['is-now', 'is-soon', 'is-watch'].includes(look(worst).cls) ? worst : null;
  const safe = act && look(act).cls !== 'is-watch' ? safeWords(act, ctx) : '';
  const sentence = householdParts(drives, ctx.bays);
  return html`<div class="dh-banner ${cls}">
    ${cls === 'is-ok' ? ICONS.ok : ICONS.warn}
    <p class="dh-banner-text">${sentence.lead ? html`<strong>${sentence.lead}</strong> ` : ''}${sentence.rest}${safe ? ` ${safe}` : ''}</p>
    ${act ? html`<button type="button" class="dh-pbtn" data-dh-dev="${act.dev}">${t('dhh.see', 'See {name}', { name: driveName(act, ctx.bays) })}</button>` : ''}
  </div>`;
}

// --- the front of the NAS, drawn (boards DrivesFront, DrivesFrontPhone; parts in drive-health-art.js) ---

const isUsb = (d) => d.transport === 'usb' || d.kind === 'usb';
const isNvme = (d) => d.kind === 'nvme' || d.transport === 'nvme' || String(d.dev || '').startsWith('nvme');
const sizeOf = (d) => (Number(d.capacity_bytes) > 0 ? formatBytes(d.capacity_bytes, { si: true, decimals: 0 }) : '');
const noDot = (s) => String(s || '').replace(/[.。]\s*$/, '');

/** "Hard drive", "SSD", "NVMe drive": the kind without the size (the sled prints the size above it). */
function kindOnly(d) {
  const kind = d.kind || (isNvme(d) ? 'nvme' : '');
  if (kind === 'hdd') return t('dhh.hdd', 'Hard drive');
  if (kind === 'ssd') return t('dhh.ssd', 'SSD');
  if (kind === 'nvme') return t('dhh.nvme', 'NVMe drive');
  return '';
}

/** The pool's name for a drawing (the copy it holds is in the title and the button's label). */
const poolName = (d, ctx) => (ctx.pools && ctx.pools.get(d.dev)?.name) || poolWords(d, ctx);

/** A sleeping drive's last reading with its time, or the temperature now; " · running hot" past its limit. */
function tempLine(d, ctx, short = false) {
  if (d.temp == null) return { text: '', hot: false };
  const hot = !d.asleep && (tooHot(d) || d.temp >= limitsOf(d, ctx.limits, ctx.notes)[0]);
  if (short) return { text: `${String(degrees(d.temp)).split(' ')[0]}°`, hot }; // "41°": the phone's narrow sled
  const words = tempWords(d);
  return { text: hot ? t('dhh.temp_hot', '{temp} · running hot', { temp: words }) : words, hot };
}

/** What a screen reader hears for a drive: where, what, the verdict and why, the temperature. */
function driveLabel(name, d, ctx) {
  const what = [kindWord(d), poolWords(d, ctx)].filter(Boolean).join(' · ');
  const v = look(d);
  const why = ['is-ok', 'is-asleep'].includes(v.cls) && !v.asleep ? '' : noDot(reasonWords(d));
  return [what ? `${name}: ${what}` : name, v.word, why, tempWords(d)].filter(Boolean).join('. ');
}

/** The drawing's state classes of a drive: st-* for the light, is-* for the words, is-sleeping for the moon. */
function stateOf(d) {
  const v = look(d);
  const st = STATE[v.cls] || 'st-cant';
  return { v, st, cls: `${st} ${v.cls}${v.asleep && st !== 'st-sleep' ? ' is-sleeping' : ''}` };
}

const wordHtml = (st, word, withLens = false) =>
  html`<span class="dhf-word">${withLens ? lens() : icon(VERDICT_ICON[st])}<span>${word}</span></span>`;

/** A bay: the sled drawn, its name, the size, kind and pool, the verdict and the temperature; a button
 *  that opens the drive. An empty bay is the open slot, not a button. */
function sledHtml(s, d, ctx) {
  if (!d)
    return html`<li><div class="dhf-sled is-empty">${art('dhf-art', 'empty', '0 0 140 210')}<span class="dhf-name">${s.label}</span><span class="dhf-empty">${t('dhp.bay_empty', 'Empty')}</span></div></li>`;
  const { v, st, cls } = stateOf(d);
  const name = driveName(d, ctx.bays) || s.label;
  const where = [kindOnly(d), poolName(d, ctx)].filter(Boolean).join(' · ');
  const temp = tempLine(d, ctx);
  // a verdict that takes two lines leaves the pool one line on a narrow sled (drive-health-lazy.css)
  const long = v.word.length > 14 ? ' is-long' : '';
  return html`<li><button type="button" class="dhf-sled ${cls}${long}" data-dh-dev="${d.dev}" aria-label="${driveLabel(name, d, ctx)}">
    ${art('dhf-art', 'sled', '0 0 140 210')}
    <span class="dhf-name" title="${name}">${name}</span>
    <span class="dhf-info">
      <span class="dhf-size">${sizeOf(d)}</span>
      ${where ? html`<span class="dhf-kind" title="${[kindOnly(d), poolWords(d, ctx)].filter(Boolean).join(' · ')}">${where}</span>` : ''}
      ${ctx.pools && ctx.pools.get(d.dev) ? raw(poolTolerancePillHtml(ctx.pools.get(d.dev), { compact: true })) : ''}
      ${wordHtml(st, v.word)}
      ${temp.text ? html`<span class="dhf-temp${temp.hot ? ' is-hot' : ''}">${d.asleep ? '' : icon('temp')}<span>${temp.text}</span></span>` : ''}
    </span>
    <span class="dhf-open" aria-hidden="true">${t('apps.open_name', 'Open {name}', { name })} ›</span>
  </button></li>`;
}

/** A bay on a phone: the small sled with its number, the size and the verdict icon with the temperature. */
function miniHtml(s, d, ctx) {
  const no = String(s.slot ?? '');
  if (!d)
    return html`<li><div class="dhf-mini is-empty">${art('dhf-art', 'empty-mini', '0 0 54 100')}<span class="dhf-no">${no}</span><span class="dhf-empty">${t('dhp.bay_empty', 'Empty')}</span></div></li>`;
  const { st, cls } = stateOf(d);
  const name = driveName(d, ctx.bays) || s.label;
  return html`<li><button type="button" class="dhf-mini ${cls}" data-dh-dev="${d.dev}" aria-label="${driveLabel(name, d, ctx)}">
    ${art('dhf-art', 'mini', '0 0 54 100')}<span class="dhf-no">${no}</span>
    <span class="dhf-info"><span class="dhf-size">${sizeOf(d)}</span><span class="dhf-word">${icon(VERDICT_ICON[st])}<span>${tempLine(d, ctx, true).text}</span></span></span>
  </button></li>`;
}

/** An M.2 stick (or an NVMe drive in no known slot): the stick drawn, a hot one with its heat; the slot
 *  and the drive, the verdict, the temperature. */
function stickHtml(slot, d, ctx) {
  const { v, st, cls } = stateOf(d);
  const name = slot.label || driveName(d, ctx.bays);
  const temp = tempLine(d, ctx, ctx.phone);
  const where = slot.slot != null ? t('dhh.slot_n', 'Slot {n}', { n: slot.slot }) : name;
  const pool = ctx.pools && ctx.pools.get(d.dev);
  return html`<li><button type="button" class="dhf-stick ${cls}" data-dh-dev="${d.dev}" aria-label="${driveLabel(name, d, ctx)}">
    ${stick(temp.hot)}
    <span class="dhf-l1">${lens()}<span>${ctx.phone ? where : [where, kindWord(d)].filter(Boolean).join(' · ')}</span></span>
    ${ctx.phone ? '' : wordHtml(st, v.word)}
    ${
      ctx.phone
        ? html`<span class="dhf-word">${icon(VERDICT_ICON[st])}<span class="dhf-temp${temp.hot ? ' is-hot' : ''}">${temp.text}</span></span>`
        : temp.text
          ? html`<span class="dhf-temp${temp.hot ? ' is-hot' : ''}">${d.asleep ? '' : icon('temp')}<span>${temp.text}</span></span>`
          : ''
    }
    ${pool || ctx.phone ? '' : html`<span class="dhf-kind">${t('dhh.no_pool', 'Not in a pool')}</span>`}
  </button></li>`;
}

/** The sticks inside the case, grouped by pool under a bracket that names it (members side by side). */
function insideHtml(items, ctx) {
  const groups = [];
  for (const [slot, d] of items) {
    const p = ctx.pools && ctx.pools.get(d.dev);
    const key = p ? p.name : '';
    const g = key ? groups.find((x) => x.key === key) : null;
    if (g) g.items.push([slot, d]);
    else groups.push({ key, p, items: [[slot, d]] });
  }
  const label = t('dhh.inside_case', 'Inside the case');
  return html`<div class="dhf-part dhf-in"><span class="dhf-label" aria-hidden="true">${label}</span>
    <ul class="dhf-inside" aria-label="${label}">${groups.map((g) => {
      const name = g.p && g.p.copies ? t('dhh.pool_mirrored', '{pool} · mirrored', { pool: g.key }) : g.key;
      return html`<li class="dhf-pool${name ? '' : ' no-pool'}">${name ? html`<span class="dhf-bracket" aria-hidden="true"><b title="${name}">${name}</b></span>` : ''}
        <ul class="dhf-sticks">${g.items.map(([slot, d]) => stickHtml(slot, d, ctx))}</ul></li>`;
    })}</ul></div>`;
}

/** A disk plugged in by USB: the disk on its cable (the disk alone on a phone), its size and pool, the verdict. */
function usbHtml(d, ctx) {
  const { v, st, cls } = stateOf(d);
  const name = driveName(d, ctx.bays);
  const temp = tempLine(d, ctx, ctx.phone);
  const pic = ctx.phone ? art('dhf-art', 'usb', '0 0 64 84') : art('dhf-art', 'cable', '0 0 78 96');
  const line = ctx.phone ? sizeOf(d) : [t('dhh.usb_disk', 'USB disk'), sizeOf(d)].filter(Boolean).join(' · ');
  const read = st === 'st-cant' ? t('dhh.no_usb_read', 'No readings over USB') : temp.text;
  return html`<li><button type="button" class="dhf-usb ${cls}" data-dh-dev="${d.dev}" aria-label="${driveLabel(name, d, ctx)}">
    ${pic}<span class="dhf-usb-text">
      <span class="dhf-l1">${line}</span>
      ${ctx.phone ? '' : html`<span class="dhf-kind" title="${poolWords(d, ctx) || name}">${poolName(d, ctx) || name}</span>`}
      ${ctx.phone ? wordHtml(st, v.word) : wordHtml(st, v.word, true)}
      ${ctx.phone || !read ? '' : html`<span class="dhf-kind${temp.hot ? ' is-hot' : ''}">${read}</span>`}
    </span>
  </button></li>`;
}

/** Where each drive is drawn, in the order the case holds them: `sleds` the bays ([slot, drive or null],
 *  then a drive in no bay that is neither NVMe nor USB; with no bay map every such drive), `inside` the
 *  M.2 sticks (an NVMe drive in no known slot after them), `usb` the disks plugged in by USB.
 *  @returns {{ front: any[], sleds: any[][], inside: any[][], usb: any[] }} */
function placeDrives(drives, config, bays) {
  const slots = baySlots(config);
  const devs = new Map((drives || []).map((d) => [d.dev, d]));
  const front = slots.filter((s) => s.kind !== 'm2');
  const placed = new Set(slots.filter((s) => s.dev && devs.has(s.dev)).map((s) => s.dev));
  const loose = (drives || []).filter((d) => !placed.has(d.dev));
  const inside = [
    ...slots.filter((s) => s.kind === 'm2' && devs.has(s.dev)).map((s) => [s, devs.get(s.dev)]),
    ...loose.filter((d) => !isUsb(d) && isNvme(d)).map((d) => [{ label: driveName(d, bays) }, d]),
  ];
  const extra = loose.filter((d) => !isUsb(d) && !isNvme(d));
  const sleds = [
    ...front.map((s) => [s, s.dev ? devs.get(s.dev) || null : null]),
    ...extra.map((d, i) => [{ label: driveName(d, bays), slot: front.length + i + 1 }, d]),
  ];
  return { front, sleds, inside, usb: loose.filter(isUsb) };
}

/** The front of the NAS, drawn: the bays as sleds in the case, then the M.2 sticks inside it grouped by
 *  pool and the disks plugged in by USB. `ctx.phone` draws the phone's small sleds. A drive in no bay
 *  that is neither NVMe nor USB gets a sled after the bays; with no bay map every such drive does.
 *  @param {any[]} drives
 *  @param {any} config
 *  @param {Map<string, any>} bays
 *  With no bay map it says Kiboto does not know the case's layout yet, with a link to set the bay order
 *  for those who may (`ctx.canSet`).
 *  @param {{ phone?: boolean, pools?: any, limits?: any, notes?: any, canSet?: boolean }} [ctx] */
export function baysHtml(drives, config, bays, ctx = {}) {
  /** @type {any} */
  const c = { ...ctx, drives, bays };
  const { front, sleds, inside, usb } = placeDrives(drives, config, bays);
  const used = sleds.filter(([s, d]) => d && s.kind).length;
  const cols = sleds.length <= 6 ? sleds.length : Math.ceil(sleds.length / 2);
  const one = c.phone ? miniHtml : sledHtml;
  const usbLabel = c.phone ? 'USB' : t('dhh.usb_plugged', 'Plugged in by USB');
  const head = front.length ? t('dhh.front', 'Front of this Kiboto') : t('dhh.your_drives', 'Your drives');
  return html`<section class="dh-box dh-home-bays dhf${c.phone ? ' is-phone' : ''}" aria-label="${head}">
    <div class="dh-box-head">
      <h4>${head}</h4>
      <span class="dh-hint">· ${t('dhh.front_hint', 'Choose a drive to open it.')}</span>
      ${front.length && !c.phone ? html`<span class="dh-hint dhf-count">${t('dhh.bays_used', 'Bays in use: {used} of {n}', { used, n: front.length })}</span>` : ''}
    </div>
    ${
      !front.length && sleds.length
        ? html`<p class="dh-hint dhf-unknown">${t('dhh.case_unknown', 'Kiboto doesn’t know this case’s layout yet.')}
            ${c.canSet ? html`<button type="button" class="dh-link" data-dh-open="bays">${t('dhh.case_set', 'Set the bay order')} ›</button>` : ''}</p>`
        : ''
    }
    ${
      sleds.length
        ? html`<div class="dhf-case"><ul class="dhf-bays dhf-cols-${cols}" aria-label="${head}">${sleds.map(([s, d]) => one(s, d, c))}</ul></div>`
        : ''
    }
    ${
      inside.length || usb.length
        ? html`<div class="dhf-under${inside.length && usb.length ? ' is-both' : ''}">
          ${inside.length ? insideHtml(inside, c) : ''}
          ${usb.length ? html`<div class="dhf-part dhf-usbs"><span class="dhf-label" aria-hidden="true">${usbLabel}</span><ul class="dhf-usblist" aria-label="${usbLabel}">${usb.map((d) => usbHtml(d, c))}</ul></div>` : ''}
        </div>`
        : ''
    }
  </section>`;
}

// --- the phone's home under the drawn front (board DrivesFrontPhone): "Needs a look", then the other drives ---

const NEEDS_LOOK = ['is-now', 'is-soon', 'is-watch', 'is-unknown'];

/** Whether a drive gets a "Needs a look" card: a warning sign, or no reading. A USB disk whose case hides
 *  its readings is no news (the board's "USB Can't read" chip); a USB disk with a warning sign is. */
const needsLook = (part, d) => NEEDS_LOOK.includes(look(d).cls) && !(part === 'usb' && look(d).cls === 'is-unknown');

/** A drive's small picture on its card: the phone's sled, its M.2 stick (a hot one with its heat), the USB disk. */
function lookPic(part, d, hot) {
  if (part === 'm2') return stick(hot);
  return part === 'usb' ? art('dhf-art is-usb', 'usb', '0 0 64 84') : art('dhf-art', 'mini', '0 0 54 100');
}

/** What a card or a chip says aloud: the drive's whole label, and "Testing" while a self-test runs. */
const spoken = (name, d, ctx) =>
  [driveLabel(name, d, ctx), d.active_test ? t('dh.testing', 'Testing') : ''].filter(Boolean).join('. ');
const testingHtml = (d) => (d.active_test ? html`<span class="dh-asleep">${t('dh.testing', 'Testing')}</span>` : '');

/** A "Needs a look" card: the drive's picture, its name with size and pool, the verdict word with its icon,
 *  the one-line reason and the temperature (past its limit: the limit too). The whole card opens the drive. */
function lookCardHtml(/** @type {any[]} */ [part, name, d], /** @type {any} */ ctx) {
  const { v, st, cls } = stateOf(d);
  const what = [part === 'm2' ? sizeOf(d) : kindWord(d), poolName(d, ctx)].filter(Boolean).join(' · ');
  const temp = tempLine(d, ctx);
  // past its limit: "71 °C, limit 70 °C", the reading itself in the verdict's colour
  const [pre, post = ''] = temp.hot
    ? t('dhh.temp_limit', '{temp}, limit {limit}', {
        temp: '\u0001',
        limit: degrees(limitsOf(d, ctx.limits, ctx.notes)[0]),
      }).split('\u0001')
    : ['', ''];
  const words = tempWords(d);
  const deg = words ? html`${pre}<span class="dhl-deg${temp.hot ? ' is-hot' : ''}">${words}</span>${post}` : '';
  const why = noDot(reasonWords(d));
  return html`<li><button type="button" class="dhl-card ${cls}" data-dh-dev="${d.dev}" aria-label="${spoken(name, d, ctx)}">
    <span class="dhl-pic">${lookPic(part, d, temp.hot)}</span>
    <span class="dhl-text">
      <span class="dhl-name">${name}${what ? html` <span class="dhl-what">· ${what}</span>` : ''}${testingHtml(d)}</span>
      <span class="dhl-word">${icon(VERDICT_ICON[st])}${v.word}</span>
      ${why || deg ? html`<span class="dhl-why">${why}${why && deg ? ' · ' : ''}${deg}</span>` : ''}
    </span>
  </button></li>`;
}

/** A chip of "The other N": the light (with the moon while asleep), the drive's short name and its word. */
function lookChipHtml(/** @type {any[]} */ [, name, d, short], /** @type {any} */ ctx) {
  const { v, cls } = stateOf(d);
  // the spoken name starts with what the chip shows ("USB · Elements 5TB: ...")
  const said = name.toLowerCase().includes(short.toLowerCase()) ? name : `${short} · ${name}`;
  return html`<li><button type="button" class="dhl-chip ${cls}" data-dh-dev="${d.dev}" aria-label="${spoken(said, d, ctx)}">
    <span class="dhl-chip-in">${v.asleep ? moon() : ''}${lens()}<span class="dhl-chip-name" title="${short}">${short}</span><span class="dhl-chip-word">${v.word}</span>${testingHtml(d)}</span>
  </button></li>`;
}

/**
 * The phone's home under the drawn front: "Needs a look", a picture card for each drive with a warning sign
 * or no reading (worst first), then "The other N" as chips in the order the case holds them ("All drives: N"
 * when none needs a look). Every drive is on one or the other; each opens its page.
 * @param {any[]} drives
 * @param {any} config
 * @param {Map<string, any>} bays
 * @param {{ pools?: any, limits?: any, notes?: any }} [ctx]
 */
export function looksHtml(drives, config, bays, ctx = {}) {
  /** @type {any} */
  const c = { ...ctx, drives, bays };
  const { sleds, inside, usb } = placeDrives(drives, config, bays);
  // [part, name, drive, the chip's short name], as the case holds them
  const all = [
    ...sleds.filter(([, d]) => d).map(([s, d]) => ['sled', driveName(d, bays) || s.label, d]),
    ...inside.map(([s, d]) => [
      'm2',
      s.label || driveName(d, bays),
      d,
      s.slot != null ? t('dhh.slot_n', 'Slot {n}', { n: s.slot }) : '',
    ]),
    ...usb.map((d) => ['usb', driveName(d, bays), d, usb.length === 1 ? 'USB' : '']),
  ].map(([part, name, d, short]) => [part, name, d, short || name]);
  const rank = (d) => ORDER.indexOf(look(d).cls);
  const cards = all.filter(([p, , d]) => needsLook(p, d)).sort((a, b) => rank(a[2]) - rank(b[2]));
  const rest = all.filter(([p, , d]) => !needsLook(p, d));
  const n = rest.length;
  const restHead = cards.length
    ? n === 1
      ? t('dhh.other_one', 'The other drive')
      : t('dhh.other_n', 'The other {n}', { n })
    : t('dhh.all_n', 'All drives: {n}', { n });
  return html`${
    cards.length
      ? html`<section class="dhl" aria-labelledby="dhl-look-h"><h4 id="dhl-look-h">${t('dhh.needs_look', 'Needs a look')}</h4>
        <ul class="dhl-cards">${cards.map((x) => lookCardHtml(x, c))}</ul></section>`
      : ''
  }${
    n
      ? html`<section class="dhl" aria-labelledby="dhl-rest-h"><h4 id="dhl-rest-h">${restHead}</h4>
        <ul class="dhl-chips">${rest.map((x) => lookChipHtml(x, c))}</ul></section>`
      : ''
  }`;
}

/**
 * The front of the NAS in miniature: a square per bay (its number), then "M.2" and "USB", each in its
 * drive's colour; `marks` (dev -> word) writes a word into a drive's square (the replacement guide's
 * "Pull this one"). Pictures only: the sentence beside it says the same in words.
 */
export function miniBaysHtml(drives, config, bays, marks = new Map()) {
  const slots = baySlots(config);
  const devs = new Map((drives || []).map((d) => [d.dev, d]));
  const placed = new Set(slots.filter((s) => s.dev && devs.has(s.dev)).map((s) => s.dev));
  const cell = (label, d, kind = '') => {
    const mark = d ? marks.get(d.dev) : '';
    const cls = [d ? look(d).cls : 'is-empty', kind, mark ? 'is-marked' : ''].filter(Boolean).join(' ');
    return html`<li class="${cls}"><span class="dh-mini-label">${label}</span>${mark ? html`<span class="dh-mini-mark">${mark}</span>` : ''}</li>`;
  };
  const cells = [
    ...slots.map((s) =>
      cell(
        s.kind === 'm2' ? 'M.2' : String(s.slot ?? s.label),
        s.dev ? devs.get(s.dev) : null,
        s.kind === 'm2' ? 'is-wide' : ''
      )
    ),
    ...(drives || [])
      .filter((d) => !placed.has(d.dev))
      .map((d) => cell(d.transport === 'usb' || d.kind === 'usb' ? 'USB' : driveName(d, bays), d, 'is-wide is-loose')),
  ];
  return cells.length ? html`<ul class="dh-mini" aria-hidden="true">${cells}</ul>` : '';
}

/**
 * The front of this Kiboto for the replacement guide's bay step (board DriveReplace): a tile per bay with
 * its name, its light and two grips, and a word at its foot; `marks` (dev -> {cls, word}, the guide's
 * frontMarks) picks out the drive to pull and the ones to keep in. An empty bay is drawn dashed with
 * "Empty"; an M.2 slot only when it holds a drive; a marked drive in no bay gets a tile of its own after
 * them. A picture: its words are said once, in its label.
 */
export function guideFrontHtml(drives, config, bays, marks = new Map()) {
  const devs = new Map((drives || []).map((d) => [d.dev, d]));
  const slots = baySlots(config).filter((s) => s.kind === 'bay' || (s.dev && devs.has(s.dev)));
  const placed = new Set(slots.map((s) => s.dev).filter(Boolean));
  const tiles = [
    ...slots.map((s) => [s.label, s.dev && devs.has(s.dev) ? s.dev : '']),
    ...[...marks.keys()]
      .filter((dev) => !placed.has(dev))
      .map((dev) => [driveName(devs.get(dev) || { dev }, bays), dev]),
  ];
  if (!tiles.some(([, dev]) => marks.has(dev))) return '';
  const empty = t('dhp.bay_empty', 'Empty');
  const said = tiles
    .map(([label, dev]) => (marks.has(dev) ? `${label}: ${marks.get(dev).word}` : dev ? '' : `${label}: ${empty}`))
    .filter(Boolean)
    .join('. ');
  return html`<ul class="rg-bays-grid" role="img" aria-label="${said}">
    ${tiles.map(([label, dev]) => {
      const mark = marks.get(dev);
      const cls = mark ? mark.cls : dev ? 'is-drive' : 'is-empty';
      return html`<li class="rg-bay ${cls}">
        <span class="rg-bay-head"><span>${label}</span><span class="rg-bay-led"></span></span>
        <span class="rg-bay-grip"></span><span class="rg-bay-grip"></span>
        <span class="rg-bay-note">${mark ? mark.word : dev ? '' : empty}</span>
      </li>`;
    })}
  </ul>`;
}

/** The first empty bay's name ('' with none, or with no bay map): where a new drive can go in first. */
export function freeBay(config) {
  return baySlots(config).find((s) => s.kind === 'bay' && !s.dev)?.label || '';
}

/** The lights and their words (the moon and the hollow ring tell Asleep and Can't read by shape), and
 *  that backups still matter. */
export function legendHtml() {
  const items = [
    ['st-ok', t('dh.label.ok', 'Healthy')],
    ['st-watch', t('dh.label.watch', 'Keep an eye on it')],
    ['st-soon', t('dh.label.soon_replace', 'Replace soon')],
    ['st-sleep', t('dh.asleep', 'Asleep')],
    ['st-cant', t('dhh.cant_read', 'Can’t read')],
  ];
  return html`<div class="dh-legend">
    <ul class="dh-legend-list">${items.map(([cls, word]) => html`<li class="${cls}">${cls === 'st-sleep' ? moon() : ''}${lens()}${word}</li>`)}</ul>
    <span class="dh-hint dh-backups">${t('dhh.backups', 'Even a drive with no warning signs can fail without warning. Keep backups.')}</span>
  </div>`;
}

/** The warning and too-hot levels of a drive: its own limit, else the usual ones for its kind. */
export function limitsOf(d, limits, notes) {
  const own = notes && notes[d.serial] && Number(notes[d.serial].temp_limit);
  if (own) return [own, own + 10];
  const nvme = d.kind === 'nvme' || String(d.dev || '').startsWith('nvme');
  const kind = nvme ? 'nvme' : d.kind === 'ssd' ? 'ssd' : 'hdd';
  const l = (limits && (limits[kind] || limits.hdd)) || (nvme ? [70, 75] : [50, 55]);
  return [Number(l[0]), Number(l[1])];
}

const pct = (v, top) => Math.max(0, Math.min(100, Math.round((v / top) * 1000) / 10));

/** Temperature now: a bar per drive with a tick at its warning level, warmest first; a sleeping
 *  drive shows its last reading, greyed, with its time; a drive that shares none says so. */
export function tempsHtml(drives, bays, limits, notes) {
  const all = drives || [];
  const rows = all
    .filter((d) => d.temp != null)
    .sort((a, b) => Number(Boolean(a.asleep)) - Number(Boolean(b.asleep)) || b.temp - a.temp);
  const none = all.filter((d) => d.temp == null && !d.asleep);
  if (!rows.length) return '';
  const top = Math.max(60, ...rows.map((d) => limitsOf(d, limits, notes)[1] + 5));
  return html`<section class="dh-box dh-temps-card" aria-labelledby="dh-temps-h">
    <div class="dh-box-head"><h4 id="dh-temps-h">${t('dhh.temps', 'Temperature now')}</h4><span class="dh-hint">${t('dhh.tick', 'tick = warning limit')}</span></div>
    <ul class="dh-temps">
      ${rows.map((d) => {
        const [warn, hot] = limitsOf(d, limits, notes);
        const cls = d.asleep ? 'is-asleep' : d.temp >= hot ? 'is-now' : d.temp >= warn ? 'is-watch' : 'is-ok';
        return html`<li class="dh-temp-row ${cls}">
          <span class="dh-temp-name">${driveName(d, bays)}</span>
          <svg class="dh-tbar" viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true" focusable="false">
            <rect class="dh-tbar-track" width="100" height="10" rx="5"></rect>
            <rect class="dh-tbar-fill" width="${pct(d.temp, top)}" height="10" rx="5"></rect>
            <rect class="dh-tbar-tick" x="${pct(warn, top)}" y="0" width="1.5" height="10"></rect>
          </svg>
          <span class="dh-temp-val">${tempHtml(d)}</span>
        </li>`;
      })}
      ${none.map(
        (d) => html`<li class="dh-temp-row is-none">
          <span class="dh-temp-name">${driveName(d, bays)}</span>
          <svg class="dh-tbar" viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true" focusable="false"><rect class="dh-tbar-track" width="100" height="10" rx="5"></rect></svg>
          <span class="dh-temp-val dh-hint">${t('dhh.no_temp', 'not shared')}</span>
        </li>`
      )}
    </ul>
    <p class="dh-hint">
      ${t('dhh.temps_hint', 'A sleeping drive shows its last reading and its time. The fans follow the warmest drive.')}
      <button type="button" class="dh-link" data-dh-open="fans">${t('dh.open_fans', 'Open fans')}</button>
    </p>
  </section>`;
}

/** What changed lately across the drives: the newest few events, each with its drive's name. `id` names
 *  the heading (the phone's list has its own copy beside the home page). */
export function changesHtml(events, bays, eventText, id = 'dh-changes-h') {
  const rows = (events || [])
    .filter((e) => e && e.ts)
    .sort((a, b) => b.ts - a.ts)
    .slice(0, 5);
  const body = rows.length
    ? html`<ul class="dh-changes">
        ${rows.map(
          (e) => html`<li class="dh-change is-${e.kind || 'note'}">
            <span class="dh-led" aria-hidden="true"></span>
            <span class="dh-change-text"><strong class="dh-change-who">${e.name || ''}</strong> ${eventText(e)}</span>
            <span class="dh-when">${formatDate(e.ts, { weekday: 'short', day: 'numeric', month: 'short' })} ${formatTime(e.ts)}</span>
          </li>`
        )}
      </ul>`
    : html`<p class="dh-hint">${t('dhh.no_changes', 'Nothing has changed in the last 30 days.')}</p>`;
  return html`<section class="dh-box dh-changes-card" aria-labelledby="${id}">
    <div class="dh-box-head"><h4 id="${id}">${t('dhh.changes', 'What changed lately')}</h4><span class="dh-hint">${t('dhh.changes_hint', 'Alerts are sent once, and again only when something changes.')}</span></div>
    ${body}
  </section>`;
}

/** When a test planned as {every, day, day_kind, hour} runs next after `now` (unix seconds), or null. */
export function nextRun(when, now = Date.now() / 1000) {
  if (!when || !['daily', 'weekly', 'monthly'].includes(when.every)) return null;
  const at = new Date(now * 1000);
  at.setMinutes(0, 0, 0);
  at.setHours(Number(when.hour) || 0);
  for (let i = 0; i < 62; i++) {
    const fits =
      when.every === 'daily' ||
      (when.every === 'weekly' && (at.getDay() + 6) % 7 === Number(when.day)) ||
      (when.every === 'monthly' && at.getDate() === Number(when.day));
    if (fits && at.getTime() / 1000 > now) return at.getTime() / 1000;
    at.setDate(at.getDate() + 1);
  }
  return null;
}

const dayTime = (ts) => `${formatDate(ts, { day: 'numeric', month: 'short' })}, ${formatTime(ts)}`;

/** What the pools' last checks (scrubs) found damaged (mkt-b, GET /api/storage/damaged-files/list):
 *  none, or how many, with the button that opens the list; null when no pool keeps checks. */
export function damagedLine(damaged) {
  const warning = checkWarning(damaged);
  if (warning)
    return ['warn', warning, ...(damaged.items?.length || damaged.handled ? [t('dmf.see', 'See the files')] : [])];
  if (!damaged || !(damaged.checks || []).some((c) => c.state)) return null;
  const at = Number(damaged.checked_at) || 0;
  const date = at ? formatDate(at, { day: 'numeric', month: 'short' }) : '';
  const n = (damaged.items || []).filter((i) => !i.handled).length;
  if (!n)
    return [
      'ok',
      at
        ? t('dmf.none_on', 'No damaged files found in the last check, {date}.', { date })
        : t('dmf.none_yet', 'No check of the pools has run yet.'),
    ];
  const said = at
    ? t('dmf.some_on', 'Damaged files found in the last check, {date}: {n}', { date, n })
    : t('dmf.some', 'Damaged files found: {n}', { n });
  return ['warn', said, t('dmf.see', 'See the files')];
}

/** The automatic checks: the last quick one, a full check owed by a drive that slept through it,
 *  and the next one, with the promise that a sleeping drive is skipped; then what the pools' last
 *  checks found damaged (`damaged`). */
export function checksHtml(sched, drives = [], bays = new Map(), now = Date.now() / 1000, damaged = null) {
  const harm = damagedLine(damaged);
  if (!sched && !harm) return '';
  const lines = [];
  if (!sched) return checksCard(lines, harm);
  const last = Number(sched.last_short_run) || 0;
  if (last)
    lines.push([
      'ok',
      t('dhh.auto_last', 'Quick check on {date}.', { date: formatDate(last, { day: 'numeric', month: 'short' }) }),
    ]);
  const owed = Object.keys(sched.long_owed || {})
    .filter((dev) => (drives || []).some((d) => d.dev === dev))
    .map((dev) => driveName(byDev(drives, dev), bays));
  if (owed.length)
    lines.push([
      'moon',
      t('dhh.auto_owed', 'Asleep at the last full check: {names}. Each is checked once it is awake.', {
        names: listOf(owed),
      }),
    ]);
  const full = nextRun(sched.extended_test_when, now);
  const quick = nextRun(sched.short_test_when, now);
  if (full)
    lines.push([
      'clock',
      t('dhh.auto_full', 'Full check next on {when}. Drives asleep then are skipped, never woken.', {
        when: dayTime(full),
      }),
    ]);
  else if (quick)
    lines.push([
      'clock',
      t('dhh.auto_quick', 'Quick check next on {when}. Drives asleep then are skipped, never woken.', {
        when: dayTime(quick),
      }),
    ]);
  else lines.push(['clock', t('dhh.auto_skip', 'A drive that is asleep then is skipped, never woken.')]);
  return checksCard(lines, harm);
}

function checksCard(lines, harm) {
  return html`<section class="dh-box dh-auto-card" aria-labelledby="dh-auto-h">
    <h4 id="dh-auto-h">${t('dhh.auto', 'Automatic checks')}</h4>
    <ul class="dh-auto">${lines.map(([icon, text]) => html`<li class="is-${icon}">${ICONS[icon]}<span>${text}</span></li>`)}${
      harm
        ? html`<li class="is-${harm[0]} dh-auto-damaged">${ICONS[harm[0]]}<span>${harm[1]}${
            harm[2] ? html` <button type="button" class="dh-link" data-dh-damaged>${harm[2]}</button>` : ''
          }</span></li>`
        : ''
    }</ul>
  </section>`;
}

/** The whole home page. `ctx`: drives, config (bay map), bays, pools, limits, notes, events,
 *  eventText, schedule, checked, canSettings. */
export function homeHtml(ctx) {
  const drives = ctx.drives || [];
  if (!drives.length) return html`${homeHeadHtml(ctx)}<p class="dh-empty">${t('dh.no_drives', 'No drives found.')}</p>`;
  return html`${homeHeadHtml(ctx)}
    ${bannerHtml(ctx)}
    <div class="dh-home-grid">
      <div class="dh-home-main">
        ${baysHtml(drives, ctx.config, ctx.bays, ctx)}
        ${legendHtml()}
        ${ctx.events ? changesHtml(ctx.events, ctx.bays, ctx.eventText) : ''}
      </div>
      <aside class="dh-home-side">
        ${tempsHtml(drives, ctx.bays, ctx.limits, ctx.notes)}
        ${checksHtml(ctx.schedule, drives, ctx.bays, Date.now() / 1000, ctx.damaged)}
        <p class="dh-home-more"><button type="button" class="dh-link" data-dh-nav="compare" data-dh-compare>${t('dh.compare_open', 'Compare all drives')}</button></p>
        <div id="dh-home-retired"></div>
      </aside>
    </div>`;
}
