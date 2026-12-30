/**
 * Calendar Week & Day time-grid direct manipulation (Wave 2):
 *  - Drag-to-create on empty time slots (15-min snap, live ghost preview)
 *  - Drag-to-move existing timed events vertically & across days (15-min snap)
 *  - Drag-to-resize bottom edge of timed events (15-min snap, min 15m)
 *
 * Touch-scroll safe: ignores touch pointers on empty slots and event bodies so native
 * vertical scrolling is never hijacked; touch drag is only active on explicit resize handles.
 * Attaches window move/up/cancel/blur listeners ONLY while a drag session is active so
 * releasing outside the window never leaves a stuck ghost or leaked listener.
 */
import { HOUR_PX, minutesOf } from './cal-model.js';

const SNAP_MIN = 15;
const MIN_DURATION_MIN = 15;
const DRAG_THRESHOLD_PX = 5;
const MAX_MIN = 23 * 60 + 45;
const DAY_END_MIN = 24 * 60 - 1;

function pad2(n) {
  return String(Math.max(0, Math.floor(n))).padStart(2, '0');
}

export function fmtMinutes(mins) {
  const m = Math.max(0, Math.min(DAY_END_MIN, Math.round(mins)));
  return `${pad2(Math.floor(m / 60))}:${pad2(m % 60)}`;
}

export function snapMinutes(mins, step = SNAP_MIN) {
  const snapped = Math.round(mins / step) * step;
  return Math.max(0, Math.min(DAY_END_MIN, snapped));
}

export function yToMinutes(colEl, clientY) {
  const rect = colEl.getBoundingClientRect();
  const relY = Math.max(0, clientY - rect.top);
  return snapMinutes((relY / HOUR_PX) * 60);
}

/** Finds the day column under clientX inside the scroll container. */
function columnAtX(scrollEl, clientX, fallbackCol) {
  const cols = /** @type {HTMLElement[]} */ (Array.from(scrollEl.querySelectorAll('.calx-col[data-calx-slot]')));
  for (const col of cols) {
    const r = col.getBoundingClientRect();
    if (clientX >= r.left && clientX <= r.right) return col;
  }
  return fallbackCol;
}

/**
 * Attaches pointer drag handlers to the Calendar window root.
 * Returns a cleanup callback that cancels any active drag session and detaches window listeners.
 *
 * @param {HTMLElement} win
 * @param {{
 *   isEditable: (evId: string) => boolean,
 *   onCreateRange: (day: string, startTime: string, endTime: string) => void,
 *   onMoveEvent: (evId: string, occ: string, day: string, startTime: string, endTime: string) => Promise<void>,
 *   onResizeEvent: (evId: string, occ: string, day: string, startTime: string, endTime: string) => Promise<void>,
 * }} callbacks
 */
export function bindGridDrag(win, callbacks) {
  /** @type {any} */
  let session = null;
  let suppressClickUntil = 0;

  function detachWindowListeners() {
    window.removeEventListener('pointermove', onWindowMove);
    window.removeEventListener('pointerup', onWindowUp);
    window.removeEventListener('pointercancel', onWindowCancel);
    window.removeEventListener('blur', onWindowBlur);
  }

  function clearGhost() {
    detachWindowListeners();
    if (session?.ghost) session.ghost.remove();
    if (session?.evEl) session.evEl.classList.remove('is-dragging');
    session = null;
  }

  function attachWindowListeners() {
    window.addEventListener('pointermove', onWindowMove);
    window.addEventListener('pointerup', onWindowUp);
    window.addEventListener('pointercancel', onWindowCancel);
    window.addEventListener('blur', onWindowBlur);
  }

  function makeGhost(col, startMin, endMin, label = '') {
    const g = document.createElement('div');
    g.className = 'calx-ghost';
    g.setAttribute('aria-hidden', 'true');
    updateGhost(g, col, startMin, endMin, label);
    col.appendChild(g);
    return g;
  }

  function updateGhost(ghost, col, startMin, endMin, label = '') {
    if (ghost.parentElement !== col) col.appendChild(ghost);
    const topPx = (startMin * HOUR_PX) / 60;
    const hPx = Math.max(((endMin - startMin) * HOUR_PX) / 60, (MIN_DURATION_MIN * HOUR_PX) / 60);
    ghost.style.top = `${topPx}px`;
    ghost.style.height = `${hPx}px`;
    const range = `${fmtMinutes(startMin)} – ${fmtMinutes(endMin)}`;
    ghost.textContent = label ? `${label} · ${range}` : range;
  }

  function onWindowMove(e) {
    if (!session || e.pointerId !== session.pointerId) return;
    const dx = Math.abs(e.clientX - session.startX);
    const dy = Math.abs(e.clientY - session.startY);
    if (!session.moved && dx < DRAG_THRESHOLD_PX && dy < DRAG_THRESHOLD_PX) return;

    if (!session.moved) {
      session.moved = true;
      if (session.evEl) session.evEl.classList.add('is-dragging');
      session.ghost = makeGhost(
        session.targetCol || session.colEl,
        session.curStart,
        session.curEnd,
        session.label || ''
      );
    }

    if (session.mode === 'create') {
      const nowMin = yToMinutes(session.colEl, e.clientY);
      const lo = Math.min(session.anchorMin, nowMin);
      const hi = Math.max(session.anchorMin, nowMin);
      session.curStart = Math.min(MAX_MIN, lo);
      session.curEnd = Math.min(DAY_END_MIN, Math.max(session.curStart + MIN_DURATION_MIN, hi));
      updateGhost(session.ghost, session.colEl, session.curStart, session.curEnd);
    } else if (session.mode === 'move') {
      const targetCol = columnAtX(session.scrollEl, e.clientX, session.colEl);
      session.targetCol = targetCol;
      session.targetDay = targetCol.dataset.calxSlot || session.day;
      const pointerMin = yToMinutes(targetCol, e.clientY);
      const nextStart = snapMinutes(
        Math.max(0, Math.min(DAY_END_MIN - session.duration, pointerMin - session.offsetMin))
      );
      session.curStart = nextStart;
      session.curEnd = Math.min(DAY_END_MIN, nextStart + session.duration);
      updateGhost(session.ghost, targetCol, session.curStart, session.curEnd, session.label);
    } else if (session.mode === 'resize') {
      const nowMin = yToMinutes(session.colEl, e.clientY);
      session.curEnd = Math.min(DAY_END_MIN, Math.max(session.origStart + MIN_DURATION_MIN, nowMin));
      updateGhost(session.ghost, session.colEl, session.origStart, session.curEnd, session.label);
    }
  }

  async function finishPointer(e, cancelled = false) {
    if (!session || e.pointerId !== session.pointerId) return;
    const s = session;
    clearGhost();
    if (cancelled || !s.moved) return;

    suppressClickUntil = Date.now() + 250;

    if (s.mode === 'create') {
      callbacks.onCreateRange(s.day, fmtMinutes(s.curStart), fmtMinutes(s.curEnd));
    } else if (s.mode === 'move') {
      const changed = s.targetDay !== s.day || s.curStart !== s.origStart || s.curEnd !== s.origEnd;
      if (changed) {
        await callbacks.onMoveEvent(s.evId, s.occ, s.targetDay, fmtMinutes(s.curStart), fmtMinutes(s.curEnd));
      }
    } else if (s.mode === 'resize') {
      if (s.curEnd !== s.origEnd) {
        await callbacks.onResizeEvent(s.evId, s.occ, s.day, fmtMinutes(s.origStart), fmtMinutes(s.curEnd));
      }
    }
  }

  function onWindowUp(e) {
    void finishPointer(e, false);
  }

  function onWindowCancel(e) {
    void finishPointer(e, true);
  }

  function onWindowBlur() {
    if (session) clearGhost();
  }

  win.addEventListener(
    'click',
    (e) => {
      if (Date.now() < suppressClickUntil) {
        e.preventDefault();
        e.stopPropagation();
      }
    },
    true
  );

  win.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return;
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;
    const scrollEl = /** @type {HTMLElement | null} */ (target.closest('[data-calx-scroll]'));
    if (!scrollEl) return;

    const resizeHandle = /** @type {HTMLElement | null} */ (target.closest('[data-calx-resize]'));
    const evEl = /** @type {HTMLElement | null} */ (target.closest('.calx-ev[data-calx-ev]'));
    const colEl = /** @type {HTMLElement | null} */ (target.closest('.calx-col[data-calx-slot]'));
    if (!colEl) return;

    if (resizeHandle && evEl) {
      const evId = evEl.dataset.calxEv || '';
      if (!evId || !callbacks.isEditable(evId)) return;
      const startMin = Number(evEl.dataset.startMin ?? minutesOf('09:00'));
      const endMin = Number(evEl.dataset.endMin ?? startMin + 60);
      const day = evEl.dataset.day || colEl.dataset.calxSlot || '';
      if (!day) return;
      e.preventDefault();
      try {
        resizeHandle.setPointerCapture?.(e.pointerId);
      } catch {
        /* pointer capture optional in synthetic tests */
      }
      session = {
        mode: 'resize',
        pointerId: e.pointerId,
        scrollEl,
        colEl,
        evEl,
        evId,
        occ: evEl.dataset.occ || '',
        day,
        startX: e.clientX,
        startY: e.clientY,
        origStart: startMin,
        origEnd: endMin,
        curStart: startMin,
        curEnd: endMin,
        moved: false,
        ghost: null,
        label: evEl.querySelector('.calx-ev-name')?.textContent?.trim() || '',
      };
      attachWindowListeners();
      return;
    }

    if (e.pointerType === 'touch') return;

    if (evEl) {
      const evId = evEl.dataset.calxEv || '';
      if (!evId || !callbacks.isEditable(evId)) return;
      const startMin = Number(evEl.dataset.startMin ?? NaN);
      const endMin = Number(evEl.dataset.endMin ?? NaN);
      const day = evEl.dataset.day || colEl.dataset.calxSlot || '';
      if (!Number.isFinite(startMin) || !Number.isFinite(endMin) || !day) return;
      const pointerMin = yToMinutes(colEl, e.clientY);
      session = {
        mode: 'move',
        pointerId: e.pointerId,
        scrollEl,
        colEl,
        targetCol: colEl,
        evEl,
        evId,
        occ: evEl.dataset.occ || '',
        day,
        targetDay: day,
        startX: e.clientX,
        startY: e.clientY,
        offsetMin: Math.max(0, pointerMin - startMin),
        duration: Math.max(MIN_DURATION_MIN, endMin - startMin),
        origStart: startMin,
        origEnd: endMin,
        curStart: startMin,
        curEnd: endMin,
        moved: false,
        ghost: null,
        label: evEl.querySelector('.calx-ev-name')?.textContent?.trim() || '',
      };
      attachWindowListeners();
      return;
    }

    if (target === colEl) {
      const day = colEl.dataset.calxSlot || '';
      if (!day) return;
      const anchorMin = yToMinutes(colEl, e.clientY);
      session = {
        mode: 'create',
        pointerId: e.pointerId,
        scrollEl,
        colEl,
        day,
        startX: e.clientX,
        startY: e.clientY,
        anchorMin,
        curStart: anchorMin,
        curEnd: Math.min(DAY_END_MIN, anchorMin + 30),
        moved: false,
        ghost: null,
      };
      attachWindowListeners();
    }
  });

  return clearGhost;
}
