/**
 * Settings › Storage › Locked snapshots (mkt-h): each pool's "Lock new snapshots for" (Off, 7, 30 or
 * 90 days) and what its time-locked snapshots hold. A locked snapshot can't be deleted through
 * Kiboto before its date, by anyone: the server refuses every delete path. Only an administrator
 * signed in changes the setting; a shorter lock applies to snapshots taken from then on.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { formatBytes, formatDate } from '../format.js';
import { html } from '../html.js';

export const LOCK_DAYS = [0, 7, 30, 90];

/** A number of days as one of the choices, as the server rounds it: the next one up, 90 at most. */
export function lockChoice(days) {
  const n = Number(days) || 0;
  if (n <= 0) return 0;
  return LOCK_DAYS.find((c) => c >= n) ?? 90;
}

/** "Off", "7 days", "30 days", "90 days". */
export function lockWords(days) {
  const words = {
    0: () => t('snlk.off', 'Off'),
    7: () => t('snlk.d7', '7 days'),
    30: () => t('snlk.d30', '30 days'),
    90: () => t('snlk.d90', '90 days'),
  };
  return (words[lockChoice(days)] || words[0])();
}

/** The options of a "Lock new snapshots for" list, the saved one chosen. */
export function lockOptions(days) {
  const now = lockChoice(days);
  return LOCK_DAYS.map((d) => html`<option value="${d}" ${d === now ? 'selected' : ''}>${lockWords(d)}</option>`);
}

/** "Locked: 3, holding 12 GB, until 12 Jan 2027", or that none is locked now. */
export function heldText(p) {
  if (!p.count) return t('snlk.none', 'No snapshot is locked now.');
  const date = formatDate(p.until);
  if (!p.known) {
    return t('snlk.held_unknown', 'Locked: {count}, until {date}. Their size shows once btrfs quotas are on.', {
      count: p.count,
      date,
    });
  }
  return t('snlk.held', 'Locked: {count}, holding {size}, until {date}', {
    count: p.count,
    size: formatBytes(p.bytes),
    date,
  });
}

function poolHtml(p, single) {
  const label = t('snlk.lock_new', 'Lock new snapshots for');
  return html`<li>
    <label class="sth-field sth-when-row"><span>${single ? label : `${p.name}: ${label}`}</span>
    <select data-lock-pool="${p.id}">${lockOptions(p.days)}</select></label>
    <p class="sth-muted" data-lock-held>${heldText(p)}</p>
  </li>`;
}

/** Saves a pool's choice; a shorter one says that the locks placed already keep their date. */
async function save(select, was, redraw) {
  const days = Number(select.value);
  select.disabled = true;
  try {
    await api.put('/api/snapshots/locks', { pool_id: select.dataset.lockPool, days });
    showToast(
      days < was
        ? t('snlk.shorter', 'Snapshots taken from now on are locked for less. Those locked already keep their date.')
        : t('dhs.saved', 'Saved.'),
      'success'
    );
  } catch (err) {
    showToast(t('prot.save_failed', 'Could not change it: {error}', { error: err?.message || '' }), 'error');
  }
  await redraw();
}

/**
 * The card's place: below the monthly check in Storage's right-hand column, under a heading of its
 * own. Drawn here, not in the window's markup, whose first-load weight may not grow.
 * @returns {HTMLElement | null}
 */
export function lockCard(doc = document) {
  const found = /** @type {HTMLElement | null} */ (doc.getElementById('snapshot-locks-card'));
  const part = doc.getElementById('sth-care-h')?.parentElement;
  if (found || !part) return found;
  part.insertAdjacentHTML(
    'beforeend',
    html`<h3 class="sth-h" id="sth-snap-h" hidden>${t('snlk.part', 'Protecting earlier versions')}</h3>
      <section id="snapshot-locks-card" class="sth-card" aria-labelledby="sth-snap-h" hidden></section>`
  );
  return /** @type {HTMLElement | null} */ (doc.getElementById('snapshot-locks-card'));
}

/**
 * Draws the card for an administrator signed in, where Kiboto keeps the locks (not on a host that
 * keeps its own snapshots); hidden for everyone else.
 * @param {HTMLElement | null} [card]
 */
export async function renderSnapshotLocksCard(card = lockCard()) {
  if (!card) return false;
  const head = card.ownerDocument.getElementById('sth-snap-h');
  const show = (on) => {
    card.hidden = !on;
    if (head) head.hidden = !on;
    return on;
  };
  let data;
  try {
    data = await api.get('/api/snapshots/locks');
  } catch {
    return show(false);
  }
  const pools = data.pools || [];
  if (!show(Boolean(data.available && data.can_change && pools.length))) return false;
  const single = pools.length === 1;
  card.innerHTML = html`<div class="sth-card-head"><h4 class="sth-card-title">${t('snlk.title', 'Locked snapshots')}</h4></div>
    <p class="sth-muted">${t(
      'snlk.desc',
      "A snapshot taken while a lock is on can't be deleted before its date by anyone using Kiboto, administrators included: not in Settings, with an API key, by an app or over a shared folder. Someone with root access to this machine's shell still can."
    )}</p>
    <ul class="sth-scrubs">${pools.map((p) => poolHtml(p, single))}</ul>`;
  card.querySelectorAll('[data-lock-pool]').forEach((node) => {
    const select = /** @type {HTMLSelectElement} */ (node);
    const was = lockChoice(pools.find((p) => p.id === select.dataset.lockPool)?.days);
    select.addEventListener('change', () => save(select, was, () => renderSnapshotLocksCard(card)));
  });
  return true;
}
