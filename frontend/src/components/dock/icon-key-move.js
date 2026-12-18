// Keyboard-driven desktop icon repositioning ("Move" menu item, OS10-UI-16), loaded lazily on demand.

export function moveIconWithKeys(el, id, { standsAt, maxSpot, settleIcon, ORIGIN_X, ORIGIN_Y, PITCH_X, PITCH_Y }) {
  const from = standsAt(el);
  el.classList.add('dragging');
  if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '0');
  el.focus();
  const steps = {
    ArrowLeft: [-PITCH_X, 0],
    ArrowRight: [PITCH_X, 0],
    ArrowUp: [0, -PITCH_Y],
    ArrowDown: [0, PITCH_Y],
  };
  const done = () => {
    el.classList.remove('dragging');
    el.removeEventListener('keydown', onKey, true);
    el.removeEventListener('blur', onBlur);
  };
  const onBlur = () => {
    el.style.left = `${from.left}px`;
    el.style.top = `${from.top}px`;
    done();
  };
  const onKey = (e) => {
    const step = steps[e.key];
    if (step) {
      const at = standsAt(el);
      const max = maxSpot(el);
      el.style.left = `${Math.max(ORIGIN_X, Math.min(max.left, at.left + step[0]))}px`;
      el.style.top = `${Math.max(ORIGIN_Y, Math.min(max.top, at.top + step[1]))}px`;
    } else if (e.key === 'Enter' || e.key === ' ') {
      done();
      settleIcon(el, id);
    } else if (e.key === 'Escape') {
      onBlur();
    } else {
      if (e.key === 'Tab') onBlur();
      return;
    }
    e.preventDefault();
    e.stopPropagation();
  };
  el.addEventListener('keydown', onKey, true);
  el.addEventListener('blur', onBlur);
}

export function sortDesktopIconsByName({ icons, maxH, colLeft, rowTop, ICON_H, savedPositions, persist, onDone }) {
  const items = icons.map(({ id, el }) => {
    const nameEl = el.querySelector('.icon-text');
    const name = (nameEl ? nameEl.innerText || nameEl.textContent : '') || id;
    return { id, el, name: String(name || '').trim() };
  });
  const rank = { 'management-desktop-icon': 0, 'containers-desktop-icon': 1, 'vm-desktop-icon': 2 };
  items.sort((a, b) => {
    const ra = rank[a.id] ?? 3;
    const rb = rank[b.id] ?? 3;
    return ra !== rb ? ra - rb : a.name.localeCompare(b.name);
  });
  let col = 0;
  let row = 0;
  items.forEach((item) => {
    if (row > 0 && rowTop(row) + ICON_H > maxH) {
      col += 1;
      row = 0;
    }
    const left = colLeft(col);
    const top = rowTop(row);
    item.el.style.left = `${left}px`;
    item.el.style.top = `${top}px`;
    savedPositions[item.id] = { left, top };
    row += 1;
  });
  persist();
  onDone();
}
