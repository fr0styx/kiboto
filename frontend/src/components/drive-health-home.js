/**
 * Drive Health, the home page: one sentence about every drive, the bays as they sit in the box
 * with each drive's verdict word, the temperature now, what changed lately and the automatic
 * checks. Drives are named by their bay ("Bay 2", "M.2 slot 1"), not by sdb or nvme0n1; a drive in
 * no bay goes by its model.
 *
 * The verdict words and how they look: Healthy, Keep an eye on it (an amber outline), Replace soon
 * (filled amber), red only for a drive that fails now or runs too hot, Asleep (grey, a moon) for a
 * sleeping drive that was fine when last read, and Can't read. A sleeping drive with a known
 * problem keeps its problem word, with the moon and the time of its last reading. Everything here
 * comes from the stored readings and the bay map: no drive is woken to draw it.
 *
 * Also the rights check every action button uses: a button the server would refuse for this
 * person (Viewer, Backup manager) is not drawn.
 */
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes, formatDate, formatTime } from '../format.js';
import { labelText, summaryText } from './drive-health-report.js';
import { baySlots } from './drive-health-bays.js';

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

/** "41 °C", or "41 °C at 11:25" with a moon for a sleeping drive (its last reading). */
export function tempWords(d) {
  if (d.temp == null) return '';
  const c = `${Math.round(d.temp)} °C`;
  if (!d.asleep || !d.reading_ts) return c;
  return t('dhh.temp_at', '{temp} at {time}', { temp: c, time: formatTime(d.reading_ts) });
}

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
export function householdSentence(drives, bays) {
  const all = drives || [];
  if (!all.length) return t('dh.no_drives', 'No drives found.');
  const by = (pick) => all.filter(pick).map((d) => driveName(d, bays));
  const parts = [];
  const now = by((d) => look(d).cls === 'is-now');
  const soon = by((d) => look(d).cls === 'is-soon');
  const watch = by((d) => look(d).cls === 'is-watch');
  const unread = by((d) => look(d).cls === 'is-unknown');
  if (now.length) parts.push(t('dhh.s_now', 'Needs attention now: {names}.', { names: listOf(now) }));
  if (soon.length) parts.push(t('dhh.s_soon', 'Replace soon: {names}.', { names: listOf(soon) }));
  if (watch.length) parts.push(t('dhh.s_watch', 'Keep an eye on: {names}.', { names: listOf(watch) }));
  if (unread.length) parts.push(t('dhh.s_unread', 'Not read yet: {names}.', { names: listOf(unread) }));
  const fine = all.length - now.length - soon.length - watch.length - unread.length;
  if (!parts.length)
    return all.length === 1
      ? t('dhh.s_one_fine', 'The drive shows no warning signs.')
      : t('dhh.s_all_fine', 'No drive shows warning signs.');
  if (fine === 1) parts.push(t('dhh.s_other_one', 'The other drive shows no warning signs.'));
  else if (fine > 1) parts.push(t('dhh.s_others', 'The other {n} show no warning signs.', { n: fine }));
  return parts.join(' ');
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

/** "Asleep and left asleep: 2", or ''. */
export function asleepWords(drives) {
  const n = (drives || []).filter((d) => d.asleep).length;
  return n ? t('dhh.left_asleep', 'Asleep and left asleep: {n}', { n }) : '';
}

// --- the home page ---

/** A bay tile (a button that opens the drive), or an empty bay. */
function tileHtml(slot, d, bays) {
  if (!d)
    return html`<li><div class="dh-tile is-empty">
      <span class="dh-tile-bay">${slot.label}</span>
      <span class="dh-tile-kind">${t('dhp.bay_empty', 'Empty')}</span>
      <span class="dh-hint">${t('dhh.empty_bay', 'Room for a spare or a bigger pool')}</span>
    </div></li>`;
  const v = look(d);
  const kind = [kindWord(d), d.role ? roleText(d.role) : ''].filter(Boolean).join(' · ');
  return html`<li><button type="button" class="dh-tile ${v.cls}" data-dh-dev="${d.dev}">
    <span class="dh-tile-bay">${driveName(d, bays)}</span>
    <span class="dh-tile-kind">${kind}</span>
    ${pillHtml(d)}
    <span class="dh-tile-reason">${reasonWords(d)}</span>
    ${tempHtml(d)}
  </button></li>`;
}

let _roleText = (r) => r;
/** drive-health.js hands over its role words (data, cache, parity…): no import cycle. */
export function setRoleText(fn) {
  _roleText = fn;
}
const roleText = (r) => _roleText(r);

/** The bays in the box with the drive in each, then the drives in no bay. */
export function baysHtml(drives, config, bays) {
  const slots = baySlots(config);
  const byDev = new Map((drives || []).map((d) => [d.dev, d]));
  const placed = slots.filter((s) => s.dev && byDev.has(s.dev));
  const loose = (drives || []).filter((d) => !placed.some((s) => s.dev === d.dev));
  const grid = placed.length
    ? html`<section class="dh-section dh-home-bays">
        <h4>${t('dhh.front', 'Front of the box')}</h4>
        <p class="dh-hint">${t('dhh.front_hint', 'Choose a drive to open it.')}</p>
        <ul class="dh-tiles">${slots.map((s) => tileHtml(s, s.dev ? byDev.get(s.dev) : null, bays))}</ul>
      </section>`
    : '';
  const rest = loose.length
    ? html`<section class="dh-section">
        <h4>${placed.length ? t('dhh.not_in_bay', 'Not in a bay') : t('dhh.your_drives', 'Your drives')}</h4>
        <ul class="dh-tiles">${loose.map((d) => tileHtml({ label: '', dev: d.dev }, d, bays))}</ul>
      </section>`
    : '';
  return html`${grid}${rest}`;
}

/** The warning and too-hot levels of a drive: its own limit, else the usual ones for its kind. */
export function limitsOf(d, limits, notes) {
  const own = notes && notes[d.serial] && Number(notes[d.serial].temp_limit);
  if (own) return [own, own + 10];
  const nvme = d.kind === 'nvme' || String(d.dev || '').startsWith('nvme');
  const l = (limits && (nvme ? limits.nvme : limits.hdd)) || (nvme ? [70, 75] : [50, 55]);
  return [Number(l[0]), Number(l[1])];
}

/** Temperature now: a bar per drive, the warning level as a tick; a sleeping drive shows its last
 *  reading, greyed, with its time. */
export function tempsHtml(drives, bays, limits, notes) {
  const rows = (drives || [])
    .filter((d) => d.temp != null)
    .sort((a, b) => Number(Boolean(a.asleep)) - Number(Boolean(b.asleep)) || b.temp - a.temp);
  if (!rows.length) return '';
  const top = Math.max(60, ...rows.map((d) => limitsOf(d, limits, notes)[1] + 5));
  return html`<section class="dh-section">
    <h4>${t('dhh.temps', 'Temperature now')}</h4>
    <ul class="dh-temps">
      ${rows.map((d) => {
        const [warn, hot] = limitsOf(d, limits, notes);
        const cls = d.asleep ? 'is-asleep' : d.temp >= hot ? 'is-now' : d.temp >= warn ? 'is-watch' : 'is-ok';
        return html`<li class="dh-temp-row ${cls}">
          <span class="dh-temp-name">${driveName(d, bays)}</span>
          <meter class="dh-temp-bar" min="0" max="${top}" low="${warn}" high="${hot}" optimum="0" value="${Math.round(d.temp)}"
            aria-label="${t('dhh.temp_of', 'Temperature of {name}', { name: driveName(d, bays) })}"></meter>
          <span class="dh-temp-val">${tempHtml(d)}</span>
        </li>`;
      })}
    </ul>
    <p class="dh-hint">
      ${t('dhh.temps_hint', 'A sleeping drive shows its last reading and its time. The fans follow the warmest drive.')}
      <button type="button" class="dh-link" data-dh-open="fans">${t('dh.open_fans', 'Open fans')}</button>
    </p>
  </section>`;
}

/** What changed lately across the drives: the newest few events, each with its drive's name. */
export function changesHtml(events, bays, eventText) {
  const rows = (events || [])
    .filter((e) => e && e.ts)
    .sort((a, b) => b.ts - a.ts)
    .slice(0, 5);
  const body = rows.length
    ? html`<ul class="dh-changes">
        ${rows.map(
          (e) => html`<li class="dh-change is-${e.kind || 'note'}">
            <span class="dh-change-who">${e.name || ''}</span>
            <span class="dh-change-text">${eventText(e)}</span>
            <span class="dh-when">${formatDate(e.ts, { weekday: 'short', day: 'numeric', month: 'short' })} ${formatTime(e.ts)}</span>
          </li>`
        )}
      </ul>`
    : html`<p class="dh-hint">${t('dhh.no_changes', 'Nothing has changed in the last 30 days.')}</p>`;
  return html`<section class="dh-section">
    <h4>${t('dhh.changes', 'What changed lately')}</h4>
    <p class="dh-hint">${t('dhh.changes_hint', 'Alerts are sent once, and again only when something changes.')}</p>
    ${body}
  </section>`;
}

/** The automatic checks in a line, with the promise that a sleeping drive is skipped. */
export function checksHtml(scheduleLine) {
  if (!scheduleLine) return '';
  return html`<section class="dh-section">
    <h4>${t('dhh.auto', 'Automatic checks')}</h4>
    <p>${scheduleLine}</p>
    <p class="dh-hint">${t('dhh.auto_skip', 'A drive that is asleep then is skipped, never woken.')}</p>
  </section>`;
}

/** The whole home page. `ctx`: drives, config (bay map), bays, limits, notes, events, eventText,
 *  scheduleLine. */
export function homeHtml(ctx) {
  const drives = ctx.drives || [];
  if (!drives.length) return html`<p class="dh-empty">${t('dh.no_drives', 'No drives found.')}</p>`;
  return html`<h3 class="dh-title" id="dh-detail-title" tabindex="-1">${t('dhh.overview', 'Overview')}</h3>
    ${baysHtml(drives, ctx.config, ctx.bays)}
    ${tempsHtml(drives, ctx.bays, ctx.limits, ctx.notes)}
    ${ctx.events ? changesHtml(ctx.events, ctx.bays, ctx.eventText) : ''}
    ${checksHtml(ctx.scheduleLine)}
    <p class="dh-hint dh-backups">${t('dhh.backups', 'Even a drive with no warning signs can fail without warning. Keep backups.')}</p>`;
}
