/**
 * Fans on a PC Kiboto doesn't know (STORAGE-4): there Kiboto only reads the fans until an
 * administrator turns control on and says, fan by fan, which ones cool the drives. The card is
 * shown only on such a PC; on a Zettlab or Aoostar machine it stays hidden.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';

const ROLES = () => [
  ['drives', t('fanb.drives', 'Follows the drives')],
  ['board', t('fanb.board', 'Left to the board')],
];

/** One row per fan: its name and a choice of role. */
function channelRow(doc, ch, disabled) {
  const row = doc.createElement('div');
  row.className = 'slider-row fan-board-row';
  const label = doc.createElement('label');
  label.className = 'slider-label';
  label.htmlFor = `fan-board-${ch.key}`;
  label.textContent = t('fanb.fan', 'Fan {n}', { n: ch.key.replace('pwm', '') });
  const pick = doc.createElement('select');
  pick.id = `fan-board-${ch.key}`;
  pick.dataset.channel = ch.key;
  pick.disabled = disabled;
  pick.title = disabled ? t('fanb.turn_on_first', 'Turn on fan control first') : '';
  for (const [value, text] of ROLES()) {
    const opt = doc.createElement('option');
    opt.value = value;
    opt.textContent = text;
    opt.selected = ch.role === value;
    pick.appendChild(opt);
  }
  row.append(label, pick);
  return row;
}

/** Shows the card for `board` ({known, on, channels}); hidden on a known board. */
export function renderFanBoard(board, doc = document) {
  const card = doc.getElementById('fan-board-card');
  const list = doc.getElementById('fan-board-channels');
  const toggle = /** @type {HTMLInputElement | null} */ (doc.getElementById('fan-board-toggle'));
  if (!card || !list || !toggle) return;
  card.hidden = !board || board.known !== false;
  if (card.hidden) return;
  toggle.checked = !!board.on;
  list.replaceChildren();
  if (!board.channels?.length) {
    const none = doc.createElement('div');
    none.className = 'card-instruction';
    none.textContent = t('fanb.none', 'No fan Kiboto could drive was found on this PC.');
    list.appendChild(none);
    return;
  }
  for (const ch of board.channels) list.appendChild(channelRow(doc, ch, !board.on));
}

/** The choice as the page shows it now: {on, channel_map}. */
export function readFanBoard(doc = document) {
  const toggle = /** @type {HTMLInputElement | null} */ (doc.getElementById('fan-board-toggle'));
  const channel_map = {};
  doc.querySelectorAll('#fan-board-channels select[data-channel]').forEach((el) => {
    const pick = /** @type {HTMLSelectElement} */ (el);
    channel_map[pick.dataset.channel || ''] = pick.value;
  });
  return { on: !!toggle?.checked, channel_map };
}

async function save(doc) {
  try {
    renderFanBoard(await api.put('/api/fans/board', readFanBoard(doc)), doc);
  } catch (e) {
    console.warn('Fan control for this PC was not saved', e);
  }
}

/** Reads the board's state once and saves each change. */
export async function initFanBoard(doc = document) {
  const card = doc.getElementById('fan-board-card');
  if (!card || card.dataset.ready) return;
  card.dataset.ready = '1';
  card.addEventListener('change', () => save(doc));
  try {
    renderFanBoard(await api.get('/api/fans/board'), doc);
  } catch (e) {
    console.warn('Fan control for this PC could not be read', e);
  }
}
