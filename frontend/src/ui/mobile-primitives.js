/**
 * Wave 5 shared mobile primitives (lazy-loaded by apps — 0 B first-load budget).
 *
 * - attachMobileOverflowBar: collapses [data-mobile-overflow] toolbar controls into an
 *   accessible ··· bottom sheet on phone/mobile-mode, delegating real .click()/change events.
 * - attachMasterDetail: manages [data-phone-pane="list|detail"] with inert on inactive panes
 *   and phone-shell Top App Bar back registration.
 * - attachFilterChipBar: single-row horizontal snap-scroll chip/tab bar with active auto-scroll.
 * - attachMobileCardTables: applies .kb-datatable--mobile-cards and auto-labels cells via thead.
 * - attachTouchScrubRail: touch-scrubbable A-Z quick-jump rail with floating letter indicator.
 */
import '../styles/mobile-primitives.css';
import { t } from '../i18n.js';
import { labelCells, watchSideScroll, watchTableCardsIn } from '../side-scroll.js';
import { attachSheetSwipe } from '../mobile-sheet.js';

export function prefersReducedMotion() {
  return typeof window !== 'undefined' && Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
}

const DOTS_SVG_NS = 'http://www.w3.org/2000/svg';
const OVERFLOW_ATTACHED = new WeakMap();

/** True when the UI is in phone or compact mobile-mode layout. */
export function isPhoneLayout() {
  if (typeof document !== 'undefined' && document.body) {
    if (document.body.classList.contains('phone-shell') || document.body.classList.contains('mobile-mode')) {
      return true;
    }
  }
  return typeof window !== 'undefined' && Boolean(window.matchMedia?.('(max-width: 600px)').matches);
}

/** @param {Element} el */
function isElementHidden(el) {
  if (!(el instanceof HTMLElement)) return true;
  if (el.hidden) return true;
  if (el.getAttribute('aria-hidden') === 'true') return true;
  if (el.classList.contains('hidden') || el.classList.contains('is-hidden')) return true;
  return false;
}

/** @param {HTMLElement} el */
function controlLabel(el) {
  return (
    el.dataset.mobileLabel ||
    el.getAttribute('aria-label') ||
    (el.textContent || '').replace(/\s+/g, ' ').trim() ||
    el.getAttribute('title') ||
    ''
  );
}

/** @param {HTMLElement} el */
function isControlDisabled(el) {
  if (el.getAttribute('aria-disabled') === 'true') return true;
  if ('disabled' in el) return Boolean(/** @type {HTMLButtonElement} */ (el).disabled);
  return false;
}

/** @param {HTMLElement} el */
function isControlActive(el) {
  return (
    el.getAttribute('aria-pressed') === 'true' ||
    el.getAttribute('aria-selected') === 'true' ||
    el.classList.contains('is-active') ||
    el.classList.contains('active')
  );
}

/** @param {HTMLElement} el */
function isControlDestructive(el) {
  return el.hasAttribute('data-mobile-destructive') || el.classList.contains('is-danger');
}

function createDotsSvg() {
  const svg = document.createElementNS(DOTS_SVG_NS, 'svg');
  svg.setAttribute('class', 'mp-overflow-dots');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  for (const cx of [5, 12, 19]) {
    const circle = document.createElementNS(DOTS_SVG_NS, 'circle');
    circle.setAttribute('cx', String(cx));
    circle.setAttribute('cy', '12');
    circle.setAttribute('r', '2');
    svg.appendChild(circle);
  }
  return svg;
}

/**
 * Collapses secondary toolbar controls marked `[data-mobile-overflow]` into a `44×44 px`
 * `···` overflow bottom sheet on phone/mobile-mode while leaving desktop untouched.
 *
 * @param {HTMLElement | null} toolbarEl
 * @param {{
 *   title?: string | (() => string),
 *   label?: string | (() => string),
 *   selector?: string,
 *   observe?: boolean,
 * }} [opts]
 */
export function attachMobileOverflowBar(toolbarEl, opts = {}) {
  if (!toolbarEl) {
    return { sync: () => {}, open: () => {}, close: () => {}, destroy: () => {} };
  }
  const existing = OVERFLOW_ATTACHED.get(toolbarEl);
  if (existing) {
    existing.sync();
    return existing;
  }

  const selector = opts.selector || '[data-mobile-overflow]';
  const getTitle = () =>
    typeof opts.title === 'function' ? opts.title() : opts.title || t('ui.more_actions', 'More actions');
  const getLabel = () =>
    typeof opts.label === 'function' ? opts.label() : opts.label || t('ui.more_actions', 'More actions');

  toolbarEl.classList.add('mobile-app-bar');

  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = 'mp-overflow-trigger';
  trigger.setAttribute('aria-haspopup', 'dialog');
  trigger.setAttribute('aria-expanded', 'false');
  trigger.setAttribute('aria-label', getLabel());
  trigger.title = getLabel();
  trigger.appendChild(createDotsSvg());

  /** @type {HTMLDialogElement | null} */
  let dialogEl = null;
  /** @type {HTMLDivElement | null} */
  let fallbackBackdrop = null;
  /** @type {HTMLElement | null} */
  let prevFocus = null;
  /** @type {((e: KeyboardEvent) => void) | null} */
  let onKeyDown = null;
  /** @type {(() => void) | null} */
  let detachSwipe = null;

  const getControls = () =>
    [...toolbarEl.querySelectorAll(selector)].filter(
      (el) => el instanceof HTMLElement && el !== trigger && !isElementHidden(el)
    );

  /** @type {MutationObserver | null} */
  let observer = null;

  const ensureTriggerMounted = () => {
    const controls = getControls();
    if (!trigger.isConnected || trigger.parentElement !== toolbarEl) {
      toolbarEl.appendChild(trigger);
    }
    const label = getLabel();
    if (trigger.getAttribute('aria-label') !== label) {
      trigger.setAttribute('aria-label', label);
      trigger.title = label;
    }
    const shouldHide = controls.length === 0;
    if (trigger.hidden !== shouldHide) trigger.hidden = shouldHide;
    // Discard any MutationRecords produced by our own trigger sync
    observer?.takeRecords?.();
  };

  const close = ({ restoreFocus = true } = {}) => {
    if (!dialogEl) return;
    detachSwipe?.();
    detachSwipe = null;
    const dlg = dialogEl;
    dialogEl = null;
    if (onKeyDown) {
      document.removeEventListener('keydown', onKeyDown);
      onKeyDown = null;
    }
    if (typeof dlg.close === 'function' && dlg.open) {
      try {
        dlg.close();
      } catch {
        // ignore if already closed
      }
    }
    dlg.classList.remove('is-open');
    dlg.remove();
    if (fallbackBackdrop) {
      fallbackBackdrop.remove();
      fallbackBackdrop = null;
    }
    trigger.setAttribute('aria-expanded', 'false');
    const targetFocus = prevFocus;
    prevFocus = null;
    if (restoreFocus && targetFocus && typeof targetFocus.focus === 'function' && targetFocus.isConnected) {
      targetFocus.focus({ preventScroll: true });
    }
  };

  const open = () => {
    close({ restoreFocus: false });
    const controls = /** @type {HTMLElement[]} */ (getControls());
    if (!controls.length || !document.body) return;

    prevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : trigger;
    const dlg = document.createElement('dialog');
    dlg.className = 'mp-overflow-dialog';
    dlg.setAttribute('aria-modal', 'true');
    const titleId = `mp-overflow-title-${Math.random().toString(36).slice(2, 8)}`;
    dlg.setAttribute('aria-labelledby', titleId);

    const sheet = document.createElement('div');
    sheet.className = 'mp-overflow-sheet';

    const handle = document.createElement('div');
    handle.className = 'mp-overflow-handle';
    handle.setAttribute('aria-hidden', 'true');
    sheet.appendChild(handle);

    const head = document.createElement('div');
    head.className = 'mp-overflow-head';
    const titleEl = document.createElement('h3');
    titleEl.className = 'mp-overflow-title';
    titleEl.id = titleId;
    titleEl.textContent = getTitle();
    head.appendChild(titleEl);
    sheet.appendChild(head);

    const list = document.createElement('div');
    list.className = 'mp-overflow-list';

    for (const ctrl of controls) {
      if (ctrl instanceof HTMLSelectElement) {
        const groupLabel = document.createElement('div');
        groupLabel.className = 'mp-overflow-group-label';
        groupLabel.textContent = ctrl.dataset.mobileLabel || ctrl.getAttribute('aria-label') || ctrl.title || '';
        if (groupLabel.textContent) list.appendChild(groupLabel);
        for (const opt of [...ctrl.options]) {
          const itemBtn = document.createElement('button');
          itemBtn.type = 'button';
          itemBtn.className = 'mp-overflow-item';
          const selected = opt.value === ctrl.value;
          if (selected) {
            itemBtn.classList.add('is-active');
            itemBtn.setAttribute('aria-pressed', 'true');
          }
          const dis = ctrl.disabled || opt.disabled;
          if (dis) {
            itemBtn.disabled = true;
            itemBtn.setAttribute('aria-disabled', 'true');
          }
          const textSpan = document.createElement('span');
          textSpan.textContent = (opt.textContent || '').trim();
          itemBtn.appendChild(textSpan);
          if (selected) {
            const check = document.createElement('span');
            check.className = 'mp-overflow-check';
            check.setAttribute('aria-hidden', 'true');
            check.textContent = '✓';
            itemBtn.appendChild(check);
          }
          itemBtn.addEventListener('click', () => {
            if (dis) return;
            close({ restoreFocus: true });
            ctrl.value = opt.value;
            ctrl.dispatchEvent(new Event('change', { bubbles: true }));
          });
          list.appendChild(itemBtn);
        }
        continue;
      }

      const labelText = controlLabel(ctrl);
      if (!labelText) continue;
      const itemBtn = document.createElement('button');
      itemBtn.type = 'button';
      itemBtn.className = 'mp-overflow-item';
      const active = isControlActive(ctrl);
      const disabled = isControlDisabled(ctrl);
      const destructive = isControlDestructive(ctrl);
      if (active) {
        itemBtn.classList.add('is-active');
        itemBtn.setAttribute('aria-pressed', 'true');
      }
      if (destructive) itemBtn.classList.add('is-danger');
      if (disabled) {
        itemBtn.disabled = true;
        itemBtn.setAttribute('aria-disabled', 'true');
      }
      const textSpan = document.createElement('span');
      textSpan.textContent = labelText;
      itemBtn.appendChild(textSpan);
      if (active) {
        const check = document.createElement('span');
        check.className = 'mp-overflow-check';
        check.setAttribute('aria-hidden', 'true');
        check.textContent = '✓';
        itemBtn.appendChild(check);
      }
      itemBtn.addEventListener('click', () => {
        if (disabled) return;
        close({ restoreFocus: true });
        ctrl.click();
      });
      list.appendChild(itemBtn);
    }
    sheet.appendChild(list);

    const footer = document.createElement('div');
    footer.className = 'mp-overflow-footer';
    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'mp-overflow-cancel';
    cancelBtn.textContent = t('common.cancel', 'Cancel');
    cancelBtn.addEventListener('click', () => close({ restoreFocus: true }));
    footer.appendChild(cancelBtn);
    sheet.appendChild(footer);

    dlg.appendChild(sheet);
    dlg.addEventListener('click', (e) => {
      if (e.target === dlg) close({ restoreFocus: true });
    });
    dlg.addEventListener('cancel', (e) => {
      e.preventDefault();
      close({ restoreFocus: true });
    });

    document.body.appendChild(dlg);
    dialogEl = dlg;
    trigger.setAttribute('aria-expanded', 'true');

    if (typeof dlg.showModal === 'function') {
      try {
        dlg.showModal();
      } catch {
        dlg.classList.add('is-open');
      }
    } else {
      const bd = document.createElement('div');
      bd.className = 'mp-overflow-backdrop';
      bd.addEventListener('click', () => close({ restoreFocus: true }));
      document.body.insertBefore(bd, dlg);
      fallbackBackdrop = bd;
      dlg.classList.add('is-open');
      dlg.setAttribute('open', '');
    }
    detachSwipe = attachSheetSwipe(sheet, () => close({ restoreFocus: true }), {
      handles: [handle, head, list],
      backdrop: fallbackBackdrop,
      backdropHost: dlg,
    });

    onKeyDown = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        close({ restoreFocus: true });
        return;
      }
      if (e.key === 'Tab') {
        const focusables = /** @type {HTMLElement[]} */ ([
          ...dlg.querySelectorAll('button:not([disabled]), [tabindex]:not([tabindex="-1"])'),
        ]);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener('keydown', onKeyDown);

    const firstFocus = /** @type {HTMLElement | null} */ (
      dlg.querySelector('.mp-overflow-item:not([disabled]), .mp-overflow-cancel')
    );
    firstFocus?.focus({ preventScroll: true });
  };

  trigger.addEventListener('click', (e) => {
    e.stopPropagation();
    open();
  });

  ensureTriggerMounted();

  if (opts.observe !== false && typeof MutationObserver !== 'undefined') {
    let scheduled = false;
    observer = new MutationObserver((records) => {
      const relevant = records.some((r) => {
        if (r.target === trigger || trigger.contains(r.target)) return false;
        if (r.type === 'childList') {
          const changed = [...r.addedNodes, ...r.removedNodes];
          if (changed.length > 0 && changed.every((n) => n === trigger)) return false;
        }
        return true;
      });
      if (!relevant || scheduled) return;
      scheduled = true;
      queueMicrotask(() => {
        scheduled = false;
        if (!toolbarEl.isConnected) return;
        ensureTriggerMounted();
      });
    });
    observer.observe(toolbarEl, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['hidden', 'class', 'disabled', 'aria-hidden', 'data-mobile-overflow'],
    });
  }

  const api = {
    sync: ensureTriggerMounted,
    open,
    close: () => close({ restoreFocus: true }),
    destroy: () => {
      close({ restoreFocus: false });
      observer?.disconnect();
      observer = null;
      trigger.remove();
      toolbarEl.classList.remove('mobile-app-bar');
      OVERFLOW_ATTACHED.delete(toolbarEl);
    },
  };
  OVERFLOW_ATTACHED.set(toolbarEl, api);
  return api;
}

/**
 * Standardized `[data-phone-pane="list|detail"]` master-detail controller.
 * Sets `inert` on the inactive pane on phone/mobile-mode and integrates with
 * `globalThis.kibotoPhoneShell` Top App Bar back navigation.
 *
 * @param {HTMLElement | null} rootEl
 * @param {{
 *   initialPane?: 'list' | 'detail',
 *   pageId?: string,
 *   manageHeader?: boolean,
 *   backLabel?: string | (() => string),
 *   onBack?: () => void,
 *   onListHeader?: () => void,
 *   listEl?: HTMLElement | null,
 *   detailEl?: HTMLElement | null,
 * }} [opts]
 */
export function attachMasterDetail(rootEl, opts = {}) {
  if (!rootEl) {
    return {
      setPane: () => {},
      getPane: () => /** @type {'list' | 'detail'} */ ('list'),
      sync: () => {},
      destroy: () => {},
    };
  }

  /** @type {'list' | 'detail'} */
  let pane = opts.initialPane === 'detail' ? 'detail' : 'list';
  let detailTitle = '';
  let ownsHeader = false;
  rootEl.classList.add('mobile-master-detail');

  const getPanes = () => ({
    list: opts.listEl || /** @type {HTMLElement | null} */ (rootEl.querySelector('[data-phone-pane="list"]')),
    detail: opts.detailEl || /** @type {HTMLElement | null} */ (rootEl.querySelector('[data-phone-pane="detail"]')),
  });

  /** @param {HTMLElement | null} el @param {boolean} isInert */
  const setInert = (el, isInert) => {
    if (!el) return;
    el.toggleAttribute('inert', isInert);
    if ('inert' in el) el.inert = isInert;
  };

  const phoneShell = () => /** @type {any} */ (globalThis).kibotoPhoneShell || null;

  const manageHeader = opts.manageHeader !== false;

  const syncHeader = () => {
    if (!manageHeader) return;
    const shell = phoneShell();
    const phone = isPhoneLayout();
    if (!phone) {
      if (ownsHeader) {
        ownsHeader = false;
        shell?.clearHeader?.();
      }
      return;
    }
    if (pane === 'detail') {
      ownsHeader = true;
      const backLabel =
        typeof opts.backLabel === 'function' ? opts.backLabel() : opts.backLabel || t('setup.back', 'Back');
      shell?.setHeader?.({
        title: detailTitle,
        backLabel,
        pageId: opts.pageId || rootEl.id || '',
        onBack: () => {
          setPane('list');
          if (typeof opts.onBack === 'function') opts.onBack();
          return true;
        },
      });
    } else if (ownsHeader) {
      ownsHeader = false;
      if (typeof opts.onListHeader === 'function') opts.onListHeader();
      else shell?.clearHeader?.();
    }
  };

  const sync = () => {
    rootEl.dataset.phoneActivePane = pane;
    const { list, detail } = getPanes();
    const phone = isPhoneLayout();
    setInert(list, phone && pane !== 'list');
    setInert(detail, phone && pane !== 'detail');
    syncHeader();
  };

  /**
   * @param {'list' | 'detail'} nextPane
   * @param {{ title?: string }} [detailOpts]
   */
  const setPane = (nextPane, detailOpts = {}) => {
    pane = nextPane === 'detail' ? 'detail' : 'list';
    if (typeof detailOpts.title === 'string') detailTitle = detailOpts.title;
    sync();
  };

  const onResize = () => sync();
  if (typeof window !== 'undefined') window.addEventListener('resize', onResize);

  sync();

  return {
    setPane,
    getPane: () => pane,
    sync,
    destroy: () => {
      if (typeof window !== 'undefined') window.removeEventListener('resize', onResize);
      const { list, detail } = getPanes();
      setInert(list, false);
      setInert(detail, false);
      if (ownsHeader) {
        ownsHeader = false;
        phoneShell()?.clearHeader?.();
      }
      delete rootEl.dataset.phoneActivePane;
      rootEl.classList.remove('mobile-master-detail');
    },
  };
}

/**
 * Turns a filter or tab bar into a single-row horizontally scrollable chip bar on phone
 * with `watchSideScroll` edge cues and automatic scroll-into-view for the active pill.
 *
 * @param {HTMLElement | null} barEl
 * @param {{ activeSelector?: string }} [opts]
 */
export function attachFilterChipBar(barEl, opts = {}) {
  if (!barEl) {
    return { scrollActiveIntoView: () => {}, destroy: () => {} };
  }
  const activeSelector = opts.activeSelector || '[aria-selected="true"], [aria-pressed="true"], .is-active, .active';
  barEl.classList.add('mobile-filter-chip-bar');
  if (!barEl.hasAttribute('data-side-scroll')) barEl.setAttribute('data-side-scroll', '');
  const stopSideScroll = watchSideScroll(barEl);

  const scrollActiveIntoView = () => {
    const active = /** @type {HTMLElement | null} */ (barEl.querySelector(activeSelector));
    if (!active) return;
    // sideways only: scrollIntoView would also scroll the page the bar is on back up to the bar, away
    // from the card a Settings entry has just opened on
    const [bar, pill] = [barEl.getBoundingClientRect(), active.getBoundingClientRect()];
    const left = barEl.scrollLeft + pill.left + pill.width / 2 - (bar.left + bar.width / 2);
    if (typeof barEl.scrollTo === 'function')
      barEl.scrollTo({ left, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
    else barEl.scrollLeft = left;
  };

  const onClick = (e) => {
    if (e.target instanceof Element && e.target.closest('button, [role="tab"], a')) {
      queueMicrotask(scrollActiveIntoView);
    }
  };
  barEl.addEventListener('click', onClick);

  /** @type {MutationObserver | null} */
  let observer = null;
  if (typeof MutationObserver !== 'undefined') {
    observer = new MutationObserver(() => scrollActiveIntoView());
    observer.observe(barEl, {
      subtree: true,
      attributes: true,
      attributeFilter: ['aria-selected', 'aria-pressed', 'class'],
    });
  }

  scrollActiveIntoView();

  return {
    scrollActiveIntoView,
    destroy: () => {
      barEl.removeEventListener('click', onClick);
      observer?.disconnect();
      observer = null;
      stopSideScroll();
      barEl.classList.remove('mobile-filter-chip-bar');
    },
  };
}

/**
 * Marks tables matching `selector` inside `rootEl` with `.kb-datatable--mobile-cards`
 * and keeps each body cell's `data-label` synced with its `<thead>` column heading.
 *
 * @param {HTMLElement | null} rootEl
 * @param {string} [selector]
 */
export function attachMobileCardTables(rootEl, selector = 'table.kb-datatable') {
  if (!rootEl) return () => {};
  const tagTables = () => {
    for (const table of rootEl.querySelectorAll(selector)) {
      table.classList.add('kb-datatable--mobile-cards');
      labelCells(/** @type {HTMLTableElement} */ (table));
    }
  };
  tagTables();
  const stopCards = watchTableCardsIn(rootEl, selector);
  /** @type {MutationObserver | null} */
  let observer = null;
  if (typeof MutationObserver !== 'undefined') {
    observer = new MutationObserver(tagTables);
    observer.observe(rootEl, { childList: true, subtree: true });
  }
  return () => {
    stopCards();
    observer?.disconnect();
    observer = null;
  };
}

/**
 * Enhances an A-Z quick-jump rail with touch-scrubbable pointer gestures
 * (`pointerdown` + `pointermove` + `pointerup`/`pointercancel` with `setPointerCapture`)
 * and a crisp floating letter indicator bubble.
 *
 * @param {HTMLElement | null} railEl
 * @param {{
 *   itemSelector?: string,
 *   letterAttr?: string,
 *   onSelect: (letter: string, itemEl: HTMLElement) => void,
 * }} opts
 */
export function attachTouchScrubRail(railEl, opts) {
  if (!railEl || !opts || typeof opts.onSelect !== 'function') return () => {};
  const itemSelector = opts.itemSelector || '[data-ct-jump]';
  const letterAttr = opts.letterAttr || 'data-ct-jump';

  let scrubbing = false;
  let lastLetter = '';
  let moveRaf = 0;
  let pendingClientY = 0;
  /** @type {Array<{ el: HTMLElement, top: number, bottom: number, height: number, letter: string }>} */
  let cachedItems = [];
  /** @type {{ top: number, height: number } | null} */
  let cachedRailRect = null;
  /** @type {HTMLDivElement | null} */
  let bubbleEl = null;

  const cancelMoveRaf = () => {
    if (moveRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(moveRaf);
    moveRaf = 0;
  };

  const clearCache = () => {
    cachedItems = [];
    cachedRailRect = null;
  };

  const cacheGeometry = () => {
    const items = /** @type {HTMLElement[]} */ ([...railEl.querySelectorAll(itemSelector)]);
    cachedItems = items.map((el) => {
      const rect = el.getBoundingClientRect();
      return {
        el,
        top: rect.top,
        bottom: rect.bottom,
        height: rect.height,
        letter: el.getAttribute(letterAttr) || (el.textContent || '').trim(),
      };
    });
    const r = railEl.getBoundingClientRect();
    cachedRailRect = { top: r.top, height: r.height };
  };

  const showBubble = (letter) => {
    if (!document.body) return;
    if (!bubbleEl) {
      bubbleEl = document.createElement('div');
      bubbleEl.className = 'mp-az-bubble';
      bubbleEl.setAttribute('aria-hidden', 'true');
      document.body.appendChild(bubbleEl);
    }
    bubbleEl.textContent = letter;
    bubbleEl.classList.add('is-visible');
  };

  const hideBubble = () => {
    if (!bubbleEl) return;
    bubbleEl.classList.remove('is-visible');
    bubbleEl.remove();
    bubbleEl = null;
  };

  /** @param {number} clientY */
  const pickAtY = (clientY) => {
    if (!cachedItems.length) return null;
    for (const entry of cachedItems) {
      if (entry.height > 0 && clientY >= entry.top && clientY <= entry.bottom) {
        return entry;
      }
    }
    if (cachedRailRect && cachedRailRect.height > 0) {
      const ratio = Math.max(0, Math.min(0.999, (clientY - cachedRailRect.top) / cachedRailRect.height));
      return cachedItems[Math.floor(ratio * cachedItems.length)] || cachedItems[0];
    }
    return cachedItems[0];
  };

  /** @param {HTMLElement} item @param {string} letter */
  const selectEntry = (item, letter) => {
    if (!letter) return;
    showBubble(letter);
    if (letter !== lastLetter) {
      lastLetter = letter;
      opts.onSelect(letter, item);
    }
  };

  /** @param {PointerEvent} e */
  const onPointerDown = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    cancelMoveRaf();
    scrubbing = true;
    lastLetter = '';
    cacheGeometry();
    if (typeof railEl.setPointerCapture === 'function' && e.pointerId !== undefined) {
      try {
        railEl.setPointerCapture(e.pointerId);
      } catch {
        // ignore if synthetic pointerId cannot be captured
      }
    }
    const direct = e.target instanceof Element ? e.target.closest(itemSelector) : null;
    if (direct instanceof HTMLElement) {
      const letter = direct.getAttribute(letterAttr) || (direct.textContent || '').trim();
      selectEntry(direct, letter);
      return;
    }
    const picked = pickAtY(e.clientY);
    if (picked) selectEntry(picked.el, picked.letter);
  };

  /** @param {PointerEvent} e */
  const onPointerMove = (e) => {
    if (!scrubbing) return;
    pendingClientY = e.clientY;
    if (moveRaf) return;
    const run = () => {
      moveRaf = 0;
      if (!scrubbing) return;
      const picked = pickAtY(pendingClientY);
      if (picked) selectEntry(picked.el, picked.letter);
    };
    if (typeof requestAnimationFrame === 'function') moveRaf = requestAnimationFrame(run);
    else run();
  };

  /** @param {PointerEvent} e */
  const onPointerEnd = (e) => {
    if (!scrubbing) return;
    cancelMoveRaf();
    scrubbing = false;
    lastLetter = '';
    clearCache();
    if (typeof railEl.releasePointerCapture === 'function' && e.pointerId !== undefined) {
      try {
        railEl.releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
    hideBubble();
  };

  railEl.addEventListener('pointerdown', onPointerDown);
  railEl.addEventListener('pointermove', onPointerMove);
  railEl.addEventListener('pointerup', onPointerEnd);
  railEl.addEventListener('pointercancel', onPointerEnd);

  return () => {
    cancelMoveRaf();
    scrubbing = false;
    clearCache();
    railEl.removeEventListener('pointerdown', onPointerDown);
    railEl.removeEventListener('pointermove', onPointerMove);
    railEl.removeEventListener('pointerup', onPointerEnd);
    railEl.removeEventListener('pointercancel', onPointerEnd);
    hideBubble();
  };
}
