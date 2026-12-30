/**
 * Visual Snapshot Tree for a VM's Snapshots tab (Wave 2).
 * Organizes snapshots into a parent -> child branching hierarchy with timestamps,
 * live/disk-only badges, a clear "Current state" indicator, and inline Revert / Delete actions.
 * Deduplicates duplicate names and breaks parent cycles safely so render never overflows or drops nodes.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDateTime } from '../../format.js';

const MAX_TREE_DEPTH = 32;

const isOff = (vm) => !vm || vm.state === 'stopped' || vm.state === 'shutoff' || vm.state === 'off';

function snapshotDate(raw) {
  if (!raw) return '';
  const d = typeof raw === 'number' ? new Date(raw > 1e12 ? raw : raw * 1000) : new Date(String(raw));
  return Number.isNaN(d.getTime()) ? String(raw) : formatDateTime(d);
}

/** Normalizes a snapshot timestamp to a sortable number (oldest first). */
function snapOrderValue(snap) {
  const raw = snap?.created_at ?? snap?.date ?? '';
  if (typeof raw === 'number' && Number.isFinite(raw)) return raw;
  const parsed = Date.parse(String(raw));
  return Number.isFinite(parsed) ? parsed : 0;
}

/**
 * Builds a cycle-free parent -> child tree of deduplicated snapshots.
 * Uses explicit `parent` links when present; for legacy snapshots without `parent`,
 * chains them chronologically so every VM gets a clear lineage tree.
 * Any parent cycle is broken by promoting the oldest member of the cycle to a root.
 * @param {any[]} snaps
 * @returns {{ roots: any[], currentName: string }}
 */
export function buildSnapshotTree(snaps) {
  const rawList = Array.isArray(snaps) ? snaps.filter((s) => s && typeof s.name === 'string' && s.name.trim()) : [];
  if (!rawList.length) return { roots: [], currentName: '' };

  // Deduplicate by snapshot name (keep latest/explicit current entry on collision)
  const dedup = new Map();
  for (const s of rawList) {
    const prev = dedup.get(s.name);
    if (!prev || s.is_current || snapOrderValue(s) >= snapOrderValue(prev)) {
      dedup.set(s.name, s);
    }
  }

  // Sort oldest-first for deterministic top-down lineage
  const ordered = [...dedup.values()].sort((a, b) => snapOrderValue(a) - snapOrderValue(b));
  const nodes = new Map();
  const orderIndex = new Map();
  for (let i = 0; i < ordered.length; i += 1) {
    const s = ordered[i];
    nodes.set(s.name, { snap: s, children: [] });
    orderIndex.set(s.name, i);
  }

  const hasAnyParent = ordered.some((s) => s.parent && nodes.has(s.parent) && s.parent !== s.name);
  /** @type {Map<string, string>} */
  const parentOf = new Map();

  for (let i = 0; i < ordered.length; i += 1) {
    const s = ordered[i];
    let p = s.parent && nodes.has(s.parent) && s.parent !== s.name ? s.parent : '';
    if (!p && !hasAnyParent && i > 0) p = ordered[i - 1].name;
    parentOf.set(s.name, p);
  }

  // Detect and break any parent cycles by promoting the oldest node in each cycle to root
  const state = new Map(); // 0 = unvisited, 1 = visiting, 2 = done
  for (const s of ordered) {
    if (state.get(s.name) === 2) continue;
    const path = [];
    const pathIdx = new Map();
    let cur = s.name;
    while (cur && state.get(cur) !== 2) {
      if (pathIdx.has(cur)) {
        const cycle = path.slice(pathIdx.get(cur));
        let oldest = cycle[0];
        for (const member of cycle) {
          if ((orderIndex.get(member) ?? 0) < (orderIndex.get(oldest) ?? 0)) oldest = member;
        }
        parentOf.set(oldest, '');
        break;
      }
      pathIdx.set(cur, path.length);
      path.push(cur);
      state.set(cur, 1);
      cur = parentOf.get(cur) || '';
    }
    for (const member of path) state.set(member, 2);
  }

  const roots = [];
  for (const s of ordered) {
    const node = nodes.get(s.name);
    const p = parentOf.get(s.name) || '';
    if (p && nodes.has(p)) {
      nodes.get(p).children.push(node);
    } else {
      roots.push(node);
    }
  }

  const explicitCurrent = ordered.find((s) => s.is_current);
  const currentName = explicitCurrent ? explicitCurrent.name : ordered[ordered.length - 1].name;
  return { roots, currentName };
}

/** Renders one snapshot node and its child branches recursively with visited/depth guards. */
function renderNode(node, vm, manage, currentName, depth = 0, visited = new Set()) {
  const s = node.snap;
  if (!s?.name || visited.has(s.name) || depth > MAX_TREE_DEPTH) return '';
  visited.add(s.name);

  const off = isOff(vm);
  const live = Boolean(s.is_live || s.mode === 'live' || s.state_at_snapshot === 'running');
  const offOnly = !live;
  const isCurrent = s.name === currentName;
  const revDisabled = offOnly && !off;
  const revTitle = revDisabled
    ? t('vsn.revert_off', 'Shut {name} down first to go back to a snapshot.', { name: vm.name || '' })
    : '';
  const when = snapshotDate(s.created_at || s.date);
  const size = s.vm_size && s.vm_size !== '0 B' ? s.vm_size : '';

  const renderedChildren = node.children
    .map((ch) => renderNode(ch, vm, manage, currentName, depth + 1, visited))
    .filter(Boolean);

  return html`<li class="vmtree-item${isCurrent ? ' is-current' : ''}${depth > 0 ? ' is-child' : ''}" data-snap="${s.name}" data-depth="${depth}">
    <div class="vmtree-card">
      <div class="vmtree-head">
        <span class="vmtree-dot${isCurrent ? ' is-current' : ''}" aria-hidden="true"></span>
        <strong class="vmtree-name">${s.name}</strong>
        <span class="vmtree-badge">${live ? t('vmtree.live', 'Live') : t('vmtree.disk', 'Disk')}</span>
        ${isCurrent ? html`<span class="vmtree-current-pill">${t('vmtree.current', 'Current state')}</span>` : ''}
      </div>
      <div class="vmtree-meta">
        ${when ? html`<span>${when}</span>` : ''}
        ${size ? html`<span>· ${size}</span>` : ''}
        ${s.description ? html`<span class="vmtree-desc">· ${s.description}</span>` : ''}
      </div>
      ${
        manage
          ? html`<div class="vmtree-actions">
              <button type="button" class="btn-pill-toggle is-small is-ghost" data-snap-act="revert" ${revDisabled ? html`disabled title="${revTitle}"` : ''}>
                ${t('vm.revert_snapshot', 'Revert')}
              </button>
              <button type="button" class="btn-pill-toggle is-small is-ghost" data-snap-act="delete">
                ${t('vm.delete_snapshot', 'Delete')}
              </button>
            </div>`
          : ''
      }
    </div>
    ${renderedChildren.length ? html`<ul class="vmtree-branch">${renderedChildren}</ul>` : ''}
  </li>`;
}

/**
 * Renders the complete visual snapshot tree (or calm empty state).
 * @param {any[]} snaps
 * @param {any} vm
 * @param {boolean} manage
 */
export function snapshotTreeHtml(snaps, vm, manage) {
  const { roots, currentName } = buildSnapshotTree(snaps);
  if (!roots.length) {
    return html`<p class="vmx-empty">${t('vm.no_snapshots', 'No snapshots yet. Take one before a big update, so you can go back.')}</p>`;
  }
  const visited = new Set();
  return html`<div class="vmtree-wrap" role="region" aria-label="${t('vmtree.aria', 'Snapshot tree')}">
    <ul class="vmtree-root">${roots.map((r) => renderNode(r, vm, manage, currentName, 0, visited))}</ul>
  </div>`;
}
