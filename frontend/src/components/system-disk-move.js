/**
 * What stayed on the system disk from before there was a pool (APPSVM-4): a card under the pool list
 * that names it and offers to move it to a pool. Nothing moves until an administrator presses Move
 * and confirms what moves and how much room it needs.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatBytes } from '../format.js';
import { showToast, showConfirmToast } from '../toast.js';

/** "virtual machines: 2, apps: jellyfin, paperless" from {vms, apps}. */
export function leftWords(left) {
  const parts = [];
  if (left?.vms) parts.push(t('sdm.vms', 'virtual machines: {n}', { n: left.vms }));
  if (left?.apps?.length) parts.push(t('sdm.apps', 'apps: {names}', { names: left.apps.join(', ') }));
  return parts.join('; ');
}

/** Room kept free on the pool beyond what moves (system_disk_move.MARGIN). */
export const MARGIN = 1024 ** 3;

/** One line per thing that would move. */
export function itemWords(item) {
  if (item.kind === 'vms') return t('sdm.kind_vms', 'Virtual machines');
  if (item.kind === 'isos') return t('sdm.kind_isos', 'Installer images');
  return t('sdm.kind_app', 'App {name}', { name: item.name });
}

/** The same with the room it takes: "App jellyfin (1.2 GB)". */
export function sizedWords(item) {
  return t('sdm.sized', '{what} ({size})', { what: itemWords(item), size: formatBytes(item.bytes || 0) });
}

/** Why the apps go to the apps' pool whatever pool is picked (STORAGE-7); '' without apps to move. */
export function appsPoolWords(pool) {
  if (!pool) return '';
  return t(
    'sdm.apps_pool',
    "Apps go to {pool}, the apps' pool, so its app backups and the copies kept before updates cover them.",
    {
      pool,
    }
  );
}

/** The pools offered: only the apps' pool when nothing but apps is left (STORAGE-7). */
export function offeredPools(data) {
  const left = data?.left_on_system_disk || {};
  const pools = data?.pools || [];
  if (!left.apps_pool || left.vms) return pools;
  return pools.filter((p) => String(p.name || p.id) === left.apps_pool);
}

/** Whether a pool has room for what would move (the pool list's free space, the room left kept). */
export function hasRoom(pool, left) {
  return Number(pool?.free_bytes || 0) >= Number(left?.bytes || 0) + MARGIN;
}

async function move(pool, button) {
  button.disabled = true;
  try {
    const plan = await api.get(`/api/storage/system-disk/move/${encodeURIComponent(pool)}`);
    const machines = plan.items.find((i) => i.kind === 'vms' && i.problem);
    if (machines) {
      const names = (machines.running || []).join(', ');
      showToast(
        t('sdm.vms_running', 'Shut these virtual machines down first; nothing moves while one runs: {names}.', {
          names,
        })
      );
      return;
    }
    const need = formatBytes(plan.needed_bytes);
    const free = formatBytes(plan.free_bytes);
    if (!plan.fits) {
      showToast(t('sdm.no_room', 'The pool has {free} free; {need} is needed.', { free, need }));
      return;
    }
    const moving = plan.items.filter((i) => !i.problem).map(sizedWords);
    const held = plan.items.filter((i) => i.problem).map((i) => `${itemWords(i)}: ${i.problem}`);
    const appsTo = plan.apps_pool ? appsPoolWords(String(plan.apps_pool).split('/').pop()) : '';
    const msg = `${t(
      'sdm.confirm',
      '{items} move to {pool}: {need} needed, {free} free. Each app stops while its folder moves. Every file is copied and compared before the old copy is deleted.',
      { items: moving.join(', '), pool, need, free }
    )}${appsTo ? ` ${appsTo}` : ''}`;
    showConfirmToast(
      t('sdm.confirm_title', 'Move to the pool?'),
      held.length ? `${msg}\n${held.join('\n')}` : msg,
      async () => {
        try {
          await api.post(`/api/storage/system-disk/move/${encodeURIComponent(pool)}`, {}, { confirmed: true });
          showToast(t('sdm.started', 'The move has started. Follow it in Tasks.'), 'success');
        } catch (e) {
          showToast(e?.message || String(e));
        }
      }
    );
  } catch (e) {
    showToast(e?.message || String(e));
  } finally {
    button.disabled = false;
  }
}

/** The card, added to `container` when `data.left_on_system_disk` names anything. */
export function renderMoveCard(container, data, doc = document) {
  const words = leftWords(data?.left_on_system_disk);
  container.querySelector('#system-disk-move')?.remove();
  if (!words) return null;
  const card = doc.createElement('div');
  card.id = 'system-disk-move';
  card.className = 'external-pools-banner';
  const text = doc.createElement('p');
  text.textContent = t(
    'sdm.desc',
    'Kept on the system disk from before there was a pool: {what}. Move them to a pool to free the system disk.',
    { what: words }
  );
  const pick = doc.createElement('select');
  pick.setAttribute('aria-label', t('sdm.pool', 'Pool'));
  for (const p of offeredPools(data)) {
    const opt = doc.createElement('option');
    const name = String(p.name || p.id);
    opt.value = name;
    opt.textContent = name;
    if (!hasRoom(p, data.left_on_system_disk)) {
      opt.disabled = true; // the server refuses it too; said here before anyone presses Move
      opt.textContent = `${name} (${t('sdm.too_small', 'not enough room')})`;
    }
    pick.appendChild(opt);
  }
  const roomy = [...pick.options].find((o) => !o.disabled);
  if (roomy) pick.value = roomy.value;
  const button = doc.createElement('button');
  button.type = 'button';
  button.className = 'btn-pill-toggle';
  button.textContent = t('sdm.move', 'Move to the pool…');
  button.disabled = !roomy;
  button.addEventListener('click', () => move(pick.value, button));
  card.append(text);
  const why = appsPoolWords(data.left_on_system_disk.apps_pool);
  if (why) {
    const note = doc.createElement('p');
    note.className = 'sdm-apps-pool';
    note.textContent = why;
    card.append(note);
  }
  card.append(pick, button);
  container.append(card);
  return card;
}
