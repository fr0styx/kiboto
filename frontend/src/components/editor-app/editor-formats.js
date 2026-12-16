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

const LANG_LABELS = {
  markdown: 'Markdown',
  yaml: 'YAML',
  json: 'JSON',
  toml: 'TOML',
  ini: 'Config',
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
  if (lang === 'yaml' || lang === 'toml' || lang === 'ini') {
    const trimmed = rawLine.trimStart();
    if (trimmed.startsWith('#') || (lang === 'ini' && trimmed.startsWith(';'))) return tok('cmt', rawLine);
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
  if (lang === 'json') {
    return scanLine(rawLine, JSON_RE, (m) => {
      const s = m[0];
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
