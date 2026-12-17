/**
 * Safe recursive-descent spreadsheet formula parser and evaluator (Wave 3: Docs app).
 * Zero eval() / zero new Function() — pure deterministic lexer + parser + cycle guard.
 *
 * Supported syntax:
 *   - Cell references: A1, $B$4, AA12
 *   - Ranges: A1:C10
 *   - Functions: SUM, AVG, AVERAGE, MIN, MAX, COUNT, COUNTA, IF, ROUND, ABS
 *   - Operators: +, -, *, /, unary +/-, =, <>, !=, <, <=, >, >=, parentheses (...)
 *   - Literals: numbers (12, 3.14) and double-quoted strings ("Yes")
 */

const MAX_RANGE_CELLS = 10000;
const MAX_DEPTH = 64;

/**
 * Converts a 0-based column index to Excel-style letters (0 -> A, 25 -> Z, 26 -> AA).
 * @param {number} idx
 * @returns {string}
 */
export function colIndexToLetter(idx) {
  let n = Math.floor(Number(idx) || 0);
  if (n < 0) return 'A';
  let out = '';
  while (n >= 0) {
    out = String.fromCharCode(65 + (n % 26)) + out;
    n = Math.floor(n / 26) - 1;
  }
  return out;
}

/**
 * Converts Excel-style column letters to a 0-based column index (A -> 0, AA -> 26).
 * @param {string} letters
 * @returns {number}
 */
export function letterToColIndex(letters) {
  const clean = String(letters || '').toUpperCase();
  if (!/^[A-Z]+$/.test(clean)) return -1;
  let result = 0;
  for (let i = 0; i < clean.length; i += 1) {
    result = result * 26 + (clean.charCodeAt(i) - 64);
  }
  return result - 1;
}

/**
 * Parses a cell reference like "B3" or "$B$3" into 0-based { row, col }, or null.
 * @param {string} ref
 * @returns {{ row: number, col: number } | null}
 */
export function parseCellRef(ref) {
  const m = /^\$?([A-Za-z]{1,3})\$?(\d+)$/.exec(String(ref || '').trim());
  if (!m) return null;
  const col = letterToColIndex(m[1]);
  const row = parseInt(m[2], 10) - 1;
  if (col < 0 || row < 0) return null;
  return { row, col };
}

class FormulaError extends Error {
  /** @param {string} code */
  constructor(code) {
    super(code);
    this.code = code;
  }
}

/**
 * @typedef {{ type: 'num' | 'str' | 'ident' | 'op' | 'lparen' | 'rparen' | 'comma' | 'colon' | 'eof', value: string }} Token
 */

/**
 * Tokenizes a formula body (after the leading '=').
 * @param {string} src
 * @returns {Token[]}
 */
function tokenize(src) {
  /** @type {Token[]} */
  const tokens = [];
  let i = 0;
  const len = src.length;

  while (i < len) {
    const ch = src[i];
    if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r') {
      i += 1;
      continue;
    }
    if ((ch >= '0' && ch <= '9') || (ch === '.' && i + 1 < len && src[i + 1] >= '0' && src[i + 1] <= '9')) {
      let start = i;
      let seenDot = false;
      while (i < len) {
        const c = src[i];
        if (c >= '0' && c <= '9') {
          i += 1;
        } else if (c === '.' && !seenDot) {
          seenDot = true;
          i += 1;
        } else {
          break;
        }
      }
      tokens.push({ type: 'num', value: src.slice(start, i) });
      continue;
    }
    if (ch === '"') {
      i += 1;
      let buf = '';
      let closed = false;
      while (i < len) {
        if (src[i] === '"') {
          if (src[i + 1] === '"') {
            buf += '"';
            i += 2;
            continue;
          }
          i += 1;
          closed = true;
          break;
        }
        buf += src[i];
        i += 1;
      }
      if (!closed) throw new FormulaError('#ERROR!');
      tokens.push({ type: 'str', value: buf });
      continue;
    }
    if ((ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') || ch === '$') {
      const start = i;
      while (i < len && /[A-Za-z0-9_$]/.test(src[i])) i += 1;
      tokens.push({ type: 'ident', value: src.slice(start, i) });
      continue;
    }
    const two = src.slice(i, i + 2);
    if (two === '<=' || two === '>=' || two === '<>' || two === '!=') {
      tokens.push({ type: 'op', value: two });
      i += 2;
      continue;
    }
    if (ch === '+' || ch === '-' || ch === '*' || ch === '/' || ch === '=' || ch === '<' || ch === '>') {
      tokens.push({ type: 'op', value: ch });
      i += 1;
      continue;
    }
    if (ch === '(') {
      tokens.push({ type: 'lparen', value: '(' });
      i += 1;
      continue;
    }
    if (ch === ')') {
      tokens.push({ type: 'rparen', value: ')' });
      i += 1;
      continue;
    }
    if (ch === ',') {
      tokens.push({ type: 'comma', value: ',' });
      i += 1;
      continue;
    }
    if (ch === ':') {
      tokens.push({ type: 'colon', value: ':' });
      i += 1;
      continue;
    }
    throw new FormulaError('#ERROR!');
  }

  tokens.push({ type: 'eof', value: '' });
  return tokens;
}

/**
 * Normalizes a numeric result to avoid IEEE-754 display dust like 0.30000000000000004.
 * @param {number} n
 * @returns {string}
 */
function cleanNumberString(n) {
  if (!Number.isFinite(n)) return '#NUM!';
  const abs = Math.abs(n);
  const clean = abs >= 9e5 || (abs > 0 && abs < 1e-6) ? Number(n.toPrecision(12)) : Math.round(n * 1e10) / 1e10;
  return String(Object.is(clean, -0) ? 0 : clean);
}

/**
 * Coerces a scalar value to a number for arithmetic, throwing #VALUE! on non-numeric strings.
 * @param {number | string} v
 * @returns {number}
 */
function toNumber(v) {
  if (typeof v === 'number') {
    if (!Number.isFinite(v)) throw new FormulaError('#NUM!');
    return v;
  }
  const s = String(v ?? '').trim();
  if (s === '') return 0;
  const n = Number(s);
  if (!Number.isFinite(n)) throw new FormulaError('#VALUE!');
  return n;
}

/**
 * Checks whether a value is truthy for IF().
 * @param {number | string} v
 * @returns {boolean}
 */
function isTruthy(v) {
  if (typeof v === 'number') return v !== 0;
  const s = String(v ?? '')
    .trim()
    .toUpperCase();
  if (!s || s === '0' || s === 'FALSE') return false;
  return true;
}

/**
 * @typedef {{ raw: string, display: string, value: number | string, isFormula: boolean, error?: string }} EvaluatedCell
 */

/**
 * Evaluates a single cell inside `rows` using a memoized cache and cycle-detection set.
 * @param {string[][]} rows
 * @param {number} rowIdx
 * @param {number} colIdx
 * @param {Map<string, EvaluatedCell>} [cache]
 * @param {Set<string>} [visiting]
 * @param {number} [depth]
 * @returns {EvaluatedCell}
 */
export function evaluateCell(rows, rowIdx, colIdx, cache = new Map(), visiting = new Set(), depth = 0) {
  const key = `${rowIdx}:${colIdx}`;
  const cached = cache.get(key);
  if (cached) return cached;

  const raw = rows[rowIdx]?.[colIdx] !== undefined ? String(rows[rowIdx][colIdx]) : '';
  const trimmed = raw.trim();

  if (!trimmed.startsWith('=')) {
    let val = /** @type {number | string} */ (raw);
    if (trimmed !== '' && /^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(trimmed)) {
      const parsed = Number(trimmed);
      if (Number.isFinite(parsed)) val = parsed;
    }
    const res = { raw, display: raw, value: val, isFormula: false };
    cache.set(key, res);
    return res;
  }

  if (visiting.has(key)) {
    return { raw, display: '#CYCLE!', value: '#CYCLE!', isFormula: true, error: '#CYCLE!' };
  }
  if (depth > MAX_DEPTH) {
    return { raw, display: '#CYCLE!', value: '#CYCLE!', isFormula: true, error: '#CYCLE!' };
  }

  visiting.add(key);
  try {
    const expr = trimmed.slice(1).trim();
    if (!expr) {
      const emptyRes = { raw, display: '', value: '', isFormula: true };
      cache.set(key, emptyRes);
      return emptyRes;
    }
    const tokens = tokenize(expr);
    let pos = 0;
    let exprDepth = 0;

    const peek = () => tokens[pos];
    const consume = () => tokens[pos++];

    const skipArg = () => {
      let parens = 0;
      while (peek().type !== 'eof') {
        const t = peek();
        if (t.type === 'lparen') {
          parens += 1;
          consume();
        } else if (t.type === 'rparen') {
          if (parens === 0) break;
          parens -= 1;
          consume();
        } else if (t.type === 'comma' && parens === 0) {
          break;
        } else {
          consume();
        }
      }
    };

    /** @param {string} refStr */
    const readCellValue = (refStr) => {
      const coord = parseCellRef(refStr);
      if (!coord) throw new FormulaError('#NAME?');
      const target = evaluateCell(rows, coord.row, coord.col, cache, visiting, depth + 1);
      if (target.error) throw new FormulaError(target.error);
      return target.value;
    };

    /** @param {string} startRef @param {string} endRef */
    const readRangeValues = (startRef, endRef) => {
      const a = parseCellRef(startRef);
      const b = parseCellRef(endRef);
      if (!a || !b) throw new FormulaError('#REF!');
      const r0 = Math.min(a.row, b.row);
      const r1 = Math.max(a.row, b.row);
      const c0 = Math.min(a.col, b.col);
      const c1 = Math.max(a.col, b.col);
      if ((r1 - r0 + 1) * (c1 - c0 + 1) > MAX_RANGE_CELLS) throw new FormulaError('#RANGE!');
      /** @type {Array<number | string>} */
      const vals = [];
      for (let r = r0; r <= r1; r += 1) {
        for (let c = c0; c <= c1; c += 1) {
          const target = evaluateCell(rows, r, c, cache, visiting, depth + 1);
          if (target.error) throw new FormulaError(target.error);
          vals.push(target.value);
        }
      }
      return vals;
    };

    /** @returns {Array<number | string>} */
    const parseArgValues = () => {
      if (peek().type === 'ident' && tokens[pos + 1]?.type === 'colon' && tokens[pos + 2]?.type === 'ident') {
        const start = consume().value;
        consume(); // ':'
        const end = consume().value;
        return readRangeValues(start, end);
      }
      return [parseComparison()];
    };

    /** @param {string} fnName */
    const parseFunctionCall = (fnName) => {
      const upper = fnName.toUpperCase();
      consume(); // '('

      if (upper === 'IF') {
        if (peek().type === 'rparen') throw new FormulaError('#VALUE!');
        const cond = parseComparison();
        if (peek().type !== 'comma') throw new FormulaError('#VALUE!');
        consume(); // ','
        if (isTruthy(cond)) {
          const thenVal = parseComparison();
          if (peek().type === 'comma') {
            consume();
            skipArg();
          }
          if (peek().type !== 'rparen') throw new FormulaError('#VALUE!');
          consume(); // ')'
          return thenVal;
        }
        skipArg();
        /** @type {number | string} */
        let elseVal = 0;
        if (peek().type === 'comma') {
          consume();
          elseVal = parseComparison();
        }
        if (peek().type !== 'rparen') throw new FormulaError('#VALUE!');
        consume(); // ')'
        return elseVal;
      }

      /** @type {Array<Array<number | string>>} */
      const argGroups = [];
      if (peek().type !== 'rparen') {
        argGroups.push(parseArgValues());
        while (peek().type === 'comma') {
          consume();
          argGroups.push(parseArgValues());
        }
      }
      if (peek().type !== 'rparen') throw new FormulaError('#ERROR!');
      consume(); // ')'

      const flat = argGroups.flat();
      /** @type {number[]} */
      const nums = [];
      for (const v of flat) {
        if (typeof v === 'number' && Number.isFinite(v)) {
          nums.push(v);
        } else if (typeof v === 'string' && v.trim() !== '' && /^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(v.trim())) {
          const parsed = Number(v.trim());
          if (Number.isFinite(parsed)) nums.push(parsed);
        }
      }

      if (upper === 'SUM') {
        return nums.reduce((acc, n) => acc + n, 0);
      }
      if (upper === 'AVG' || upper === 'AVERAGE') {
        if (!nums.length) throw new FormulaError('#DIV/0!');
        return nums.reduce((acc, n) => acc + n, 0) / nums.length;
      }
      if (upper === 'MIN') {
        if (!nums.length) return 0;
        return Math.min(...nums);
      }
      if (upper === 'MAX') {
        if (!nums.length) return 0;
        return Math.max(...nums);
      }
      if (upper === 'COUNT') {
        return nums.length;
      }
      if (upper === 'COUNTA') {
        return flat.filter((v) => String(v ?? '').trim() !== '').length;
      }
      if (upper === 'ABS') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        return Math.abs(toNumber(argGroups[0][0] ?? 0));
      }
      if (upper === 'ROUND') {
        if (argGroups.length < 1 || argGroups.length > 2) throw new FormulaError('#VALUE!');
        const val = toNumber(argGroups[0][0] ?? 0);
        const digits = argGroups[1] ? Math.max(0, Math.min(10, Math.trunc(toNumber(argGroups[1][0] ?? 0)))) : 0;
        const factor = 10 ** digits;
        return Math.round(val * factor) / factor;
      }
      throw new FormulaError('#NAME?');
    };

    /** @returns {number | string} */
    const parsePrimary = () => {
      exprDepth += 1;
      if (exprDepth > MAX_DEPTH) throw new FormulaError('#ERROR!');
      try {
        return parsePrimaryInner();
      } finally {
        exprDepth -= 1;
      }
    };

    /** @returns {number | string} */
    const parsePrimaryInner = () => {
      const tok = peek();
      if (tok.type === 'num') {
        consume();
        return Number(tok.value);
      }
      if (tok.type === 'str') {
        consume();
        return tok.value;
      }
      if (tok.type === 'lparen') {
        consume();
        const inner = parseComparison();
        if (peek().type !== 'rparen') throw new FormulaError('#ERROR!');
        consume();
        return inner;
      }
      if (tok.type === 'ident') {
        consume();
        if (peek().type === 'lparen') {
          return parseFunctionCall(tok.value);
        }
        const upper = tok.value.toUpperCase();
        if (upper === 'TRUE') return 1;
        if (upper === 'FALSE') return 0;
        return readCellValue(tok.value);
      }
      throw new FormulaError('#ERROR!');
    };

    /** @returns {number | string} */
    const parseUnary = () => {
      exprDepth += 1;
      if (exprDepth > MAX_DEPTH) throw new FormulaError('#ERROR!');
      try {
        const tok = peek();
        if (tok.type === 'op' && tok.value === '+') {
          consume();
          return toNumber(parseUnary());
        }
        if (tok.type === 'op' && tok.value === '-') {
          consume();
          return -toNumber(parseUnary());
        }
        return parsePrimary();
      } finally {
        exprDepth -= 1;
      }
    };

    /** @returns {number | string} */
    const parseMulDiv = () => {
      let left = parseUnary();
      while (peek().type === 'op' && (peek().value === '*' || peek().value === '/')) {
        const op = consume().value;
        const right = parseUnary();
        const a = toNumber(left);
        const b = toNumber(right);
        if (op === '*') {
          left = a * b;
        } else {
          if (b === 0) throw new FormulaError('#DIV/0!');
          left = a / b;
        }
      }
      return left;
    };

    /** @returns {number | string} */
    const parseAddSub = () => {
      let left = parseMulDiv();
      while (peek().type === 'op' && (peek().value === '+' || peek().value === '-')) {
        const op = consume().value;
        const right = parseMulDiv();
        const a = toNumber(left);
        const b = toNumber(right);
        left = op === '+' ? a + b : a - b;
      }
      return left;
    };

    /** @returns {number | string} */
    const parseComparison = () => {
      let left = parseAddSub();
      while (
        peek().type === 'op' &&
        (peek().value === '=' ||
          peek().value === '<>' ||
          peek().value === '!=' ||
          peek().value === '<' ||
          peek().value === '<=' ||
          peek().value === '>' ||
          peek().value === '>=')
      ) {
        const op = consume().value;
        const right = parseAddSub();
        const bothNum =
          (typeof left === 'number' ||
            (typeof left === 'string' && left.trim() !== '' && Number.isFinite(Number(left)))) &&
          (typeof right === 'number' ||
            (typeof right === 'string' && right.trim() !== '' && Number.isFinite(Number(right))));
        const l = bothNum ? Number(left) : String(left ?? '');
        const r = bothNum ? Number(right) : String(right ?? '');
        let ok = false;
        if (op === '=') ok = l === r;
        else if (op === '<>' || op === '!=') ok = l !== r;
        else if (op === '<') ok = l < r;
        else if (op === '<=') ok = l <= r;
        else if (op === '>') ok = l > r;
        else if (op === '>=') ok = l >= r;
        left = ok ? 1 : 0;
      }
      return left;
    };

    const value = parseComparison();
    if (peek().type !== 'eof') throw new FormulaError('#ERROR!');
    const display = typeof value === 'number' ? cleanNumberString(value) : String(value ?? '');
    const res = { raw, display, value, isFormula: true };
    cache.set(key, res);
    return res;
  } catch (err) {
    const code = err instanceof FormulaError ? err.code : '#ERROR!';
    const errRes = { raw, display: code, value: code, isFormula: true, error: code };
    cache.set(key, errRes);
    return errRes;
  } finally {
    visiting.delete(key);
  }
}

/**
 * Evaluates all cells in a 2D spreadsheet grid.
 * @param {string[][]} rows
 * @returns {EvaluatedCell[][]}
 */
export function evaluateSheet(rows) {
  const safeRows = Array.isArray(rows) ? rows : [];
  const cache = new Map();
  return safeRows.map((row, r) =>
    (Array.isArray(row) ? row : []).map((_cell, c) => evaluateCell(safeRows, r, c, cache))
  );
}
