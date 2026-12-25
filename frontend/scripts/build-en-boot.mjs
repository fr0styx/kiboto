// Generates frontend/src/locales/en-boot.js containing ONLY the subset of en.js keys
// needed on an English first boot: keys whose en.js value differs from inline t() fallbacks
// or HTML data-i18n text, keys called without a fallback, and ICU plural keys.
// Saves ~138 kB brotli on every English page load without altering any visible string.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { assignKeys } from './locale-parts.mjs';

const ROOT = process.cwd();
const OUT_PATH = path.join(ROOT, 'frontend/src/locales/en-boot.js');
const LATE_PATH = path.join(ROOT, 'frontend/src/locales/en-late.js');

const RUNTIME_PREFIXES = ['sec.check.', 'sec.fix.'];

/** Every key an English first paint could need, the app windows' included. */
async function collectEnBootAll(rootDir = ROOT) {
  const { default: en } = await import(pathToFileURL(path.join(rootDir, 'frontend/src/locales/en.js')).href);
  const overrides = {};

  function walkJs(dir) {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        if (ent.name === 'locales' || ent.name === '__tests__') continue;
        walkJs(p);
      } else if (ent.name.endsWith('.js')) {
        const txt = fs.readFileSync(p, 'utf8');
        const re = /\bt\(\s*['"]([a-zA-Z0-9_.-]+)['"]\s*(,\s*(['"`])((?:\\.|(?!\3).)*)\3)?/g;
        let m;
        while ((m = re.exec(txt))) {
          const [, k, hasLit, , fb] = m;
          if (en[k] === undefined) continue;
          if (!hasLit || fb !== en[k]) overrides[k] = en[k];
        }
        for (const hm of txt.matchAll(/data-i18n(?:-[a-z-]+)?=['"]([a-zA-Z0-9_.-]+)['"]/g)) {
          const k = hm[1];
          if (en[k] !== undefined && !txt.includes(en[k])) overrides[k] = en[k];
        }
      }
    }
  }

  function walkHtml(dir) {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        walkHtml(p);
      } else if (ent.name.endsWith('.html')) {
        const txt = fs.readFileSync(p, 'utf8');
        for (const m of txt.matchAll(/data-i18n="([^"]+)"[^>]*>([^<]*)</g)) {
          const k = m[1];
          const inner = m[2].replace(/\s+/g, ' ').trim();
          if (en[k] !== undefined && inner !== en[k]) overrides[k] = en[k];
        }
        for (const attr of ['title', 'placeholder', 'aria-label']) {
          const re = new RegExp(`data-i18n-${attr}="([^"]+)"`, 'g');
          for (const m of txt.matchAll(re)) {
            const k = m[1];
            const tagStart = txt.lastIndexOf('<', m.index);
            const tagEnd = txt.indexOf('>', m.index);
            const tag = txt.slice(tagStart, tagEnd + 1);
            const am = tag.match(new RegExp(`\\b${attr}="([^"]*)"`));
            if (en[k] !== undefined && (!am || am[1] !== en[k])) overrides[k] = en[k];
          }
        }
      }
    }
  }

  walkJs(path.join(rootDir, 'frontend/src'));
  walkHtml(path.join(rootDir, 'frontend'));

  for (const [k, v] of Object.entries(en)) {
    if (typeof v === 'string' && (v.includes(', plural,') || k.startsWith('srv.outside_hours_'))) overrides[k] = v;
    // keys built at run time (t(`sec.check.${id}`, the server's own words)) are invisible to the
    // scan above; the security check's names and fixes read in Kiboto's words, not the server's
    if (RUNTIME_PREFIXES.some((p) => k.startsWith(p))) overrides[k] = v;
  }

  const sorted = {};
  for (const k of Object.keys(overrides).sort()) sorted[k] = overrides[k];
  return sorted;
}

/** Only the shell's keys (locale-parts.mjs): a window's own come with the window (its part, en-<part>). */
const shellOnly = async (rootDir, words, { named = false } = {}) => {
  const { assign, nameless } = await assignKeys(rootDir);
  return Object.fromEntries(Object.entries(words).filter(([k]) => assign[k] === '*' && !(named && nameless.has(k))));
};

/** The English keys of the first paint (en-boot.js): the shell's. */
export async function collectEnBootOverrides(rootDir = ROOT) {
  return shellOnly(rootDir, await collectEnBootAll(rootDir));
}

/**
 * The English keys no page names in full (t(`dh.f.${key}.title`, the server's words), alerts,
 * job titles, confirmations): until they arrive the server's own wording shows. They load right
 * after the page opens (en-late.js), never with the first paint.
 */
async function collectEnLateAll(rootDir = ROOT, bootAll = null) {
  const { default: en } = await import(pathToFileURL(path.join(rootDir, 'frontend/src/locales/en.js')).href);
  const inBoot = bootAll || (await collectEnBootAll(rootDir));
  let code = '';
  const walk = (dir) => {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        if (['locales', '__tests__', 'node_modules', 'vendor'].includes(ent.name)) continue;
        walk(p);
      } else if (/\.(js|html)$/.test(ent.name)) code += fs.readFileSync(p, 'utf8');
    }
  };
  walk(path.join(rootDir, 'frontend'));
  // every key-shaped string the code quotes in full ('k', "k" or `k`), found in one pass: the same
  // answer as code.includes(`'${k}'`) per key, without scanning megabytes once for each of the
  // ~13,000 keys (half a minute on the NAS). The closing quote is only looked at, never taken, so
  // in 'a'b' both a and b are found.
  const quoted = new Set();
  for (const m of code.matchAll(/(['"`])([\w.-]+)(?=\1)/g)) quoted.add(m[2]);
  const late = {};
  for (const k of Object.keys(en).sort()) {
    if (k in inBoot || typeof en[k] !== 'string') continue;
    // a key written out in full is either in the boot file or carries its English beside it
    if (quoted.has(k)) continue;
    // an Activity row's sentence (actlog.l.<key>): the row carries the server's same English as the
    // fallback (activity-rows.js entrySentence; change_labels.py keeps both in step), so English needs no copy
    if (k.startsWith('actlog.l.')) continue;
    // Jobs' waiting runs and Coming up (jobs.w.*, jobs.cu.*): the server sends the same English beside each key
    // (jobs_waits.py, jobs_schedule.py; tests/test_jobscv_jobs.py keeps both in step), so English needs no copy
    if (k.startsWith('jobs.w.') || k.startsWith('jobs.cu.')) continue;
    // Calendar's invitation and reminder pushes (alert.cal_*): the server words them in the person's language
    // and sends finished text (calendar_app.py, calendar_reminders.py); no page shows them by key
    if (k.startsWith('alert.cal_')) continue;
    // Drive Health's wear and drive-list alerts (alert.drive_life/gone/new.*): the server records each with its
    // English beside the keys (drive_alerts.py on_wear, check_drive_list); an Activity row falls back to it
    if (/^alert\.drive_(life|gone|new)\./.test(k)) continue;
    // the pools' alerts (alert.pool.*): the server words them in the household's language and sends finished
    // text (pool_alerts.py _text, without message keys); no page shows them by key
    if (k.startsWith('alert.pool.')) continue;
    late[k] = en[k];
  }
  return late;
}

/** The shell's English keys built at run time (en-late.js); a window's own are in its part. A key nothing
 *  names (no module writes it out or builds it, nor does the server) is never shown by its key, so English
 *  needs no copy of it here; a t() call without its English beside it still fetches the whole en.js. */
export async function collectEnLate(rootDir = ROOT) {
  return shellOnly(rootDir, await collectEnLateAll(rootDir), { named: true });
}

// UI-19: the words of the sign-in screen in every other language. Before anyone is signed in a German,
// Chinese, French or Spanish browser loads only these (frontend/src/locales/signin-<lang>.js); the
// whole language follows after sign-in. They are the keys of the sign-in and lock screens in
// index.html and those the scripts that draw them use (an invite's sign-up form included).
export const SIGNIN_LANGS = ['de', 'zh', 'fr', 'es'];
export const SIGNIN_SCRIPTS = [
  'frontend/src/components/auth.js',
  'frontend/src/components/session.js',
  'frontend/src/components/first-password.js',
  'frontend/src/components/invites.js',
  'frontend/src/passkeys.js',
  'frontend/src/error-text.js',
  'frontend/src/api.js',
  // shown on the sign-in screen too: an error toast's Details and Dismiss, the offline banner, the install hint
  'frontend/src/toast.js',
  'frontend/src/pwa.js',
  'frontend/src/connection.js',
];
// Sentences the routes before sign-in send by key (said() in backend/api/auth.py, invites.py and passkeys.py,
// and the password rules they use): a kid's sign-in hours, why a new password can't be used. They are not
// written out in any script, so they are named here (tests/test_os10_ui2_signin_server_words.py keeps the list).
export const SIGNIN_SERVER_KEYS = [
  'srv.outside_hours_daily',
  'srv.outside_hours_days',
  'srv.pw_too_short',
  'srv.pw_default',
  'srv.pw_common',
  'srv.pw_leaked',
  'srv.place_not_a_folder',
  'srv.helper_ended', // a helper's sign-in after their time (mkt-g)
];
const signinPath = (rootDir, lang) => path.join(rootDir, `frontend/src/locales/signin-${lang}.js`);

/** The part of index.html from the sign-in screen to the end of the lock screen. */
export function signinMarkup(page) {
  const start = page.indexOf('<div id="login-overlay"');
  const lock = page.indexOf('<div id="lock-overlay"');
  if (start < 0 || lock < start) throw new Error('index.html: the sign-in or lock screen is missing');
  const tags = /<div\b|<\/div>/g;
  tags.lastIndex = lock;
  let depth = 0;
  let m;
  while ((m = tags.exec(page))) {
    depth += m[0] === '</div>' ? -1 : 1;
    if (depth === 0) return page.slice(start, tags.lastIndex);
  }
  throw new Error('index.html: the lock screen is not closed');
}

/** The keys the sign-in screen shows, sorted. */
export function collectSignInKeys(rootDir = ROOT) {
  const keys = new Set();
  const page = signinMarkup(fs.readFileSync(path.join(rootDir, 'frontend/index.html'), 'utf8'));
  for (const m of page.matchAll(/data-i18n(?:-[a-z-]+)?="([a-zA-Z0-9_.-]+)"/g)) keys.add(m[1]);
  for (const rel of SIGNIN_SCRIPTS) {
    const txt = fs.readFileSync(path.join(rootDir, rel), 'utf8');
    for (const m of txt.matchAll(/\bt\(\s*['"]([a-zA-Z0-9_.-]+)['"]/g)) keys.add(m[1]);
    for (const m of txt.matchAll(/data-i18n(?:-[a-z-]+)?=['"]([a-zA-Z0-9_.-]+)['"]/g)) keys.add(m[1]);
  }
  for (const k of SIGNIN_SERVER_KEYS) keys.add(k);
  return [...keys].sort();
}

/** lang -> its sign-in words (only the keys that language has). */
export async function collectSignIn(rootDir = ROOT) {
  const keys = collectSignInKeys(rootDir);
  const out = {};
  for (const lang of SIGNIN_LANGS) {
    const { default: all } = await import(pathToFileURL(path.join(rootDir, `frontend/src/locales/${lang}.js`)).href);
    const part = {};
    for (const k of keys) if (typeof all[k] === 'string') part[k] = all[k];
    out[lang] = part;
  }
  return out;
}

// The words of each language in parts (langsplit-a): <lang>-shared, the shell's words loaded after sign-in
// (without the sign-in words for non-English languages), and <lang>-<part>, the words of one window, loaded
// when it opens (locale-parts.mjs says which key is whose). For pure-English boots, en-boot.js, en-late.js,
// and tiny en-<part> override chunks suffice; when switching back to English from another language or on a
// fallback-less miss, en-shared and per-window en-full-<part> chunks supply full English strings without
// ever bundling the monolithic en.js file.
export const LANGS = ['en', ...SIGNIN_LANGS];

/** name ('en-shared', 'de-shared', 'de-files', 'en-files', 'en-full-files', ...) -> its words, keys sorted. */
export async function collectLocaleParts(rootDir = ROOT) {
  const { assign } = await assignKeys(rootDir);
  const bootAll = await collectEnBootAll(rootDir);
  const english = { ...bootAll, ...(await collectEnLateAll(rootDir, bootAll)) };
  const signin = new Set(collectSignInKeys(rootDir));
  /** @type {Record<string, Record<string, string>>} */
  const out = {};
  for (const lang of LANGS) {
    const { default: all } = await import(pathToFileURL(path.join(rootDir, `frontend/src/locales/${lang}.js`)).href);
    for (const k of Object.keys(all).sort()) {
      if (typeof all[k] !== 'string') continue;
      const part = assign[k] || '*';
      if (lang === 'en') {
        if (part === '*') {
          (out['en-shared'] ||= {})[k] = all[k];
        } else {
          (out[`en-full-${part}`] ||= {})[k] = all[k];
          if (k in english) (out[`en-${part}`] ||= {})[k] = all[k];
        }
        continue;
      }
      if (part === '*' && signin.has(k)) continue;
      (out[`${lang}-${part === '*' ? 'shared' : part}`] ||= {})[k] = all[k];
    }
  }
  return out;
}

/** A part as the browser gets it (the module the plugin makes; the budgets measure this). */
export const partSource = (words) => `export default ${JSON.stringify(words)};\n`;

const PART_ID = 'virtual:locale-part/';
const INDEX_ID = 'virtual:locale-parts';

/** Vite / Vitest plugin: virtual:locale-part/<name> is a part's words (export default), virtual:locale-parts
 *  the loaders of the windows' parts by name (PARTS), for i18n.js. Made from the sources on every build. */
export function localePartsPlugin() {
  const rootDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
  /** @type {Promise<Record<string, Record<string, string>>> | null} */
  let made = null;
  return {
    name: 'kiboto-locale-parts',
    enforce: /** @type {const} */ ('pre'),
    resolveId: (/** @type {string} */ id) => (id === INDEX_ID || id.startsWith(PART_ID) ? `\0${id}` : null),
    watchChange() {
      made = null;
    },
    async load(/** @type {string} */ id) {
      if (!id.startsWith(`\0${INDEX_ID}`) && !id.startsWith(`\0${PART_ID}`)) return null;
      made ||= collectLocaleParts(rootDir);
      const parts = await made;
      if (id === `\0${INDEX_ID}`) {
        const names = Object.keys(parts).filter((n) => !n.endsWith('-shared'));
        return `export const PARTS = {\n${names.map((n) => `  '${n}': () => import('${PART_ID}${n}'),`).join('\n')}\n};\n`;
      }
      return partSource(parts[id.slice(PART_ID.length + 1)] || {});
    },
  };
}

function fileOf(what, obj) {
  return `// Auto-generated by frontend/scripts/build-en-boot.mjs — ${what}.\nexport default ${JSON.stringify(obj, null, 2)};\n`;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const overrides = await collectEnBootOverrides(ROOT);
  const late = await collectEnLate(ROOT);
  const { problems } = await assignKeys(ROOT);
  for (const p of problems) console.warn(`locale parts: ${p}`);
  const signin = await collectSignIn(ROOT);
  const files = [
    [OUT_PATH, fileOf('English boot overrides only', overrides), Object.keys(overrides).length],
    [LATE_PATH, fileOf('English keys built at run time, loaded after the page opens', late), Object.keys(late).length],
    ...SIGNIN_LANGS.map((lang) => [
      signinPath(ROOT, lang),
      fileOf("the sign-in screen's words, loaded before the rest of the language", signin[lang]),
      Object.keys(signin[lang]).length,
    ]),
  ];
  for (const [out, content, n] of files) {
    const name = path.basename(out);
    if (process.argv.includes('--check')) {
      const existing = fs.existsSync(out) ? fs.readFileSync(out, 'utf8') : '';
      if (existing !== content) {
        console.error(`${name} is out of sync with en.js. Run: node frontend/scripts/build-en-boot.mjs`);
        process.exit(1);
      }
      console.log(`${name} is up to date (${n} keys).`);
    } else {
      fs.writeFileSync(out, content, 'utf8');
      console.log(`Wrote ${out} (${n} keys, ${content.length} bytes).`);
    }
  }
}
