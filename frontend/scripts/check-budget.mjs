// Fails the build if the first page load (index.html plus every script and stylesheet it
// loads or preloads) is over budget, measured as the Brotli bytes the browser downloads.
// A browser in German (or Chinese, French, Spanish) also loads that language's sign-in words
// before anyone signs in (UI-19, signin-<lang>.js): its first load is measured with them, against
// the same budget.
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';

const ROOT = process.argv[2] || 'static';
// 221 kB since NUX-15: the start page's inline styles became classes in the global sheet (+0.9 kB)
const BUDGET = Number(process.env.FIRST_LOAD_BUDGET_BYTES || 221_000);
const LANGS = ['de', 'zh', 'fr', 'es'];

const size = (p) => (existsSync(`${p}.br`) ? statSync(`${p}.br`).size : statSync(p).size);
const html = readFileSync(join(ROOT, 'index.html'), 'utf8');
const urls = [...new Set([...html.matchAll(/(?:src|href)="(\/assets\/[^"]+\.(?:js|css))"/g)].map((m) => m[1]))];
const rows = [['index.html', size(join(ROOT, 'index.html'))], ...urls.map((u) => [u, size(join(ROOT, u))])];
const total = rows.reduce((n, [, s]) => n + s, 0);
rows
  .sort((a, b) => b[1] - a[1])
  .slice(0, 8)
  .forEach(([u, s]) => console.log(`${(s / 1000).toFixed(1).padStart(8)} kB  ${u}`));
const kb = (n) => `${(n / 1000).toFixed(1)} kB`;
console.log(`first load: ${kb(total)} (budget ${(BUDGET / 1000).toFixed(0)} kB)`);
let over = total > BUDGET;
const assets = readdirSync(join(ROOT, 'assets'));
for (const lang of LANGS) {
  const part = assets.find((f) => new RegExp(`^signin-${lang}-[\\w-]+\\.js$`).test(f));
  if (!part) {
    console.error(`No sign-in words for ${lang} in the build (signin-${lang}.js).`);
    over = true;
    continue;
  }
  const withPart = total + size(join(ROOT, 'assets', part));
  console.log(`first load in ${lang}: ${kb(withPart)} (with its sign-in words)`);
  if (withPart > BUDGET) over = true;
}
if (over) {
  console.error('First load is over budget.');
  process.exit(1);
}
