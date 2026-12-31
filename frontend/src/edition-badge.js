/**
 * Dynamic edition/channel badge for #suite-brand-badge and #drawer-sub-badge.
 * Kept standalone (imports only i18n.js) so sign-in / boot code never pulls desktop-theme or wallpapers.
 */
import { t } from './i18n.js';

let _serverChannel = '';

function normalizeChannel(raw) {
  const s = String(raw || '')
    .trim()
    .toLowerCase();
  if (s === 'beta' || s === 'preview') return 'preview';
  if (s === 'edge') return 'edge';
  if (s === 'stable') return 'stable';
  return '';
}

/** Records a channel reported by /api/system/about for fresh browsers before Settings > Updates is opened. */
export function syncServerChannel(raw) {
  const norm = normalizeChannel(raw);
  if (!norm) return;
  _serverChannel = norm;
  try {
    const existing = normalizeChannel(localStorage.getItem('kiboto_update_channel'));
    if (!existing || norm !== 'stable') localStorage.setItem('kiboto_update_channel', norm);
  } catch {
    /* storage blocked */
  }
}

/** Shows Beta on Kiboto OS, Preview/Edge on non-stable channels, and hides the badge on Stable Companion. */
export function syncEditionBadge() {
  if (typeof document === 'undefined') return;
  const edition = document.documentElement?.dataset?.edition || '';
  let stored = '';
  try {
    stored = normalizeChannel(localStorage.getItem('kiboto_update_channel'));
  } catch {
    /* storage blocked */
  }
  const channel = stored || _serverChannel || 'stable';
  const drawerLabel =
    edition === 'os'
      ? t('settings.drawer_badge', 'Beta')
      : channel === 'preview'
        ? t('updates.channel_preview', 'Preview')
        : channel === 'edge'
          ? t('updates.channel_edge', 'Edge')
          : '';
  const navLabel = edition === 'os' ? t('nav.badge', 'Beta') : drawerLabel;
  const badge = document.getElementById('suite-brand-badge');
  const drawerSub = document.getElementById('drawer-sub-badge');
  const drawerSep = document.getElementById('drawer-sub-sep');
  if (badge) {
    badge.textContent = navLabel;
    badge.hidden = !navLabel;
  }
  if (drawerSub) {
    drawerSub.textContent = drawerLabel;
    drawerSub.hidden = !drawerLabel;
  }
  if (drawerSep) drawerSep.hidden = !drawerLabel;
}

export function _resetEditionBadgeForTests() {
  _serverChannel = '';
}

if (typeof window !== 'undefined') {
  window.addEventListener('kiboto:lang-changed', syncEditionBadge);
}
