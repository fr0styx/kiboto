/**
 * Pure formatting, single-pass XSS-safe & ReDoS-free syntax highlighting, search, and diff helpers
 * for the built-in Editor app. Zero external dependencies — 100% lazy-loaded.
 */

import { escapeHtml } from '../../utils.js';

export const EDITABLE_EXT_RE =
  /\.(md|markdown|mdx|txt|text|log|json|jsonc|yaml|yml|toml|ini|cfg|conf|env|properties|sh|bash|zsh|fish|py|js|mjs|cjs|jsx|ts|mts|tsx|css|scss|html|htm|xml|svg|sql|csv|tsv|dockerfile|service|timer|socket|mount|caddyfile)$/i;

const EDITABLE_EXACT = new Set([
  'dockerfile',
  'makefile',
  'caddyfile',
  'compose.yaml',
  'compose.yml',
  '.env',
  '.gitignore',
  '.dockerignore',
  '.editorconfig',
]);

const MAX_HIGHLIGHT_CHARS = 200_000;
const MAX_HIGHLIGHT_LINES = 4000;
const MAX_HIGHLIGHT_LINE_CHARS = 4000;

/** Whether a filename is a text/code/config file suitable for "Open in Editor". */
export function isEditableName(name) {
  const base = String(name || '')
    .split('/')
    .pop()
    .toLowerCase();
  if (!base) return false;
  if (EDITABLE_EXACT.has(base) || base.startsWith('.env.')) return true;
  return EDITABLE_EXT_RE.test(base);
}

/** Whether the language or filename should offer live Markdown preview. */
export function isMarkdownFile(name, lang = '') {
  return lang === 'markdown' || /\.(md|markdown|mdx)$/i.test(String(name || ''));
}

export const LANG_LABELS = {
  markdown: 'Markdown',
  yaml: 'YAML',
  json: 'JSON',
  jsonc: 'JSONC',
  toml: 'TOML',
  ini: 'Config',
  systemd: 'Systemd',
  shell: 'Shell',
  python: 'Python',
  javascript: 'JavaScript',
  typescript: 'TypeScript',
  css: 'CSS',
  html: 'HTML',
  xml: 'XML',
  sql: 'SQL',
  csv: 'CSV',
  log: 'Log',
  dockerfile: 'Dockerfile',
  plaintext: 'Plain text',
};

/** Display label for a syntax language slug. */
export function languageLabel(lang) {
  return LANG_LABELS[String(lang || 'plaintext')] || LANG_LABELS.plaintext;
}

export const ENCODING_LABELS = {
  'utf-8': 'UTF-8',
  'utf-8-sig': 'UTF-8 BOM',
  cp1252: 'Windows-1252',
  'iso-8859-1': 'Latin-1',
  'utf-16-le': 'UTF-16 LE',
  'utf-16-be': 'UTF-16 BE',
};

/** Display label for an encoding identifier. */
export function encodingLabel(enc) {
  const key = String(enc || 'utf-8').toLowerCase();
  return ENCODING_LABELS[key] || String(enc || 'UTF-8').toUpperCase();
}

export const CHECKABLE_LANGS = new Set(['json', 'jsonc', 'yaml', 'toml', 'xml', 'ini', 'systemd']);
export const FORMATTABLE_LANGS = new Set(['json', 'yaml', 'xml']);

const CODE_KEYWORDS = new Set([
  'and',
  'async',
  'await',
  'break',
  'case',
  'catch',
  'class',
  'const',
  'continue',
  'create',
  'def',
  'default',
  'delete',
  'do',
  'done',
  'echo',
  'elif',
  'else',
  'esac',
  'except',
  'export',
  'extends',
  'false',
  'fi',
  'finally',
  'for',
  'from',
  'function',
  'if',
  'import',
  'in',
  'insert',
  'interface',
  'is',
  'join',
  'lambda',
  'let',
  'new',
  'none',
  'not',
  'null',
  'or',
  'pass',
  'raise',
  'return',
  'select',
  'static',
  'switch',
  'table',
  'then',
  'throw',
  'true',
  'try',
  'type',
  'typeof',
  'update',
  'var',
  'void',
  'where',
  'while',
  'with',
  'yield',
  'RUN',
  'FROM',
  'COPY',
  'WORKDIR',
  'ENV',
  'CMD',
  'ENTRYPOINT',
  'EXPOSE',
]);

function tok(cls, rawText) {
  return `<span class="ed-tok-${cls}">${escapeHtml(rawText)}</span>`;
}

/**
 * Tokenizes a raw line in a single linear pass using non-overlapping patterns, escaping every
 * emitted slice so escaped HTML entities can never be split or mis-tokenized.
 */
function scanLine(rawLine, regex, classify) {
  regex.lastIndex = 0;
  let out = '';
  let last = 0;
  let m;
  while ((m = regex.exec(rawLine)) !== null) {
    if (m.index > last) out += escapeHtml(rawLine.slice(last, m.index));
    out += classify(m);
    last = m.index + m[0].length;
    if (m[0].length === 0) regex.lastIndex += 1;
  }
  if (last < rawLine.length) out += escapeHtml(rawLine.slice(last));
  return out;
}

const MD_RE = /`[^`]+`|\*\*[^*]+\*\*/g;
const KV_VAL_RE = /"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\b(?:true|false|null|yes|no|on|off)\b|\b\d+(?:\.\d+)?\b/gi;
const JSON_RE =
  /"(?:[^"\\]|\\.)*"(?=\s*:)|"(?:[^"\\]|\\.)*"|\b(?:true|false|null)\b|-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b/g;
const JSONC_RE =
  /\/\/.*$|\/\*[\s\S]*?\*\/|"(?:[^"\\]|\\.)*"(?=\s*:)|"(?:[^"\\]|\\.)*"|\b(?:true|false|null)\b|-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b/g;
const HTML_RE = /<!--[\s\S]*?-->|<\/?[\w:-]+|\/?>|[\w:-]+(?==")|"(?:[^"\\]|\\.)*"/g;
const LOG_RE =
  /\b(?:ERROR|FATAL|CRIT|CRITICAL|FAIL|FAILED)\b|\b(?:WARN|WARNING)\b|\b(?:INFO|OK|PASS|PASSED)\b|\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b/g;
const CODE_HASH_RE = /#.*$|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`[^`]*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][\w]*\b/g;
const CODE_SLASH_RE = /\/\/.*$|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`[^`]*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][\w]*\b/g;

function highlightLine(rawLine, lang) {
  if (!rawLine) return '';
  if (lang === 'plaintext' || lang === 'csv' || rawLine.length > MAX_HIGHLIGHT_LINE_CHARS) {
    return escapeHtml(rawLine);
  }
  if (lang === 'markdown') {
    if (/^#{1,6}\s/.test(rawLine)) return tok('head', rawLine);
    if (/^>\s/.test(rawLine)) return tok('cmt', rawLine);
    const task = rawLine.match(/^(\s*[-*+]\s+\[[ xX]\])(.*)$/);
    if (task) return tok('key', task[1]) + highlightLine(task[2], 'markdown');
    return scanLine(rawLine, MD_RE, (m) => (m[0].startsWith('`') ? tok('str', m[0]) : tok('kw', m[0])));
  }
  if (lang === 'yaml' || lang === 'toml' || lang === 'ini' || lang === 'systemd') {
    const trimmed = rawLine.trimStart();
    if (trimmed.startsWith('#') || ((lang === 'ini' || lang === 'systemd') && trimmed.startsWith(';')))
      return tok('cmt', rawLine);
    if (lang !== 'yaml' && /^\[[^\]]+\]\s*$/.test(trimmed)) return tok('head', rawLine);
    const kv = rawLine.match(/^(\s*(?:-\s+)?)([\w.-]+)(\s*[:=]\s*)(.*)$/);
    if (kv) {
      const val = scanLine(kv[4], KV_VAL_RE, (m) => {
        const s = m[0];
        if (s.startsWith('"') || s.startsWith("'")) return tok('str', s);
        if (/^\d/.test(s)) return tok('num', s);
        return tok('kw', s);
      });
      return `${escapeHtml(kv[1])}${tok('key', kv[2])}${escapeHtml(kv[3])}${val}`;
    }
    return escapeHtml(rawLine);
  }
  if (lang === 'json' || lang === 'jsonc') {
    return scanLine(rawLine, lang === 'jsonc' ? JSONC_RE : JSON_RE, (m) => {
      const s = m[0];
      if (s.startsWith('//') || s.startsWith('/*')) return tok('cmt', s);
      if (s.startsWith('"')) {
        const rest = rawLine.slice(m.index + s.length);
        return /^\s*:/.test(rest) ? tok('key', s) : tok('str', s);
      }
      if (/^(?:true|false|null)$/.test(s)) return tok('kw', s);
      return tok('num', s);
    });
  }
  if (lang === 'html' || lang === 'xml') {
    return scanLine(rawLine, HTML_RE, (m) => {
      const s = m[0];
      if (s.startsWith('<!--')) return tok('cmt', s);
      if (s.startsWith('<') || s.endsWith('>')) return tok('kw', s);
      if (s.startsWith('"')) return tok('str', s);
      return tok('key', s);
    });
  }
  if (lang === 'log') {
    return scanLine(rawLine, LOG_RE, (m) => {
      const s = m[0];
      if (/^(?:ERROR|FATAL|CRIT|CRITICAL|FAIL|FAILED)$/.test(s)) return tok('err', s);
      if (/^(?:WARN|WARNING)$/.test(s)) return tok('num', s);
      if (/^(?:INFO|OK|PASS|PASSED)$/.test(s)) return tok('str', s);
      return tok('cmt', s);
    });
  }
  const hashComment = lang === 'python' || lang === 'shell' || lang === 'dockerfile';
  const re = hashComment ? CODE_HASH_RE : CODE_SLASH_RE;
  return scanLine(rawLine, re, (m) => {
    const s = m[0];
    if (s.startsWith('#') || s.startsWith('//')) return tok('cmt', s);
    if (s.startsWith('"') || s.startsWith("'") || s.startsWith('`')) return tok('str', s);
    if (/^\d/.test(s)) return tok('num', s);
    if (CODE_KEYWORDS.has(s) || CODE_KEYWORDS.has(s.toLowerCase())) return tok('kw', s);
    return escapeHtml(s);
  });
}

/** Syntax-highlights code safely in a single linear pass for the Editor overlay. */
export function highlightCode(text, lang = 'plaintext') {
  const raw = String(text ?? '');
  if (lang === 'plaintext' || raw.length > MAX_HIGHLIGHT_CHARS) {
    return `${escapeHtml(raw)}\n`;
  }
  const lines = raw.split('\n');
  if (lines.length > MAX_HIGHLIGHT_LINES) {
    return `${escapeHtml(raw)}\n`;
  }
  return `${lines.map((line) => highlightLine(line, lang)).join('\n')}\n`;
}

/**
 * Finds all match offsets for `query` in `text`.
 * @returns {Array<{ start: number, end: number }>}
 */
export function findAllMatches(text, query, caseSensitive = false) {
  const q = String(query || '');
  if (!q) return [];
  const hay = caseSensitive ? String(text || '') : String(text || '').toLowerCase();
  const needle = caseSensitive ? q : q.toLowerCase();
  const out = [];
  let idx = 0;
  while (idx <= hay.length - needle.length) {
    const pos = hay.indexOf(needle, idx);
    if (pos === -1) break;
    out.push({ start: pos, end: pos + needle.length });
    idx = pos + Math.max(1, needle.length);
  }
  return out;
}

/**
 * Computes a clean line-by-line diff between `oldText` and `newText` for version comparison.
 * @returns {Array<{ kind: 'eq'|'add'|'del', oldLine: number|null, newLine: number|null, text: string }>}
 */
export function computeLineDiff(oldText, newText) {
  const a = String(oldText ?? '').split('\n');
  const b = String(newText ?? '').split('\n');
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let endA = a.length - 1;
  let endB = b.length - 1;
  while (endA >= start && endB >= start && a[endA] === b[endB]) {
    endA -= 1;
    endB -= 1;
  }
  /** @type {Array<{ kind: 'eq'|'add'|'del', oldLine: number|null, newLine: number|null, text: string }>} */
  const out = [];
  for (let i = 0; i < start; i += 1) out.push({ kind: 'eq', oldLine: i + 1, newLine: i + 1, text: a[i] });

  const midA = a.slice(start, endA + 1);
  const midB = b.slice(start, endB + 1);
  const m = midA.length;
  const n = midB.length;
  if (m * n <= 250000) {
    const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
    for (let i = m - 1; i >= 0; i -= 1) {
      for (let j = n - 1; j >= 0; j -= 1) {
        dp[i][j] = midA[i] === midB[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < m && j < n) {
      if (midA[i] === midB[j]) {
        out.push({ kind: 'eq', oldLine: start + i + 1, newLine: start + j + 1, text: midA[i] });
        i += 1;
        j += 1;
      } else if (dp[i + 1][j] >= dp[i][j + 1]) {
        out.push({ kind: 'del', oldLine: start + i + 1, newLine: null, text: midA[i] });
        i += 1;
      } else {
        out.push({ kind: 'add', oldLine: null, newLine: start + j + 1, text: midB[j] });
        j += 1;
      }
    }
    while (i < m) {
      out.push({ kind: 'del', oldLine: start + i + 1, newLine: null, text: midA[i] });
      i += 1;
    }
    while (j < n) {
      out.push({ kind: 'add', oldLine: null, newLine: start + j + 1, text: midB[j] });
      j += 1;
    }
  } else {
    for (let i = 0; i < m; i += 1) out.push({ kind: 'del', oldLine: start + i + 1, newLine: null, text: midA[i] });
    for (let j = 0; j < n; j += 1) out.push({ kind: 'add', oldLine: null, newLine: start + j + 1, text: midB[j] });
  }

  for (let k = 0; k < a.length - 1 - endA; k += 1) {
    const oi = endA + 1 + k;
    const ni = endB + 1 + k;
    out.push({ kind: 'eq', oldLine: oi + 1, newLine: ni + 1, text: a[oi] });
  }
  return out;
}

/** Builds a sibling copy path ("name (copy).ext", "name (copy 2).ext", ...) for Save-as-copy. */
export function copyPathFor(filePath, attempt = 1) {
  const s = String(filePath || '');
  const slash = s.lastIndexOf('/');
  const dir = slash >= 0 ? s.slice(0, slash + 1) : '';
  const name = slash >= 0 ? s.slice(slash + 1) : s;
  const suffix = attempt <= 1 ? ' (copy)' : ` (copy ${attempt})`;
  const dot = name.lastIndexOf('.');
  if (dot > 0) return `${dir}${name.slice(0, dot)}${suffix}${name.slice(dot)}`;
  return `${dir}${name}${suffix}`;
}

const MAX_FIND_REGEX_LEN = 256;
const MAX_FIND_MATCHES = 10_000;
const COLON_INDENT_LANGS = new Set([
  'yaml',
  'python',
  'javascript',
  'typescript',
  'css',
  'ini',
  'shell',
  'sql',
  'dockerfile',
]);

function escapeRegex(s) {
  return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * Linear-time static guard rejecting nested quantifiers (e.g. `(a+)+`, `(?:\w*)*`, `((a+)){2,}`)
 * to prevent catastrophic regex backtracking in the browser UI thread.
 */
function hasNestedQuantifier(pattern) {
  /** @type {boolean[]} */
  const groupHasQuant = [];
  let inCharClass = false;
  for (let i = 0; i < pattern.length; i += 1) {
    const ch = pattern[i];
    if (ch === '\\') {
      i += 1;
      continue;
    }
    if (inCharClass) {
      if (ch === ']') inCharClass = false;
      continue;
    }
    if (ch === '[') {
      inCharClass = true;
      continue;
    }
    if (ch === '(') {
      groupHasQuant.push(false);
      continue;
    }
    if (ch === ')') {
      const hadQuant = groupHasQuant.pop() || false;
      const next = pattern[i + 1] || '';
      const isQuantified = next === '+' || next === '*' || next === '{';
      if (hadQuant && isQuantified) return true;
      if ((hadQuant || isQuantified) && groupHasQuant.length > 0) {
        groupHasQuant[groupHasQuant.length - 1] = true;
      }
      continue;
    }
    if (groupHasQuant.length > 0 && (ch === '+' || ch === '*' || ch === '{')) {
      groupHasQuant[groupHasQuant.length - 1] = true;
    }
  }
  return false;
}

/**
 * Converts a 0-based character offset to 1-based `{ line, col }`.
 * @param {string} text
 * @param {number} offset
 * @returns {{ line: number, col: number }}
 */
export function offsetToLineCol(text, offset) {
  const raw = String(text ?? '');
  const clamped = Math.max(0, Math.min(raw.length, Math.floor(Number(offset) || 0)));
  const before = raw.slice(0, clamped);
  const lastNl = before.lastIndexOf('\n');
  let line = 1;
  for (let i = 0; i < before.length; i += 1) {
    if (before.charCodeAt(i) === 10) line += 1;
  }
  return { line, col: clamped - lastNl };
}

/**
 * Converts a 1-based `(line, col)` coordinate into a clamped 0-based character offset.
 * @param {string} text
 * @param {number} line
 * @param {number} [col=1]
 * @returns {number}
 */
export function lineColToOffset(text, line, col = 1) {
  const raw = String(text ?? '');
  const targetLine = Math.max(1, Math.floor(Number(line) || 1));
  const targetCol = Math.max(1, Math.floor(Number(col) || 1));
  const lines = raw.split('\n');
  const clampedLine = Math.min(targetLine, lines.length);
  let offset = 0;
  for (let i = 0; i < clampedLine - 1; i += 1) {
    offset += lines[i].length + 1;
  }
  const lineLen = lines[clampedLine - 1].length;
  return offset + Math.min(targetCol - 1, lineLen);
}

/**
 * Parses a Go-to-line prompt value (`"42"` or `"42:10"`).
 * @param {string} input
 * @returns {{ line: number, col: number } | null}
 */
export function parseLineColInput(input) {
  const trimmed = String(input || '').trim();
  const m = trimmed.match(/^(\d+)(?:[:,\s]+(\d+))?$/);
  if (!m) return null;
  const line = Number(m[1]);
  const col = m[2] ? Number(m[2]) : 1;
  if (!Number.isFinite(line) || line < 1 || !Number.isFinite(col) || col < 1) return null;
  return { line, col };
}

/**
 * Strips // line comments and /* *\/ block comments outside JSON strings while keeping newlines for line/col accuracy.
 * @param {string} text
 * @returns {string}
 */
export function stripJsoncComments(text) {
  const s = String(text ?? '');
  let out = '';
  let inStr = false;
  for (let i = 0; i < s.length; i += 1) {
    const ch = s[i];
    if (inStr) {
      out += ch;
      if (ch === '\\' && i + 1 < s.length) {
        out += s[i + 1];
        i += 1;
        continue;
      }
      if (ch === '"') inStr = false;
      continue;
    }
    if (ch === '"') {
      inStr = true;
      out += ch;
    } else if (ch === '/' && s[i + 1] === '/') {
      i += 2;
      while (i < s.length && s[i] !== '\n') i += 1;
      if (i < s.length) out += '\n';
    } else if (ch === '/' && s[i + 1] === '*') {
      i += 2;
      while (i < s.length) {
        if (s[i] === '*' && s[i + 1] === '/') {
          i += 1;
          break;
        }
        if (s[i] === '\n') out += '\n';
        i += 1;
      }
    } else {
      out += ch;
    }
  }
  return out;
}

/**
 * Fast client-side JSON / JSONC validation with line/column extraction.
 * @param {string} text
 * @param {{ comments?: boolean }} [opts]
 * @returns {{ valid: boolean, error: string | null, line: number | null, col: number | null }}
 */
export function validateJsonClient(text, opts = {}) {
  const raw = String(text ?? '');
  const payload = opts?.comments ? stripJsoncComments(raw) : raw;
  try {
    JSON.parse(payload);
    return { valid: true, error: null, line: null, col: null };
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err || 'Invalid JSON');
    const lc = msg.match(/line\s+(\d+)\s+column\s+(\d+)/i);
    if (lc) {
      return { valid: false, error: msg, line: Number(lc[1]), col: Number(lc[2]) };
    }
    const pos = msg.match(/position\s+(\d+)/i);
    if (pos) {
      const loc = offsetToLineCol(payload, Number(pos[1]));
      return { valid: false, error: msg, line: loc.line, col: loc.col };
    }
    return { valid: false, error: msg, line: 1, col: 1 };
  }
}

/**
 * Counts added and removed lines in a `computeLineDiff` result.
 * @param {Array<{ kind: 'eq'|'add'|'del' }>} rows
 * @returns {{ added: number, removed: number }}
 */
export function diffStats(rows) {
  let added = 0;
  let removed = 0;
  for (const r of rows || []) {
    if (r.kind === 'add') added += 1;
    else if (r.kind === 'del') removed += 1;
  }
  return { added, removed };
}

/**
 * Searches `text` with optional case sensitivity, whole-word boundaries, and regular expressions.
 * Caps regex length at 256 chars, match count at 10,000, and advances safely on zero-length matches.
 * @param {string} text
 * @param {string} query
 * @param {{ caseSensitive?: boolean, wholeWord?: boolean, regex?: boolean }} [opts]
 * @returns {{ matches: Array<{ start: number, end: number, text: string, groups: string[] }>, error: string | null, capped: boolean }}
 */
export function searchMatches(text, query, opts = {}) {
  const q = String(query || '');
  if (!q) return { matches: [], error: null, capped: false };
  const hay = String(text ?? '');
  const caseSensitive = Boolean(opts.caseSensitive);
  const wholeWord = Boolean(opts.wholeWord);
  const regex = Boolean(opts.regex);

  if (regex && q.length > MAX_FIND_REGEX_LEN) {
    return { matches: [], error: 'Pattern exceeds 256 character limit.', capped: false };
  }
  if (regex && hasNestedQuantifier(q)) {
    return { matches: [], error: 'Nested quantifiers are not allowed.', capped: false };
  }

  let re;
  try {
    const core = regex ? q : escapeRegex(q);
    const pattern = wholeWord ? `\\b(?:${core})\\b` : core;
    re = new RegExp(pattern, caseSensitive ? 'g' : 'gi');
  } catch (err) {
    return {
      matches: [],
      error: err instanceof Error ? err.message : 'Invalid regular expression.',
      capped: false,
    };
  }

  /** @type {Array<{ start: number, end: number, text: string, groups: string[] }>} */
  const matches = [];
  let capped = false;
  let m;
  while ((m = re.exec(hay)) !== null) {
    matches.push({
      start: m.index,
      end: m.index + m[0].length,
      text: m[0],
      groups: m.slice(1).map((g) => (g === undefined ? '' : g)),
    });
    if (matches.length >= MAX_FIND_MATCHES) {
      capped = true;
      break;
    }
    if (m[0].length === 0) {
      re.lastIndex += 1;
    }
  }
  return { matches, error: null, capped };
}

/**
 * Expands `$&`, `$$`, and `$1`..`$9` placeholders for regex replacement mode.
 * @param {string} template
 * @param {{ text: string, groups?: string[] }} match
 * @param {boolean} [regexMode=false]
 * @returns {string}
 */
export function expandReplacement(template, match, regexMode = false) {
  const raw = String(template ?? '');
  if (!regexMode) return raw;
  return raw.replace(/\$([$&1-9])/g, (full, token) => {
    if (token === '$') return '$';
    if (token === '&') return match.text ?? '';
    const idx = Number(token) - 1;
    if (match.groups && idx < match.groups.length) return match.groups[idx] ?? '';
    return full;
  });
}

/**
 * Applies Tab / Shift+Tab indentation across a single cursor or multi-line selection.
 * @param {string} text
 * @param {number} start
 * @param {number} end
 * @param {{ outdent?: boolean, unit?: string }} [opts]
 * @returns {{ value: string, start: number, end: number }}
 */
export function applyIndent(text, start, end, opts = {}) {
  const raw = String(text ?? '');
  const outdent = Boolean(opts.outdent);
  const unit = typeof opts.unit === 'string' && opts.unit.length ? opts.unit : '  ';
  const s = Math.max(0, Math.min(raw.length, Math.floor(Number(start) || 0)));
  const e = Math.max(s, Math.min(raw.length, Math.floor(Number(end) || 0)));
  const selected = raw.slice(s, e);

  if (!outdent && !selected.includes('\n')) {
    return {
      value: raw.slice(0, s) + unit + raw.slice(e),
      start: s + unit.length,
      end: s + unit.length,
    };
  }

  const blockStart = s === 0 ? 0 : raw.lastIndexOf('\n', s - 1) + 1;
  const effectiveEnd = e > s && raw[e - 1] === '\n' ? e - 1 : e;
  const nlAfter = raw.indexOf('\n', effectiveEnd);
  const blockEnd = nlAfter === -1 ? raw.length : nlAfter;
  const lines = raw.slice(blockStart, blockEnd).split('\n');

  if (!outdent) {
    const indented = lines.map((line) => unit + line).join('\n');
    const newStart = s === blockStart ? blockStart : s + unit.length;
    const newEnd = e + unit.length * lines.length;
    return {
      value: raw.slice(0, blockStart) + indented + raw.slice(blockEnd),
      start: newStart,
      end: newEnd,
    };
  }

  const outdentRe = unit === '\t' ? /^\t|^ {1,4}/ : new RegExp(`^\\t|^ {1,${unit.length}}`);
  let removedFirst = 0;
  let totalRemoved = 0;
  const outdentedLines = lines.map((line, idx) => {
    const m = line.match(outdentRe);
    if (!m) return line;
    const n = m[0].length;
    if (idx === 0) removedFirst = n;
    totalRemoved += n;
    return line.slice(n);
  });
  const newStart = Math.max(blockStart, s - removedFirst);
  const newEnd = Math.max(newStart, e - totalRemoved);
  return {
    value: raw.slice(0, blockStart) + outdentedLines.join('\n') + raw.slice(blockEnd),
    start: newStart,
    end: newEnd,
  };
}

/**
 * Computes the indentation string to insert after pressing Enter at `cursorPos`.
 * Preserves current line leading whitespace and adds one `unit` after `{`, `[`, or `:` (in structured languages).
 * @param {string} text
 * @param {number} cursorPos
 * @param {string} [lang='plaintext']
 * @param {string} [unit='  ']
 * @returns {string}
 */
export function computeAutoIndent(text, cursorPos, lang = 'plaintext', unit = '  ') {
  const raw = String(text ?? '');
  const pos = Math.max(0, Math.min(raw.length, Math.floor(Number(cursorPos) || 0)));
  const lineStart = pos === 0 ? 0 : raw.lastIndexOf('\n', pos - 1) + 1;
  const lineBefore = raw.slice(lineStart, pos);
  const baseMatch = lineBefore.match(/^[ \t]*/);
  const baseIndent = baseMatch ? baseMatch[0] : '';
  const trimmed = lineBefore.trimEnd();
  const indUnit = typeof unit === 'string' && unit.length ? unit : '  ';
  if (trimmed.endsWith('{') || trimmed.endsWith('[')) {
    return baseIndent + indUnit;
  }
  if (trimmed.endsWith(':') && COLON_INDENT_LANGS.has(String(lang || ''))) {
    return baseIndent + indUnit;
  }
  return baseIndent;
}

const SLASH_COMMENT_LANGS = new Set([
  'javascript',
  'typescript',
  'js',
  'ts',
  'jsx',
  'tsx',
  'jsonc',
  'css',
  'scss',
  'c',
  'cpp',
  'java',
  'go',
  'rust',
  'php',
  'swift',
  'kotlin',
]);
const DASH_COMMENT_LANGS = new Set(['sql', 'lua']);
const HTML_COMMENT_LANGS = new Set(['html', 'xml', 'svg', 'markdown', 'md']);

/**
 * Returns the line comment style for a language id.
 * @param {string} [lang='plaintext']
 * @returns {{ prefix: string, suffix?: string }}
 */
export function commentStyleFor(lang = 'plaintext') {
  const key = String(lang || 'plaintext').toLowerCase();
  if (HTML_COMMENT_LANGS.has(key)) return { prefix: '<!-- ', suffix: ' -->' };
  if (DASH_COMMENT_LANGS.has(key)) return { prefix: '-- ' };
  if (SLASH_COMMENT_LANGS.has(key)) return { prefix: '// ' };
  return { prefix: '# ' };
}

/**
 * Toggles line comments on the current line or every line spanned by [start, end].
 * @param {string} text
 * @param {number} start
 * @param {number} end
 * @param {string} [lang='plaintext']
 */
export function toggleLineComment(text, start, end, lang = 'plaintext') {
  const raw = String(text ?? '');
  const s = Math.max(0, Math.min(raw.length, Math.floor(Number(start) || 0)));
  const e = Math.max(s, Math.min(raw.length, Math.floor(Number(end) || 0)));
  const blockStart = s === 0 ? 0 : raw.lastIndexOf('\n', s - 1) + 1;
  const effEnd = e > s && raw[e - 1] === '\n' ? e - 1 : e;
  const nextNl = raw.indexOf('\n', effEnd);
  const blockEnd = nextNl === -1 ? raw.length : nextNl;
  const lines = raw.slice(blockStart, blockEnd).split('\n');
  const style = commentStyleFor(lang);
  const trimPre = style.prefix.trim();
  const trimSuf = style.suffix ? style.suffix.trim() : '';

  const nonEmpty = lines.filter((l) => l.trim().length > 0);
  const allCommented =
    nonEmpty.length > 0 &&
    nonEmpty.every((l) => {
      const tr = l.trim();
      return trimSuf ? tr.startsWith(trimPre) && tr.endsWith(trimSuf) : tr.startsWith(trimPre);
    });

  let startDelta = 0;
  let totalDelta = 0;
  const nextLines = lines.map((line, idx) => {
    if (!line.trim()) return line;
    const indentMatch = line.match(/^[ \t]*/);
    const indent = indentMatch ? indentMatch[0] : '';
    const rest = line.slice(indent.length);
    let updated;
    if (allCommented) {
      if (trimSuf) {
        let inner = rest.slice(trimPre.length);
        if (inner.startsWith(' ')) inner = inner.slice(1);
        const rtrim = inner.trimEnd();
        const trailWs = inner.slice(rtrim.length);
        let core = rtrim.slice(0, rtrim.length - trimSuf.length);
        if (core.endsWith(' ')) core = core.slice(0, -1);
        updated = `${indent}${core}${trailWs}`;
      } else {
        const after = rest.slice(trimPre.length);
        updated = `${indent}${after.startsWith(' ') ? after.slice(1) : after}`;
      }
    } else if (trimSuf) {
      updated = `${indent}${style.prefix}${rest}${style.suffix}`;
    } else {
      updated = `${indent}${style.prefix}${rest}`;
    }
    const delta = updated.length - line.length;
    if (idx === 0) startDelta = delta;
    totalDelta += delta;
    return updated;
  });

  const value = `${raw.slice(0, blockStart)}${nextLines.join('\n')}${raw.slice(blockEnd)}`;
  const nextStart = s === e ? Math.max(blockStart, s + startDelta) : blockStart;
  const nextEnd = s === e ? nextStart : Math.max(nextStart, blockEnd + totalDelta);
  return { value, start: nextStart, end: nextEnd };
}

/**
 * Moves the current line or selected line block up (-1) or down (+1).
 * @param {string} text
 * @param {number} start
 * @param {number} end
 * @param {-1 | 1} direction
 */
export function moveLines(text, start, end, direction) {
  const raw = String(text ?? '');
  const s = Math.max(0, Math.min(raw.length, Math.floor(Number(start) || 0)));
  const e = Math.max(s, Math.min(raw.length, Math.floor(Number(end) || 0)));
  const lines = raw.split('\n');
  const effEnd = e > s && raw[e - 1] === '\n' ? e - 1 : e;

  let offset = 0;
  let firstIdx = 0;
  let lastIdx = 0;
  for (let i = 0; i < lines.length; i += 1) {
    const lineEnd = offset + lines[i].length;
    if (s >= offset && s <= lineEnd) firstIdx = i;
    if (effEnd >= offset && effEnd <= lineEnd) {
      lastIdx = i;
      break;
    }
    offset = lineEnd + 1;
  }

  if (direction < 0) {
    if (firstIdx === 0) return { value: raw, start: s, end: e };
    const swapLine = lines[firstIdx - 1];
    const moved = lines.slice(firstIdx, lastIdx + 1);
    const nextLines = [...lines.slice(0, firstIdx - 1), ...moved, swapLine, ...lines.slice(lastIdx + 1)];
    const shift = -(swapLine.length + 1);
    return { value: nextLines.join('\n'), start: Math.max(0, s + shift), end: Math.max(0, e + shift) };
  }
  if (lastIdx >= lines.length - 1) return { value: raw, start: s, end: e };
  const swapLine = lines[lastIdx + 1];
  const moved = lines.slice(firstIdx, lastIdx + 1);
  const nextLines = [...lines.slice(0, firstIdx), swapLine, ...moved, ...lines.slice(lastIdx + 2)];
  const shift = swapLine.length + 1;
  return { value: nextLines.join('\n'), start: s + shift, end: e + shift };
}

/**
 * Deletes the current line or all lines overlapped by [start, end].
 * @param {string} text
 * @param {number} start
 * @param {number} end
 */
export function deleteCurrentLine(text, start, end) {
  const raw = String(text ?? '');
  const s = Math.max(0, Math.min(raw.length, Math.floor(Number(start) || 0)));
  const e = Math.max(s, Math.min(raw.length, Math.floor(Number(end) || 0)));
  const blockStart = s === 0 ? 0 : raw.lastIndexOf('\n', s - 1) + 1;
  const effEnd = e > s && raw[e - 1] === '\n' ? e - 1 : e;
  const nextNl = raw.indexOf('\n', effEnd);
  let cutStart = blockStart;
  let cutEnd = nextNl === -1 ? raw.length : nextNl + 1;
  if (nextNl === -1 && blockStart > 0) {
    cutStart = blockStart - 1;
  }
  const value = `${raw.slice(0, cutStart)}${raw.slice(cutEnd)}`;
  const cursor = Math.min(
    value.length,
    cutStart === blockStart - 1 ? value.lastIndexOf('\n', Math.max(0, cutStart - 1)) + 1 : blockStart
  );
  return { value, start: Math.max(0, cursor), end: Math.max(0, cursor) };
}

const AUTO_PAIRS = {
  '(': ')',
  '[': ']',
  '{': '}',
  '"': '"',
  "'": "'",
  '`': '`',
};
const CLOSE_CHARS = new Set([')', ']', '}', '"', "'", '`']);
const QUOTE_CHARS = new Set(['"', "'", '`']);

/**
 * Lightweight auto-pair brackets & quotes with wrap-selection and closing-char skip-over.
 * @param {string} text
 * @param {number} start
 * @param {number} end
 * @param {string} key
 * @returns {{ handled: boolean, value: string, start: number, end: number }}
 */
export function applyAutoPair(text, start, end, key) {
  const raw = String(text ?? '');
  const s = Math.max(0, Math.min(raw.length, Math.floor(Number(start) || 0)));
  const e = Math.max(s, Math.min(raw.length, Math.floor(Number(end) || 0)));
  const close = AUTO_PAIRS[key];

  // Wrap selection when typing an opener
  if (s !== e && close) {
    const wrapped = `${raw.slice(0, s)}${key}${raw.slice(s, e)}${close}${raw.slice(e)}`;
    return { handled: true, value: wrapped, start: s + 1, end: e + 1 };
  }

  // Skip over matching closing character at cursor
  if (s === e && CLOSE_CHARS.has(key) && raw[s] === key) {
    return { handled: true, value: raw, start: s + 1, end: s + 1 };
  }

  // Auto-insert pair when cursor is collapsed
  if (s === e && close) {
    const prev = s > 0 ? raw[s - 1] : '';
    const next = s < raw.length ? raw[s] : '';
    if (QUOTE_CHARS.has(key) && /[A-Za-z0-9_\\]/.test(prev)) {
      return { handled: false, value: raw, start: s, end: e };
    }
    if (next && !/^[\s)\]},;:.]$/.test(next)) {
      return { handled: false, value: raw, start: s, end: e };
    }
    const inserted = `${raw.slice(0, s)}${key}${close}${raw.slice(e)}`;
    return { handled: true, value: inserted, start: s + 1, end: s + 1 };
  }

  return { handled: false, value: raw, start: s, end: e };
}
