/**
 * Safe recursive-descent spreadsheet formula parser and evaluator (Wave 3: Docs app).
 * Zero eval() / zero new Function() — pure deterministic lexer + parser + cycle guard.
 *
 * Supported syntax:
 *   - Cell references: A1, $B$4, AA12, Sheet2!A1, 'My Sheet'!B2
 *   - Ranges: A1:C10, Sheet2!B2:B10, 'My Sheet'!A1:C5
 *   - Functions: SUM, AVG, AVERAGE, MEDIAN, MIN, MAX, COUNT, COUNTA, SUMIF, COUNTIF,
 *                IF, IFERROR, AND, OR, NOT, CONCAT, CONCATENATE,
 *                VLOOKUP, XLOOKUP, INDEX, MATCH, TODAY, NOW, PMT,
 *                LEN, UPPER, LOWER, TRIM, LEFT, RIGHT,
 *                ROUND, ROUNDUP, ROUNDDOWN, ABS, INT, MOD, SQRT, POWER
 *   - Operators: +, -, *, /, unary +/-, & (concat), =, <>, !=, <, <=, >, >=, parentheses (...)
 *   - Literals: numbers (12, 3.14) and double-quoted strings ("Yes")
 */

import { t } from '../../i18n.js';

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
 * @typedef {{ type: 'num' | 'str' | 'qstr' | 'ident' | 'op' | 'lparen' | 'rparen' | 'comma' | 'colon' | 'bang' | 'eof', value: string }} Token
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
      const start = i;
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
    if (ch === "'") {
      i += 1;
      let buf = '';
      let closed = false;
      while (i < len) {
        if (src[i] === "'") {
          if (src[i + 1] === "'") {
            buf += "'";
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
      tokens.push({ type: 'qstr', value: buf });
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
    if (
      ch === '+' ||
      ch === '-' ||
      ch === '*' ||
      ch === '/' ||
      ch === '^' ||
      ch === '=' ||
      ch === '<' ||
      ch === '>' ||
      ch === '&'
    ) {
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
    if (ch === '!') {
      tokens.push({ type: 'bang', value: '!' });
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
 * Tries to parse a value as a finite number, returning null if non-numeric.
 * @param {number | string} v
 * @returns {number | null}
 */
function tryNumber(v) {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  const s = String(v ?? '').trim();
  if (s === '' || !/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

/**
 * Checks whether a value is truthy for IF()/AND()/OR()/NOT().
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
 * Matches a cell value against SUMIF/COUNTIF criteria (supports >, >=, <, <=, <>, !=, = or exact match).
 * @param {number | string} cellVal
 * @param {number | string} criteria
 * @returns {boolean}
 */
function matchesCriteria(cellVal, criteria) {
  if (typeof criteria === 'number') {
    const n = tryNumber(cellVal);
    return n !== null && n === criteria;
  }
  const raw = String(criteria ?? '').trim();
  const opMatch = /^(<=|>=|<>|!=|=|<|>)(.*)$/.exec(raw);
  if (opMatch) {
    const op = opMatch[1];
    const rhsRaw = opMatch[2].trim();
    const rhsNum = tryNumber(rhsRaw);
    const lhsNum = tryNumber(cellVal);
    if (rhsNum !== null) {
      if (lhsNum === null) return op === '<>' || op === '!=';
      if (op === '=') return lhsNum === rhsNum;
      if (op === '<>' || op === '!=') return lhsNum !== rhsNum;
      if (op === '<') return lhsNum < rhsNum;
      if (op === '<=') return lhsNum <= rhsNum;
      if (op === '>') return lhsNum > rhsNum;
      if (op === '>=') return lhsNum >= rhsNum;
    }
    const lhsStr = String(cellVal ?? '').toLowerCase();
    const rhsStr = rhsRaw.toLowerCase();
    if (op === '=') return lhsStr === rhsStr;
    if (op === '<>' || op === '!=') return lhsStr !== rhsStr;
    if (op === '<') return lhsStr < rhsStr;
    if (op === '<=') return lhsStr <= rhsStr;
    if (op === '>') return lhsStr > rhsStr;
    if (op === '>=') return lhsStr >= rhsStr;
    return false;
  }
  const critNum = tryNumber(raw);
  const cellNum = tryNumber(cellVal);
  if (critNum !== null && cellNum !== null) return cellNum === critNum;
  return (
    String(cellVal ?? '')
      .trim()
      .toLowerCase() === raw.toLowerCase()
  );
}

/**
 * @typedef {{ name: string, signature: string, description: string }} FormulaCatalogEntry
 * @type {readonly FormulaCatalogEntry[]}
 */
export const FORMULA_CATALOG = [
  {
    name: 'SUM',
    signature: 'SUM(range, ...)',
    get description() {
      return t('docapp.fn_sum', 'Adds all numbers in the selected cells or ranges.');
    },
  },
  {
    name: 'AVERAGE',
    signature: 'AVERAGE(range, ...)',
    get description() {
      return t('docapp.fn_average', 'Returns the arithmetic mean of numeric values.');
    },
  },
  {
    name: 'MEDIAN',
    signature: 'MEDIAN(range, ...)',
    get description() {
      return t('docapp.fn_median', 'Returns the middle numeric value in a dataset.');
    },
  },
  {
    name: 'MIN',
    signature: 'MIN(range, ...)',
    get description() {
      return t('docapp.fn_min', 'Returns the smallest number in the arguments.');
    },
  },
  {
    name: 'MAX',
    signature: 'MAX(range, ...)',
    get description() {
      return t('docapp.fn_max', 'Returns the largest number in the arguments.');
    },
  },
  {
    name: 'COUNT',
    signature: 'COUNT(range, ...)',
    get description() {
      return t('docapp.fn_count', 'Counts cells containing numeric values.');
    },
  },
  {
    name: 'COUNTA',
    signature: 'COUNTA(range, ...)',
    get description() {
      return t('docapp.fn_counta', 'Counts non-empty cells.');
    },
  },
  {
    name: 'SUMIF',
    signature: 'SUMIF(range, criteria, [sum_range])',
    get description() {
      return t('docapp.fn_sumif', 'Sums cells matching a condition.');
    },
  },
  {
    name: 'COUNTIF',
    signature: 'COUNTIF(range, criteria)',
    get description() {
      return t('docapp.fn_countif', 'Counts cells matching a condition.');
    },
  },
  {
    name: 'IF',
    signature: 'IF(condition, value_if_true, [value_if_false])',
    get description() {
      return t('docapp.fn_if', 'Returns one value if true and another if false.');
    },
  },
  {
    name: 'IFERROR',
    signature: 'IFERROR(value, fallback)',
    get description() {
      return t('docapp.fn_iferror', 'Returns fallback when an expression evaluates to an error.');
    },
  },
  {
    name: 'VLOOKUP',
    signature: 'VLOOKUP(lookup, table, col_index, [approx])',
    get description() {
      return t('docapp.fn_vlookup', 'Looks up a value in the first column and returns a value in the same row.');
    },
  },
  {
    name: 'XLOOKUP',
    signature: 'XLOOKUP(lookup, lookup_range, return_range, [if_not_found], [match_mode], [search_mode])',
    get description() {
      return t('docapp.fn_xlookup', 'Searches a range and returns the matching item from another range.');
    },
  },
  {
    name: 'INDEX',
    signature: 'INDEX(range, row_num, [col_num])',
    get description() {
      return t('docapp.fn_index', 'Returns the value at a given row and column in a range.');
    },
  },
  {
    name: 'MATCH',
    signature: 'MATCH(lookup, lookup_range, [match_type])',
    get description() {
      return t('docapp.fn_match', 'Returns the 1-based position of a matching value in a 1D range.');
    },
  },
  {
    name: 'TODAY',
    signature: 'TODAY()',
    get description() {
      return t('docapp.fn_today', 'Returns today\u2019s date (YYYY-MM-DD).');
    },
  },
  {
    name: 'NOW',
    signature: 'NOW()',
    get description() {
      return t('docapp.fn_now', 'Returns the current date and time (YYYY-MM-DD HH:MM).');
    },
  },
  {
    name: 'PMT',
    signature: 'PMT(rate, nper, pv, [fv], [type])',
    get description() {
      return t('docapp.fn_pmt', 'Calculates the periodic payment for a constant-rate loan.');
    },
  },
  {
    name: 'AND',
    signature: 'AND(cond1, cond2, ...)',
    get description() {
      return t('docapp.fn_and', 'Returns 1 if all conditions are true, otherwise 0.');
    },
  },
  {
    name: 'OR',
    signature: 'OR(cond1, cond2, ...)',
    get description() {
      return t('docapp.fn_or', 'Returns 1 if any condition is true, otherwise 0.');
    },
  },
  {
    name: 'NOT',
    signature: 'NOT(condition)',
    get description() {
      return t('docapp.fn_not', 'Inverts a boolean condition.');
    },
  },
  {
    name: 'CONCAT',
    signature: 'CONCAT(value1, value2, ...)',
    get description() {
      return t('docapp.fn_concat', 'Joins text or cell values together.');
    },
  },
  {
    name: 'LEN',
    signature: 'LEN(text)',
    get description() {
      return t('docapp.fn_len', 'Returns the character length of a string.');
    },
  },
  {
    name: 'UPPER',
    signature: 'UPPER(text)',
    get description() {
      return t('docapp.fn_upper', 'Converts text to uppercase.');
    },
  },
  {
    name: 'LOWER',
    signature: 'LOWER(text)',
    get description() {
      return t('docapp.fn_lower', 'Converts text to lowercase.');
    },
  },
  {
    name: 'TRIM',
    signature: 'TRIM(text)',
    get description() {
      return t('docapp.fn_trim', 'Removes leading, trailing, and repeated spaces.');
    },
  },
  {
    name: 'LEFT',
    signature: 'LEFT(text, [num_chars])',
    get description() {
      return t('docapp.fn_left', 'Returns the leftmost characters of text.');
    },
  },
  {
    name: 'RIGHT',
    signature: 'RIGHT(text, [num_chars])',
    get description() {
      return t('docapp.fn_right', 'Returns the rightmost characters of text.');
    },
  },
  {
    name: 'ROUND',
    signature: 'ROUND(number, [digits])',
    get description() {
      return t('docapp.fn_round', 'Rounds a number to a specified number of decimals.');
    },
  },
  {
    name: 'ROUNDUP',
    signature: 'ROUNDUP(number, [digits])',
    get description() {
      return t('docapp.fn_roundup', 'Rounds a number away from zero.');
    },
  },
  {
    name: 'ROUNDDOWN',
    signature: 'ROUNDDOWN(number, [digits])',
    get description() {
      return t('docapp.fn_rounddown', 'Rounds a number toward zero.');
    },
  },
  {
    name: 'ABS',
    signature: 'ABS(number)',
    get description() {
      return t('docapp.fn_abs', 'Returns the absolute value of a number.');
    },
  },
  {
    name: 'INT',
    signature: 'INT(number)',
    get description() {
      return t('docapp.fn_int', 'Rounds a number down to the nearest integer.');
    },
  },
  {
    name: 'MOD',
    signature: 'MOD(dividend, divisor)',
    get description() {
      return t('docapp.fn_mod', 'Returns the remainder after division.');
    },
  },
  {
    name: 'SQRT',
    signature: 'SQRT(number)',
    get description() {
      return t('docapp.fn_sqrt', 'Returns the square root of a non-negative number.');
    },
  },
  {
    name: 'POWER',
    signature: 'POWER(base, exponent)',
    get description() {
      return t('docapp.fn_power', 'Raises a number to a power.');
    },
  },
];

/**
 * Finds formula function autocomplete matches for the token before `cursorPos`.
 * @param {string} rawValue
 * @param {number} [cursorPos]
 * @returns {{ prefix: string, replaceStart: number, replaceEnd: number, items: FormulaCatalogEntry[] } | null}
 */
export function matchFormulaCompletions(rawValue, cursorPos) {
  const val = String(rawValue ?? '');
  if (!val.trimStart().startsWith('=')) return null;
  const pos = Math.max(0, Math.min(val.length, cursorPos === undefined ? val.length : Math.floor(cursorPos)));
  const before = val.slice(0, pos);
  const eqIdx = before.indexOf('=');
  if (eqIdx === -1) return null;
  // Don't suggest inside an unclosed double-quoted string
  const quoteCount = (before.match(/"/g) || []).length;
  if (quoteCount % 2 === 1) return null;
  const tail = before.slice(eqIdx + 1);
  // Match trailing function-name prefix after =, (, comma, space, or operator
  const m = /(?:^|[(\s,+\-*/&=<>!])([A-Za-z]*)$/.exec(tail);
  if (!m) return null;
  const prefix = m[1].toUpperCase();
  const replaceStart = pos - m[1].length;
  // Only show default top functions immediately after '=', not right after '(' or ','
  if (!prefix && tail.trim() !== '') return null;
  // If user is typing a cell ref like A1 or already closed with '(', don't suggest
  if (val[pos] === '(') return null;
  const items = prefix ? FORMULA_CATALOG.filter((f) => f.name.startsWith(prefix)) : FORMULA_CATALOG.slice(0, 10);
  if (!items.length) return null;
  return { prefix, replaceStart, replaceEnd: pos, items: items.slice(0, 10) };
}

/** Deterministic O(N*M) glob matcher (* any seq, ? any char, ~ escapes; case-insensitive, zero RegExp). */
function wildcardMatch(candidate, pattern) {
  const s = String(candidate ?? '').toLowerCase();
  const rawPat = String(pattern ?? '').toLowerCase();
  /** @type {Array<{ type: 'star' | 'q' | 'lit', ch?: string }>} */
  const tokens = [];
  for (let i = 0; i < rawPat.length; i += 1) {
    const ch = rawPat[i];
    if (ch === '~' && i + 1 < rawPat.length) {
      tokens.push({ type: 'lit', ch: rawPat[i + 1] });
      i += 1;
    } else if (ch === '*') {
      if (!tokens.length || tokens[tokens.length - 1].type !== 'star') tokens.push({ type: 'star' });
    } else if (ch === '?') {
      tokens.push({ type: 'q' });
    } else {
      tokens.push({ type: 'lit', ch });
    }
  }
  let si = 0;
  let pi = 0;
  let starPi = -1;
  let starSi = 0;
  while (si < s.length) {
    const tok = tokens[pi];
    if (tok && (tok.type === 'q' || (tok.type === 'lit' && tok.ch === s[si]))) {
      si += 1;
      pi += 1;
    } else if (tok && tok.type === 'star') {
      starPi = pi;
      starSi = si;
      pi += 1;
    } else if (starPi !== -1) {
      pi = starPi + 1;
      starSi += 1;
      si = starSi;
    } else {
      return false;
    }
  }
  while (pi < tokens.length && tokens[pi].type === 'star') pi += 1;
  return pi === tokens.length;
}

function lookupEqual(a, b, allowWildcard = false) {
  if (allowWildcard && typeof b === 'string' && /[*?~]/.test(b)) {
    return wildcardMatch(a, b);
  }
  const an = tryNumber(a);
  const bn = tryNumber(b);
  if (an !== null && bn !== null) return an === bn;
  return String(a ?? '').toLowerCase() === String(b ?? '').toLowerCase();
}

/** Compares two lookup values of compatible type, returning -1, 0, 1, or null if incompatible. */
function lookupCompare(a, b) {
  const an = tryNumber(a);
  const bn = tryNumber(b);
  if (an !== null && bn !== null) return an < bn ? -1 : an > bn ? 1 : 0;
  if (an !== null || bn !== null) return null;
  const as = String(a ?? '').toLowerCase();
  const bs = String(b ?? '').toLowerCase();
  return as < bs ? -1 : as > bs ? 1 : 0;
}

/**
 * @typedef {{ raw: string, display: string, value: number | string, isFormula: boolean, error?: string }} EvaluatedCell
 * @typedef {{
 *   sheetKey?: string,
 *   sheetLookup?: (sheetName: string) => { key: string, rows: string[][] } | null,
 *   now?: Date | number,
 * }} FormulaOptions
 */

/**
 * Evaluates a single cell inside `rows` using a memoized cache and cycle-detection set.
 * @param {string[][]} rows
 * @param {number} rowIdx
 * @param {number} colIdx
 * @param {Map<string, EvaluatedCell>} [cache]
 * @param {Set<string>} [visiting]
 * @param {number} [depth]
 * @param {FormulaOptions | null} [options]
 * @returns {EvaluatedCell}
 */
export function evaluateCell(rows, rowIdx, colIdx, cache = new Map(), visiting = new Set(), depth = 0, options = null) {
  const sheetKey = options?.sheetKey ?? '';
  const key = `${sheetKey}:${rowIdx}:${colIdx}`;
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

    /**
     * Resolves a sheet name to `{ rows, options }` for evaluation.
     * @param {string | null} sheetName
     */
    const resolveTargetSheet = (sheetName) => {
      if (sheetName === null) {
        return { targetRows: rows, targetOpts: options };
      }
      if (!options?.sheetLookup) throw new FormulaError('#REF!');
      const found = options.sheetLookup(sheetName);
      if (!found || !Array.isArray(found.rows)) throw new FormulaError('#REF!');
      return {
        targetRows: found.rows,
        targetOpts: { sheetKey: found.key, sheetLookup: options.sheetLookup },
      };
    };

    /** @param {string} refStr @param {string | null} [sheetName] */
    const readCellValue = (refStr, sheetName = null) => {
      const coord = parseCellRef(refStr);
      if (!coord) throw new FormulaError(sheetName !== null ? '#REF!' : '#NAME?');
      const { targetRows, targetOpts } = resolveTargetSheet(sheetName);
      const target = evaluateCell(targetRows, coord.row, coord.col, cache, visiting, depth + 1, targetOpts);
      if (target.error) throw new FormulaError(target.error);
      return target.value;
    };

    /** @param {string} startRef @param {string} endRef @param {string | null} [sheetName] */
    const readRangeMatrix = (startRef, endRef, sheetName = null) => {
      const a = parseCellRef(startRef);
      const b = parseCellRef(endRef);
      if (!a || !b) throw new FormulaError('#REF!');
      const r0 = Math.min(a.row, b.row);
      const r1 = Math.max(a.row, b.row);
      const c0 = Math.min(a.col, b.col);
      const c1 = Math.max(a.col, b.col);
      if ((r1 - r0 + 1) * (c1 - c0 + 1) > MAX_RANGE_CELLS) throw new FormulaError('#RANGE!');
      const { targetRows, targetOpts } = resolveTargetSheet(sheetName);
      /** @type {Array<number | string>} */
      const vals = [];
      /** @type {Array<Array<number | string>>} */
      const matrix = [];
      for (let r = r0; r <= r1; r += 1) {
        /** @type {Array<number | string>} */
        const rowVals = [];
        for (let c = c0; c <= c1; c += 1) {
          const target = evaluateCell(targetRows, r, c, cache, visiting, depth + 1, targetOpts);
          if (target.error) throw new FormulaError(target.error);
          vals.push(target.value);
          rowVals.push(target.value);
        }
        matrix.push(rowVals);
      }
      return { values: vals, matrix, isRange: true };
    };

    /** @returns {{ values: Array<number | string>, matrix: Array<Array<number | string>>, isRange: boolean }} */
    const parseArgEntry = () => {
      // Cross-sheet range: Sheet2!A1:B10 or 'My Sheet'!A1:B10
      if (
        (peek().type === 'ident' || peek().type === 'qstr') &&
        tokens[pos + 1]?.type === 'bang' &&
        tokens[pos + 2]?.type === 'ident' &&
        tokens[pos + 3]?.type === 'colon' &&
        tokens[pos + 4]?.type === 'ident'
      ) {
        const sheetName = consume().value;
        consume(); // '!'
        const start = consume().value;
        consume(); // ':'
        const end = consume().value;
        return readRangeMatrix(start, end, sheetName);
      }
      // Same-sheet range: A1:B10
      if (peek().type === 'ident' && tokens[pos + 1]?.type === 'colon' && tokens[pos + 2]?.type === 'ident') {
        const start = consume().value;
        consume(); // ':'
        const end = consume().value;
        return readRangeMatrix(start, end, null);
      }
      const single = parseComparison();
      return { values: [single], matrix: [[single]], isRange: false };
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

      if (upper === 'IFERROR') {
        if (peek().type === 'rparen') throw new FormulaError('#VALUE!');
        const startPos = pos;
        let failed = false;
        /** @type {number | string} */
        let firstVal = 0;
        try {
          firstVal = parseComparison();
        } catch (err) {
          if (err instanceof FormulaError) {
            failed = true;
            pos = startPos;
            skipArg();
          } else {
            throw err;
          }
        }
        if (peek().type !== 'comma') throw new FormulaError('#VALUE!');
        consume(); // ','
        if (!failed) {
          skipArg();
          if (peek().type !== 'rparen') throw new FormulaError('#VALUE!');
          consume(); // ')'
          return firstVal;
        }
        const fallbackVal = parseComparison();
        if (peek().type !== 'rparen') throw new FormulaError('#VALUE!');
        consume(); // ')'
        return fallbackVal;
      }

      /** @type {Array<{ values: Array<number | string>, matrix: Array<Array<number | string>>, isRange: boolean }>} */
      const argEntries = [];
      if (peek().type !== 'rparen') {
        argEntries.push(parseArgEntry());
        while (peek().type === 'comma') {
          consume();
          argEntries.push(parseArgEntry());
        }
      }
      if (peek().type !== 'rparen') throw new FormulaError('#ERROR!');
      consume(); // ')'
      const argGroups = argEntries.map((a) => a.values);

      const flat = argGroups.flat();
      /** @type {number[]} */
      const nums = [];
      for (const v of flat) {
        const parsed = tryNumber(v);
        if (parsed !== null) nums.push(parsed);
      }

      if (upper === 'SUM') {
        return nums.reduce((acc, n) => acc + n, 0);
      }
      if (upper === 'AVG' || upper === 'AVERAGE') {
        if (!nums.length) throw new FormulaError('#DIV/0!');
        return nums.reduce((acc, n) => acc + n, 0) / nums.length;
      }
      if (upper === 'MEDIAN') {
        if (!nums.length) throw new FormulaError('#NUM!');
        const sorted = nums.slice().sort((a, b) => a - b);
        const mid = Math.floor(sorted.length / 2);
        return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
      }
      if (upper === 'MIN') {
        if (!nums.length) return 0;
        let lo = nums[0];
        for (let idx = 1; idx < nums.length; idx += 1) {
          if (nums[idx] < lo) lo = nums[idx];
        }
        return lo;
      }
      if (upper === 'MAX') {
        if (!nums.length) return 0;
        let hi = nums[0];
        for (let idx = 1; idx < nums.length; idx += 1) {
          if (nums[idx] > hi) hi = nums[idx];
        }
        return hi;
      }
      if (upper === 'COUNT') {
        return nums.length;
      }
      if (upper === 'COUNTA') {
        return flat.filter((v) => String(v ?? '').trim() !== '').length;
      }
      if (upper === 'COUNTIF') {
        if (argGroups.length !== 2) throw new FormulaError('#VALUE!');
        const rangeVals = argGroups[0];
        const crit = argGroups[1][0] ?? '';
        let count = 0;
        for (const v of rangeVals) {
          if (matchesCriteria(v, crit)) count += 1;
        }
        return count;
      }
      if (upper === 'SUMIF') {
        if (argGroups.length < 2 || argGroups.length > 3) throw new FormulaError('#VALUE!');
        const rangeVals = argGroups[0];
        const crit = argGroups[1][0] ?? '';
        const sumVals = argGroups.length === 3 ? argGroups[2] : rangeVals;
        let total = 0;
        for (let idx = 0; idx < rangeVals.length; idx += 1) {
          if (matchesCriteria(rangeVals[idx], crit)) {
            const n = tryNumber(sumVals[idx] ?? '');
            if (n !== null) total += n;
          }
        }
        return total;
      }
      if (upper === 'CONCAT' || upper === 'CONCATENATE') {
        return flat.map((v) => String(v ?? '')).join('');
      }
      if (upper === 'AND') {
        if (!flat.length) throw new FormulaError('#VALUE!');
        return flat.every((v) => isTruthy(v)) ? 1 : 0;
      }
      if (upper === 'OR') {
        if (!flat.length) throw new FormulaError('#VALUE!');
        return flat.some((v) => isTruthy(v)) ? 1 : 0;
      }
      if (upper === 'NOT') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        return isTruthy(argGroups[0][0] ?? 0) ? 0 : 1;
      }
      if (upper === 'LEN') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        return String(argGroups[0][0] ?? '').length;
      }
      if (upper === 'UPPER') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        return String(argGroups[0][0] ?? '').toUpperCase();
      }
      if (upper === 'LOWER') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        return String(argGroups[0][0] ?? '').toLowerCase();
      }
      if (upper === 'TRIM') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        return String(argGroups[0][0] ?? '')
          .trim()
          .replace(/\s+/g, ' ');
      }
      if (upper === 'LEFT') {
        if (argGroups.length < 1 || argGroups.length > 2) throw new FormulaError('#VALUE!');
        const str = String(argGroups[0][0] ?? '');
        const n = argGroups[1] ? Math.trunc(toNumber(argGroups[1][0] ?? 1)) : 1;
        if (n < 0) throw new FormulaError('#VALUE!');
        return str.slice(0, n);
      }
      if (upper === 'RIGHT') {
        if (argGroups.length < 1 || argGroups.length > 2) throw new FormulaError('#VALUE!');
        const str = String(argGroups[0][0] ?? '');
        const n = argGroups[1] ? Math.trunc(toNumber(argGroups[1][0] ?? 1)) : 1;
        if (n < 0) throw new FormulaError('#VALUE!');
        return n === 0 ? '' : str.slice(-n);
      }
      if (upper === 'ABS') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        return Math.abs(toNumber(argGroups[0][0] ?? 0));
      }
      if (upper === 'INT') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        return Math.floor(toNumber(argGroups[0][0] ?? 0));
      }
      if (upper === 'MOD') {
        if (argGroups.length !== 2) throw new FormulaError('#VALUE!');
        const dividend = toNumber(argGroups[0][0] ?? 0);
        const divisor = toNumber(argGroups[1][0] ?? 0);
        if (divisor === 0) throw new FormulaError('#DIV/0!');
        return dividend - divisor * Math.floor(dividend / divisor);
      }
      if (upper === 'SQRT') {
        if (argGroups.length !== 1) throw new FormulaError('#VALUE!');
        const n = toNumber(argGroups[0][0] ?? 0);
        if (n < 0) throw new FormulaError('#NUM!');
        return Math.sqrt(n);
      }
      if (upper === 'POWER') {
        if (argGroups.length !== 2) throw new FormulaError('#VALUE!');
        const base = toNumber(argGroups[0][0] ?? 0);
        const exp = toNumber(argGroups[1][0] ?? 0);
        const out = Math.pow(base, exp);
        if (!Number.isFinite(out)) throw new FormulaError('#NUM!');
        return out;
      }
      if (upper === 'ROUND' || upper === 'ROUNDUP' || upper === 'ROUNDDOWN') {
        if (argGroups.length < 1 || argGroups.length > 2) throw new FormulaError('#VALUE!');
        const val = toNumber(argGroups[0][0] ?? 0);
        const digits = argGroups[1] ? Math.max(0, Math.min(10, Math.trunc(toNumber(argGroups[1][0] ?? 0)))) : 0;
        const factor = 10 ** digits;
        if (upper === 'ROUND') return Math.round(val * factor) / factor;
        const sign = val < 0 ? -1 : 1;
        if (upper === 'ROUNDUP') return (sign * Math.ceil(Math.abs(val) * factor - 1e-12)) / factor;
        return (sign * Math.floor(Math.abs(val) * factor + 1e-12)) / factor;
      }
      if (upper === 'TODAY' || upper === 'NOW') {
        if (argEntries.length !== 0) throw new FormulaError('#VALUE!');
        const d = options?.now !== undefined ? new Date(options.now) : new Date();
        if (Number.isNaN(d.getTime())) throw new FormulaError('#VALUE!');
        const pad = (n) => String(n).padStart(2, '0');
        const datePart = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
        if (upper === 'TODAY') return datePart;
        return `${datePart} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
      }
      if (upper === 'PMT') {
        if (argEntries.length < 3 || argEntries.length > 5) throw new FormulaError('#VALUE!');
        const rate = toNumber(argGroups[0][0] ?? 0);
        const nper = toNumber(argGroups[1][0] ?? 0);
        const pv = toNumber(argGroups[2][0] ?? 0);
        const fv = argEntries.length >= 4 ? toNumber(argGroups[3][0] ?? 0) : 0;
        const payType = argEntries.length >= 5 && toNumber(argGroups[4][0] ?? 0) !== 0 ? 1 : 0;
        if (nper === 0) throw new FormulaError('#NUM!');
        if (rate === 0) return -(pv + fv) / nper;
        const pvif = Math.pow(1 + rate, nper);
        const denom = (1 + rate * payType) * (pvif - 1);
        if (denom === 0 || !Number.isFinite(pvif)) throw new FormulaError('#NUM!');
        const pmt = (-rate * (pv * pvif + fv)) / denom;
        if (!Number.isFinite(pmt)) throw new FormulaError('#NUM!');
        return pmt;
      }
      if (upper === 'VLOOKUP') {
        if (argEntries.length < 3 || argEntries.length > 4) throw new FormulaError('#VALUE!');
        const lookupVal = argGroups[0][0] ?? '';
        const table = argEntries[1].matrix;
        const colIdx = Math.trunc(toNumber(argGroups[2][0] ?? 0));
        if (!table.length || !table[0].length) throw new FormulaError('#VALUE!');
        if (colIdx < 1) throw new FormulaError('#VALUE!');
        if (colIdx > table[0].length) throw new FormulaError('#REF!');
        const approx = argEntries.length === 4 ? isTruthy(argGroups[3][0] ?? 0) : true;
        if (!approx) {
          for (let r = 0; r < table.length; r += 1) {
            if (lookupEqual(table[r][0], lookupVal, true)) return table[r][colIdx - 1];
          }
          throw new FormulaError('#N/A');
        }
        let bestRow = -1;
        for (let r = 0; r < table.length; r += 1) {
          const cmp = lookupCompare(table[r][0], lookupVal);
          if (cmp === null) continue;
          if (cmp <= 0) bestRow = r;
          else if (bestRow !== -1) break;
        }
        if (bestRow === -1) throw new FormulaError('#N/A');
        return table[bestRow][colIdx - 1];
      }
      if (upper === 'XLOOKUP') {
        if (argEntries.length < 3 || argEntries.length > 6) throw new FormulaError('#VALUE!');
        const lookupVal = argGroups[0][0] ?? '';
        const lookupArr = argEntries[1].values;
        const returnArr = argEntries[2].values;
        if (!lookupArr.length || lookupArr.length !== returnArr.length) throw new FormulaError('#VALUE!');
        const hasFallback = argEntries.length >= 4;
        const fallback = hasFallback ? (argGroups[3][0] ?? '') : '';
        const matchMode = argEntries.length >= 5 ? Math.trunc(toNumber(argGroups[4][0] ?? 0)) : 0;
        const searchMode = argEntries.length >= 6 ? Math.trunc(toNumber(argGroups[5][0] ?? 1)) : 1;
        if (![0, -1, 1, 2].includes(matchMode) || ![1, -1].includes(searchMode)) throw new FormulaError('#VALUE!');

        const indices = [];
        if (searchMode === -1) {
          for (let idx = lookupArr.length - 1; idx >= 0; idx -= 1) indices.push(idx);
        } else {
          for (let idx = 0; idx < lookupArr.length; idx += 1) indices.push(idx);
        }

        for (const idx of indices) {
          if (lookupEqual(lookupArr[idx], lookupVal, matchMode === 2)) return returnArr[idx];
        }
        if (matchMode === -1 || matchMode === 1) {
          let bestIdx = -1;
          for (const idx of indices) {
            const cmp = lookupCompare(lookupArr[idx], lookupVal);
            if (cmp === null) continue;
            if (matchMode === -1 && cmp < 0) {
              if (bestIdx === -1 || (lookupCompare(lookupArr[idx], lookupArr[bestIdx]) ?? 0) > 0) bestIdx = idx;
            } else if (matchMode === 1 && cmp > 0) {
              if (bestIdx === -1 || (lookupCompare(lookupArr[idx], lookupArr[bestIdx]) ?? 0) < 0) bestIdx = idx;
            }
          }
          if (bestIdx !== -1) return returnArr[bestIdx];
        }
        if (hasFallback) return fallback;
        throw new FormulaError('#N/A');
      }
      if (upper === 'INDEX') {
        if (argEntries.length < 2 || argEntries.length > 3) throw new FormulaError('#VALUE!');
        const mat = argEntries[0].matrix;
        const numRows = mat.length;
        const numCols = mat[0]?.length || 0;
        if (!numRows || !numCols) throw new FormulaError('#REF!');
        let rIdx = Math.trunc(toNumber(argGroups[1][0] ?? 0));
        let cIdx = argEntries.length === 3 ? Math.trunc(toNumber(argGroups[2][0] ?? 0)) : 1;
        // 1D horizontal range with single index argument
        if (argEntries.length === 2 && numRows === 1 && numCols > 1) {
          cIdx = rIdx;
          rIdx = 1;
        }
        if (rIdx < 1 || rIdx > numRows || cIdx < 1 || cIdx > numCols) throw new FormulaError('#REF!');
        return mat[rIdx - 1][cIdx - 1];
      }
      if (upper === 'MATCH') {
        if (argEntries.length < 2 || argEntries.length > 3) throw new FormulaError('#VALUE!');
        const lookupVal = argGroups[0][0] ?? '';
        const mat = argEntries[1].matrix;
        const numRows = mat.length;
        const numCols = mat[0]?.length || 0;
        if (numRows > 1 && numCols > 1) throw new FormulaError('#N/A');
        const arr = argEntries[1].values;
        const matchType = argEntries.length === 3 ? Math.trunc(toNumber(argGroups[2][0] ?? 1)) : 1;
        if (matchType === 0) {
          for (let idx = 0; idx < arr.length; idx += 1) {
            if (lookupEqual(arr[idx], lookupVal, true)) return idx + 1;
          }
          throw new FormulaError('#N/A');
        }
        if (matchType > 0) {
          let best = -1;
          for (let idx = 0; idx < arr.length; idx += 1) {
            const cmp = lookupCompare(arr[idx], lookupVal);
            if (cmp === null) continue;
            if (cmp <= 0) best = idx;
            else if (best !== -1) break;
          }
          if (best === -1) throw new FormulaError('#N/A');
          return best + 1;
        }
        // matchType < 0: smallest value >= lookupVal (descending order)
        let best = -1;
        for (let idx = 0; idx < arr.length; idx += 1) {
          const cmp = lookupCompare(arr[idx], lookupVal);
          if (cmp === null) continue;
          if (cmp >= 0) best = idx;
          else if (best !== -1) break;
        }
        if (best === -1) throw new FormulaError('#N/A');
        return best + 1;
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
      if (tok.type === 'qstr') {
        consume();
        if (peek().type !== 'bang') throw new FormulaError('#ERROR!');
        consume(); // '!'
        if (peek().type !== 'ident') throw new FormulaError('#REF!');
        const cellTok = consume();
        return readCellValue(cellTok.value, tok.value);
      }
      if (tok.type === 'ident') {
        consume();
        if (peek().type === 'bang') {
          consume(); // '!'
          if (peek().type !== 'ident') throw new FormulaError('#REF!');
          const cellTok = consume();
          return readCellValue(cellTok.value, tok.value);
        }
        if (peek().type === 'lparen') {
          return parseFunctionCall(tok.value);
        }
        const upper = tok.value.toUpperCase();
        if (upper === 'TRUE') return 1;
        if (upper === 'FALSE') return 0;
        return readCellValue(tok.value, null);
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
    const parsePower = () => {
      let base = parseUnary();
      if (peek().type === 'op' && peek().value === '^') {
        consume();
        const exp = parsePower();
        const a = toNumber(base);
        const b = toNumber(exp);
        const res = Math.pow(a, b);
        if (!Number.isFinite(res)) throw new FormulaError('#NUM!');
        return res;
      }
      return base;
    };

    /** @returns {number | string} */
    const parseMulDiv = () => {
      let left = parsePower();
      while (peek().type === 'op' && (peek().value === '*' || peek().value === '/')) {
        const op = consume().value;
        const right = parsePower();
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
    const parseConcat = () => {
      let left = parseAddSub();
      while (peek().type === 'op' && peek().value === '&') {
        consume();
        const right = parseAddSub();
        left = String(left ?? '') + String(right ?? '');
      }
      return left;
    };

    /** @returns {number | string} */
    const parseComparison = () => {
      let left = parseConcat();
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
        const right = parseConcat();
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
 * @param {FormulaOptions | null} [options]
 * @returns {EvaluatedCell[][]}
 */
export function evaluateSheet(rows, options = null) {
  const safeRows = Array.isArray(rows) ? rows : [];
  const cache = new Map();
  return safeRows.map((row, r) =>
    (Array.isArray(row) ? row : []).map((_cell, c) => evaluateCell(safeRows, r, c, cache, new Set(), 0, options))
  );
}

/**
 * Formats a sheet prefix for formulas, single-quoting when needed.
 * @param {string} name
 */
function formatSheetPrefix(name) {
  if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) return `${name}!`;
  return `'${name.replace(/'/g, "''")}'!`;
}

/**
 * Formats a single cell coordinate with optional `$` absolute markers.
 * @param {number} c
 * @param {number} r
 * @param {boolean} cAbs
 * @param {boolean} rAbs
 */
function formatCellCoord(c, r, cAbs, rAbs) {
  return `${cAbs ? '$' : ''}${colIndexToLetter(c)}${rAbs ? '$' : ''}${r + 1}`;
}

const FORMULA_REF_RE =
  /(?:'((?:[^']|'')+)'!|([A-Za-z_][A-Za-z0-9_]*)!)?(\$?)([A-Za-z]{1,3})(\$?)(\d+)(?::(\$?)([A-Za-z]{1,3})(\$?)(\d+))?/g;

/**
 * Rewrites cell and range references inside a `=...` formula while leaving string literals untouched.
 * @param {string} formula
 * @param {(ref: {
 *   sheetName: string | null,
 *   isRange: boolean,
 *   c1: number, r1: number, c1Abs: boolean, r1Abs: boolean,
 *   c2: number, r2: number, c2Abs: boolean, r2Abs: boolean,
 * }) => { refError?: boolean, sheetName?: string | null, c1?: number, r1?: number, c2?: number, r2?: number } | null} mapper
 * @returns {string}
 */
export function rewriteFormulaRefs(formula, mapper) {
  const raw = String(formula ?? '');
  if (!raw.startsWith('=')) return raw;
  let out = '';
  let i = 0;
  while (i < raw.length) {
    const qStart = raw.indexOf('"', i);
    const segEnd = qStart === -1 ? raw.length : qStart;
    const seg = raw.slice(i, segEnd);
    out += seg.replace(
      FORMULA_REF_RE,
      (match, qSheet, plainSheet, c1AbsS, c1Letters, r1AbsS, r1Num, c2AbsS, c2Letters, r2AbsS, r2Num, offset, str) => {
        const afterIdx = offset + match.length;
        if (!qSheet && !plainSheet && !c2Letters && str[afterIdx] === '(') return match;
        if (offset > 0 && /[A-Za-z0-9_$]/.test(str[offset - 1]) && !qSheet && !plainSheet) return match;
        const c1 = letterToColIndex(c1Letters);
        const r1 = parseInt(r1Num, 10) - 1;
        if (c1 < 0 || r1 < 0) return match;
        const isRange = Boolean(c2Letters && r2Num);
        const c2 = isRange ? letterToColIndex(c2Letters) : c1;
        const r2 = isRange ? parseInt(r2Num, 10) - 1 : r1;
        if (isRange && (c2 < 0 || r2 < 0)) return match;
        const sheetName = qSheet ? qSheet.replace(/''/g, "'") : plainSheet || null;
        const res = mapper({
          sheetName,
          isRange,
          c1,
          r1,
          c1Abs: c1AbsS === '$',
          r1Abs: r1AbsS === '$',
          c2,
          r2,
          c2Abs: c2AbsS === '$',
          r2Abs: r2AbsS === '$',
        });
        if (!res) return match;
        if (res.refError) return '#REF!';
        const nextSheet = res.sheetName !== undefined ? res.sheetName : sheetName;
        const prefix = nextSheet ? formatSheetPrefix(nextSheet) : '';
        const nc1 = res.c1 !== undefined ? res.c1 : c1;
        const nr1 = res.r1 !== undefined ? res.r1 : r1;
        if (!isRange) return `${prefix}${formatCellCoord(nc1, nr1, c1AbsS === '$', r1AbsS === '$')}`;
        const nc2 = res.c2 !== undefined ? res.c2 : c2;
        const nr2 = res.r2 !== undefined ? res.r2 : r2;
        return `${prefix}${formatCellCoord(nc1, nr1, c1AbsS === '$', r1AbsS === '$')}:${formatCellCoord(nc2, nr2, c2AbsS === '$', r2AbsS === '$')}`;
      }
    );
    if (qStart === -1) break;
    let j = qStart + 1;
    while (j < raw.length) {
      if (raw[j] === '"') {
        if (raw[j + 1] === '"') {
          j += 2;
          continue;
        }
        j += 1;
        break;
      }
      j += 1;
    }
    out += raw.slice(qStart, j);
    i = j;
  }
  return out;
}

/**
 * Rewrites cross-sheet references after a sheet tab is renamed.
 * @param {string} formula
 * @param {string} oldName
 * @param {string} newName
 */
export function rewriteFormulaForSheetRename(formula, oldName, newName) {
  const oldLow = String(oldName || '').toLowerCase();
  if (!oldLow || !newName) return String(formula ?? '');
  return rewriteFormulaRefs(formula, (ref) => {
    if (ref.sheetName && ref.sheetName.toLowerCase() === oldLow) {
      return { sheetName: newName };
    }
    return null;
  });
}

/**
 * @param {string | null} refSheet
 * @param {string} targetSheet
 * @param {string} formulaSheet
 */
function targetsSheet(refSheet, targetSheet, formulaSheet) {
  if (refSheet === null) return formulaSheet.toLowerCase() === targetSheet.toLowerCase();
  return refSheet.toLowerCase() === targetSheet.toLowerCase();
}

/**
 * Rewrites cell and range references after deleting `deletedRow` in `targetSheet`.
 * @param {string} formula
 * @param {number} deletedRow
 * @param {string} targetSheet
 * @param {string} formulaSheet
 */
export function rewriteFormulaForRowDelete(formula, deletedRow, targetSheet, formulaSheet) {
  return rewriteFormulaRefs(formula, (ref) => {
    if (!targetsSheet(ref.sheetName, targetSheet, formulaSheet)) return null;
    if (!ref.isRange) {
      if (ref.r1 === deletedRow) return { refError: true };
      if (ref.r1 > deletedRow) return { r1: ref.r1 - 1 };
      return null;
    }
    const lo = Math.min(ref.r1, ref.r2);
    const hi = Math.max(ref.r1, ref.r2);
    if (lo === deletedRow && hi === deletedRow) return { refError: true };
    const nLo = lo > deletedRow ? lo - 1 : lo;
    const nHi = hi >= deletedRow ? hi - 1 : hi;
    if (nLo > nHi) return { refError: true };
    return ref.r1 <= ref.r2 ? { r1: nLo, r2: nHi } : { r1: nHi, r2: nLo };
  });
}

/**
 * Rewrites cell and range references after deleting `deletedCol` in `targetSheet`.
 * @param {string} formula
 * @param {number} deletedCol
 * @param {string} targetSheet
 * @param {string} formulaSheet
 */
export function rewriteFormulaForColDelete(formula, deletedCol, targetSheet, formulaSheet) {
  return rewriteFormulaRefs(formula, (ref) => {
    if (!targetsSheet(ref.sheetName, targetSheet, formulaSheet)) return null;
    if (!ref.isRange) {
      if (ref.c1 === deletedCol) return { refError: true };
      if (ref.c1 > deletedCol) return { c1: ref.c1 - 1 };
      return null;
    }
    const lo = Math.min(ref.c1, ref.c2);
    const hi = Math.max(ref.c1, ref.c2);
    if (lo === deletedCol && hi === deletedCol) return { refError: true };
    const nLo = lo > deletedCol ? lo - 1 : lo;
    const nHi = hi >= deletedCol ? hi - 1 : hi;
    if (nLo > nHi) return { refError: true };
    return ref.c1 <= ref.c2 ? { c1: nLo, c2: nHi } : { c1: nHi, c2: nLo };
  });
}

/**
 * Remaps moved row references after sorting a data block (`origToNew` maps old row -> new row).
 * @param {string} formula
 * @param {Map<number, number>} origToNew
 * @param {string} targetSheet
 * @param {string} formulaSheet
 */
export function rewriteFormulaForRowRemap(formula, origToNew, targetSheet, formulaSheet) {
  return rewriteFormulaRefs(formula, (ref) => {
    if (!targetsSheet(ref.sheetName, targetSheet, formulaSheet)) return null;
    if (!ref.isRange) {
      const mapped = origToNew.get(ref.r1);
      return mapped !== undefined && mapped !== ref.r1 ? { r1: mapped } : null;
    }
    if (ref.r1 === ref.r2) {
      const mapped = origToNew.get(ref.r1);
      return mapped !== undefined && mapped !== ref.r1 ? { r1: mapped, r2: mapped } : null;
    }
    return null;
  });
}

/**
 * Returns true if a row contains a vertical aggregate/summary formula referencing rows above it
 * (so sorting data rows keeps trailing Total/Summary rows pinned at the bottom).
 * @param {string[]} row
 * @param {number} rowIdx
 * @param {number} startRow
 */
export function isSummaryFormulaRow(row, rowIdx, startRow) {
  if (!Array.isArray(row)) return false;
  for (const cell of row) {
    const val = String(cell ?? '').trim();
    if (!val.startsWith('=')) continue;
    let isSummary = false;
    rewriteFormulaRefs(val, (ref) => {
      if (ref.sheetName !== null) return null;
      if (
        ref.isRange &&
        ref.r1 !== ref.r2 &&
        Math.min(ref.r1, ref.r2) >= startRow &&
        Math.max(ref.r1, ref.r2) < rowIdx
      ) {
        isSummary = true;
      }
      return null;
    });
    if (isSummary) return true;
  }
  return false;
}
