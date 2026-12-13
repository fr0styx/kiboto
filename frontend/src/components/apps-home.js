/**
 * Discover's first page (appcv-a, as its board): the Featured card, "Start here" with a few
 * large cards, then a row per category, some of them as a list of short rows. Every figure on it is
 * the catalog's own (its apps and their categories). The picks and their one-line blurbs are
 * Kiboto's own words, not a popularity count: Kiboto keeps no such numbers. The Featured app
 * changes with the week, from a short list of picks.
 */
import { html } from '../html.js';
import { t } from '../i18n.js';
import { appLogoHtml, cardActionHtml, categoryLabel, categoryOf, notCheckedHtml } from './catalog-view.js';

/** Featured, in turn by the week of the year: [catalog id, blurb key, English]. */
export const FEATURED = [
  [
    'immich',
    'acv.ft_immich',
    'Your phone’s photos, backed up at home. Faces, places and shared albums, with no cloud bill.',
  ],
  [
    'jellyfin',
    'acv.ft_jellyfin',
    'Your films, shows and music on every screen in the house, served from your own box.',
  ],
  [
    'homeassistant',
    'acv.ft_homeassistant',
    'Lights, heating and sensors in one place, run at home and not in someone else’s cloud.',
  ],
  ['nextcloud', 'acv.ft_nextcloud', 'Files, calendars and contacts that sync to every phone and laptop in the house.'],
];

/** Start here: good first apps for a home, with a short line each. */
export const START_HERE = [
  ['jellyfin', 'acv.st_jellyfin', 'Watch your films and shows on every screen in the house.'],
  ['homeassistant', 'acv.st_homeassistant', 'Lights, heating and sensors in one place, without the cloud.'],
  ['nextcloud', 'acv.st_nextcloud', 'Files, calendars and contacts that sync to your phone.'],
  ['paperless-ngx', 'acv.st_paperless', 'Scan a letter once, find it again in seconds.'],
];

/** The one line under an app's name on its page: its pick's line, when it is one of the picks. */
export function blurbOf(id) {
  const pick = START_HERE.find(([p]) => p === id) || FEATURED.find(([p]) => p === id);
  return pick ? t(pick[1], pick[2]) : '';
}

/** The categories drawn as a list of short rows (the board's "Smart home"); the others as cards. */
export const LIST_CATS = ['automation', 'network', 'monitoring', 'dev', 'utilities'];

/** One line under each category's title. */
const TAGLINES = {
  media: ['acv.tag_media', 'Films, shows and music on every screen'],
  photos: ['acv.tag_photos', 'Your pictures, kept at home'],
  cloud: ['acv.tag_cloud', 'Your files on every device, no cloud bill'],
  productivity: ['acv.tag_productivity', 'Notes, recipes, money and paperwork'],
  automation: ['acv.tag_automation', 'Run the house from your own box'],
  network: ['acv.tag_network', 'Privacy and safety for every device'],
  monitoring: ['acv.tag_monitoring', 'Keep an eye on what matters'],
  downloads: ['acv.tag_downloads', 'Fetch and sort what you download'],
  dev: ['acv.tag_dev', 'Tools for tinkerers'],
  ai: ['acv.tag_ai', 'Helpers that run on this box'],
  games: ['acv.tag_games', 'Servers for the games you play together'],
  utilities: ['acv.tag_utilities', 'Small tools that do one job well'],
  other: ['acv.tag_other', 'Everything else'],
};

/** The shorter name a category wears in the sidebar and as a phone's chip, where the long one is cut. */
const SHORT = {
  media: ['acv.short_media', 'Media'],
  network: ['acv.short_network', 'Network'],
  ai: ['acv.short_ai', 'AI'],
};

export function shortLabel(cat) {
  const s = SHORT[cat];
  return s ? t(s[0], s[1]) : categoryLabel(cat);
}

export function tagline(cat) {
  const [key, english] = TAGLINES[cat] || TAGLINES.other;
  return t(key, english);
}

/** The week of the year (ISO-ish: Monday starts it), so Featured changes once a week. */
export function weekOf(now = new Date()) {
  const start = Date.UTC(now.getUTCFullYear(), 0, 1);
  const day = Math.floor((now.getTime() - start) / 86400000);
  return Math.floor((day + ((new Date(start).getUTCDay() + 6) % 7)) / 7);
}

/** The picks the catalog really has, in their order: [{ app, blurb }]. */
export function picksOf(list, apps) {
  const byId = new Map((apps || []).map((a) => [a.id, a]));
  return list
    .filter(([id]) => byId.has(id))
    .map(([id, key, english]) => ({ app: byId.get(id), blurb: t(key, english) }));
}

/** The Featured pick shown: the week's, unless the person chose another dot. */
export function featuredIndex(count, chosen = -1, now = new Date()) {
  if (!count) return -1;
  return chosen >= 0 && chosen < count ? chosen : weekOf(now) % count;
}

/** The app's tile: its logo, or its category's sign on the category's colours. */
export function tileHtml(app, cls = 'aps-tile') {
  return html`<span class="${cls}" data-cat="${categoryOf(app)}" aria-hidden="true">${appLogoHtml(app)}</span>`;
}

/**
 * The Featured card: the label, the app's tile and name, the blurb, Install (or Open…), Learn more
 * and the dots that choose another pick. The picture is a calm drawing, not a screenshot: the
 * catalog has none.
 */
export function featuredHtml(picks, index, actionOf) {
  const pick = picks[index];
  if (!pick) return '';
  const { app, blurb } = pick;
  const dots = picks.map(
    (p, i) =>
      html`<button type="button" class="aps-ft-dot" data-ft="${i}" aria-pressed="${String(i === index)}" aria-label="${t('acv.ft_show', 'Show {name}', { name: p.app.name })}"></button>`
  );
  return html`<section class="aps-ft" aria-labelledby="aps-ft-name" data-app-id="${app.id}">
    <div class="aps-ft-art" aria-hidden="true"><div class="aps-ft-screen"><span class="aps-ft-bar"></span><span class="aps-ft-cells">${Array.from({ length: 15 }, () => html`<i></i>`)}</span></div></div>
    <div class="aps-ft-text">
      <span class="aps-ft-label">${t('acv.featured', 'Featured this week')}</span>
      <div class="aps-ft-title">${tileHtml(app, 'aps-tile aps-tile-ft')}<h3 class="aps-ft-name" id="aps-ft-name">${app.name}</h3></div>
      <p class="aps-ft-blurb">${blurb}</p>
      <div class="aps-ft-acts">
        <span class="aps-ft-main">${cardActionHtml(app, { ...actionOf(app), big: true })}</span>
        <a class="aps-ft-more aps-card-link-plain" href="#/apps/app/${encodeURIComponent(app.id)}" data-app-id="${app.id}">${t('acv.learn_more', 'Learn more')}</a>
        <span class="aps-ft-note">${t('acv.free_oss', 'Free · open source')}</span>
      </div>
    </div>
    ${picks.length > 1 ? html`<div class="aps-ft-dots" role="group" data-i18n-aria-label="acv.featured" aria-label="${t('acv.featured', 'Featured this week')}">${dots}</div>` : ''}
  </section>`;
}

/** A section's heading: title, the line under it and "See all". */
export function sectionHead(id, title, line, seeAll = '') {
  return html`<div class="aps-row-head"><h3 class="aps-row-title" id="aps-row-${id}">${title}</h3><span class="aps-row-line">${line}</span>${seeAll}</div>`;
}

/** Start here: four large cards. */
export function startHereHtml(picks, actionOf) {
  if (!picks.length) return '';
  const card = ({ app, blurb }) =>
    html`<article class="catalog-app-card aps-card aps-card-big" data-app-id="${app.id}">
      ${tileHtml(app, 'aps-tile aps-card-logo')}
      <div class="aps-card-text">
        <a class="aps-card-link" href="#/apps/app/${encodeURIComponent(app.id)}" data-app-id="${app.id}">${app.name}</a>
        <p class="aps-card-tag">${blurb}</p>
      </div>
      <div class="aps-card-act">${cardActionHtml(app, actionOf(app))}</div>
    </article>`;
  const all = html`<button type="button" class="aps-see-all" data-cat="*">${t('acv.see_all', 'See all')}</button>`;
  return html`<section class="aps-row aps-start" aria-labelledby="aps-row-start">
    ${sectionHead('start', t('acv.start', 'Start here'), t('acv.start_line', 'Kiboto’s picks for a first app'), all)}
    <div class="aps-grid aps-grid-big">${picks.map(card)}</div>
  </section>`;
}

/** One app as a short row: tile, name, one line and its button. */
export function listRowHtml(app, state) {
  return html`<div class="catalog-app-card aps-card aps-line" data-app-id="${app.id}">
    ${tileHtml(app, 'aps-tile aps-card-logo')}
    <div class="aps-card-text">
      <a class="aps-card-link" href="#/apps/app/${encodeURIComponent(app.id)}" data-app-id="${app.id}">${app.name}</a>${notCheckedHtml(app)}
      <p class="aps-card-tag">${app.description || ''}</p>
    </div>
    <div class="aps-card-act">${cardActionHtml(app, state)}</div>
  </div>`;
}

/** A category's section on the first page: cards, or a list of short rows for LIST_CATS. */
export function categoryRowHtml(id, list, rowApps, card, actionOf) {
  const more =
    list.length > rowApps
      ? html`<button type="button" class="aps-see-all" data-cat="${id}">${t('aps.see_all', 'See all {count}', { count: list.length })}</button>`
      : '';
  const shown = list.slice(0, rowApps);
  const body = LIST_CATS.includes(id)
    ? html`<div class="aps-lines">${shown.map((a) => listRowHtml(a, actionOf(a)))}</div>`
    : html`<div class="aps-grid">${shown.map((a) => card(a))}</div>`;
  return html`<section class="aps-row" aria-labelledby="aps-row-${id}">${sectionHead(id, categoryLabel(id), tagline(id), more)}${body}</section>`;
}
