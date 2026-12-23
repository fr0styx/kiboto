/**
 * Kiboto Dashboard Layout & Mini-Preview Canvas
 * Handles dynamic modular tile reordering, visibility toggling, scaling, and presets.
 */
import '../styles/02-lcd-themes.css';
import '../styles/06-lcd-bigip-layout.css';
import { api } from '../api.js';
import { state, defaultVis } from '../state.js';
import '../toast.js';
import { t } from '../i18n.js';

const $ = (id) => document.getElementById(id);
let isDraggingPreview = false;

/** The front screen's ready-made layouts: which modules each shows. */
export const PRESETS = {
  default: defaultVis,
  thermal: {
    'metric-storage': false,
    'metric-cpu': true,
    'metric-mem': false,
    'metric-fans': true,
    'metric-net': false,
    'metric-disks': true,
  },
  storage: {
    'metric-storage': true,
    'metric-cpu': false,
    'metric-mem': false,
    'metric-fans': false,
    'metric-net': false,
    'metric-disks': true,
  },
  'disks-only': {
    'metric-storage': false,
    'metric-cpu': false,
    'metric-mem': false,
    'metric-fans': false,
    'metric-net': false,
    'metric-disks': true,
  },
};

/** Each preset's name: its chip and the card's badge say the same (fpfix-a). */
export const PRESET_NAME = {
  default: () => t('settings.preset_default', 'Default'),
  thermal: () => t('settings.preset_thermal', 'Thermal'),
  storage: () => t('settings.preset_storage', 'Storage'),
  'disks-only': () => t('settings.preset_disks', 'Disks'),
  mine: () => t('settings.preset_mine', 'Mine'),
};

/** The layout someone saved with "Save as my preset" (kept with the layout on the server). */
let myPreset = null;

/**
 * Puts a preset on the screen and saves it: the cards and "Save as my preset" did nothing (#71).
 * @param {string} key one of PRESETS, or "mine"
 */
export function applyScreenPreset(key) {
  if (key === 'mine') {
    if (!myPreset) return Promise.resolve();
    state.dashVis = { ...state.dashVis, ...myPreset.vis };
    if (myPreset.order?.length) state.dashOrder = [...myPreset.order];
    state.dashSizes = { ...state.dashSizes, ...myPreset.sizes };
  } else if (PRESETS[key]) {
    state.dashVis = { ...state.dashVis, ...PRESETS[key] };
  } else {
    return Promise.resolve();
  }
  applyDashboardLayout();
  evaluateActivePreset();
  return persistDashboardLayout();
}

/** Keeps what the screen shows now as "My preset", with a card to bring it back. */
export function saveMyPreset() {
  myPreset = { vis: { ...state.dashVis }, order: [...state.dashOrder], sizes: { ...state.dashSizes } };
  showMyPresetCard();
  evaluateActivePreset();
  return persistDashboardLayout({ withPreset: true });
}

/** The "Mine" chip beside the presets, once someone saved a layout of their own. */
function showMyPresetCard() {
  const grid = document.querySelector('.preset-btn-card')?.parentElement;
  if (!grid || !myPreset || grid.querySelector('[data-preset="mine"]')) return;
  const card = document.createElement('button');
  card.type = 'button';
  card.className = 'preset-btn-card scr-chip';
  card.dataset.preset = 'mine';
  const name = document.createElement('span');
  name.className = 'preset-name';
  name.dataset.i18n = 'settings.preset_mine';
  name.textContent = PRESET_NAME.mine();
  card.append(name);
  grid.appendChild(card);
}

/**
 * Shows or hides one overview card and saves it: the card switches only moved on the page and were never saved,
 * so the screen and the presets never heard of them (15 Dec).
 * @param {string} id a card's module id (metric-storage, ...)
 * @param {boolean} on
 */
export function setScreenCard(id, on) {
  if (!id) return Promise.resolve();
  state.dashVis = { ...state.dashVis, [id]: !!on };
  applyDashboardLayout();
  evaluateActivePreset(); // the chip and badge follow even where the web copy of the screen isn't drawn
  return persistDashboardLayout();
}

/**
 * Makes one overview card compact or full and saves it (the Compact/Full buttons did nothing either).
 * @param {string} id
 * @param {string} size "compact" or "full"
 */
export function setScreenCardSize(id, size) {
  if (!id || (size !== 'compact' && size !== 'full')) return Promise.resolve();
  state.dashSizes = { ...state.dashSizes, [id]: size };
  applyDashboardLayout();
  evaluateActivePreset(); // the chip and badge follow even where the web copy of the screen isn't drawn
  return persistDashboardLayout();
}

let presetClicks = false;
/** The preset cards, the save button, the card switches and their Compact/Full buttons, heard at the page: the
 *  drawer is loaded later. */
export function setupScreenPresets() {
  if (presetClicks) return;
  presetClicks = true;
  document.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    const card = /** @type {HTMLElement | null} */ (target?.closest?.('.preset-btn-card'));
    const size = /** @type {HTMLElement | null} */ (target?.closest?.('.seg-size-btn'));
    if (card?.dataset.preset) applyScreenPreset(card.dataset.preset);
    else if (size?.dataset.metricId) setScreenCardSize(size.dataset.metricId, size.dataset.size || '');
    else if (target?.closest?.('#btn-save-custom-preset')) saveMyPreset();
  });
  document.addEventListener('change', (e) => {
    const box = /** @type {HTMLInputElement | null} */ (e.target);
    if (box?.classList?.contains('metric-vis-toggle') && box.dataset.metricId)
      setScreenCard(box.dataset.metricId, box.checked);
  });
}

export function applyDashboardLayout() {
  const screenCanvasEl = $('screen');
  const dashCardsContainer = $('dashboard-cards-container');
  const diskRowEl = $('diskRow');
  if (!dashCardsContainer || !screenCanvasEl) return;

  const curStyle = state.screenLayoutStyle || 'classic';
  const isStreamline = curStyle === 'streamline';
  screenCanvasEl.classList.toggle('layout-streamline', isStreamline);
  screenCanvasEl.classList.toggle('layout-classic', !isStreamline);

  if (typeof document !== 'undefined' && document.body) {
    document.body.classList.toggle('layout-streamline', isStreamline);
    document.body.classList.toggle('layout-classic', !isStreamline);
  }

  document.querySelectorAll('.mini-preview-inner').forEach((el) => {
    el.classList.toggle('layout-streamline', isStreamline);
    el.classList.toggle('layout-classic', !isStreamline);
  });

  const cardMap = {};
  dashCardsContainer.querySelectorAll('.card').forEach((c) => {
    cardMap[c.dataset.metricId] = c;
  });

  state.dashOrder.forEach((id) => {
    if (cardMap[id]) dashCardsContainer.appendChild(cardMap[id]);
  });

  const parentContainer = dashCardsContainer.parentElement || screenCanvasEl;
  if (diskRowEl && parentContainer) {
    const disksIdx = state.dashOrder.indexOf('metric-disks');
    const firstCardIdx = state.dashOrder.findIndex((id) => id !== 'metric-disks' && cardMap[id]);
    if (disksIdx !== -1 && firstCardIdx !== -1 && disksIdx < firstCardIdx) {
      parentContainer.insertBefore(diskRowEl, dashCardsContainer);
    } else {
      parentContainer.appendChild(diskRowEl);
    }
  }

  const allDecks = [
    screenCanvasEl.querySelector('.sl-main-deck'),
    ...document.querySelectorAll('.mini-preview-inner .sl-main-deck'),
  ].filter(Boolean);

  allDecks.forEach((slDeck) => {
    const slCardMap = {};
    slDeck.querySelectorAll('.sl-card').forEach((c) => {
      if (c.dataset.metricId) slCardMap[c.dataset.metricId] = c;
    });

    state.dashOrder.forEach((id) => {
      if (slCardMap[id]) slDeck.appendChild(slCardMap[id]);
    });

    const parent = slDeck.parentElement;
    const slBayRow = parent ? parent.querySelector('#sl-bay-row') || parent.querySelector('.sl-bay-row') : null;
    if (slBayRow && parent) {
      const disksIdx = state.dashOrder.indexOf('metric-disks');
      const firstCardIdx = state.dashOrder.findIndex((id) => id !== 'metric-disks' && slCardMap[id]);
      if (disksIdx !== -1 && firstCardIdx !== -1 && disksIdx < firstCardIdx) {
        parent.insertBefore(slBayRow, slDeck);
      } else {
        parent.appendChild(slBayRow);
      }
    }

    Object.keys(state.dashVis).forEach((id) => {
      if (id !== 'metric-disks' && slCardMap[id]) {
        slCardMap[id].classList.toggle('card-hidden', !state.dashVis[id]);
      }
    });

    if (slBayRow) {
      slBayRow.classList.toggle('card-hidden', state.dashVis['metric-disks'] === false);
    }
  });

  let allTopHidden = true;
  Object.keys(state.dashVis).forEach((id) => {
    if (id !== 'metric-disks' && cardMap[id]) {
      const isHidden = !state.dashVis[id];
      cardMap[id].classList.toggle('card-hidden', isHidden);
      if (!isHidden) allTopHidden = false;
      cardMap[id].classList.toggle('card-compact', state.dashSizes[id] === 'compact');
    }
  });

  dashCardsContainer.classList.toggle('card-hidden', allTopHidden);

  if (diskRowEl) {
    diskRowEl.classList.toggle('card-hidden', state.dashVis['metric-disks'] === false);
    diskRowEl.classList.toggle('compact', state.dashSizes['metric-disks'] === 'compact');
  }

  screenCanvasEl.classList.toggle('no-disks', state.dashVis['metric-disks'] === false);
  screenCanvasEl.classList.toggle('no-cards', allTopHidden);

  document.querySelectorAll('.dash-module-item').forEach((item) => {
    const id = item.dataset.metricTarget;
    const isEnabled = state.dashVis[id] !== false;
    item.classList.toggle('disabled', !isEnabled);

    const toggle = item.querySelector('.metric-vis-toggle');
    if (toggle) toggle.checked = isEnabled;

    const currentSize = state.dashSizes[id] || 'full';
    item.querySelectorAll('.seg-size-btn').forEach((sBtn) => {
      sBtn.classList.toggle('active', sBtn.dataset.size === currentSize);
    });
  });

  if ($('clock-format-btn')) {
    $('clock-format-btn').textContent =
      state.clockFormat === '12' ? t('settings.clock_12h', '12 Hours') : t('settings.clock_24h', '24 Hours');
  }

  evaluateActivePreset();
  syncMiniPreviewStructure();
}

export function evaluateActivePreset() {
  const presetBadge = $('preset-state-badge');
  const isVisMatch = (v) => Object.keys(v).every((k) => state.dashVis[k] === v[k]);
  showMyPresetCard();
  const known = Object.keys(PRESETS).find((k) => isVisMatch(PRESETS[k]));
  if (known === 'disks-only' || (!known && myPreset && isVisMatch(myPreset.vis))) {
    const key = known || 'mine';
    document.querySelectorAll('.preset-btn-card').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.preset === key);
    });
    if (presetBadge) presetBadge.textContent = PRESET_NAME[key]();
    return;
  }

  const isDefault = isVisMatch(defaultVis);
  const isThermal = isVisMatch({
    'metric-storage': false,
    'metric-cpu': true,
    'metric-mem': false,
    'metric-fans': true,
    'metric-net': false,
    'metric-disks': true,
  });
  const isStorage = isVisMatch({
    'metric-storage': true,
    'metric-cpu': false,
    'metric-mem': false,
    'metric-fans': false,
    'metric-net': false,
    'metric-disks': true,
  });

  let activeKey = null;
  if (isDefault) activeKey = 'default';
  else if (isThermal) activeKey = 'thermal';
  else if (isStorage) activeKey = 'storage';

  document.querySelectorAll('.preset-btn-card').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.preset === activeKey);
  });

  if (presetBadge)
    presetBadge.textContent = activeKey ? PRESET_NAME[activeKey]() : t('settings.badge_custom', 'Custom');
}

export async function persistDashboardLayout({ withPreset = false } = {}) {
  try {
    const resp = await api.post('/api/layout', {
      order: state.dashOrder,
      vis: state.dashVis,
      sizes: state.dashSizes,
      clock_format: state.clockFormat,
      timezone: state.currentTimezone,
      style: state.screenLayoutStyle || 'classic',
      ...(withPreset && myPreset ? { my_preset: myPreset } : {}),
    });
    if (resp.layout && resp.layout.version) {
      state.activeLayoutVersion = resp.layout.version;
    }
  } catch (err) {
    console.warn('Could not persist layout', err);
  }
}

export async function fetchDashboardLayout() {
  try {
    const data = await api.get('/api/layout');
    if (data.version) state.activeLayoutVersion = data.version;
    if (data.order) state.dashOrder = data.order;
    if (data.vis) state.dashVis = data.vis;
    if (data.sizes) state.dashSizes = data.sizes;
    if (data.my_preset?.vis) myPreset = data.my_preset;
    if (data.clock_format) state.clockFormat = data.clock_format;
    if (data.timezone) state.currentTimezone = data.timezone;
    if (data.style) {
      state.screenLayoutStyle = data.style;
      if (typeof localStorage !== 'undefined') {
        try {
          localStorage.setItem('screen_layout_style', data.style);
        } catch (e) {}
      }
    }
  } catch (err) {
    console.warn('Failed to load layout from server:', err);
  }
  applyDashboardLayout();
}

export function syncMiniPreviewStructure() {
  const miniInner = $('mini-preview-inner');
  const screenEl = $('screen');
  if (!miniInner || !screenEl) return;

  let miniCardsContainer = miniInner.querySelector('.cards');
  let miniDiskRow = miniInner.querySelector('.disks');
  const screenDiskRow = screenEl.querySelector('#diskRow');

  if (!miniCardsContainer || !miniDiskRow) {
    miniInner.innerHTML = screenEl.innerHTML.replace(/\s+id="[^"]*"/g, '');
    miniCardsContainer = miniInner.querySelector('.cards');
    miniDiskRow = miniInner.querySelector('.disks');
    miniInner.className = 'mini-preview-inner ' + screenEl.className;
    setupMiniPreviewInteractivity();
  }

  if (screenDiskRow && screenDiskRow.children.length > 0 && miniDiskRow.children.length === 0) {
    miniDiskRow.innerHTML = screenDiskRow.innerHTML.replace(/\s+id="[^"]*"/g, '');
  }

  const sFanRowStruct = screenEl.querySelector('.fan-row');
  const dFanRowStruct = miniInner.querySelector('.fan-row');
  if (sFanRowStruct && dFanRowStruct) {
    dFanRowStruct.innerHTML = sFanRowStruct.innerHTML;
    dFanRowStruct.className = sFanRowStruct.className;
  }

  const cardMap = {};
  miniCardsContainer.querySelectorAll('.card').forEach((c) => {
    cardMap[c.dataset.metricId] = c;
  });

  state.dashOrder.forEach((id) => {
    if (cardMap[id]) miniCardsContainer.appendChild(cardMap[id]);
  });

  const miniParent = (miniCardsContainer && miniCardsContainer.parentElement) || miniInner;
  const disksIdx = state.dashOrder.indexOf('metric-disks');
  const firstCardIdx = state.dashOrder.findIndex((id) => id !== 'metric-disks' && cardMap[id]);
  if (miniDiskRow && miniParent) {
    if (disksIdx !== -1 && firstCardIdx !== -1 && disksIdx < firstCardIdx) {
      miniParent.insertBefore(miniDiskRow, miniCardsContainer);
    } else {
      miniParent.appendChild(miniDiskRow);
    }
  }

  Object.keys(state.dashVis).forEach((id) => {
    if (id !== 'metric-disks' && cardMap[id]) {
      cardMap[id].classList.toggle('card-hidden', !state.dashVis[id]);
      cardMap[id].classList.toggle('card-compact', state.dashSizes[id] === 'compact');
    }
  });

  miniDiskRow.classList.toggle('card-hidden', state.dashVis['metric-disks'] === false);
  miniDiskRow.classList.toggle('compact', state.dashSizes['metric-disks'] === 'compact');

  const sHeader = screenEl.querySelector('header');
  const mHeader = miniInner.querySelector('header');
  const stripIds = (html) => html.replace(/\s+id="[^"]*"/g, '');
  if (sHeader && mHeader) mHeader.innerHTML = stripIds(sHeader.innerHTML);

  Object.keys(cardMap).forEach((id) => {
    const sCard = screenEl.querySelector(`.cards > [data-metric-id="${id}"]`);
    if (sCard && cardMap[id]) {
      cardMap[id].innerHTML = stripIds(sCard.innerHTML);
    }
  });

  const miniSlDeck = miniInner.querySelector('.sl-main-deck');
  const miniSlBayRow = miniInner.querySelector('.sl-bay-row');
  if (miniSlDeck) {
    const slCardMap = {};
    miniSlDeck.querySelectorAll('.sl-card').forEach((c) => {
      if (c.dataset.metricId) slCardMap[c.dataset.metricId] = c;
    });

    state.dashOrder.forEach((id) => {
      if (slCardMap[id]) miniSlDeck.appendChild(slCardMap[id]);
    });

    if (miniSlBayRow && miniSlDeck.parentElement) {
      const disksIdx = state.dashOrder.indexOf('metric-disks');
      const firstCardIdx = state.dashOrder.findIndex((id) => id !== 'metric-disks' && slCardMap[id]);
      if (disksIdx !== -1 && firstCardIdx !== -1 && disksIdx < firstCardIdx) {
        miniSlDeck.parentElement.insertBefore(miniSlBayRow, miniSlDeck);
      } else {
        miniSlDeck.parentElement.appendChild(miniSlBayRow);
      }
    }

    Object.keys(state.dashVis).forEach((id) => {
      if (id !== 'metric-disks' && slCardMap[id]) {
        slCardMap[id].classList.toggle('card-hidden', !state.dashVis[id]);
      }
    });

    if (miniSlBayRow) {
      miniSlBayRow.classList.toggle('card-hidden', state.dashVis['metric-disks'] === false);
    }

    Object.keys(slCardMap).forEach((id) => {
      const sCard = screenEl.querySelector(`.sl-main-deck > [data-metric-id="${id}"]`);
      if (sCard && slCardMap[id]) {
        slCardMap[id].innerHTML = stripIds(sCard.innerHTML);
      }
    });
  }

  const screenSlBayRow = screenEl.querySelector('#sl-bay-row');
  if (screenSlBayRow && miniSlBayRow && screenSlBayRow.children.length > 0 && miniSlBayRow.children.length === 0) {
    miniSlBayRow.innerHTML = stripIds(screenSlBayRow.innerHTML);
  }

  setupMiniPreviewInteractivity();

  miniInner.className = 'mini-preview-inner ' + screenEl.className;
  fitMiniPreviewScale();
}

export function fitMiniPreviewScale() {
  if (window.innerWidth <= 720) {
    const inner = $('mini-preview-inner');
    if (inner) inner.style.transform = '';
    return;
  }
  const canvas = $('mini-lcd-canvas');
  const inner = $('mini-preview-inner');
  if (!canvas || !inner) return;
  const cw = canvas.clientWidth;
  const ch = canvas.clientHeight;
  if (!cw || !ch) return;
  const sW = (cw - 4) / 640;
  const sH = (ch - 4) / 172;
  const s = Math.min(sW, sH, 0.78);
  inner.style.setProperty('--mini-scale', s.toFixed(3));
  inner.style.transform = `translate(-50%, -50%) scale(${s.toFixed(3)})`;
}

export function syncMiniPreviewTelemetry() {
  const miniInner = document.getElementById('mini-preview-inner');
  const screenEl = document.getElementById('screen');
  if (!miniInner || !screenEl || isDraggingPreview) return;

  const stripIds = (html) => html.replace(/\s+id="[^"]*"/g, '');

  const sHeader = screenEl.querySelector('header');
  const mHeader = miniInner.querySelector('header');
  if (sHeader && mHeader) mHeader.innerHTML = stripIds(sHeader.innerHTML);

  const miniCardsContainer = miniInner.querySelector('.cards');
  if (miniCardsContainer) {
    miniCardsContainer.querySelectorAll('.card').forEach((c) => {
      const id = c.dataset.metricId;
      if (id) {
        const sCard = screenEl.querySelector(`[data-metric-id="${id}"]`);
        if (sCard) c.innerHTML = stripIds(sCard.innerHTML);
      }
    });
  }

  const screenDiskRow = screenEl.querySelector('#diskRow');
  const miniDiskRow = miniInner.querySelector('.disks');
  if (screenDiskRow && miniDiskRow) {
    miniDiskRow.innerHTML = stripIds(screenDiskRow.innerHTML);
  }

  const sStreamline = screenEl.querySelector('#streamline-container');
  const mStreamline = miniInner.querySelector('.streamline-container');
  if (sStreamline && mStreamline) {
    mStreamline.querySelectorAll('.sl-card').forEach((c) => {
      const id = c.dataset.metricId;
      if (id) {
        const sCard = sStreamline.querySelector(`.sl-main-deck > [data-metric-id="${id}"]`);
        if (sCard) c.innerHTML = stripIds(sCard.innerHTML);
      }
    });

    const sSlBayRow = sStreamline.querySelector('.sl-bay-row');
    const mSlBayRow = mStreamline.querySelector('.sl-bay-row');
    if (sSlBayRow && mSlBayRow) {
      mSlBayRow.innerHTML = stripIds(sSlBayRow.innerHTML);
    }
  }
}

export function setupMiniPreviewInteractivity() {
  setupScreenPresets();
  const miniInner = $('mini-preview-inner');
  if (!miniInner) return;

  let draggedMetricId = null;

  const draggableItems = miniInner.querySelectorAll(
    '.cards > .card, #diskRow, .disks, .sl-main-deck > .sl-card, .sl-bay-row'
  );
  draggableItems.forEach((el) => {
    const metricId = el.dataset.metricId;
    if (!metricId) return;

    el.setAttribute('draggable', 'true');

    if (el._hasMiniDrag) return;
    el._hasMiniDrag = true;

    el.addEventListener('dragstart', (e) => {
      e.stopPropagation();
      isDraggingPreview = true;
      draggedMetricId = metricId;
      el.classList.add('mini-dragging');
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', metricId);
    });

    el.addEventListener('dragend', (e) => {
      e.stopPropagation();
      isDraggingPreview = false;
      draggedMetricId = null;
      el.classList.remove('mini-dragging');
      draggableItems.forEach((c) => c.classList.remove('mini-drag-over'));
    });

    el.addEventListener('dragover', (e) => {
      if (!draggedMetricId || draggedMetricId === metricId) return;
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = 'move';
      el.classList.add('mini-drag-over');
    });

    el.addEventListener('dragleave', (e) => {
      e.stopPropagation();
      el.classList.remove('mini-drag-over');
    });

    el.addEventListener('drop', (e) => {
      e.preventDefault();
      e.stopPropagation();
      el.classList.remove('mini-drag-over');
      if (!draggedMetricId) return;

      if (draggedMetricId === 'metric-disks') {
        // Just swap the position of disks!
        const wasFirst = state.dashOrder.indexOf('metric-disks') === 0;
        const newOrder = state.dashOrder.filter((x) => x !== 'metric-disks');
        if (wasFirst) newOrder.push('metric-disks');
        else newOrder.unshift('metric-disks');
        state.dashOrder = newOrder;
      } else if (metricId === 'metric-disks') {
        // Dragging a card onto the disks deck -> swap the decks too!
        const wasFirst = state.dashOrder.indexOf('metric-disks') === 0;
        const newOrder = state.dashOrder.filter((x) => x !== 'metric-disks');
        if (wasFirst) newOrder.push('metric-disks');
        else newOrder.unshift('metric-disks');
        state.dashOrder = newOrder;
      } else {
        const oldIdx = state.dashOrder.indexOf(draggedMetricId);
        const targetIdx = state.dashOrder.indexOf(metricId);
        if (oldIdx !== -1 && targetIdx !== -1 && oldIdx !== targetIdx) {
          const newOrder = [...state.dashOrder];
          newOrder.splice(oldIdx, 1);
          newOrder.splice(targetIdx, 0, draggedMetricId);
          state.dashOrder = newOrder;
        }
      }

      isDraggingPreview = false;
      draggedMetricId = null;

      try {
        applyDashboardLayout();
      } catch (err) {
        console.error('applyDashboardLayout failed:', err);
      }
      persistDashboardLayout();
    });
  });

  const miniCardsContainer = miniInner.querySelector('.cards');
  if (miniCardsContainer && !miniCardsContainer._hasMiniDrop) {
    miniCardsContainer._hasMiniDrop = true;
    miniCardsContainer.addEventListener('dragover', (e) => {
      if (!draggedMetricId) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
    });

    miniCardsContainer.addEventListener('drop', (e) => {
      if (!draggedMetricId) return;
      if (draggedMetricId === 'metric-disks') {
        e.preventDefault();
        e.stopPropagation();
        // Just swap the position of disks! If it was first, put it last. If it was last, put it first.
        const wasFirst = state.dashOrder.indexOf('metric-disks') === 0;
        const newOrder = state.dashOrder.filter((x) => x !== 'metric-disks');
        if (wasFirst) newOrder.push('metric-disks'); // move to bottom
        else newOrder.unshift('metric-disks'); // move to top
        state.dashOrder = newOrder;

        isDraggingPreview = false;
        draggedMetricId = null;
        try {
          applyDashboardLayout();
        } catch (err) {
          console.error('applyDashboardLayout failed:', err);
        }
        persistDashboardLayout();
        return;
      }

      if (e.target === miniCardsContainer) {
        e.preventDefault();
        const dropX = e.clientX;
        const cards = Array.from(miniCardsContainer.querySelectorAll('.card'));
        let closestCardId = null;
        let minDiff = Infinity;
        cards.forEach((c) => {
          const cr = c.getBoundingClientRect();
          const cardCenter = cr.left + cr.width / 2;
          const diff = Math.abs(dropX - cardCenter);
          if (diff < minDiff) {
            minDiff = diff;
            closestCardId = c.dataset.metricId;
          }
        });
        if (closestCardId && closestCardId !== draggedMetricId) {
          const oldIdx = state.dashOrder.indexOf(draggedMetricId);
          const targetIdx = state.dashOrder.indexOf(closestCardId);
          if (oldIdx !== -1 && targetIdx !== -1 && oldIdx !== targetIdx) {
            const newOrder = [...state.dashOrder];
            newOrder.splice(oldIdx, 1);
            newOrder.splice(targetIdx, 0, draggedMetricId);
            state.dashOrder = newOrder;
            try {
              applyDashboardLayout();
            } catch (err) {
              console.error('applyDashboardLayout failed:', err);
            }
            persistDashboardLayout();
          }
        }
        isDraggingPreview = false;
        draggedMetricId = null;
      }
    });
  }

  const miniSlDeck = miniInner.querySelector('.sl-main-deck');
  if (miniSlDeck && !miniSlDeck._hasMiniDrop) {
    miniSlDeck._hasMiniDrop = true;
    miniSlDeck.addEventListener('dragover', (e) => {
      if (!draggedMetricId) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
    });

    miniSlDeck.addEventListener('drop', (e) => {
      if (!draggedMetricId) return;
      if (draggedMetricId === 'metric-disks') {
        e.preventDefault();
        e.stopPropagation();
        const wasFirst = state.dashOrder.indexOf('metric-disks') === 0;
        const newOrder = state.dashOrder.filter((x) => x !== 'metric-disks');
        if (wasFirst) newOrder.push('metric-disks');
        else newOrder.unshift('metric-disks');
        state.dashOrder = newOrder;

        isDraggingPreview = false;
        draggedMetricId = null;
        try {
          applyDashboardLayout();
        } catch (err) {
          console.error('applyDashboardLayout failed:', err);
        }
        persistDashboardLayout();
        return;
      }

      if (e.target === miniSlDeck || miniSlDeck.contains(/** @type {Node} */ (e.target))) {
        e.preventDefault();
        const dropX = e.clientX;
        const cards = Array.from(miniSlDeck.querySelectorAll('.sl-card'));
        let closestCardId = null;
        let minDiff = Infinity;
        cards.forEach((c) => {
          const cr = c.getBoundingClientRect();
          const cardCenter = cr.left + cr.width / 2;
          const diff = Math.abs(dropX - cardCenter);
          if (diff < minDiff) {
            minDiff = diff;
            closestCardId = c.dataset.metricId;
          }
        });
        if (closestCardId && closestCardId !== draggedMetricId) {
          const oldIdx = state.dashOrder.indexOf(draggedMetricId);
          const targetIdx = state.dashOrder.indexOf(closestCardId);
          if (oldIdx !== -1 && targetIdx !== -1 && oldIdx !== targetIdx) {
            const newOrder = [...state.dashOrder];
            newOrder.splice(oldIdx, 1);
            newOrder.splice(targetIdx, 0, draggedMetricId);
            state.dashOrder = newOrder;
            try {
              applyDashboardLayout();
            } catch (err) {
              console.error('applyDashboardLayout failed:', err);
            }
            persistDashboardLayout();
          }
        }
        isDraggingPreview = false;
        draggedMetricId = null;
      }
    });
  }

  if (!miniInner._hasMiniDrop) {
    miniInner._hasMiniDrop = true;
    miniInner.addEventListener('dragover', (e) => {
      if (!draggedMetricId) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
    });

    miniInner.addEventListener('drop', (e) => {
      if (!draggedMetricId) return;
      if (draggedMetricId === 'metric-disks') {
        const wasFirst = state.dashOrder.indexOf('metric-disks') === 0;
        const newOrder = state.dashOrder.filter((x) => x !== 'metric-disks');
        if (wasFirst) newOrder.push('metric-disks');
        else newOrder.unshift('metric-disks');
        state.dashOrder = newOrder;
        isDraggingPreview = false;
        draggedMetricId = null;
        try {
          applyDashboardLayout();
        } catch (err) {
          console.error('applyDashboardLayout failed:', err);
        }
        persistDashboardLayout();
      }
    });
  }
}

if (typeof window !== 'undefined') {
  window.applyDashboardLayout = applyDashboardLayout;
  window.fetchDashboardLayout = fetchDashboardLayout;
  window.state = state;
}
