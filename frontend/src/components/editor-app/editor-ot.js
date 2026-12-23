/**
 * Text operations for editing together (later-editor), the same as the server's (backend/services/editor_rooms.py).
 *
 * An operation is a list of steps over the text: a positive number keeps that many characters, a negative
 * number deletes that many, a string inserts itself. Lengths count UTF-16 code units, as strings do here.
 */

/** @typedef {Array<number | string>} TextOp */

/**
 * Adds a step, joining it with the last one of the same kind; an insert goes before a delete.
 * @param {TextOp} out
 * @param {number | string} step
 */
export function push(out, step) {
  if (step === 0 || step === '') return;
  if (!out.length) {
    out.push(step);
    return;
  }
  const last = out[out.length - 1];
  if (typeof step === 'string') {
    if (typeof last === 'string') out[out.length - 1] = last + step;
    else if (last < 0) {
      const before = out[out.length - 2];
      if (typeof before === 'string') out[out.length - 2] = before + step;
      else out.splice(out.length - 1, 0, step);
    } else out.push(step);
  } else if (typeof last === 'number' && last > 0 === step > 0) out[out.length - 1] = last + step;
  else out.push(step);
}

/** @param {TextOp} op @returns {[number, number]} (length it applies to, length it leaves) */
export function lengths(op) {
  let base = 0;
  let after = 0;
  for (const step of op) {
    if (typeof step === 'string') after += step.length;
    else if (step > 0) {
      base += step;
      after += step;
    } else base -= step;
  }
  return [base, after];
}

/** @param {string} text @param {TextOp} op */
export function apply(text, op) {
  let out = '';
  let pos = 0;
  for (const step of op) {
    if (typeof step === 'string') out += step;
    else if (step > 0) {
      if (pos + step > text.length) throw new Error('keeps past the end');
      out += text.slice(pos, pos + step);
      pos += step;
    } else pos -= step;
  }
  if (pos !== text.length) throw new Error('does not cover the text');
  return out;
}

/**
 * Two operations on one text: [a', b'] where b' applies after a and a' after b. Where both insert at one place,
 * a's text comes first (the server puts the incoming edit first too).
 * @param {TextOp} a @param {TextOp} b @returns {[TextOp, TextOp]}
 */
export function transform(a, b) {
  /** @type {TextOp} */ const a2 = [];
  /** @type {TextOp} */ const b2 = [];
  let i = 0;
  let j = 0;
  let x = a[i++];
  let y = b[j++];
  while (x !== undefined || y !== undefined) {
    if (typeof x === 'string') {
      push(a2, x);
      push(b2, x.length);
      x = a[i++];
      continue;
    }
    if (typeof y === 'string') {
      push(a2, y.length);
      push(b2, y);
      y = b[j++];
      continue;
    }
    if (x === undefined || y === undefined) throw new Error('operations of different lengths');
    const n = Math.min(Math.abs(x), Math.abs(y));
    if (x > 0 && y > 0) {
      push(a2, n);
      push(b2, n);
    } else if (x < 0 && y > 0) push(a2, -n);
    else if (x > 0 && y < 0) push(b2, -n);
    x = Math.abs(x) > n ? (x > 0 ? x - n : x + n) : a[i++];
    y = Math.abs(y) > n ? (y > 0 ? y - n : y + n) : b[j++];
  }
  return [a2, b2];
}

/**
 * One operation that does what a and then b do.
 * @param {TextOp} a @param {TextOp} b @returns {TextOp}
 */
export function compose(a, b) {
  /** @type {TextOp} */ const out = [];
  let i = 0;
  let j = 0;
  let x = a[i++];
  let y = b[j++];
  while (x !== undefined || y !== undefined) {
    if (typeof x === 'number' && x < 0) {
      push(out, x);
      x = a[i++];
      continue;
    }
    if (typeof y === 'string') {
      push(out, y);
      y = b[j++];
      continue;
    }
    if (x === undefined || y === undefined) throw new Error('operations do not follow each other');
    if (typeof x === 'string') {
      if (y < 0) {
        const n = Math.min(x.length, -y);
        x = x.length > n ? x.slice(n) : a[i++];
        y = -y > n ? y + n : b[j++];
      } else {
        const n = Math.min(x.length, y);
        push(out, x.slice(0, n));
        x = x.length > n ? x.slice(n) : a[i++];
        y = y > n ? y - n : b[j++];
      }
      continue;
    }
    const n = Math.min(x, Math.abs(y));
    push(out, y > 0 ? n : -n);
    x = x > n ? x - n : a[i++];
    y = Math.abs(y) > n ? (y > 0 ? y - n : y + n) : b[j++];
  }
  return out;
}

/** Where a position in the text before op ends up after it (an insert at the position pushes it on). */
export function moveIndex(/** @type {TextOp} */ op, /** @type {number} */ index) {
  let left = index;
  let moved = index;
  for (const step of op) {
    if (typeof step === 'string') moved += step.length;
    else if (step > 0) left -= step;
    else {
      moved -= Math.min(left, -step);
      left += step;
    }
    if (left < 0) break;
  }
  return moved;
}

const isHigh = (/** @type {string} */ s, /** @type {number} */ i) => {
  const c = s.charCodeAt(i);
  return c >= 0xd800 && c <= 0xdbff;
};
const isLow = (/** @type {string} */ s, /** @type {number} */ i) => {
  const c = s.charCodeAt(i);
  return c >= 0xdc00 && c <= 0xdfff;
};

/**
 * The operation that turns one text into another: one changed stretch between the same start and end (what
 * a keystroke, a paste or a replace in a text box does). It never splits a character made of two units.
 * @param {string} before @param {string} after @returns {TextOp}
 */
export function diffOp(before, after) {
  const max = Math.min(before.length, after.length);
  let start = 0;
  while (start < max && before.charCodeAt(start) === after.charCodeAt(start)) start += 1;
  if (start > 0 && isHigh(before, start - 1)) start -= 1;
  let end = 0;
  while (end < max - start && before.charCodeAt(before.length - 1 - end) === after.charCodeAt(after.length - 1 - end)) {
    end += 1;
  }
  if (end > 0 && isLow(before, before.length - end)) end -= 1;
  /** @type {TextOp} */ const op = [];
  push(op, start);
  push(op, after.slice(start, after.length - end));
  push(op, -(before.length - start - end));
  push(op, end);
  return op;
}
