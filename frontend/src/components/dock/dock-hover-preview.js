// The small window above the Dock, loaded on the first hover: one row for an app (its icon, its name, what its window is
// doing, Minimise and Close) with a live picture under it when the window is small, and the home, bell and copy cards.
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

const SVG_NS = 'http://www.w3.org/2000/svg';
const LINES = { min: 'M3.5 11.5h9', close: 'M4 4l8 8M12 4l-8 8' };

/** The window a Dock item's card is about: for Files, the one used last. */
const cardWindowId = (id, DockManager) => (id === 'fm' && DockManager.lastUsedFmId?.()) || id;

/** What that window is doing, as the Dock's mark shows it: top, open (behind), min or closed. */
export function windowState(id, { isRunning = true, isMinimized = false, DockManager }) {
  if (!isRunning) return 'closed';
  const rec = DockManager.windows[id];
  if (rec ? rec.minimized : isMinimized) return 'min';
  return DockManager.activeId === id ? 'top' : 'open';
}

const STATE_WORDS = {
  top: () => t('dock.state_top', 'On top now'),
  open: () => t('dock.state_open', 'Open behind'),
  min: () => t('dock.state_min', 'Minimized'),
  closed: () => t('dock.state_closed', 'Not open'),
};

/** The Dock's own icon for the app: the same sprite, and the same row of the collection's tiles. */
function appIcon(dockItem, icon) {
  const ico = mk('span', 'dkw-ico');
  const svg = document.createElementNS(SVG_NS, 'svg');
  const use = document.createElementNS(SVG_NS, 'use');
  use.setAttribute('href', icon || '#i-chip');
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  ico.append(svg);
  if (dockItem) {
    const from = getComputedStyle(dockItem);
    for (const name of ['--clear-row', '--clear-original', '--clear-size']) {
      const value = from.getPropertyValue(name).trim();
      if (value) ico.style.setProperty(name, value);
    }
  }
  return ico;
}

function rowButton(cls, label, line, onClick) {
  const btn = /** @type {HTMLButtonElement} */ (mk('button', `dkw-btn ${cls}`));
  btn.type = 'button';
  btn.title = label;
  btn.setAttribute('aria-label', label);
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(SVG_NS, 'path');
  path.setAttribute('d', line);
  svg.append(path);
  btn.append(svg);
  // focus stays where it was, so the window that comes forward can take it
  btn.addEventListener('mousedown', (e) => e.preventDefault());
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    onClick();
  });
  return btn;
}

/** Brings the card's window forward, opens it again, or starts the app. */
function openFromCard(opts, state) {
  const { id, DockManager, KNOWN_APPS, hideDockTooltip, bringToFront } = opts;
  const winId = cardWindowId(id, DockManager);
  hideDockTooltip();
  if (state === 'closed') {
    const app = KNOWN_APPS?.[id];
    if (!app?.launch) return;
    app.launch();
    KibotoEventBus.emit('app:launched', { id });
    return;
  }
  if (id === 'fm') return void DockManager.focusWindow(winId);
  const rec = DockManager.windows[winId];
  DockManager.restore(winId);
  const winEl = rec?.lazyStub || !rec?.el ? null : resolveAppWindow(id, DockManager);
  if (winEl) bringToFront?.(windowCard(winEl));
}

/** The app's row: a button that brings the window forward (plain text when it is on top already). */
export function buildAppRow(opts) {
  const { id, title = '', icon = '', dockItem = null, DockManager, KNOWN_APPS, hideDockTooltip } = opts;
  const winId = cardWindowId(id, DockManager);
  const state = windowState(winId, opts);
  const app = KNOWN_APPS?.[id];
  const name = (state === 'closed' ? app?.getTitle?.() : DockManager.windows[winId]?.title) || title || id;

  const row = mk('div', 'dkw');
  row.dataset.state = state;
  const main = mk(state === 'top' ? 'div' : 'button', 'dkw-main');
  if (state !== 'top') {
    /** @type {HTMLButtonElement} */ (main).type = 'button';
    main.addEventListener('mousedown', (e) => e.preventDefault());
    main.addEventListener('click', (e) => {
      e.stopPropagation();
      openFromCard(opts, state);
    });
  }
  const text = mk('span', 'dkw-text');
  const word = mk('span', 'dkw-state');
  if (state !== 'closed') word.append(mk('i', 'dkw-mark'));
  word.append(STATE_WORDS[state]());
  text.append(mk('span', 'dkw-name', name), word);
  main.append(appIcon(dockItem, icon || app?.icon), text);
  row.append(main);

  const act = (method) => () => {
    hideDockTooltip();
    DockManager[method](winId);
  };
  if (state === 'top' || state === 'open') {
    row.append(rowButton('dkw-min', t('dock.minimise', 'Minimize'), LINES.min, act('minimize')));
  }
  if (state !== 'closed') {
    row.append(rowButton('dkw-close', t('dock.close_window', 'Close Window'), LINES.close, act('closeWindow')));
  }
  return row;
}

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

const windowCard = (winEl) =>
  winEl.querySelector(
    '.smart-modal-window, .os-window, .management-window, .containers-manager-window, .vm-manager-window, .file-manager-window, #screen'
  ) || winEl;

/** The home, bell and copy cards, and a small window's live picture; null for an app that has none. */
export function generatePreviewForWindow(opts) {
  const { id, isRunning = true, DockManager, hideDockTooltip, bellEvents, eventView, formatTime } = opts;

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

  const winId = cardWindowId(id, DockManager);
  const rec = DockManager.windows[winId];
  if (!isRunning || (rec && (rec.closed || rec.lazyStub || !rec.el))) return null;
  const winEl = resolveAppWindow(id, DockManager);
  if (!winEl) return null;
  const winCard = windowCard(winEl);
  // Copying a big window (more than 350 nodes) would stutter: the row alone says enough.
  const nodeCount = typeof winCard.getElementsByTagName === 'function' ? winCard.getElementsByTagName('*').length : 0;
  return nodeCount > 350 ? null : livePicture(opts, winCard, windowState(winId, opts));
}

function livePicture(opts, winCard, state) {
  const { id } = opts;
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

  const PREVIEW_MAX_W = 251;
  const PREVIEW_MAX_H = 150;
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

  if (state !== 'top') {
    container.classList.add('dkw-opens');
    container.addEventListener('click', (e) => {
      e.stopPropagation();
      openFromCard(opts, state);
    });
  }
  return container;
}

/** Fills the card (an app's row, or the header of the home, bell and copy cards), its picture, and places it. */
export function hydrateDockTooltipPreview(tooltipEl, opts) {
  const {
    dockItem,
    dockPos,
    wasVisibleForItem,
    id,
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
    tooltip.innerHTML = html`<div class="dock-tooltip-header"><div class="dock-tooltip-title"><svg class="ic ic-sm" id="dock-tooltip-icon"><use href="#i-chip"/></svg><span id="dock-tooltip-text"></span></div><div class="dock-tooltip-actions"><span class="dock-tooltip-status" id="dock-tooltip-badge"></span><button type="button" class="dock-tooltip-close-btn" id="dock-tooltip-close-btn" data-i18n-title="dock.close_window" data-i18n-aria-label="dock.close_window">✕</button></div></div><div id="dock-tooltip-app"></div><div class="dock-tooltip-preview" id="dock-tooltip-preview-content"></div>`;
    tooltip.addEventListener('mouseenter', () => cancelHide?.());
    tooltip.addEventListener('mouseleave', () => hideDockTooltip());
  }
  tooltip.dataset.currentWindowId = id;
  tooltip.dataset.dockPos = dockPos;
  tooltip.classList.add('visible');
  const isApp = !['home', 'notif', 'copy'].includes(id);
  tooltip.classList.toggle('is-app', isApp);
  document.getElementById('dock-tooltip-app')?.replaceChildren(...(isApp ? [buildAppRow(opts)] : []));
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
    if (id === 'home' || id === 'notif') {
      closeBtn.style.display = 'none';
    } else {
      closeBtn.style.display = 'flex';
      closeBtn.onclick = (e) => {
        e.stopPropagation();
        hideDockTooltip();
        DockManager.closeWindow(id);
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
  if (tooltip && dockItem && (isApp || !wasVisibleForItem)) {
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
