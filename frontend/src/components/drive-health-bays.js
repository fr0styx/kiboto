/**
 * Drive Health: where each drive sits, from the same bay layout as the Storage page's drive bays
 * (/api/chassis/config). The drawn front of the NAS (drive-health-home.js baysHtml) is built from it.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';

/** The bays and M.2 slots with the drive in each: [{label, dev, kind}] (dev '' for an empty bay,
 *  kind 'bay' or 'm2'). */
export function baySlots(config) {
  if (!config || !Array.isArray(config.bays) || !config.bays.length) return [];
  const bays = config.bays.map((b) => ({
    label: b.custom_label || t('dhp.bay_n', 'Bay {n}', { n: b.slot_index }),
    dev: (b.is_populated && b.disk && b.disk.dev) || '',
    kind: 'bay',
    slot: b.slot_index,
    ...(b.disk && b.disk.pool ? { pool: b.disk.pool } : {}),
  }));
  const m2 = (config.nvme_slots || []).map((s) => ({
    label: t('dhp.m2_n', 'M.2 slot {n}', { n: s.slot_index }),
    dev: (s.disk && s.disk.dev) || '',
    kind: 'm2',
    slot: s.slot_index,
  }));
  return [...bays, ...m2];
}

/** The bay layout, or null when it cannot be read (no map then). */
export async function readBays() {
  try {
    const res = await api.request('/api/chassis/config');
    return res && res.ok ? await res.json() : null;
  } catch (e) {
    return null;
  }
}
