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
