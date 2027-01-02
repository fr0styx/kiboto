/**
 * App Center's catalog: categories, filtering, the installed match and the app card (appui-a: logo,
 * name, one line and one button). The server sends the templates (backend/services/catalog_templates.py).
 */
import { t } from '../i18n.js';
import { signedUrl } from '../signed-url.js';
import { html } from '../html.js';
import { catSvg } from './apps-icons.js';

/** Categories in display order: [id, translation key, English label, emoji] */
export const CATALOG_CATEGORIES = [
  ['media', 'catalog.cat_media', 'Media & Streaming', '🎬'],
  ['photos', 'catalog.cat_photos', 'Photos', '📸'],
  ['cloud', 'catalog.cat_cloud', 'Cloud & Files', '☁️'],
  ['productivity', 'catalog.cat_productivity', 'Productivity', '📝'],
  ['automation', 'catalog.cat_automation', 'Smart Home', '⚡'],
  ['network', 'catalog.cat_network', 'Network & Security', '🛡️'],
  ['monitoring', 'catalog.cat_monitoring', 'Monitoring', '📈'],
  ['downloads', 'catalog.cat_downloads', 'Downloads', '📥'],
  ['dev', 'catalog.cat_dev', 'Developer', '🧑‍💻'],
  ['ai', 'catalog.cat_ai', 'AI & Search', '🤖'],
  ['games', 'catalog.cat_games', 'Games', '🎮'],
  ['utilities', 'catalog.cat_utilities', 'Utilities', '🛠️'],
  ['other', 'catalog.cat_other', 'Other', '📦'],
];
const BY_ID = Object.fromEntries(CATALOG_CATEGORIES.map((c) => [c[0], c]));

/** The "Kiboto picks" filter beside the categories (mkt-p): community apps Kiboto reviewed by hand. */
export const PICKS = 'picks';

/** Whether the app is a Kiboto pick (its own source, catalog_picks on the server). */
export function isPick(app) {
  const trust = app && app.trust;
  return Boolean(app) && (app.source_id === PICKS || (trust && typeof trust === 'object' && trust.source === PICKS));
}

/** The category an app is listed under: its own when Kiboto knows it, else Other. */
export function categoryOf(app) {
  const cat = app && app.category;
  return cat && BY_ID[cat] ? cat : 'other';
}

export function categoryLabel(cat) {
  if (cat === PICKS) return t('kpk.label', 'Kiboto picks');
  const c = BY_ID[cat] || BY_ID.other;
  return t(c[1], c[2]);
}

/** Image name without registry defaults or tag, for matching installed containers. */
export function imageRepo(image) {
  return String(image || '')
    .toLowerCase()
    .replace(/@sha256:[a-f0-9]+$/, '')
    .replace(/:[^/:]+$/, '')
    .replace(/^(docker\.io\/)?(library\/)?/, '');
}

/** True when a container on this host runs the app's image. */
export function isInstalled(app, containers) {
  return Boolean(installedContainer(app, containers));
}

/** The installed container made from this catalog app, or null. */
export function installedContainer(app, containers) {
  const repo = imageRepo(app.image);
  if (!repo) return null;
  return (containers || []).find((c) => imageRepo(c.image || c.Image) === repo) || null;
}

/** A look-up of installed containers by image, built once per list: (app) => container | null.
 *  The grid searched every container for every card on every key typed in the search. */
export function installedIndex(containers) {
  const byRepo = new Map();
  for (const c of containers || []) {
    const repo = imageRepo(c.image || c.Image);
    if (repo && !byRepo.has(repo)) byRepo.set(repo, c);
  }
  return (app) => byRepo.get(imageRepo(app && app.image)) || null;
}

/** The page of an installed, running app, for the card's Open (SET-25); '' when there is none. */
export function appPageUrl(container, host = typeof window !== 'undefined' ? window.location.hostname : '') {
  if (!container || container.state !== 'running' || !container.webui_url) return '';
  const url = String(container.webui_url).replace('[HOST]', host);
  return /^https?:\/\//i.test(url) ? url : '';
}

/** Catalog metadata is usually English. Match translated topics against the app's own
 *  words, so a recipe search finds recipe managers, not every productivity app. */
function searchWords(query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return [];
  /** @type {Array<[string, RegExp]>} */
  const topics = [
    [t('tags.recipe', 'Recipes'), /\brecipes?\b/],
    ['菜谱', /\brecipes?\b/], // the Chinese search hint uses this synonym for 食谱
    [t('catalog.cat_photos', 'Photos'), /\bphotos?\b/],
    [t('catalog.sf_music', 'Music'), /\bmusic\b/],
    [t('catalog.sf_movies', 'Movies'), /\b(?:movies?|films?)\b/],
    [t('catalog.sf_podcasts', 'Podcasts'), /\bpodcasts?\b/],
    [t('catalog.sf_books', 'Books'), /\bbooks?\b/],
    [t('catalog.sf_audiobooks', 'Audiobooks'), /\baudiobooks?\b/],
    [t('catalog.sf_files', 'Files'), /\bfiles?\b/],
  ];
  return q.split(/\s+/).map((word) => ({
    word,
    patterns: topics.filter(([label]) => label.toLowerCase().includes(word)).map(([, pattern]) => pattern),
  }));
}

/** Apps matching a category and a search, including translated descriptions on the home page. */
export function filterCatalog(apps, cat, query, blurbs = new Map()) {
  const words = searchWords(query);
  return (apps || []).filter((app) => {
    if (cat === PICKS) {
      if (!isPick(app)) return false;
    } else if (cat && cat !== 'all' && categoryOf(app) !== cat) return false;
    if (!words.length) return true;
    const hay = [
      app.name,
      app.description,
      blurbs.get(app.id),
      app.id,
      app.image,
      app.source_name,
      categoryLabel(app.category),
      ...(app.tags || []),
    ]
      .join(' ')
      .toLowerCase();
    return words.every(({ word, patterns }) => hay.includes(word) || patterns.some((pattern) => pattern.test(hay)));
  });
}

/** How many apps each category has: { id: count }. */
export function categoryCounts(apps) {
  const counts = {};
  for (const app of apps || []) counts[categoryOf(app)] = (counts[categoryOf(app)] || 0) + 1;
  return counts;
}

/** A logo from the web goes through Kiboto, so the browser never asks a third party (SEC-38). */
export function logoSrc(url) {
  return /^https?:\/\//i.test(url || '') ? `/api/docker/catalog/logo?url=${encodeURIComponent(url)}` : url || '';
}

/** The app's logo, or its category's sign when it has none (or the logo does not load). The sign
 *  sits on the tile's colours (apps-store-lazy.css .aps-tile[data-cat]). */
export function appLogoHtml(app) {
  const icon = catSvg(categoryOf(app), 'aps-logo-ic');
  return app && app.logo
    ? html`<img src="${signedUrl(logoSrc(app.logo))}" alt="" loading="lazy" decoding="async" data-img-fallback="hide-show-next:flex" /><span class="aps-logo-sign aps-logo-spare">${icon}</span>`
    : html`<span class="aps-logo-sign">${icon}</span>`;
}

const CURATED = ['curated', 'builtin', 'built-in', 'kiboto'];

/** Whether Kiboto checked the app (its own catalog); false for community and added apps, null when
 *  the server says nothing about it, or for a Kiboto pick (reviewed by hand, marked on its own). */
export function isChecked(app) {
  const trust = app && app.trust;
  if (!trust || typeof trust !== 'object' || isPick(app)) return null;
  return CURATED.includes(String(trust.source || '').toLowerCase());
}

/** The one mark a card may carry (owner's answer, 8 Dec): "Not checked" on an app Kiboto did not
 *  check. Those come only from a community source someone turned on, or from a file added here. */
export function notCheckedHtml(app) {
  if (isPick(app))
    return html`<span class="aps-mark" title="${t('kpk.mark_hint', 'Made by other people; Kiboto reviewed what it asks for before listing it')}" data-i18n-title="kpk.mark_hint">${t('kpk.mark', 'Kiboto pick')}</span>`;
  return isChecked(app) === false
    ? html`<span class="aps-mark" title="${t('aps.not_checked_hint', 'Made by other people; Kiboto did not review it')}" data-i18n-title="aps.not_checked_hint">${t('aps.not_checked', 'Not checked')}</span>`
    : '';
}

/** The card's one button for what the app is to this machine: Install, Open, Update, or the install
 *  under way with its progress filling the pill; none for someone who can't install. Soft pills, as
 *  the board: Install in the accent's colour, Open plain, Update amber. `big`: the Featured card's. */
export function cardActionHtml(app, { action = 'install', openUrl = '', pct = 0, big = false } = {}) {
  const name = app.name || app.id;
  const size = big ? ' is-big' : '';
  if (action === 'open' && openUrl)
    return html`<a class="aps-pill aps-act catalog-open${size}" href="${openUrl}" target="_blank" rel="noopener noreferrer" aria-label="${t('apps.open_name', 'Open {name}', { name })}">${t('apps.open', 'Open')}</a>`;
  if (action === 'open' || action === 'show')
    return html`<button type="button" class="aps-pill aps-act aps-act-show${size}" data-appid="${app.id}" aria-label="${t('aps.open_installed', 'Open {name} in Installed', { name })}" title="${t('aps.open_installed_hint', 'It is stopped or has no web page: see it in Installed')}" data-i18n-title="aps.open_installed_hint">${t('apps.open', 'Open')}</button>`;
  if (action === 'update')
    return html`<button type="button" class="aps-pill aps-act aps-act-update${size}" data-appid="${app.id}" aria-label="${t('aps.update_named', 'Update {name}', { name })}">${t('dkt.update_badge', 'Update')}</button>`;
  if (action === 'installing')
    return html`<button type="button" class="aps-pill aps-act aps-act-installing${size}" data-appid="${app.id}" data-pct="${String(pct)}" aria-label="${t('aps.installing_named', 'Installing {name}: {pct}%. Show its progress', { name, pct })}"><span class="aps-pill-fill" aria-hidden="true"></span><span class="aps-pill-words">${t('aps.installing', 'Installing… {pct}%', { pct })}</span></button>`;
  if (action === 'install')
    return html`<button type="button" class="aps-pill aps-act aps-act-install btn-deploy-app${size}" data-appid="${app.id}" aria-label="${t('aps.install_named', 'Install {name}', { name })}">${t('catalog.install', 'Install')}</button>`;
  return '';
}

/** Fills each install pill to its percent (a custom property: the page carries no inline styles). */
export function fillPills(root) {
  for (const el of /** @type {NodeListOf<HTMLElement>} */ (root ? root.querySelectorAll('[data-pct]') : []))
    el.style.setProperty('--aps-pct', `${Math.max(0, Math.min(100, Number(el.dataset.pct) || 0))}%`);
}

/** One app card: logo, name, one line about it, the "Not checked" mark where it applies and one
 *  button. The name is the link to the app's page and its click area covers the whole card. Keeps
 *  the .catalog-app-card / .btn-deploy-app hooks. */
export function catalogCardHtml(app, opts = {}) {
  return html`
    <article class="catalog-app-card aps-card${opts.action === 'open' || opts.action === 'show' || opts.action === 'update' ? ' is-installed' : ''}" data-app-id="${app.id}">
      <span class="aps-card-logo aps-tile" data-cat="${categoryOf(app)}" aria-hidden="true">${appLogoHtml(app)}</span>
      <div class="aps-card-text">
        <a class="aps-card-link" href="#/apps/app/${encodeURIComponent(app.id || '')}" data-app-id="${app.id}">${app.name || app.id}</a>
        <p class="aps-card-tag">${app.description || ''}</p>
        ${notCheckedHtml(app)}
      </div>
      <div class="aps-card-act">${cardActionHtml(app, opts)}</div>
    </article>`;
}
