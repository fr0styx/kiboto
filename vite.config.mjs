import { cpSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig, minifySync } from 'vite';
import { collections } from './frontend/src/components/look-collections.js';
import { iconsAtBuildTime } from './frontend/scripts/icons-build.mjs';
import { mgmtSectionsPlugin } from './frontend/scripts/mgmt-sections-build.mjs';
import { settingsIndexPlugin } from './frontend/scripts/settings-index-build.mjs';
import { localePartsPlugin } from './frontend/scripts/build-en-boot.mjs';

// HTML comments are notes for us, not bytes for the browser (FE-01 first-load budget); stripped
// until none is left, since one pass over "<!<!-- -->-- -->" would leave a "<!--" behind
export const withoutComments = (html) => {
  let prev;
  do {
    prev = html;
    html = html.replace(/<!--(?!\[if)[\s\S]*?-->\n?/g, '');
  } while (html !== prev);
  return html;
};
// Leading indentation is for us too (about 0.7 kB after Brotli); <pre>, <textarea> and <script>
// keep theirs, since whitespace means something there. A line break stays, so inline spacing does too.
const KEEP_WHITESPACE = /(<(pre|textarea|script)\b[\s\S]*?<\/\2>)/gi;
export const withoutIndent = (html) =>
  html
    .split(KEEP_WHITESPACE)
    .map((part, i) => (i % 3 === 1 ? part : i % 3 === 2 ? '' : part.replace(/\n[ \t]+/g, '\n')))
    .join('');
// The inline scripts' comments and long names are for us as well (about 0.8 kB after Brotli): each
// plain <script> is minified (the minifier Vite ships). The server allows them by the hash of what is
// built (backend/csp.py). A script the minifier cannot read stops the build rather than ship broken.
export const withSmallScripts = (html) =>
  html.replace(/<script>([\s\S]*?)<\/script>/g, (all, code) => {
    const out = minifySync('inline.js', code, { compress: true, mangle: true });
    if (out.errors?.length) throw new Error(`index.html inline script: ${out.errors[0].message}`);
    return `<script>${out.code.trim()}</script>`;
  });
// The desktop's own script holds the first paint until it has run (instant refresh): the first frame
// then has the dock, the Start button and what boot-hints.js kept, instead of the bare page. The
// build drops the attribute from the source tag, so it is put back on the built one.
export const withRenderBlocking = (html) =>
  html.replace(
    /<script type="module" crossorigin src="(\/assets\/main-[\w-]+\.js)">/,
    '<script type="module" crossorigin blocking="render" src="$1">'
  );
// Resolve only this build's assets, never files left over from an older build.
// The tiny map goes in the desktop head. A returning user needs just their own palette.
export function withCollectionAssets(html, bundle) {
  const marker = '/* @kb-collection-files */ null';
  if (!bundle || !html.includes(marker)) return html;
  const names = Object.keys(bundle);
  function asset(name, ext) {
    const file = names.find((key) => key.startsWith('assets/' + name + '-') && key.endsWith('.' + ext));
    if (!file) throw new Error('Missing collection asset ' + name);
    return '/' + file;
  }
  const phoneShellFile =
    names.find((key) => bundle[key]?.name === 'phone-shell' && key.endsWith('.js')) ||
    names.find((key) => /^assets\/phone-shell-[\w-]+\.js$/.test(key) && !key.startsWith('assets/phone-shell-alerts-'));
  const files = {
    themes: Object.fromEntries(collections.map(({ id }) => [id, asset(id, 'css')])),
    chrome: asset('collections-lazy', 'css'),
    light: asset('light-lazy', 'css'),
    responsive: asset('responsive-lazy', 'css'),
    lcd: asset('lcd-direct', 'css'),
    vmConsole: asset('vm-console-direct', 'css'),
    icons: [asset('clear-tiles', 'svg'), asset('clear-marks', 'svg')],
    ...(phoneShellFile ? { phoneShell: '/' + phoneShellFile } : {}),
  };
  return html.replace(marker, JSON.stringify(files));
}

// Place Vite's main-*.css right after the critical <style> block and before the preboot <script>,
// so every stylesheet injected by the preboot script (themes, light, responsive, direct modes)
// lands AFTER main-*.css in DOM cascade order while main-*.css still overrides <style> fallbacks.
export const withMainStylesheetBeforePreboot = (html) => {
  const linkRe = /\n?<link rel="stylesheet" crossorigin href="\/assets\/main-[\w-]+\.css">/;
  const match = html.match(linkRe);
  if (!match || !html.includes('</style>\n<script>')) return html;
  const tag = match[0].replace(/^\n/, '');
  return html.replace(linkRe, '').replace('</style>\n<script>', `</style>\n${tag}\n<script>`);
};

export const stripHtmlComments = () => ({
  name: 'kb-strip-html-comments',
  transformIndexHtml: {
    order: 'post',
    handler: (html, context) => {
      const ready = withCollectionAssets(html, context?.bundle);
      return withMainStylesheetBeforePreboot(
        withRenderBlocking(withSmallScripts(withoutIndent(withoutComments(ready))))
      );
    },
  },
});

// the repository's folder (tests load this file where import.meta.url is not a file: URL)
const HERE = import.meta.url.startsWith('file:') ? dirname(fileURLToPath(import.meta.url)) : process.cwd();

// Third-party code served as its own files and never bundled (ADR 0031): copied as published from
// frontend/vendor/<name>/ to static/vendor/<name>/ (spice-html5 loads only when its window connects)
export const VENDOR_AS_FILES = ['spice-html5-0.3.0'];
const vendorAsFiles = () => ({
  name: 'kb-vendor-as-files',
  apply: 'build',
  writeBundle(options) {
    for (const name of VENDOR_AS_FILES) {
      cpSync(resolve(HERE, 'frontend/vendor', name), resolve(options.dir, 'vendor', name), { recursive: true });
    }
  },
});

// Minify the copied static/sw.js at build time so Service Worker update checks transfer fewer bytes
// while keeping frontend/public/sw.js readable for unit tests.
export const minifySwSource = (code) => {
  const out = minifySync('sw.js', code, { compress: true, mangle: true });
  if (out.errors?.length) throw new Error(`sw.js: ${out.errors[0].message}`);
  return out.code;
};

const minifyServiceWorker = () => {
  let outDir = resolve(HERE, 'static');
  return {
    name: 'kb-minify-sw',
    apply: 'build',
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir);
    },
    closeBundle() {
      const swPath = resolve(outDir, 'sw.js');
      let raw;
      try {
        raw = readFileSync(swPath, 'utf8');
      } catch (e) {
        if (e && e.code === 'ENOENT') return;
        throw e;
      }
      writeFileSync(swPath, minifySwSource(raw));
    },
  };
};
// Small boot-shared runtime modules grouped into one chunk so HTTP/1.1 first load avoids
// dozens of tiny parallel requests without pulling lazy feature code into boot.
const BOOT_CORE_MODULES = new Set([
  'event-bus.js',
  'html.js',
  'motion.js',
  'dom-watch.js',
  'device.js',
  'format.js',
  'utils.js',
  'icons.js',
  'ui/primitives.js',
  'signed-url.js',
  'a11y.js',
  'client-logger.js',
  'route-access.js',
  'router.js',
  'event-view.js',
  'hide-marks.js',
  'stale-build.js',
  'error-details.js',
  'api.js',
  'components/session.js',
  'account-desktop-prefs.js',
  'management-dom.js',
  'components/setup-wizard-gate.js',
  'components/first-password.js',
  'passkeys-check.js',
  'file-preview-loader.js',
  'state.js',
  'look.js',
  'components/look-collections.js',
  'lazy-windows.js',
  'boot-hints.js',
  'window-geometry.js',
  'components/dock/console-dom.js',
]);

export default defineConfig({
  root: 'frontend',
  // emoji in index.html and the window templates become icons at build time (PERF-8)
  plugins: [
    mgmtSectionsPlugin(),
    settingsIndexPlugin(),
    localePartsPlugin(),
    iconsAtBuildTime(),
    stripHtmlComments(),
    vendorAsFiles(),
    minifyServiceWorker(),
  ],
  build: {
    outDir: '../static',
    emptyOutDir: false,
    modulePreload: { polyfill: false },
    chunkSizeWarningLimit: 800,
    rollupOptions: {
      // the desktop, the small page a console share link opens (ADR 0016) and watch together's guests' page
      input: {
        main: resolve(HERE, 'frontend/index.html'),
        'console-share': resolve(HERE, 'frontend/console-share/index.html'),
        watch: resolve(HERE, 'frontend/watch/index.html'),
        // the phone test of this NAS's own remote access server (opened at home, signed in)
        'port-test': resolve(HERE, 'frontend/port-test/index.html'),
      },
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/@novnc/novnc')) {
            return 'vendor-novnc';
          }
          if (id.includes('node_modules/chart.js')) {
            return 'vendor-chartjs';
          }
          if (id.includes('node_modules/hammerjs') || id.includes('chartjs-plugin-zoom')) {
            return 'vendor-zoom';
          }
          if (id.includes('node_modules/qrcode')) {
            return 'vendor-qrcode';
          }
          if (id.includes('frontend/src/i18n.js')) {
            return 'app-i18n';
          }
          const norm = id.replaceAll('\\', '/');
          const idx = norm.indexOf('/frontend/src/');
          if (idx !== -1 && BOOT_CORE_MODULES.has(norm.slice(idx + 14))) {
            return 'boot-core';
          }
        },
      },
    },
  },
});
