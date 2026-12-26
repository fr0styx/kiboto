// Lazy-loaded Dock hover preview engine (tooltip positioning, DOM clone, canvas copy, home/notif/copy/splash cards).
// Split out of dock-manager.js to keep first-load Brotli lean.

import { KibotoEventBus } from '../../event-bus.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
const mk = (tag, cls, txt) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (txt) n.textContent = txt;
  return n;
};

export function buildStubHoverPreview(id, stub, onRestore) {
  const ns = 'http://www.w3.org/2000/svg';
  const el = mk('div', 'dock-preview-app-splash dock-preview-stub');
  const ring = mk('div', 'dock-splash-icon-ring');
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', stub?.icon || '#i-chip');
  svg.appendChild(use);
  ring.appendChild(svg);
  const chip = mk('div', 'dock-preview-action-chip dkp-chip-gap');
  chip.appendChild(mk('span', '', `↩ ${t('dock.click_to_restore', 'Click to restore')}`));
  el.append(ring, mk('div', 'dock-splash-title', stub?.title || id), chip);
  el.addEventListener('click', (e) => {
    e.stopPropagation();
    onRestore(id);
  });
  return el;
}

const APP_DESCRIPTIONS = {
  fm: () => t('dock.desc_fm', 'Your files and the shared folders'),
  containers: () => t('dock.desc_containers', 'Docker Containers & Compose Stacks'),
  vm: () => t('dock.desc_vm', 'KVM Virtual Machine Management'),
  management: () => t('dock.desc_mgmt', 'Settings for the whole server'),
  console: () => t('dock.desc_console', 'Kiboto Appliance LCD Display'),
  'drive-health': () => t('dock.desc_smart', 'S.M.A.R.T. Health & Diagnostics'),
  'cloud-remote': () => t('dock.desc_remotes', 'Cloud Storage & Remote Mounts'),
  kib: () => t('dock.desc_kib', 'AI Knowledge & Visual Search'),
  'app-deploy': () => 'App Deployment & Compose Stacks',
};

function resolveAppWindow(id, DockManager) {
  const lastFm = id === 'fm' ? DockManager.lastUsedFmId() : null;
  if (lastFm && DockManager.windows[lastFm]?.el) return DockManager.windows[lastFm].el;
  if (DockManager.windows[id]?.el) return DockManager.windows[id].el;
  if (id === 'management')
    return document.getElementById('management-window') || document.querySelector('.management-window');
  if (id === 'containers') {
    return document.getElementById('containers-manager-window') || document.querySelector('.containers-manager-window');
  }
  if (id === 'vm') return document.getElementById('vm-manager-window') || document.querySelector('.vm-manager-window');
  if (id === 'fm') {
    return (
      document.querySelector('.file-manager-window.active-window') ||
      document.getElementById('file-manager-window') ||
      document.querySelector('.file-manager-window')
    );
  }
  if (id === 'console') return document.getElementById('screen-window') || document.getElementById('screen');
  if (id === 'diagnostics') return document.querySelector('#smart-modal-overlay .smart-modal-window');
  if (id === 'cloud-remote') return document.getElementById('cloud-remote-window');
  if (id === 'app-deploy') return document.getElementById('app-deploy-modal-window');
  return document.getElementById(id) || document.getElementById(`${id}-window`);
}

function isAppWindowRunning(id, winEl, DockManager) {
  if (DockManager.windows[id]) return !DockManager.windows[id].closed;
  if (id === 'fm') {
    return Object.entries(DockManager.windows).some(
      ([k, v]) => (k === 'fm' || k.startsWith('fm-') || k.startsWith('file-manager-window')) && !v.closed
    );
  }
  if (winEl) {
    const overlay =
      winEl.closest?.('.os-modal-overlay, .smart-modal-overlay, #console-modal-overlay, #management-modal-overlay') ||
      winEl;
    return overlay.style.display !== 'none' || overlay.classList.contains('open');
  }
  return false;
}

export function generatePreviewForWindow(opts) {
  const {
    id,
    isRunning = true,
    isMinimized = false,
    title = '',
    icon = '',
    DockManager,
    KNOWN_APPS,
    hideDockTooltip,
    bringToFront,
    bellEvents,
    eventView,
    formatTime,
  } = opts;

  if (id === 'home') {
    const container = document.createElement('div');
    container.className = 'dock-preview-desktop-home';
    const bgUrl = document.documentElement.style.getPropertyValue('--wallpaper-image') || '';
    if (bgUrl && bgUrl !== 'none') container.style.backgroundImage = bgUrl;
    else
      container.style.background = 'radial-gradient(ellipse at 50% 40%, var(--role-n1) 0%, var(--role-desktop) 100%)';
    const activeWins = Object.keys(DockManager.windows).filter(
      (k) => !DockManager.windows[k].closed && !DockManager.windows[k].minimized
    );
    const countStr = t('dock.active_windows', '{count, plural, one {# active window} other {# active windows}}', {
      count: activeWins.length,
    });
    container.innerHTML = html`
      <div class="dock-desktop-home-card">
        <span class="dkp-e18">🖥️</span>
        <strong>${t('dock.desktop_workspace', 'Desktop Workspace')}</strong>
        <span>${countStr}</span>
      </div>
      <div class="dock-preview-hover-overlay">
        <div class="dock-preview-action-chip">
          <span>↩ ${t('dock.click_to_focus', 'Click to Bring to Front')}</span>
        </div>
      </div>
    `;
    container.addEventListener('click', (e) => {
      e.stopPropagation();
      hideDockTooltip();
      DockManager.toggleDesktop();
    });
    return container;
  }

  if (id === 'notif') {
    const container = document.createElement('div');
    container.className = 'dock-preview-notif-feed';
    container.addEventListener('click', (e) => {
      e.stopPropagation();
      hideDockTooltip();
      if (window.toggleNotificationCenter) window.toggleNotificationCenter();
    });

    const events = bellEvents();
    if (events.length === 0) {
      container.innerHTML = html`
        <div class="dkp-empty">
          <span class="dkp-empty-icon">🔔</span>
          <strong class="dkp-strong-xs">${t('dock.notifications', 'Notifications')}</strong>
          <span class="dkp-muted-xs">${t('dock.no_alerts', 'No recent notifications')}</span>
        </div>
      `;
      return container;
    }

    const recent = events.slice(0, 2).map((ev) => {
      const view = eventView(ev);
      return { view, timeStr: formatTime(view.when, undefined, '') };
    });

    container.innerHTML = html`
      <div class="dkp-head">
        <span class="dkp-head-title">${t('dock.recent_alerts', 'Recent alerts')}</span>
        <span class="dkp-head-count"
          >${t('dock.alerts_total', '{count, plural, one {# in all} other {# in all}}', { count: events.length })}</span
        >
      </div>
      <div class="dkp-list">
        ${recent.map(
          ({ view, timeStr }) => html`
            <div class="dock-notif-feed-item">
              <span class="dkp-ico">${view.icon}</span>
              <div class="dkp-body">
                <div class="dkp-row">
                  <strong class="dock-notif-feed-item-title">${view.title || t('dock.alert_untitled', 'Alert')}</strong>
                  <span class="dkp-time">${timeStr}</span>
                </div>
                <div class="dock-notif-feed-item-msg">${view.message || ''}</div>
              </div>
            </div>
          `
        )}
      </div>
      <div class="dock-preview-hover-overlay">
        <div class="dock-preview-action-chip">
          <span>🔔 ${t('dock.open_alerts', 'Open the notifications')}</span>
        </div>
      </div>
    `;
    const titleEls = container.querySelectorAll('.dock-notif-feed-item-title');
    recent.forEach(({ view }, idx) => {
      const el = /** @type {HTMLElement | undefined} */ (titleEls[idx]);
      if (el && view.color) el.style.color = view.color;
    });
    return container;
  }

  if (id === 'copy') {
    const container = document.createElement('div');
    container.className = 'dock-preview-summary';
    const status = document.getElementById('copy-toast-status')?.textContent || t('dock.copy_default', 'Copying');
    const pct = document.getElementById('copy-toast-pct')?.textContent || '0%';
    const file = document.getElementById('copy-toast-file')?.textContent || t('dock.copy_preparing', 'Preparing…');
    container.innerHTML = html`
      <div class="dkp-row-xs">
        <strong class="dkp-strong">${status}</strong>
        <strong class="dkp-ok">${pct}</strong>
      </div>
      <div class="dkp-bar"><div class="dkp-bar-fill"></div></div>
      <div class="dkp-file">${file}</div>
    `;
    const fill = /** @type {HTMLElement | null} */ (container.querySelector('.dkp-bar-fill'));
    if (fill) fill.style.width = pct;
    return container;
  }

  const stubId = id === 'fm' ? DockManager.lastUsedFmId() || id : id;
  const stubRec = DockManager.windows[stubId] || DockManager.windows[id];
  if (stubRec && !stubRec.closed && (stubRec.lazyStub || !stubRec.el)) {
    return buildStubHoverPreview(stubId, stubRec, (targetId) => {
      hideDockTooltip();
      DockManager.restore(targetId);
    });
  }

  const winEl = resolveAppWindow(id, DockManager);
  const appRunning = isRunning || isAppWindowRunning(id, winEl, DockManager);

  if (appRunning && winEl) {
    const winCard =
      winEl.querySelector(
        '.smart-modal-window, .os-window, .management-window, .containers-manager-window, .vm-manager-window, .file-manager-window, #screen'
      ) || winEl;

    // Avoid janky deep DOM cloning on huge windows (>350 nodes): show a crisp lightweight summary card.
    const nodeCount = typeof winCard.getElementsByTagName === 'function' ? winCard.getElementsByTagName('*').length : 0;
    if (nodeCount > 350) {
      const container = document.createElement('div');
      container.className = 'dock-preview-app-splash dock-preview-lightweight';
      const appObj = KNOWN_APPS[id];
      const appTitle = appObj?.getTitle ? appObj.getTitle() : title || id;
      const appIcon = appObj?.icon || icon || '#i-chip';
      const appDesc = (APP_DESCRIPTIONS[id] ? APP_DESCRIPTIONS[id]() : '') || '';
      const actionText = isMinimized
        ? `↩ ${t('dock.click_to_restore', 'Click to Restore')}`
        : `🔍 ${t('dock.click_to_focus', 'Click to Bring to Front')}`;
      container.innerHTML = html`
        <div class="dock-splash-icon-ring"><svg><use href="${appIcon}" /></svg></div>
        <div class="dock-splash-title">${appTitle}</div>
        ${appDesc ? html`<div class="dock-splash-desc">${appDesc}</div>` : ''}
        <div class="dock-preview-action-chip dkp-chip-gap"><span>${actionText}</span></div>
      `;
      container.addEventListener('click', (e) => {
        e.stopPropagation();
        hideDockTooltip();
        if (id === 'fm') DockManager.focusWindow(DockManager.lastUsedFmId() || 'fm');
        else {
          DockManager.restore(id);
          if (winCard) bringToFront(winCard);
        }
      });
      return container;
    }

    let origW = parseInt(winCard.style?.width, 10) || winCard.offsetWidth;
    let origH = parseInt(winCard.style?.height, 10) || winCard.offsetHeight;
    if (!origW || origW < 300) {
      origW =
        id === 'management'
          ? 1080
          : id === 'containers'
            ? 1040
            : id === 'fm'
              ? 920
              : id === 'console'
                ? 640
                : id === 'smart'
                  ? 760
                  : 960;
    }
    if (!origH || origH < 200) {
      origH =
        id === 'management'
          ? 680
          : id === 'containers'
            ? 660
            : id === 'fm'
              ? 580
              : id === 'console'
                ? 172
                : id === 'smart'
                  ? 520
                  : 600;
    }

    const clone = /** @type {HTMLElement} */ (winCard.cloneNode(true));
    clone.removeAttribute('id');
    clone.querySelectorAll('[id]').forEach((el) => el.removeAttribute('id'));
    clone.querySelectorAll('[name]').forEach((el) => el.removeAttribute('name'));
    clone.classList.remove('window-minimized', 'window-dragging', 'hidden');
    clone.classList.add('dock-cloned-preview-win');
    for (const [k, v] of [
      ['display', 'flex'],
      ['visibility', 'visible'],
      ['opacity', '1'],
      ['transform', 'none'],
      ['position', 'relative'],
      ['top', '0px'],
      ['left', '0px'],
      ['right', 'auto'],
      ['bottom', 'auto'],
      ['inset', 'auto'],
      ['width', `${origW}px`],
      ['height', `${origH}px`],
      ['max-width', 'none'],
      ['max-height', 'none'],
      ['min-width', '0'],
      ['min-height', '0'],
      ['pointer-events', 'none'],
      ['user-select', 'none'],
      ['margin', '0'],
      ['transition', 'none'],
      ['animation', 'none'],
    ]) {
      clone.style.setProperty(k, v, 'important');
    }

    const srcCanvases = winCard.querySelectorAll('canvas');
    const cloneCanvases = clone.querySelectorAll('canvas');
    srcCanvases.forEach((srcC, idx) => {
      const dstC = /** @type {HTMLCanvasElement | undefined} */ (cloneCanvases[idx]);
      if (dstC && srcC.width && srcC.height) {
        dstC.width = srcC.width;
        dstC.height = srcC.height;
        const ctx = dstC.getContext('2d');
        if (ctx) {
          try {
            ctx.drawImage(srcC, 0, 0);
          } catch {}
        }
      }
    });

    const PREVIEW_MAX_W = 260;
    const PREVIEW_MAX_H = 156;
    const scale = Math.min(PREVIEW_MAX_W / origW, PREVIEW_MAX_H / origH);
    const scaler = document.createElement('div');
    scaler.className = 'dock-preview-live-scaler';
    scaler.style.width = `${origW}px`;
    scaler.style.height = `${origH}px`;
    scaler.style.transform = `scale(${scale})`;
    scaler.style.transformOrigin = 'top left';
    scaler.style.left = `${Math.max(0, Math.round((PREVIEW_MAX_W - origW * scale) / 2))}px`;
    scaler.style.top = `${Math.max(0, Math.round((PREVIEW_MAX_H - origH * scale) / 2))}px`;
    scaler.appendChild(clone);

    const container = document.createElement('div');
    container.className = 'dock-preview-live-container';
    container.appendChild(scaler);

    const overlay = document.createElement('div');
    overlay.className = 'dock-preview-hover-overlay';
    const chip = document.createElement('div');
    chip.className = 'dock-preview-action-chip';
    chip.innerHTML = isMinimized
      ? html`<span>↩ ${t('dock.click_to_restore', 'Click to Restore')}</span>`
      : html`<span>🔍 ${t('dock.click_to_focus', 'Click to Bring to Front')}</span>`;
    overlay.appendChild(chip);
    container.appendChild(overlay);

    container.addEventListener('click', (e) => {
      e.stopPropagation();
      hideDockTooltip();
      if (id === 'fm') DockManager.focusWindow(DockManager.lastUsedFmId() || 'fm');
      else {
        DockManager.restore(id);
        if (winCard) bringToFront(winCard);
      }
    });
    return container;
  }

  if (KNOWN_APPS[id] || title) {
    const container = document.createElement('div');
    container.className = 'dock-preview-app-splash';
    const appObj = KNOWN_APPS[id];
    const appTitle = appObj?.getTitle ? appObj.getTitle() : title || id;
    const appIcon = appObj?.icon || icon || '#i-chip';
    const appDesc = (APP_DESCRIPTIONS[id] ? APP_DESCRIPTIONS[id]() : '') || 'Application';
    container.innerHTML = html`
      <div class="dock-splash-icon-ring"><svg><use href="${appIcon}" /></svg></div>
      <div class="dock-splash-title">${appTitle}</div>
      <div class="dock-splash-desc">${appDesc}</div>
      <div class="dock-preview-action-chip dkp-chip-gap">
        <span>▶ ${t('dock.click_to_open', 'Click to open application')}</span>
      </div>
    `;
    container.addEventListener('click', (e) => {
      e.stopPropagation();
      hideDockTooltip();
      if (appObj?.launch) {
        appObj.launch();
        KibotoEventBus.emit('app:launched', { id });
      }
    });
    return container;
  }
  return null;
}

/** Populates header badge/close button, positions tooltip, and hydrates the preview body. */
export function hydrateDockTooltipPreview(tooltipEl, opts) {
  const {
    dockItem,
    dockPos,
    wasVisibleForItem,
    id,
    isRunning,
    isMinimized,
    title,
    icon,
    DockManager,
    hideDockTooltip,
    cancelHide,
    bellEvents,
    isEventChecked,
  } = opts;
  let tooltip = tooltipEl || document.getElementById('dock-hover-tooltip');
  if (!tooltip) {
    tooltip = document.createElement('div');
    tooltip.id = 'dock-hover-tooltip';
    tooltip.className = 'dock-hover-tooltip';
    document.body.appendChild(tooltip);
  }
  if (!tooltip.querySelector('#dock-tooltip-preview-content')) {
    tooltip.innerHTML = html`<div class="dock-tooltip-header"><div class="dock-tooltip-title"><svg class="ic ic-sm" id="dock-tooltip-icon"><use href="#i-chip"/></svg><span id="dock-tooltip-text"></span></div><div class="dock-tooltip-actions"><span class="dock-tooltip-status" id="dock-tooltip-badge"></span><button type="button" class="dock-tooltip-close-btn" id="dock-tooltip-close-btn" data-i18n-title="dock.close_window" data-i18n-aria-label="dock.close_window">✕</button></div></div><div class="dock-tooltip-preview" id="dock-tooltip-preview-content"></div>`;
    tooltip.addEventListener('mouseenter', () => cancelHide?.());
    tooltip.addEventListener('mouseleave', () => hideDockTooltip());
  }
  tooltip.dataset.currentWindowId = id;
  tooltip.dataset.dockPos = dockPos;
  tooltip.classList.add('visible');
  const isClosed = !isRunning;
  const previewEl = document.getElementById('dock-tooltip-preview-content');
  const textEl = document.getElementById('dock-tooltip-text');
  const iconEl = document.getElementById('dock-tooltip-icon');
  const badgeEl = document.getElementById('dock-tooltip-badge');
  const closeBtn = document.getElementById('dock-tooltip-close-btn');

  if (textEl) textEl.textContent = title;
  if (iconEl) iconEl.innerHTML = html`<use href="${icon}" />`;
  if (badgeEl) {
    if (id === 'home') {
      badgeEl.textContent = t('ui.desktop', 'Desktop');
      badgeEl.className = 'dock-tooltip-status active';
    } else if (id === 'notif') {
      const unread = bellEvents().filter((e) => !isEventChecked(e)).length;
      badgeEl.textContent = (
        unread > 0
          ? t('dock.badge_unread', '{count} unread', { count: unread > 99 ? '99+' : unread })
          : t('dock.badge_clear', 'All caught up')
      ).toLocaleUpperCase();
      badgeEl.className = 'dock-tooltip-status ' + (unread > 0 ? 'alert' : 'active');
    } else if (isClosed) {
      badgeEl.textContent = 'PINNED';
      badgeEl.className = 'dock-tooltip-status pinned';
    } else {
      badgeEl.textContent = (
        isMinimized ? t('dock.badge_minimized', 'Minimized') : t('dock.badge_active', 'Active')
      ).toLocaleUpperCase();
      badgeEl.className = 'dock-tooltip-status ' + (isMinimized ? 'minimized' : 'active');
    }
  }
  if (closeBtn) {
    const closeLabel = t('dock.close_window', 'Close Window');
    closeBtn.setAttribute('title', closeLabel);
    closeBtn.setAttribute('aria-label', closeLabel);
    if (isClosed || id === 'home' || id === 'notif') {
      closeBtn.style.display = 'none';
    } else {
      closeBtn.style.display = 'flex';
      closeBtn.onclick = (e) => {
        e.stopPropagation();
        hideDockTooltip();
        DockManager.closeWindow(id === 'fm' ? DockManager.lastUsedFmId() || id : id);
      };
    }
  }
  let previewContent = null;
  if (previewEl) {
    previewContent = generatePreviewForWindow(opts);
    if (previewContent) {
      if (typeof previewEl.replaceChildren === 'function') previewEl.replaceChildren(previewContent);
      else {
        previewEl.innerHTML = '';
        previewEl.appendChild(previewContent);
      }
      previewEl.style.display = 'flex';
    } else {
      previewEl.style.display = 'none';
      if (typeof previewEl.replaceChildren === 'function') previewEl.replaceChildren();
      else previewEl.innerHTML = '';
    }
  }
  if (tooltip && dockItem && !wasVisibleForItem) {
    const dockEl = document.getElementById('os-dock');
    const dockRect = dockEl ? dockEl.getBoundingClientRect() : null;
    const rect = dockItem.getBoundingClientRect();
    const tooltipW = tooltip.offsetWidth || 280;
    const tooltipH = tooltip.offsetHeight || 190;
    let tipX;
    let tipY;
    if (dockPos === 'left') {
      tipX = dockRect ? Math.round(dockRect.right + 12) : Math.round(rect.right + 12);
      tipY = Math.max(
        56,
        Math.min(window.innerHeight - tooltipH - 16, Math.round(rect.top + rect.height / 2 - tooltipH / 2))
      );
      tooltip.style.setProperty(
        '--arrow-y',
        `${Math.max(16, Math.min(tooltipH - 16, Math.round(rect.top + rect.height / 2 - tipY)))}px`
      );
    } else {
      const hasLayout = dockItem.offsetWidth > 0;
      const op = hasLayout ? dockItem.offsetParent : null;
      let centerX;
      if (hasLayout && dockEl && dockRect && op === dockEl) {
        centerX = dockRect.left + dockItem.offsetLeft - (dockEl.scrollLeft || 0) + dockItem.offsetWidth / 2;
      } else if (hasLayout && op) {
        const opRect = op.getBoundingClientRect();
        centerX = opRect.left + dockItem.offsetLeft - (op.scrollLeft || 0) + dockItem.offsetWidth / 2;
      } else {
        centerX = rect.left + rect.width / 2;
      }
      tipX = Math.max(16, Math.min(window.innerWidth - tooltipW - 16, Math.round(centerX - tooltipW / 2)));
      if (dockPos === 'top') {
        tipY = dockRect ? Math.round(dockRect.bottom + 12) : Math.round(rect.bottom + 12);
      } else {
        const anchorTop = dockRect && dockRect.top > 0 ? dockRect.top : rect.top;
        tipY = Math.max(12, Math.round(anchorTop - tooltipH - (dockRect && dockRect.top > 0 ? 14 : 10)));
      }
      tooltip.style.setProperty('--arrow-x', `${Math.max(16, Math.min(tooltipW - 16, Math.round(centerX - tipX)))}px`);
    }
    tooltip.style.setProperty('--tip-x', `${tipX}px`);
    tooltip.style.setProperty('--tip-y', `${tipY}px`);
  }
  return previewEl ? previewContent : null;
}
