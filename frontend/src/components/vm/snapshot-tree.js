/**
 * Visual Snapshot Tree for a VM's Snapshots tab (Wave 2).
 * Organizes snapshots into a parent -> child branching hierarchy with timestamps,
 * live/disk-only badges, a clear "Current state" indicator, and inline Revert / Delete actions.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDateTime } from '../../format.js';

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
 * Builds a parent -> child tree of snapshots.
 * Uses explicit `parent` links when present; for legacy snapshots without `parent`,
 * chains them chronologically so every VM gets a clear lineage tree.
 * @param {any[]} snaps
 * @returns {{ roots: any[], currentName: string }}
 */
export function buildSnapshotTree(snaps) {
  const list = Array.isArray(snaps) ? snaps.filter((s) => s && s.name) : [];
  if (!list.length) return { roots: [], currentName: '' };

  // Sort oldest-first for clean top-down lineage
  const ordered = [...list].sort((a, b) => snapOrderValue(a) - snapOrderValue(b));
  const nodes = new Map();
  for (const s of ordered) {
    nodes.set(s.name, { snap: s, children: [] });
  }

  const hasAnyParent = ordered.some((s) => s.parent && nodes.has(s.parent) && s.parent !== s.name);
  const roots = [];

  for (let i = 0; i < ordered.length; i += 1) {
    const s = ordered[i];
    const node = nodes.get(s.name);
    let parentName = s.parent && nodes.has(s.parent) && s.parent !== s.name ? s.parent : '';
    if (!parentName && !hasAnyParent && i > 0) {
      parentName = ordered[i - 1].name;
    }
    if (parentName && nodes.has(parentName)) {
      nodes.get(parentName).children.push(node);
    } else {
      roots.push(node);
    }
  }

  const explicitCurrent = ordered.find((s) => s.is_current);
  const currentName = explicitCurrent ? explicitCurrent.name : ordered[ordered.length - 1].name;
  return { roots, currentName };
}

/** Renders one snapshot node and its child branches recursively. */
function renderNode(node, vm, manage, currentName, depth = 0) {
  const s = node.snap;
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
    ${
      node.children.length
        ? html`<ul class="vmtree-branch">${node.children.map((ch) => renderNode(ch, vm, manage, currentName, depth + 1))}</ul>`
        : ''
    }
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
  return html`<div class="vmtree-wrap" role="region" aria-label="${t('vmtree.aria', 'Snapshot tree')}">
    <ul class="vmtree-root">${roots.map((r) => renderNode(r, vm, manage, currentName, 0))}</ul>
  </div>`;
}
