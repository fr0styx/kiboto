// Generates frontend/src/locales/en-boot.js containing ONLY the subset of en.js keys
// needed on an English first boot: keys whose en.js value differs from inline t() fallbacks
// or HTML data-i18n text, keys called without a fallback, and ICU plural keys.
// Saves ~138 kB brotli on every English page load without altering any visible string.
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const ROOT = process.cwd();
const OUT_PATH = path.join(ROOT, 'frontend/src/locales/en-boot.js');
const LATE_PATH = path.join(ROOT, 'frontend/src/locales/en-late.js');

const RUNTIME_PREFIXES = ['sec.check.', 'sec.fix.'];

export async function collectEnBootOverrides(rootDir = ROOT) {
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
    if (typeof v === 'string' && (v.includes(', plural,') || k.startsWith('srv.'))) overrides[k] = v;
    // keys built at run time (t(`sec.check.${id}`, the server's own words)) are invisible to the
    // scan above; the security check's names and fixes read in Kiboto's words, not the server's
    if (RUNTIME_PREFIXES.some((p) => k.startsWith(p))) overrides[k] = v;
  }

  const sorted = {};
  for (const k of Object.keys(overrides).sort()) sorted[k] = overrides[k];
  return sorted;
}

/**
 * The English keys no page names in full (t(`dh.f.${key}.title`, the server's words), alerts,
 * job titles, confirmations): until they arrive the server's own wording shows. They load right
 * after the page opens (en-late.js), never with the first paint.
 */
export async function collectEnLate(rootDir = ROOT, boot = null) {
  const { default: en } = await import(pathToFileURL(path.join(rootDir, 'frontend/src/locales/en.js')).href);
  const inBoot = boot || (await collectEnBootOverrides(rootDir));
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
    late[k] = en[k];
  }
  return late;
}

function fileOf(what, obj) {
  return `// Auto-generated by frontend/scripts/build-en-boot.mjs — ${what}.\nexport default ${JSON.stringify(obj, null, 2)};\n`;
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const overrides = await collectEnBootOverrides(ROOT);
  const late = await collectEnLate(ROOT, overrides);
  const files = [
    [OUT_PATH, fileOf('English boot overrides only', overrides), Object.keys(overrides).length],
    [LATE_PATH, fileOf('English keys built at run time, loaded after the page opens', late), Object.keys(late).length],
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
