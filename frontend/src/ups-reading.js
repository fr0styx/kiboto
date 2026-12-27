/**
 * What a UPS reading says, in one word, for every place that shows it (the desktop's widget, the top
 * bar, the first setup, Power): one answer, so two places cannot disagree. A UPS that cannot be read
 * or reached is its own case: neither missing nor well.
 */

/** Whether the UPS runs on its battery: its own word for it, never a "BATT" inside another word
 *  (REPLACEBATT asks for a new battery while the mains are on). */
export function upsOnBattery(ups) {
  if (typeof ups?.on_battery === 'boolean') return ups.on_battery;
  return /\b(OB|ONBATT|ON BATT)/i.test(String(ups?.status || ''));
}

/**
 * none: no UPS. unreachable: one is set up and does not answer. unreadable: it is there and says
 * nothing Kiboto can use (no right to open it, or a status that names neither mains nor battery).
 * @returns {'none' | 'unreachable' | 'unreadable' | 'battery' | 'mains'}
 */
export function upsReading(ups) {
  if (ups?.permission_error || ups?.unreadable) return 'unreadable';
  if (!ups?.available) return ups?.unreachable ? 'unreachable' : 'none';
  if (ups.power_state === 'unknown') return 'unreadable';
  return upsOnBattery(ups) ? 'battery' : 'mains';
}
