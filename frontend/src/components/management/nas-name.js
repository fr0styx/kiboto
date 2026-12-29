/**
 * Find this NAS by name (NFEAT-8): the card in Network → File Sharing Services that turns
 * <name>.local on or off and changes the name; the old name keeps answering.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { renderShortAddress } from './short-address.js';

const $ = (id) => document.getElementById(id);

/** The status line under the title. */
export function nasNameStatus(st) {
  if (st.error) return st.error;
  if (!st.enabled) return t('nas_name.off', 'Off: computers find this Kiboto only by its address.');
  if (st.held)
    return t(
      'nas_name.held',
      'Held back: the second NAS took over and answers to this name. Take the name back under Backup.'
    );
  if (!st.running) return t('nas_name.starting', 'Starting…');
  const on = t('nas_name.on', 'On: {address} on this network.', { address: st.address });
  return st.windows ? `${on} ${t('nas_name.windows', 'Windows PCs list it under Network.')}` : on;
}

export function renderNasName(st) {
  const card = $('nas-name-card');
  if (!card || !st) return;
  /** @type {HTMLInputElement} */ ($('nas-name-toggle')).checked = Boolean(st.enabled); // a switch (lookfix-4)
  $('nas-name-status').textContent = nasNameStatus(st);
  const input = /** @type {HTMLInputElement} */ ($('nas-name-input'));
  if (document.activeElement !== input) input.value = st.name || '';
  const link = /** @type {HTMLAnchorElement} */ ($('nas-name-link'));
  link.hidden = !(st.enabled && st.running) || Boolean(st.short); // on Kiboto OS the row under it has the address
  link.href = st.url || '#';
  link.textContent = st.url || '';
  const old = $('nas-name-old');
  const list = (names) => names.map((n) => `${n}.local`).join(', ');
  const still = st.running && st.checked === false ? [] : st.also_answers || []; // it is still asking the network
  const lines = [];
  if (still.length)
    lines.push(
      t('nas_name.old', 'Also still answers to {names}, so older bookmarks keep working.', { names: list(still) })
    );
  if (st.taken?.length)
    lines.push(t('nas_name.taken', 'Another device on this network has {names}.', { names: list(st.taken) }));
  old.hidden = !lines.length;
  old.textContent = lines.join(' ');
  renderShortAddress(st.short);
}

async function put(body) {
  try {
    renderNasName(await api.put('/api/network/nas-name', body));
  } catch (err) {
    const sw = /** @type {HTMLInputElement | null} */ ($('nas-name-toggle'));
    if (sw && 'enabled' in body) sw.checked = !body.enabled; // the switch as it was
    showToast(/** @type {Error} */ (err).message || t('nas_name.failed', 'The name could not be changed.'), 'error');
  }
}

/** Loads the card and wires its controls once. */
export async function loadNasNameCard() {
  const card = $('nas-name-card');
  if (!card) return;
  if (!card.dataset.bound) {
    card.dataset.bound = '1';
    $('nas-name-toggle').addEventListener('change', () => {
      put({ enabled: /** @type {HTMLInputElement} */ ($('nas-name-toggle')).checked });
    });
    $('nas-name-save').addEventListener('click', () => {
      put({ name: /** @type {HTMLInputElement} */ ($('nas-name-input')).value.trim() });
    });
    $('nas-name-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') $('nas-name-save').click();
    });
  }
  try {
    renderNasName(await api.get('/api/network/nas-name'));
  } catch (err) {
    $('nas-name-status').textContent = /** @type {Error} */ (err).message || '';
  }
}
