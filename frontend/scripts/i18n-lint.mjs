// Translation lint (FE-13, FE-14). Fails when:
//  - code formats dates or numbers with toLocale*String() instead of format.js;
//  - code or markup uses a key that en.js doesn't define;
//  - a language is missing a key, or has keys en.js doesn't;
//  - a translation drops or invents a {placeholder};
//  - more toasts show hard-coded text than the recorded baseline (it can only go down);
//  - a file has more hard-coded English than its recorded baseline (UX-9, UX-12, UX-21; it can only
//    go down): titles, placeholders, aria-labels, textContent writes, and the text between tags in
//    HTML and in JS templates, ALL-CAPS labels and text around ${} included.
//  - a language speaks to people in the wrong form: German uses Sie, French vous, Spanish tú,
//    Chinese 你 (UX-35; docs/TRANSLATING.md);
//  - more English strings count something without a plural rule, more UI code formats numbers
//    with toFixed(), or more strings carry emoji than the baseline (UX-35; they can only go down).
// Run with --update-baseline after converting strings to t() or data-i18n-*; --list prints them.
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { readable, textNodes } from './i18n-text.mjs';

const ROOT = process.cwd();
const BASELINE = join(ROOT, 'frontend/scripts/i18n-baseline.json');
const { ALL_TRANSLATIONS } = await import(pathToFileURL(join(ROOT, 'frontend/src/locales/all.js')).href);
const en = ALL_TRANSLATIONS.en;
const errors = [];

function* walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (name !== '__tests__' && name !== 'locales') yield* walk(p);
    } else if (p.endsWith('.js')) yield p;
  }
}

const visible = readable; // text a person reads, as opposed to ids, file names or acronyms
const UI_ATTR = /\s(title|placeholder|aria-label)="((?:[^"<>{}$]|\$\{[^{}]*\})*)"/g;
const UI_ASSIGN =
  /\.(?:textContent|innerText|title|placeholder)\s*=\s*(['"`])((?:(?!\1)[^\\$]|\\.|\$\{[^{}`]*\})*)\1\s*;/g;
const holes = (text) => text.replace(/\$\{[^{}]*\}/g, '\u0000'); // ${...} is not text
const LIST = process.argv.includes('--list'); // print each hard-coded string

function hardcodedUi(src, rel = '') {
  let n = 0;
  const hit = (text) => {
    n++;
    if (LIST) console.log(`${rel}: ${text.trim().slice(0, 100)}`);
  };
  for (const m of src.matchAll(UI_ATTR)) {
    const before = src.slice(Math.max(0, m.index - 400), m.index);
    const tag = before.slice(before.lastIndexOf('<')) + src.slice(m.index, src.indexOf('>', m.index));
    if (/\bt\(\s*['"]/.test(m[2])) continue; // a string that calls t() mid-way
    if (/\sdata-sample\b/.test(tag)) continue; // a sample value, the same in every language
    if (/^\$\{[^{}]*\}$/.test(m[2])) continue; // the whole value comes from code
    if (!tag.includes(`data-i18n-${m[1]}`) && visible(holes(m[2]))) hit(m[0]);
  }
  for (const m of src.matchAll(UI_ASSIGN)) if (visible(holes(m[2]))) hit(m[0]);
  for (const text of textNodes(src, rel)) hit(text);
  return n;
}

const windowsDir = join(ROOT, 'frontend/src/windows');
const files = [
  ...walk(join(ROOT, 'frontend/src')),
  join(ROOT, 'frontend/index.html'),
  ...readdirSync(windowsDir)
    .filter((f) => f.endsWith('.html'))
    .map((f) => join(windowsDir, f)),
];
let rawToasts = 0;
let rawDialogs = 0;
let rawUi = 0;
const perFile = {};
for (const file of files) {
  const src = readFileSync(file, 'utf8');
  const rel = file.slice(ROOT.length + 1);
  const used = [
    ...[...src.matchAll(/\bt\(\s*(['"`])([a-z0-9_.-]+)\1/gi)].map((m) => m[2]),
    ...[...src.matchAll(/data-i18n(?:-title|-placeholder|-aria-label)?="([^"$]+)"/g)].map((m) => m[1]),
  ];
  for (const key of new Set(used)) {
    if (/[._]$/.test(key)) continue; // a prefix completed at runtime, e.g. t('settings.theme_' + name)
    if (!(key in en)) errors.push(`${rel}: key "${key}" is not defined in locales/en.js`);
  }
  rawToasts += [...src.matchAll(/showToast\(\s*['"`]/g)].length;
  // confirmation, prompt and action dialogs: an English title, or English on their buttons
  rawDialogs +=
    [...src.matchAll(/show(?:Confirm|Prompt|Action)Toast\(\s*['"`][A-Za-z]/g)].length +
    [...src.matchAll(/\b(?:okText|cancelText):\s*['"`][A-Za-z]/g)].length;
  const ui = hardcodedUi(src, rel);
  rawUi += ui;
  if (ui) perFile[rel] = ui;
  if (!rel.endsWith('format.js')) {
    for (const m of src.matchAll(/\.toLocale(?:Date|Time)?String\(/g)) {
      const line = src.slice(0, m.index).split('\n').length;
      errors.push(
        `${rel}:${line}: use formatDateTime/formatDate/formatTime/formatNumber from format.js, not toLocale*String() (FE-14)`
      );
    }
  }
}

// {name} and the ICU plural {name, plural, ...} both count as the placeholder "name"
const placeholders = (s) =>
  [...new Set([...String(s).matchAll(/\{([a-zA-Z0-9_]+)(?:\}|, plural,)/g)].map((m) => m[1]))].sort().join(',');
for (const [lang, dict] of Object.entries(ALL_TRANSLATIONS)) {
  if (lang === 'en') continue;
  for (const key of Object.keys(en)) {
    if (!(key in dict)) errors.push(`locales/${lang}.js: missing "${key}"`);
    else if (placeholders(dict[key]) !== placeholders(en[key])) {
      errors.push(
        `locales/${lang}.js: "${key}" has placeholders {${placeholders(dict[key])}}, en has {${placeholders(en[key])}}`
      );
    }
  }
  for (const key of Object.keys(dict)) if (!(key in en)) errors.push(`locales/${lang}.js: "${key}" is not in en.js`);
}

// One form of address per language (UX-35)
// (?<!\p{L}) and (?!\p{L}) instead of \b, which takes accented letters for word breaks
const words = (alts) => new RegExp(`(?<!\\p{L})(?:${alts})(?!\\p{L})`, 'u');
const ADDRESS = {
  de: [
    words('du|Du|dein\\p{L}*|Dein\\p{L}*|dich|Dich|dir|Dir|euch|euer|eure\\p{L}*'),
    'German speaks to people as "Sie"',
  ],
  fr: [words("tu|Tu|ton|Ton|ta|tes|toi|te|t'(?=\\p{L})"), 'French speaks to people as "vous"'],
  es: [words('usted|Usted|ustedes|Ustedes'), 'Spanish speaks to people as "tú"'],
  zh: [/您/, 'Chinese uses 你, not 您'],
};
for (const [lang, [re, rule]] of Object.entries(ADDRESS)) {
  for (const [key, value] of Object.entries(ALL_TRANSLATIONS[lang] || {})) {
    if (re.test(String(value))) errors.push(`locales/${lang}.js: "${key}": ${rule}: ${String(value).slice(0, 80)}`);
  }
}
// German "du" imperatives the pronoun check can't see ("Prüfe …", "Stecke …"): a sentence that starts
// with one of these verbs and has no "Sie" (OS9-UI-21). Drive Health's texts also go into alert e-mails.
const DU_VERBS =
  'Wähle|Gib|Klicke|Prüfe|Plane|Stecke|Tausche|Halte|Wechsle|Kopiere|Betreibe|Ersetze|Probiere|Drücke|Tippe|' +
  // OS10-UI-17d: "Hebe die Sperre erst auf" passed the check ("Sichere" is left out: also the adjective "safe")
  'Hebe|Öffne|Lege|Starte|Füge|Entferne|Schalte|Setze|Verwende|Nutze|Erstelle|Lösche|Bestätige|Versuche|Stelle|Schließe';
const DU_IMPERATIVE = new RegExp(
  `(?:^|[.!?:;]\\s+|\\(|„)(?:${DU_VERBS})(?!\\p{L})(?![^.!?]*(?<!\\p{L})Sie(?!\\p{L}))`,
  'u'
);
for (const [key, value] of Object.entries(ALL_TRANSLATIONS.de || {})) {
  if (DU_IMPERATIVE.test(String(value)))
    errors.push(`locales/de.js: "${key}": German speaks to people as "Sie": ${String(value).slice(0, 80)}`);
}
// Spanish "usted" imperatives the pronoun check can't see ("Actualice la página", "Inténtelo"),
// most of them on every error toast through err.next_* (A11-UX-11). ES_USTED flags one that starts a
// sentence; nouns that look the same ("Ajuste", "Active-Backup") are left out. ES_USTED_ANY lists
// usted forms with a pronoun attached that can't be anything else, wherever they stand.
const ES_USTED =
  'Actualice|Introduzca|Ingrese|Elija|Escriba|Pulse|Presione|Compruebe|Verifique|Consulte|Inspeccione|' +
  'Seleccione|Vuelva|Reinicie|Abra|Pida|Espere|Use|Utilice|Haga|Revise|Desactive|Elimine|Añada|Agregue|' +
  'Cree|Configure|Guarde|Copie|Pegue|Mueva|Arrastre|Marque|Desmarque|Anote|Repita|Confirme|Supervise|' +
  'Audite|Detecte|Compare|Permita|Proteja|Reciba|Obtenga|Implemente|Administre|Exporte|Monte|Suba|' +
  'Descargue|Instale|Cierre|Apague|Encienda|Conecte|Desconecte|Recupere|Restaure|Cambie|Pruebe|Intente|' +
  'Establezca|Asigne|Ejecute|Indique|Defina|Busque|Mantenga|Tenga|Dé|Diga|Vea|Lea|Mire';
const ES_USTED_ANY =
  'Inténtelo|Hágalo|Asegúrese|Póngase|Cámbiela|Cámbielo|Iníciela|Inícielo|Actualícela|Actualícelo|' +
  'Ábralo|Ábrala|Ábralos|Guárdelo|Guárdela|Péguelo|Revíselo|Revísela|Despliéguelo|Complétela|' +
  'Desbloquéelo|Reemplácela|Reemplácelo|Sustitúyalo|Sustitúyala|Retírela|Retírelo|Apáguela|Apáguelo|' +
  'Actívelo|Actívela|Desactívelo|Desactívela|Vincúlelo|Instálelas|Instálelos|Arrástrelos|Déjelo|Déjela|' +
  'Elíjalo|Elíjala|Escríbalo|Escríbala|Pídalo|Pídala|Súbalo|Súbala|Añádalo|Añádala';
const lower = (alts) => alts.replace(/(^|\|)(\p{Lu})/gu, (m, sep, c) => sep + c.toLowerCase());
const ES_USTED_START = new RegExp(`(?:^|[.!?:;]\\s+|\\(|«|¿|¡)(?:${ES_USTED})(?!\\p{L})`, 'u');
const ES_USTED_FORM = words(`${ES_USTED_ANY}|${lower(ES_USTED_ANY)}`);
for (const [key, value] of Object.entries(ALL_TRANSLATIONS.es || {})) {
  if (ES_USTED_START.test(String(value)) || ES_USTED_FORM.test(String(value)))
    errors.push(`locales/es.js: "${key}": Spanish speaks to people as "tú": ${String(value).slice(0, 80)}`);
}
// A count English says in the plural form must be a plural in the languages that have one too
for (const key of Object.keys(en)) {
  if (!String(en[key]).includes(', plural,')) continue;
  for (const lang of ['de', 'fr', 'es']) {
    const value = ALL_TRANSLATIONS[lang]?.[key];
    if (value != null && !String(value).includes(', plural,'))
      errors.push(`locales/${lang}.js: "${key}" needs a plural, as en has: ${String(value).slice(0, 80)}`);
  }
}
// "{count} files" reads wrong for one file in English and wrong in most languages: use
// "{count, plural, one {# file} other {# files}}"
// A11-UX-23: a count of photos, faces or people is a count too ("1 photos read, 1 faces")
const COUNTED = /\{(?:count|n|num|total|photos|faces|people|\w+_count|\w+Count)\}\s+[A-Za-z-]+(?:s|\(s\))(?![A-Za-z])/;
const missingPlurals = Object.values(en).filter(
  (v) => !String(v).includes(', plural,') && COUNTED.test(String(v))
).length;
const emojiStrings = Object.values(en).filter((v) => /\p{Extended_Pictographic}/u.test(String(v))).length;
let toFixed = 0;
for (const file of files) {
  if (file.endsWith('.js') && !file.endsWith('format.js'))
    toFixed += (readFileSync(file, 'utf8').match(/\.toFixed\(/g) || []).length;
}

let baseline = { raw_toasts: Infinity, hardcoded_ui: Infinity, per_file: null };
try {
  baseline = JSON.parse(readFileSync(BASELINE, 'utf8'));
} catch (e) {
  /* first run */
}
if (process.argv.includes('--update-baseline')) {
  const sorted = Object.fromEntries(Object.entries(perFile).sort(([x], [y]) => x.localeCompare(y)));
  writeFileSync(
    BASELINE,
    JSON.stringify(
      {
        raw_toasts: rawToasts,
        raw_dialogs: rawDialogs,
        hardcoded_ui: rawUi,
        missing_plurals: missingPlurals,
        to_fixed: toFixed,
        emoji_strings: emojiStrings,
        per_file: sorted,
      },
      null,
      2
    ) + '\n'
  );
  console.log(`baseline: ${rawToasts} toasts and ${rawUi} UI strings with hard-coded text`);
} else {
  if (rawToasts > baseline.raw_toasts) {
    errors.push(
      `${rawToasts} toasts use hard-coded text (baseline ${baseline.raw_toasts}); use t('key', 'English text')`
    );
  }
  for (const [name, now, why] of [
    ['raw_dialogs', rawDialogs, 'confirmation or prompt dialogs have a hard-coded English title or button; use t()'],
    [
      'missing_plurals',
      missingPlurals,
      'English strings count something without a plural rule; use {count, plural, one {# file} other {# files}}',
    ],
    [
      'to_fixed',
      toFixed,
      'toFixed() calls format numbers outside format.js; use formatNumber() so each language gets its own separators',
    ],
    [
      'emoji_strings',
      emojiStrings,
      'strings carry emoji; put the icon in the markup (aria-hidden) and keep the words plain',
    ],
  ]) {
    if (now > (baseline[name] ?? Infinity)) errors.push(`${now} ${why} (baseline ${baseline[name]})`);
  }
  // per file, so translating one screen can't hide new English in another (UX-21)
  for (const [rel, n] of Object.entries(perFile)) {
    const allowed = baseline.per_file ? (baseline.per_file[rel] ?? 0) : Infinity;
    if (n > allowed) {
      errors.push(
        `${rel}: ${n} hard-coded English strings (baseline ${allowed}); use t('key', 'English text'), data-i18n, or data-i18n-title / -placeholder / -aria-label (npm run lint:i18n -- --list shows them)`
      );
    }
  }
}

if (errors.length) {
  for (const e of errors) console.error(`✗ ${e}`);
  console.error(`\n${errors.length} translation problem(s).`);
  process.exit(1);
}
console.log(
  `i18n lint: ${Object.keys(en).length} keys in 5 languages, all used keys defined, one form of address each; ${rawToasts} hard-coded toasts (baseline ${baseline.raw_toasts}); ${rawUi} hard-coded UI strings (baseline ${baseline.hardcoded_ui}); ${missingPlurals} counts without plurals, ${toFixed} toFixed(), ${emojiStrings} strings with emoji.`
);
