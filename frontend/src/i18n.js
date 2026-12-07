/**
 * Kiboto - Lightweight Internationalization (i18n) Engine
 * Supported Languages: English (en), Deutsch (de), 简体中文 (zh), Français (fr), Español (es).
 */

const STORAGE_KEY = 'kiboto_language'; // gitleaks:allow (a storage key name)

export const SUPPORTED_LANGUAGES = [
  { code: 'en', name: 'English' },
  { code: 'de', name: 'Deutsch' },
  { code: 'zh', name: '简体中文' },
  { code: 'fr', name: 'Français' },
  { code: 'es', name: 'Español' },
];

// Every language is its own file, loaded when it is used (FE-03). English too: every t()
// call carries its English text, so the first paint doesn't wait for the dictionary (B6
// first-load budget); it arrives right after and fills in the few strings that differ.
const LOADERS = {
  en: () => import('./locales/en.js'),
  de: () => import('./locales/de.js'),
  zh: () => import('./locales/zh.js'),
  fr: () => import('./locales/fr.js'),
  es: () => import('./locales/es.js'),
};

// The sign-in screen's words in each other language (UI-19, made by build-en-boot.mjs): before anyone
// is signed in only these load, so a German or Chinese browser's first load stays within the budget
// that English has. The rest of the language follows once someone is signed in (loadRestOfLanguage).
const SIGNIN_LOADERS = {
  de: () => import('./locales/signin-de.js'),
  zh: () => import('./locales/signin-zh.js'),
  fr: () => import('./locales/signin-fr.js'),
  es: () => import('./locales/signin-es.js'),
};

const loadEnBoot = () => import('./locales/en-boot.js');
// keys built at run time (alerts, job titles, drive findings): right after the page opens
const loadEnLate = () => import('./locales/en-late.js');

// Languages loaded so far.
export const TRANSLATIONS = {};

let _enBoot = null;
let _enBootLoading = null;
let _hadNonEnglish = false;

const _loading = {};
const _signinLoading = {};
// languages whose TRANSLATIONS hold only the sign-in screen's words so far
const _partial = {};
// someone is signed in: languages load in full from now on
let _rest = false;
let _completeWaiters = [];

function _ensureEnBoot() {
  if (_enBoot) return Promise.resolve(true);
  if (!_enBootLoading) {
    _enBootLoading = loadEnBoot()
      .then((mod) => {
        _enBoot = mod.default;
        return true;
      })
      .catch((err) => {
        _enBootLoading = null;
        console.warn('[i18n] Could not load English boot overrides:', err);
        return false;
      });
  }
  return _enBootLoading;
}

/** Loads a language's strings in full (once). Resolves to false for unknown languages. */
export function loadLanguage(lang) {
  if (TRANSLATIONS[lang] && !_partial[lang]) return Promise.resolve(true);
  if (!LOADERS[lang]) return Promise.resolve(false);
  if (!_loading[lang]) {
    _loading[lang] = LOADERS[lang]()
      .then((mod) => {
        TRANSLATIONS[lang] = mod.default;
        delete _partial[lang];
        return true;
      })
      .catch((err) => {
        delete _loading[lang];
        console.warn(`[i18n] Could not load language '${lang}':`, err);
        return false;
      });
  }
  return _loading[lang];
}

/** Loads only the sign-in screen's words of a language (once); the whole language where it has no
 *  such part, or when that part can't be loaded. */
function loadSignIn(lang) {
  if (TRANSLATIONS[lang]) return Promise.resolve(true);
  if (!SIGNIN_LOADERS[lang]) return loadLanguage(lang);
  if (!_signinLoading[lang]) {
    _signinLoading[lang] = SIGNIN_LOADERS[lang]()
      .then((mod) => {
        if (!TRANSLATIONS[lang]) {
          TRANSLATIONS[lang] = mod.default;
          _partial[lang] = true;
        }
        return true;
      })
      .catch(() => {
        delete _signinLoading[lang];
        return loadLanguage(lang);
      });
  }
  return _signinLoading[lang];
}

/** Whether only the sign-in screen's words of `lang` are in so far. */
export function languagePartial(lang = _currentLang) {
  return Boolean(_partial[lang]);
}

function _wakeComplete() {
  if (_partial[_currentLang]) return;
  const waiting = _completeWaiters;
  _completeWaiters = [];
  waiting.forEach((resolve) => resolve(undefined));
}

/** Resolves once the language in use is in full: at once for English or a language loaded whole;
 *  for the sign-in part, after someone signed in and the rest arrived (windows wait for this). */
export function textsComplete() {
  if (!_partial[_currentLang]) return Promise.resolve();
  return new Promise((resolve) => _completeWaiters.push(resolve));
}

/** The rest of the language in use, once it is in: the page shows it, and parts drawn in code are
 *  told (kiboto:lang-changed) so they draw themselves again. */
function _fillRest(lang) {
  if (!_partial[lang]) return Promise.resolve(true);
  return loadLanguage(lang).then((ok) => {
    if (ok && _currentLang === lang && typeof document !== 'undefined') {
      applyTranslations();
      window.dispatchEvent(new CustomEvent('kiboto:lang-changed', { detail: { lang } }));
    }
    if (!ok) delete _partial[lang]; // the sign-in words stay; nothing waits for ever
    _wakeComplete();
    return ok;
  });
}

/** Someone is signed in (or the page needs no sign-in): the whole language loads from now on. */
export function loadRestOfLanguage() {
  _rest = true;
  return _fillRest(_currentLang);
}

export function isSupportedLanguage(lang) {
  return Boolean(LOADERS[lang]);
}

function _savedLanguage() {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch (e) {
    return null;
  }
}

function _browserLanguage() {
  if (typeof navigator === 'undefined' || !navigator.language) return null;
  const lang = navigator.language.split('-')[0].toLowerCase();
  return LOADERS[lang] ? lang : null;
}

// Start fetching the language in use while the rest of the app loads.
// For English, only the tiny boot overrides (~13 kB br) load up front; the full en.js
// (~150 kB br) loads on demand only if a fallback-less key misses or when switching back
// from another language (PERF-9).
(() => {
  const saved = _savedLanguage();
  const lang = saved && LOADERS[saved] ? saved : _browserLanguage() || 'en';
  if (lang === 'en') {
    _ensureEnBoot();
  } else {
    loadSignIn(lang);
  }
})();

let _englishForMisses = null;

let _enLate = null;

/** Adds the run-time English keys once the page is up, then fills them in where they show. */
export function loadEnglishLate(load = loadEnLate) {
  if (!_enLate) {
    _enLate = load()
      .then((mod) => {
        _enBoot = { ...(_enBoot || {}), ...mod.default };
        if (_currentLang === 'en' && !TRANSLATIONS.en && typeof document !== 'undefined') {
          applyTranslations();
          window.dispatchEvent(new CustomEvent('kiboto:lang-changed', { detail: { lang: 'en' } }));
        }
        return true;
      })
      .catch((err) => {
        _enLate = null;
        console.warn('[i18n] Could not load the rest of English:', err);
        return false;
      });
  }
  return _enLate;
}

function _whenIdle(fn) {
  if (typeof window === 'undefined') return;
  const idle = /** @type {any} */ (window).requestIdleCallback;
  if (typeof idle === 'function') idle(fn, { timeout: 3000 });
  else setTimeout(fn, 1500);
}

function _fetchEnglishForMisses() {
  if (_englishForMisses) return;
  _englishForMisses = loadLanguage('en').then((ok) => {
    if (ok && typeof document !== 'undefined') applyTranslations();
  });
}

let _currentLang = 'en';

export function getLanguage() {
  return _currentLang;
}

/**
 * ICU plurals (UX-12): "{count, plural, =0 {none} one {# item} other {# items}}" picks the form
 * the language's plural rules ask for; # is the number.
 */
export function formatPlurals(str, params, lang = 'en') {
  if (!params || str.indexOf(', plural,') < 0) return str;
  let out = '';
  let i = 0;
  while (i < str.length) {
    const m = /\{(\w+), plural,/.exec(str.slice(i));
    if (!m) {
      out += str.slice(i);
      break;
    }
    const start = i + m.index;
    out += str.slice(i, start);
    // the whole {name, plural, ...} block, braces balanced
    let depth = 0;
    let end = start;
    for (; end < str.length; end++) {
      if (str[end] === '{') depth++;
      else if (str[end] === '}' && --depth === 0) break;
    }
    const body = str.slice(start + m[0].length, end);
    const n = Number(params[m[1]]);
    const forms = {};
    const re = /\s*(=\d+|zero|one|two|few|many|other)\s*\{/g;
    let f;
    while ((f = re.exec(body))) {
      let d = 1;
      let j = re.lastIndex;
      for (; j < body.length && d; j++) {
        if (body[j] === '{') d++;
        else if (body[j] === '}') d--;
      }
      forms[f[1]] = body.slice(re.lastIndex, j - 1);
      re.lastIndex = j;
    }
    let category;
    try {
      category = new Intl.PluralRules(lang).select(n);
    } catch {
      category = n === 1 ? 'one' : 'other';
    }
    const chosen = forms[`=${n}`] ?? forms[category] ?? forms.other ?? '';
    out += chosen.replace(/#/g, Number.isFinite(n) ? String(n) : '');
    i = end + 1;
  }
  return out;
}

let _englishOnly = false;

/** What `fn`'s t() calls say in English (each fallback is the English source text), in any language:
 *  an app's English name stays a search word for people who read Kiboto in German or Chinese. */
export function english(fn) {
  _englishOnly = true;
  try {
    return fn();
  } finally {
    _englishOnly = false;
  }
}

export function t(key, fallback = '', params = null) {
  let str;
  const dict = TRANSLATIONS[_currentLang];
  if (_englishOnly) {
    str = fallback || key;
  } else if (dict && dict[key] != null) {
    str = dict[key];
  } else if (_currentLang === 'en' && _enBoot && _enBoot[key] != null) {
    str = _enBoot[key];
  } else {
    const enDict = TRANSLATIONS.en;
    if (enDict && enDict[key] != null) {
      str = enDict[key];
    } else {
      str = fallback || key;
      // not while only the sign-in words are in: the rest of the language comes after sign-in
      if (!enDict && !_partial[_currentLang] && (_currentLang !== 'en' || !fallback)) _fetchEnglishForMisses();
    }
  }

  if (params && typeof params === 'object') {
    str = formatPlurals(str, params, _currentLang);
    // one pass, the value as it is: "$&" in a name is not a pattern, and a value holding "{count}"
    // is not filled again (OS9-UI-23a)
    str = str.replace(/\{(\w+)\}/g, (whole, name) =>
      Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : whole
    );
  }
  return str;
}

/** Shows the page in `lang`; `remember: false` (the browser's own language before anyone chose one)
 *  does not store it, so it never becomes the person's choice on their other browsers. */
export async function setLanguage(lang, { remember = true } = {}) {
  if (!isSupportedLanguage(lang)) {
    lang = 'en';
  }
  if (lang === 'en' && !_hadNonEnglish && !TRANSLATIONS.en) {
    await _ensureEnBoot();
    _whenIdle(() => loadEnglishLate());
  } else {
    if (lang !== 'en') _hadNonEnglish = true;
    if (!(await (_rest ? loadLanguage(lang) : loadSignIn(lang)))) {
      lang = 'en';
      await _ensureEnBoot();
    }
  }
  _currentLang = lang;
  try {
    if (remember) localStorage.setItem(STORAGE_KEY, lang);
  } catch (e) {
    // Ignore localStorage write error
  }
  applyTranslations();
  syncLanguageSelectors();

  // Dispatch custom event for components that dynamically generate content
  window.dispatchEvent(new CustomEvent('kiboto:lang-changed', { detail: { lang } }));
  if (_rest && _partial[lang]) _fillRest(lang); // signed in while this part loaded
  _wakeComplete();
}

function _collectI18nNodes(root, attr) {
  const scope = root && typeof root.querySelectorAll === 'function' ? root : document;
  const list = Array.from(scope.querySelectorAll(`[${attr}]`));
  if (scope !== document && typeof scope.hasAttribute === 'function' && scope.hasAttribute(attr)) {
    list.unshift(scope);
  }
  return list;
}

/** @param {Document | Element | null} [root] */
export function applyTranslations(root = document) {
  const scope = root || document;
  // Elements with data-i18n: replace textContent only when changed
  for (const el of _collectI18nNodes(scope, 'data-i18n')) {
    const key = el.getAttribute('data-i18n');
    if (key) {
      const before = el.textContent;
      const after = t(key, before);
      if (after !== before) el.textContent = after;
    }
  }

  // Elements with data-i18n-title: replace title attribute
  for (const el of _collectI18nNodes(scope, 'data-i18n-title')) {
    const key = el.getAttribute('data-i18n-title');
    if (key) {
      const before = el.getAttribute('title') || '';
      const after = t(key, before);
      if (after !== before) el.setAttribute('title', after);
      // an icon-only button named from its title before the page was translated keeps that name
      // otherwise (the Kib window's rename button stayed English, SET-26 screenshots)
      if (el.getAttribute('aria-label') === before && !el.hasAttribute('data-i18n-aria-label') && after !== before)
        el.setAttribute('aria-label', after);
    }
  }

  // Elements with data-i18n-placeholder: replace placeholder
  for (const el of _collectI18nNodes(scope, 'data-i18n-placeholder')) {
    const key = el.getAttribute('data-i18n-placeholder');
    if (key) {
      const before = el.getAttribute('placeholder') || '';
      const after = t(key, before);
      if (after !== before) el.setAttribute('placeholder', after);
    }
  }

  // Elements with data-i18n-aria-label: replace aria-label (FE-10)
  for (const el of _collectI18nNodes(scope, 'data-i18n-aria-label')) {
    const key = el.getAttribute('data-i18n-aria-label');
    if (key) {
      const before = el.getAttribute('aria-label') || '';
      const after = t(key, before);
      if (after !== before) el.setAttribute('aria-label', after);
    }
  }

  // Update HTML lang attribute on full-document sweeps
  if (scope === document && document.documentElement && document.documentElement.lang !== _currentLang) {
    document.documentElement.lang = _currentLang;
  }
}

function syncLanguageSelectors() {
  const selects = document.querySelectorAll('.language-picker-select');
  selects.forEach((sel) => {
    if (sel.value !== _currentLang) {
      sel.value = _currentLang;
    }
  });
}

let _menusBound = false;

/** Every language menu on the page changes the language, also one that is drawn later. The menu
 *  in Settings is: it was not there yet when the menus were bound one by one, so it did nothing
 *  while the same menu in the top bar worked (SET-10). */
export function bindLanguageMenus(doc = document) {
  if (_menusBound) return;
  _menusBound = true;
  doc.addEventListener('change', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    const menu = /** @type {HTMLSelectElement | null} */ (
      target && target.closest ? target.closest('.language-picker-select') : null
    );
    if (menu) setLanguage(menu.value);
  });
}

/** `full`: a page with no sign-in (a Watch-together invite, a console share link) needs its words
 *  from the whole language, not only the sign-in screen's, so the language loads in full there. */
export function initI18n({ full = false } = {}) {
  if (full) _rest = true;
  let saved = null;
  try {
    saved = localStorage.getItem(STORAGE_KEY);
  } catch (e) {}

  const chosen = Boolean(saved);
  if (!saved) saved = _browserLanguage();

  const ready = setLanguage(saved || 'en', { remember: chosen });

  bindLanguageMenus();
  return ready;
}
