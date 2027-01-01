/** One UPS reading, shared by Power, the desktop, setup and Monitor. */
import { t } from './i18n.js';

/** A word of its own: REPLACEBATT and NOBATT are not power cuts. */
export function upsOnBattery(ups) {
  if (ups?.power_state) return ups.power_state === 'on_battery';
  return ups?.on_battery === true || /\b(OB|ON ?BATT(?:ERY)?)\b/i.test(ups?.status);
}

/**
 * Keep the source distinct from the condition: charging and a low battery can both occur on mains.
 * A voltage, a percentage or the absence of an outage flag alone never establishes mains power.
 * @returns {'none' | 'unreachable' | 'unreadable' | 'battery' | 'mains'}
 */
export function upsReading(ups) {
  if (ups?.permission_error || ups?.unreadable || ups?.stale) return 'unreadable';
  if (ups?.unreachable) return 'unreachable';
  if (!ups?.available) return 'none';
  if (ups.power_state === 'unknown' || /\b(COMMLOST|STALE|OFFLINE)\b/i.test(ups.status)) return 'unreadable';
  if (upsOnBattery(ups)) return 'battery';
  return ups.power_state === 'online' || /\b(OL|ONLINE)\b/i.test(ups.status) ? 'mains' : 'unreadable';
}

const TREND_MS = 120000;
let last = null;

function chargeOf(ups) {
  const pct = ups?.battery_charge_pct;
  return Number.isFinite(pct) && pct >= 0 && pct <= 100 ? pct : null;
}

function deviceKey(ups) {
  return JSON.stringify([ups.model, ups.protocol, ups.ups_name, ups.serial]);
}

/** Record only incoming readings, never redraws. A rise is evidence of a trend, not a charger flag.
 * A flat percentage must not keep the hint alive indefinitely. No history is stored across sessions. */
export function observeUpsReading(ups) {
  const charge = chargeOf(ups);
  if (
    upsReading(ups) !== 'mains' ||
    !ups.model ||
    charge === null ||
    charge === 100 ||
    (ups.battery_state && ups.battery_state !== 'unknown')
  ) {
    last = null;
    return;
  }
  const key = deviceKey(ups);
  const now = Date.now();
  let risingUntil = 0;
  if (last?.key === key && now >= last.at && now - last.at <= TREND_MS) {
    if (charge > last.charge) risingUntil = now + TREND_MS;
    else if (charge === last.charge) risingUntil = last.risingUntil;
  }
  last = { key, charge, at: now, risingUntil };
}

/** Keep a usable source alongside a warning, so e.g. replacement never implies a power cut. */
export function upsPresentation(ups) {
  const source = upsReading(ups);
  const readable = source === 'battery' || source === 'mains';
  const charge = readable ? chargeOf(ups) : null;
  const status = ups?.status || '';
  const flaggedLow = ups?.battery_low || /\b(LB|LOW ?BATT(?:ERY)?)\b/i.test(status);
  const low = readable && (flaggedLow || (charge !== null && charge <= 20));
  const show = (state, label, tone) => ({ source, state, label, tone, charge, low, flaggedLow });
  if (source === 'none') return show(source, t('upx.no_ups_short', 'No UPS'), 'muted');
  if (!readable) return show(source, t('upx.no_reading', 'No reading'), 'warn');
  if (/\b(FSD|SHUTTING DOWN)\b/i.test(status))
    return show('shutdownRequested', t('upx.requested', 'Shutdown requested'), 'crit');
  if (/\b(FAULT|ALARM|OVER|OVERLOAD|NOBATT|OFF)\b/i.test(status))
    return show('fault', t('upx.fault', 'UPS fault'), 'crit');
  if (/\b(RB|REPLACE ?BATT(?:ERY)?)\b/i.test(status))
    return show('replace', t('upx.replace', 'Replace battery'), 'warn');
  if (/\bBYPASS\b/i.test(status)) return show('bypass', t('upx.bypass', 'Bypass'), 'warn');
  const charging = ups.battery_state === 'charging' || (!ups.battery_state && /\b(CHRG|CHARGING)\b/i.test(status));
  if (low && (source === 'battery' || (flaggedLow && !charging)))
    return show('low', t('upx.low', 'Low battery'), source === 'battery' ? 'crit' : 'warn');
  if (/\b(TEST|SELF[- ]?TEST)\b/i.test(status)) return show('test', t('upx.test', 'Self-test'), 'warn');
  if (source === 'battery') return show(source, t('upx.state_battery', 'On battery'), 'warn');
  if (ups.battery_state === 'discharging' || (!ups.battery_state && /\b(DISCHRG|DISCHARGING)\b/i.test(status)))
    return show('discharging', t('upx.discharging', 'Discharging'), 'warn');
  if (charging) return show('charging', t('upx.charging', 'Charging'), low ? 'warn' : 'ok');
  if (
    (!ups.battery_state || ups.battery_state === 'unknown') &&
    last &&
    last.charge === charge &&
    last.key === deviceKey(ups) &&
    Date.now() < last.risingUntil
  )
    return show('likelyCharging', t('upx.charge_rising', 'Charge rising'), low ? 'warn' : 'ok');
  if (low) return show('low', t('upx.low', 'Low battery'), 'warn');
  return show(source, t('upx.state_mains', 'On mains power'), 'ok');
}

/** Preserve familiar short badges for the two ordinary readings. */
export function upsBadge({ source, state, label }) {
  if (source === 'battery') {
    const cut = t('wid.ups_on_batt', 'ON BATT');
    return state === 'battery' ? cut : [cut, label].join(' · ');
  }
  if (state === 'mains') return t('wid.ups_online', 'ONLINE');
  return label;
}

/** Spoken and hover text keeps the source even when the short badge prioritises a warning. */
export function upsDescription({ source, state, label }) {
  if (source === 'unreachable')
    return t('upx.say_unreachable', 'Kiboto cannot reach your UPS. Check its cable or connection.');
  if (source === 'unreadable') return t('upx.say_unreadable', 'A UPS was found, but Kiboto cannot read it.');
  if (state === 'battery') return t('upx.say_cut', 'Power cut: this Kiboto runs on its battery.');
  if (source === state) return label;
  const power = source === 'battery' ? t('upx.state_battery', 'On battery') : t('upx.state_mains', 'On mains power');
  return [power, label].join(' · ');
}
