/**
 * Drive Health, compare view: where each drive sits, as a simple map of the box's bays coloured
 * by its verdict. It reads the same bay layout as the Storage page's drive bays
 * (/api/chassis/config); a box with no bays known shows no map. A bay opens its drive.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { labelText } from './drive-health-report.js';

/** The bays and M.2 slots with the drive in each: [{label, dev, kind}] (dev '' for an empty bay,
 *  kind 'bay' or 'm2'). */
export function baySlots(config) {
  if (!config || !Array.isArray(config.bays) || !config.bays.length) return [];
  const bays = config.bays.map((b) => ({
    label: b.custom_label || t('dhp.bay_n', 'Bay {n}', { n: b.slot_index }),
    dev: (b.is_populated && b.disk && b.disk.dev) || '',
    kind: 'bay',
    slot: b.slot_index,
  }));
  const m2 = (config.nvme_slots || []).map((s) => ({
    label: t('dhp.m2_n', 'M.2 slot {n}', { n: s.slot_index }),
    dev: (s.disk && s.disk.dev) || '',
    kind: 'm2',
    slot: s.slot_index,
  }));
  return [...bays, ...m2];
}

/** The map as an element, or null when no bay holds one of these drives. */
export function bayMap(config, drives, onPick) {
  const slots = baySlots(config);
  const byDev = new Map((drives || []).map((d) => [d.dev, d]));
  if (!slots.some((s) => byDev.has(s.dev))) return null;
  const box = document.createElement('section');
  box.className = 'dh-bays';
  const title = document.createElement('h4');
  title.textContent = t('dhp.bays_title', 'Where they sit');
  const grid = document.createElement('ul');
  grid.className = 'dh-bay-grid';
  for (const s of slots) {
    const d = byDev.get(s.dev);
    const li = document.createElement('li');
    const tile = document.createElement(d ? 'button' : 'div');
    tile.className = `dh-bay is-${d ? d.verdict || 'unknown' : 'empty'}`;
    const name = document.createElement('span');
    name.className = 'dh-bay-label';
    name.textContent = s.label;
    const what = document.createElement('span');
    what.className = 'dh-bay-drive';
    what.textContent = d ? d.model || d.dev : t('dhp.bay_empty', 'Empty');
    tile.append(name, what);
    if (d) {
      /** @type {HTMLButtonElement} */ (tile).type = 'button';
      const pill = document.createElement('span');
      pill.className = `dh-pill is-${d.verdict || 'unknown'}`;
      pill.textContent = labelText(d);
      tile.append(pill);
      tile.addEventListener('click', () => onPick(d.dev));
    }
    li.append(tile);
    grid.append(li);
  }
  box.append(title, grid);
  return box;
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
