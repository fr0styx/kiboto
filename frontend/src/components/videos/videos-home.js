/**
 * The Videos window's views: Home (the library line, the Up next banner, then rows: Up next with one
 * card per show, new episodes grouped by show, new films, new home videos, My list and the family
 * lists; videos-tiles.js draws them, videos-rows.js moves through them), Films, TV shows and a show's seasons, Home videos by month, Folders inside folders,
 * a film's detail page, search, a list and Video settings (videos-settings.js: the folders, and for
 * administrators TMDb, OpenSubtitles, age limits and sharing; each person's own part). Everything comes
 * from GET /api/videos/* (the NAS reads its index and the person's records, never a folder), so
 * opening the app wakes no drive. A poster the NAS can't give without waking a drive is a plain card.
 *
 * Moving between views keeps a trail: Back returns to the view before at the place it was scrolled
 * to; a section tab starts a new trail. Only the window's content area scrolls (never the page), so
 * on phones the bar and the tabs stay where they are.
 */
import { api } from '../../api.js';
import { invalidateSwrPrefix, isSwrSame, readSwr, writeSwr } from '../../app-swr.js';
import { signedUrl } from '../../signed-url.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showActionToast, showDangerConfirm, showPromptToast, showToast } from '../../toast.js';
import { bindLongPress, changeList, listName, mark, menuEntries, openMenu } from './videos-actions.js';
import { detailEntries, detailHtml, loadInfo } from './videos-detail.js';
import { POLL_MS, downloadCopy, errorText, offlineAct, offlineActive, offlineLine } from './videos-offline.js';
import { whyText } from './videos-library.js';
import {
  AZ_MIN,
  arrange,
  chipKeys,
  filterEntries,
  gridHtml,
  gridShape,
  jumpTo,
  letterOf,
  monthsHtml,
  savedView,
  saveView,
  toolsHtml,
} from './videos-sections.js';
import { firstSeason, showEntries, showHtml } from './videos-show.js';
import { bindRows } from './videos-rows.js';
import {
  cardHtml,
  cardTitle,
  leftText,
  newShowHtml,
  rowHtml,
  rowShape,
  shownName,
  showCardHtml,
  spotHtml,
  statusHtml,
  statusWords,
} from './videos-tiles.js';

export { cardHtml, cardTitle, pctStep, shownName, showCardHtml } from './videos-tiles.js';

export const SEARCH_DELAY_MS = 250;
export const TABS = ['home', 'films', 'shows', 'clips', 'folders'];
const SWR_KEYS = {
  home: 'videos:home',
  films: 'videos:section:film',
  shows: 'videos:section:show',
  clips: 'videos:section:home',
};

function folderOf(path) {
  const parts = String(path || '').split('/');
  return parts.length > 2 ? parts[parts.length - 2] : '';
}

const lastPart = (path) =>
  String(path || '')
    .split('/')
    .filter(Boolean)
    .pop() || String(path || '');

export function folderCardHtml(f) {
  return html`<li class="vapp-item">
    <button type="button" class="vapp-card is-folder" data-vapp-folder="${f.path}" title="${f.path}">
      <span class="vapp-poster" aria-hidden="true">
        ${f.poster_url ? html`<img class="vapp-img" src="${signedUrl(f.poster_url)}" alt="" loading="lazy" decoding="async">` : ''}
        <svg class="vapp-ph" viewBox="0 0 24 24"><use href="#i-video"/></svg>
      </span>
      <span class="vapp-name">${f.name}</span>
      <span class="vapp-sub">${[f.parent, t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: f.count || 0 })].filter(Boolean).join(' · ')}</span>
    </button>
  </li>`;
}

function section(key, title, cards, opts = /** @type {{wide?: boolean, more?: string, moreText?: string}} */ ({})) {
  if (!cards.length) return '';
  return html`<section class="vapp-section" aria-labelledby="vapp-h-${key}">
    <div class="vapp-section-head">
      <h2 class="vapp-h" id="vapp-h-${key}">${title}</h2>
      ${opts.more ? html`<button type="button" class="vapp-link" data-vapp-go="${opts.more}">${opts.moreText || t('vhome.see_all', 'See all')}</button>` : ''}
    </div>
    <ul class="vapp-row${opts.wide ? ' is-grid' : ''}" role="list" data-vapp-row="${key}">${cards}</ul>
  </section>`;
}

/** Films and episodes open their page; home videos and the rows that resume play at once. */
const opensPage = (item) => item.kind === 'film' || item.kind === 'episode';

/** A row of videos on Home, tall only when every tile in it has a real poster; opts.spoilers: the
 * person hides spoilers (A11-QA-11). */
function videoRow(
  key,
  title,
  items,
  opts = /** @type {{play?: boolean, more?: string, moreText?: string, note?: string, spoilers?: boolean, eager?: {left: number}}} */ ({})
) {
  const shape = opts.play ? 'wide' : rowShape(items);
  const spoilers = Boolean(opts.spoilers);
  const eager = opts.eager;
  const cards = items.map((i) =>
    cardHtml(i, folderOf(i.path), {
      detail: !opts.play && opensPage(i),
      shape,
      spoilers,
      eager: eager ? eager.left-- > 0 : false,
    })
  );
  return rowHtml(key, title, cards, { shape, more: opts.more, moreText: opts.moreText, note: opts.note });
}

function listsHtml(lists, spoilers = false, eager = undefined) {
  return (lists || [])
    .filter((l) => l.items && l.items.length)
    .map((l) =>
      videoRow(`list-${l.id}`, listName(l), l.items, {
        spoilers,
        eager,
        more: `list:${l.id}`,
        moreText: l.count > l.items.length ? t('vhome.see_all_n', 'See all {n}', { n: l.count }) : '',
      })
    );
}

/** The line that tells a person with an age limit that some videos are hidden from them. */
export function limitNote(d) {
  return d && d.limited
    ? html`<p class="vapp-note is-top" data-vapp-limited>${t('vmeta.limited', 'Some videos are hidden by the age limit set for you.')}</p>`
    : '';
}

/**
 * The home from GET /api/videos/home: the library line, the Up next banner, then the rows (Up next
 * plays at once; new episodes open their show; new films and the lists open a film's page).
 * `spoilers`: the person hides spoilers (their Videos view), kept here as on a show's page (A11-QA-11).
 */
export function homeHtml(data, spoilers = false) {
  const d = data || {};
  const up = d.up_next || [];
  const eager = { left: 6 };
  const upRow = videoRow('up', t('vhome.next_up', 'Up next'), up, {
    play: true,
    spoilers,
    eager,
    note: t('vhome.note_up', 'One card per show, newest first'),
  });
  const shows = (d.new_shows || []).map((g) => newShowHtml(g, spoilers, eager.left-- > 0));
  const rows = [
    upRow,
    rowHtml('new-shows', t('vhome.new_episodes', 'New episodes'), shows, {
      shape: 'wide',
      note: t('vhome.note_new', 'Grouped by show'),
      more: 'shows',
    }),
    videoRow('new-films', t('vhome.new_films', 'New films'), d.new_films || [], { eager }),
    videoRow('new-home', t('vhome.new_home', 'New home videos'), d.new_home || [], { play: true, eager }),
    ...listsHtml(d.lists, spoilers, eager),
  ].filter(Boolean);
  if (!rows.length) return html`${statusHtml(d.status, d.can_manage)}${emptyHtml(d)}`;
  return html`${statusHtml(d.status, d.can_manage)}${limitNote(d)}${spotHtml(up[0], spoilers)}${rows}
    ${d.can_make_lists ? html`<div class="vapp-actions is-foot"><button type="button" class="btn-pill-toggle is-ghost is-small" data-vapp-new-list>${t('vlist.new', 'New family list…')}</button></div>` : ''}
    ${d.indexed ? '' : html`<p class="vapp-note">${t('vapp.not_indexed', 'New videos and your folders appear once Kib has looked through your folders.')}</p>`}`;
}

/** Nothing to show yet: the reason, and where to go from here. */
export function emptyHtml(d = /** @type {any} */ ({})) {
  const why =
    whyText(d.why, d.can_manage) ||
    (d.indexed
      ? t('vapp.none', 'No videos found in your folders yet.')
      : t(
          'vapp.none_unindexed',
          'Your videos show here once Kib has looked through your folders. Until then, open a film in Files.'
        ));
  return html`<div class="vapp-empty">
    <svg class="vapp-empty-ic" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-video"/></svg>
    <p>${why}</p>
    <div class="vapp-actions is-center">
      <button type="button" class="btn-pill-toggle${d.can_manage ? ' is-primary' : ''}" data-vapp-go="settings">${t('vset.title', 'Cinema settings')}</button>
      <button type="button" class="btn-pill-toggle" data-vapp-files>${t('vapp.open_files', 'Open Files')}</button>
    </div>
  </div>`;
}

/** A list of videos as a grid (a folder's, a list's, search results). */
export function listHtml(items, emptyText) {
  if (!items.length) return html`<p class="vapp-note">${emptyText}</p>`;
  return html`<ul class="vapp-row is-grid" role="list">${items.map((i) => cardHtml(i, leftText(i.progress), { detail: opensPage(i) }))}</ul>`;
}

/** A section (films, shows, home) with its toolbar, sorted and filtered as the person chose. */
export function sectionHtml(kind, all, view) {
  if (!all.length) {
    return html`<p class="vapp-note">${
      {
        films: t(
          'vsec.no_films',
          'No films yet. Kiboto calls a video a film when its name has a year, it has a movie.nfo, or it sits in a Films folder.'
        ),
        shows: t('vsec.no_shows', 'No TV shows yet. Kiboto finds episodes by names like S01E02 or Season folders.'),
        home: t('vsec.no_home', 'No home videos yet. Videos from phones and cameras show here by month.'),
      }[kind]
    }</p>`;
  }
  const shown = arrange(all, kind, view);
  const az = view.sort === 'name' && shown.length > AZ_MIN;
  const letter = (i) => (az ? letterOf(kind === 'shows' ? i.name : i.title || i.name) : '');
  const shape = gridShape(shown, kind); // tall only when every tile has a real poster
  let cardIdx = 0;
  const card = (i) => {
    const eager = cardIdx++ < 6;
    return kind === 'shows'
      ? showCardHtml(i, letter(i), shape, eager)
      : cardHtml(i, '', { detail: kind === 'films', letter: letter(i), shape, eager });
  };
  const body = !shown.length
    ? html`<p class="vapp-note">${t('vsec.none_match', 'Nothing here matches. Show all to see everything.')}</p>`
    : kind === 'home'
      ? monthsHtml(shown, card, view)
      : gridHtml(shown.map(card), shape, view);
  return html`${toolsHtml(kind, all, shown, view)}${body}`;
}

function folderPageHtml(d) {
  const folders = (d.folders || []).map(folderCardHtml);
  const items = d.items || [];
  if (!d.path && !folders.length)
    return html`<p class="vapp-note">${t('vsec.no_folders', 'No folder holds videos you may open yet.')}</p>`;
  return html`${d.path ? html`<div class="vapp-tools"><button type="button" class="btn-pill-toggle" data-vapp-files="${d.path}">${t('vapp.show_in_files', 'Show in Files')}</button></div>` : ''}
    ${folders.length ? html`<ul class="vapp-row is-grid is-folders" role="list">${folders}</ul>` : ''}
    ${d.path && (items.length || !folders.length) ? listHtml(items, t('vapp.folder_empty', 'Kib knows no videos in this folder yet. Show it in Files to see everything in it.')) : ''}`;
}

function searchPageHtml(d) {
  const g = d.groups || { shows: [], films: [], episodes: [], home: d.items || [] };
  const spoken = d.spoken || [];
  const any = g.shows.length + g.films.length + g.episodes.length + g.home.length + spoken.length;
  if (!any)
    return html`<p class="vapp-note">${t('vhome.no_results', 'No video matches that. Search looks in titles, show names and file names.')}</p>`;
  return html`${section(
    's-shows',
    t('vsec.shows', 'TV shows'),
    g.shows.map((s) => showCardHtml(s)),
    { wide: true }
  )}
    ${section(
      's-films',
      t('vsec.films', 'Films'),
      g.films.map((i) => cardHtml(i, '', { detail: true })),
      { wide: true }
    )}
    ${section(
      's-eps',
      t('vsec.episodes', 'Episodes'),
      g.episodes.map((i) => cardHtml(i, '', { detail: true })),
      { wide: true }
    )}
    ${section(
      's-home',
      t('vsec.home', 'Home videos'),
      g.home.map((i) => cardHtml(i, folderOf(i.path))),
      { wide: true }
    )}
    ${section(
      's-spoken',
      t('vhome.spoken', 'Said in these videos'),
      spoken.map((i) => cardHtml(i, '', { detail: opensPage(i) })),
      { wide: true }
    )}`;
}

function listPageHtml(list) {
  if (!list) return html`<p class="vapp-note" role="alert">${t('vlist.gone', 'This list is gone.')}</p>`;
  const manage = list.family && list.can_edit;
  return html`${
    manage
      ? html`<div class="vapp-tools vapp-actions"><button type="button" class="btn-pill-toggle is-small" data-vapp-list-rename="${list.id}">${t('vlist.rename', 'Rename')}</button>
        <button type="button" class="btn-pill-toggle is-small is-ghost" data-vapp-list-delete="${list.id}">${t('vlist.delete', 'Delete list')}</button></div>`
      : ''
  }
    ${list.family ? html`<p class="vapp-note is-top">${t('vlist.family_note', 'Everyone in the household sees this list, each person only the videos they may open.')}</p>` : ''}
    ${listHtml(list.items || [], list.family ? t('vlist.empty_family', 'Nothing in this list yet. Add videos from their ⋯ menu.') : t('vlist.empty_mine', 'Nothing in My list yet. Add videos from their ⋯ menu.'))}`;
}

const failed = () =>
  html`<p class="vapp-note" role="alert">${t('vapp.load_failed', "Your videos couldn't be loaded. Try again in a moment.")}</p>`;

/** Lightweight CSS-only placeholder cards on cold open without SWR (never uses .vapp-card/.vapp-spot/.vapp-shelf). */
export function coldPlaceholderHtml(view) {
  const tile = (wide) =>
    html`<div class="vapp-skel-tile${wide ? ' is-wide' : ''}"><span class="vapp-skel-art"></span><span class="vapp-skel-line"></span><span class="vapp-skel-line is-short"></span></div>`;
  if (view === 'home') {
    return html`<div class="vapp-skel" aria-hidden="true">
      <div class="vapp-skel-status"></div>
      <div class="vapp-skel-hero"></div>
      <div class="vapp-skel-head"></div>
      <div class="vapp-skel-row">${Array.from({ length: 5 }, () => tile(true))}</div>
      <div class="vapp-skel-head"></div>
      <div class="vapp-skel-row">${Array.from({ length: 6 }, () => tile(false))}</div>
    </div>`;
  }
  const wide = view === 'clips';
  return html`<div class="vapp-skel" aria-hidden="true">
    <div class="vapp-skel-tools"></div>
    <div class="vapp-skel-grid${wide ? ' is-wide' : ''}">${Array.from({ length: 8 }, () => tile(wide))}</div>
  </div>`;
}

/**
 * The window's views in one element and moving between them.
 * host: {body, heading, back, search, find?, findOpen?, status?, tabs?, settings?, root?, open(path, name, gallery, opts),
 *        files(path), download?(path, name)}
 */
export function createHome(host, get = (u) => api.get(u)) {
  const st = {
    cur: { view: 'home', arg: '' },
    stack: /** @type {{view: string, arg: string, scroll: number}[]} */ ([]),
    seq: 0,
    timer: /** @type {any} */ (null),
    offTimer: /** @type {any} */ (null), // asks again while the film's copy to watch offline is made
    data: /** @type {any} */ (null),
    items: /** @type {any[]} */ ([]),
    byPath: new Map(),
    look: { ...savedView(), decade: '', genre: '' },
    factsOpen: false, // the detail page's Details section, kept open across its repaints
    season: /** @type {any} */ (null),
    info: /** @type {any} */ (null),
    plays: { asleep: false, plays: null, checking: false },
    lists: /** @type {any[] | null} */ (null),
    lib: /** @type {any} */ (null),
    unrows: /** @type {null | (() => void)} */ (null), // undoes the rows' keys and side-scroll cues
    setMod: /** @type {any} */ (null),
    rendered: /** @type {{view: string, arg: string} | null} */ (null),
  };
  const enc = encodeURIComponent;
  const root = () => host.root || host.body;

  function listsNow() {
    if (st.lists) return Promise.resolve(st.lists);
    return get('/api/videos/lists').then((r) => (st.lists = (r && r.lists) || []));
  }

  // each view: what it loads, its heading, its markup and the videos it shows
  const VIEWS = {
    home: {
      load: () => get('/api/videos/home'),
      title: () => t('vapp.title', 'Cinema'),
      paint: (d) => homeHtml(d, st.look.spoilers),
      items: (d) => [
        ...(d.up_next || []),
        ...(d.new_films || []),
        ...(d.new_home || []),
        ...(d.lists || []).flatMap((l) => l.items || []),
      ],
    },
    films: sectionView('films', t('vsec.films', 'Films')),
    shows: sectionView('shows', t('vsec.shows', 'TV shows')),
    clips: sectionView('home', t('vsec.home', 'Home videos')),
    folders: {
      load: () => get('/api/videos/folder'),
      title: () => t('vsec.folders', 'Folders'),
      paint: folderPageHtml,
      items: () => [],
    },
    folder: {
      load: (p) => get(`/api/videos/folder?path=${enc(p)}`),
      title: (p) => lastPart(p),
      paint: (d) => folderPageHtml({ ...d, path: d.path || st.cur.arg }),
      items: (d) => d.items || [],
    },
    show: {
      load: (k) => get(`/api/videos/show?key=${enc(k)}`),
      title: (k, d) => (d && d.name) || '',
      paint: (d) => showHtml(d, st.season ?? firstSeason(d), st.look.spoilers),
      items: (d) => (d.seasons || []).flatMap((s) => s.episodes),
    },
    detail: {
      load: (p) => Promise.all([get(`/api/videos/item?path=${enc(p)}`), listsNow().catch(() => [])]).then(([d]) => d),
      title: (p, d) => (d && d.item ? cardTitle(d.item) : shownName(lastPart(p))),
      paint: (d) =>
        detailHtml(d, st.info, st.plays, st.lists || [], { open: st.factsOpen, spoilers: st.look.spoilers }),
      items: (d) => [d.item],
    },
    settings: {
      load: async () => {
        st.setMod = st.setMod || (await import('./videos-settings.js'));
        return st.setMod.loadSettings(get);
      },
      title: () => t('vset.title', 'Cinema settings'),
      paint: (d) => st.setMod.settingsHtml({ ...d, view: st.look }),
      items: () => [],
    },
    search: {
      load: (q) => get(`/api/videos/search?q=${enc(q)}`),
      title: (q) => t('vhome.results', 'Results for “{q}”', { q }),
      paint: searchPageHtml,
      items: (d) => [...(d.items || []), ...(d.spoken || [])],
    },
    list: {
      load: (id) => {
        st.lists = null;
        return listsNow().then((all) => all.find((l) => String(l.id) === String(id)) || null);
      },
      title: (id, d) => (d ? listName(d) : ''),
      paint: listPageHtml,
      items: (d) => (d && d.items) || [],
    },
  };

  function sectionView(kind, title) {
    return {
      load: () => get(`/api/videos/section?kind=${kind}`),
      title: () => title,
      paint: (d) => html`${limitNote(d)}${sectionHtml(kind, (kind === 'shows' ? d.shows : d.items) || [], st.look)}`,
      items: (d) => (kind === 'shows' ? [] : d.items || []),
    };
  }

  function say(markup) {
    host.body.innerHTML = String(markup);
    host.body.setAttribute('aria-busy', 'false');
  }

  function rootView() {
    return st.stack.length ? st.stack[0].view : st.cur.view;
  }

  function chrome() {
    host.back.hidden = !st.stack.length;
    // Video settings are a page of their own: no section tab is "current", and Back says where it goes.
    // One header row: the tabs on a section, Back and the page's name on a page opened from one.
    const inSettings = st.cur.view === 'settings';
    // the settings page draws its own header (Back, Settings, For me | Household…), as the board does
    host.root?.classList.toggle('is-vset', inSettings);
    if (host.tabs) host.tabs.hidden = inSettings || (st.stack.length > 0 && st.cur.view !== 'search');
    (host.find || host.search).hidden = inSettings;
    if (host.findOpen) host.findOpen.hidden = inSettings;
    if (host.find && st.cur.view === 'search') host.find.classList.add('is-open'); // its words stay in view
    host.back.textContent = inSettings ? t('vset.back', 'Back to videos') : t('vapp.back', 'Back');
    const tab = rootView();
    host.tabs?.querySelectorAll('[data-vapp-tab]').forEach((b) => {
      const on = /** @type {HTMLElement} */ (b).dataset.vappTab === tab;
      b.toggleAttribute('data-focus-first', on); // opening the window puts focus here, not in the search box
      if (on) b.setAttribute('aria-current', 'page');
      else b.removeAttribute('aria-current');
    });
    host.settings?.setAttribute('aria-pressed', inSettings ? 'true' : 'false');
    syncPhoneHeader();
  }

  function syncPhoneHeader(titleOverride = '') {
    if (!document.body.classList.contains('phone-shell')) return;
    const pageId = host.root?.id || 'videos-window';
    const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
    if (!ps?.setHeader) return;
    const drilled = st.stack.length > 0 || st.cur.view === 'settings';
    if (!drilled) {
      ps.clearHeader?.(pageId);
      return;
    }
    const title =
      titleOverride ||
      host.heading.textContent?.trim() ||
      (st.cur.view === 'settings' ? t('vset.title', 'Cinema settings') : t('vapp.title', 'Cinema'));
    ps.setHeader({
      pageId,
      title,
      onBack: () => {
        if (st.cur.view === 'search') host.search.value = '';
        back();
      },
    });
  }

  /** Shows the data loaded for the current view again (after a sort, a season, a mark). */
  function paint() {
    const v = VIEWS[st.cur.view];
    const d = st.data;
    st.items = v.items(d) || [];
    st.byPath = new Map(st.items.filter(Boolean).map((i) => [i.path, i]));
    st.unrows?.();
    say(v.paint(d));
    st.rendered = { view: st.cur.view, arg: st.cur.arg };
    st.unrows = bindRows(host.body);
    topStatus();
    const nextTitle = v.title(st.cur.arg, d);
    host.heading.textContent = nextTitle;
    syncPhoneHeader(nextTitle);
  }

  /** On a phone the library's button (a moon with the sleeping drives, else the folders) sits in the
   *  header row beside search, as the VideosPhone board draws it; Home only. */
  function topStatus() {
    if (!host.status) return;
    const btn = st.cur.view === 'home' ? host.body.querySelector('[data-vapp-status-open]') : null;
    host.status.replaceChildren(...(btn ? [btn.cloneNode(true)] : []));
  }

  /** The search box on a phone opens from its round button (and closes again while empty). */
  function toggleFind() {
    if (!host.find || !host.findOpen) return;
    const open = !host.find.classList.contains('is-open');
    host.find.classList.toggle('is-open', open);
    host.findOpen.setAttribute('aria-expanded', String(open));
    if (open) host.search.focus();
  }

  function counts(d) {
    if (!d || !d.counts || !host.tabs) return;
    const has = { films: d.counts.films, shows: d.counts.shows, clips: d.counts.home };
    for (const [tab, n] of Object.entries(has)) {
      const b = /** @type {HTMLElement | null} */ (host.tabs.querySelector(`[data-vapp-tab="${tab}"]`));
      if (b) b.hidden = !n && d.indexed;
    }
  }

  async function render(scroll = 0) {
    const my = ++st.seq;
    const { view, arg } = st.cur;
    const v = VIEWS[view];
    const cacheKey = SWR_KEYS[view] || '';
    st.lib?.destroy();
    st.lib = null;
    chrome();
    const initialTitle = v.title(arg, null);
    host.heading.textContent = initialTitle;
    syncPhoneHeader(initialTitle);

    const cached = cacheKey ? readSwr(cacheKey) : null;
    const hasCached = Boolean(cached && cached.data != null);
    const sameRendered = Boolean(
      cacheKey && st.rendered && st.rendered.view === view && st.rendered.arg === arg && st.data != null
    );
    let prevData = null;

    if (hasCached) {
      prevData = cached.data;
      st.data = cached.data;
      if (view === 'home') {
        counts(cached.data);
        st.lists = null;
      }
      paint();
      host.body.scrollTop = scroll;
    } else if (sameRendered) {
      prevData = st.data;
    } else if (view === 'home' || view === 'films' || view === 'shows' || view === 'clips') {
      st.rendered = null;
      st.unrows?.();
      st.unrows = null;
      host.body.innerHTML = String(coldPlaceholderHtml(view));
      host.body.setAttribute('aria-busy', 'true');
    } else {
      st.rendered = null;
      host.body.setAttribute('aria-busy', 'true');
    }

    try {
      const d = await v.load(arg);
      if (my !== st.seq) return;
      if (cacheKey && d != null) writeSwr(cacheKey, d);
      const hadPainted = hasCached || sameRendered;
      if (cacheKey && hadPainted && isSwrSame(prevData, d)) {
        host.body.setAttribute('aria-busy', 'false');
        return;
      }
      const keepScroll = hadPainted ? host.body.scrollTop : scroll;
      st.data = d;
      if (view === 'home') {
        counts(d);
        st.lists = null; // the home's lists are previews; the menu asks for the whole lists
      }
      if (view === 'detail' && d) {
        st.plays = d.asleep
          ? { asleep: true, plays: null, checking: false }
          : st.info
            ? { ...st.plays, asleep: false, checking: false }
            : { asleep: false, plays: null, checking: true };
      }
      paint();
      host.body.scrollTop = keepScroll;
      after(view, d, my);
    } catch (err) {
      if (my !== st.seq) return;
      const status = Number(/** @type {any} */ (err)?.status || 0);
      if (status === 403) invalidateSwrPrefix('videos:');
      if ((hasCached || sameRendered) && status !== 401 && status !== 403) {
        host.body.setAttribute('aria-busy', 'false');
        return;
      }
      st.rendered = null;
      say(failed());
    }
  }

  function after(view, d, my) {
    if (view === 'detail') pollOffline(my);
    if (view === 'settings') {
      st.lib = st.setMod.bindSettings({
        body: host.body,
        get,
        data: d,
        reload: () => refresh(),
        back: () => back(),
        onView: (patch) => {
          st.look = { ...st.look, ...patch };
          saveView(st.look);
        },
      });
    } else if (view === 'detail' && st.plays.checking) {
      loadInfo(d, get).then((got) => {
        if (my !== st.seq) return;
        st.info = got.info;
        st.plays = { ...got.plays, checking: false };
        const top = host.body.scrollTop;
        paint();
        host.body.scrollTop = top;
      });
    }
  }

  /** Goes to a view: push (Back returns), replace (same place in the trail) or root (a tab). */
  function go(view, arg = '', how = 'push') {
    if (!VIEWS[view]) return Promise.resolve();
    if (how === 'push') st.stack.push({ ...st.cur, scroll: host.body.scrollTop });
    if (how === 'root') st.stack = [];
    if (view !== 'show' || st.cur.arg !== arg) st.season = null;
    if (view !== 'detail' || st.cur.arg !== arg) {
      st.info = null;
      st.factsOpen = false;
      st.plays = { asleep: false, plays: null, checking: false };
    }
    st.cur = { view, arg: String(arg || '') };
    return render(0);
  }

  function back() {
    const prev = st.stack.pop();
    if (!prev) return go('home', '', 'root');
    if (prev.view !== 'detail') {
      st.info = null;
      st.plays = { asleep: false, plays: null, checking: false };
    }
    st.cur = { view: prev.view, arg: prev.arg };
    return render(prev.scroll);
  }

  /** Reads the current view again, where it is scrolled to (after a mark or a list change). */
  function refresh() {
    return render(host.body.scrollTop);
  }

  // ---- playing --------------------------------------------------------------------------------

  function galleryFor(path) {
    const view = st.cur.view;
    let list = /** @type {any[]} */ ([]);
    if (view === 'folder' || view === 'show' || view === 'list') list = st.items;
    else if (view === 'clips') list = arrange(st.items, 'home', st.look);
    else if (view === 'detail' && st.data?.item?.kind === 'episode') list = [];
    if (!list.some((i) => i && i.path === path)) return null;
    return list.map((i) => ({ path: i.path, name: i.name }));
  }

  function play(path, name, from = undefined) {
    host.open(path, name || lastPart(path), galleryFor(path), from ? { from } : {});
  }

  /** "Find subtitles online" on a film's page: its dialog loads only when asked for. */
  async function findSubs(opener) {
    const it = st.data && st.data.item;
    if (!it) return;
    const { openSubs } = await import('./videos-subs.js');
    openSubs({ root: root(), path: it.path, title: cardTitle(it), opener });
  }

  /** "Mark the intro…" on an episode's page: its dialog loads only when asked for; the page reads again after. */
  async function markIntro(opener) {
    const it = st.data && st.data.item;
    if (!it) return;
    const { openIntro } = await import('./videos-intro.js');
    openIntro({ root: root(), path: it.path, title: cardTitle(it), intro: st.data.intro, opener, done: refresh });
  }

  // ---- marks and lists --------------------------------------------------------------------------

  const MARKED = {
    watched: () => t('vmark.done_watched', 'Marked as watched.'),
    unwatched: () => t('vmark.done_unwatched', 'Marked as not watched.'),
    hide: () => t('vmark.done_hide', 'Removed from Up next.'),
    unhide: () => t('vmark.done_unhide', 'Back in Up next.'),
  };

  async function doMark(paths, act) {
    try {
      await mark(paths, act);
      // taken off Up next: Undo puts it back (until then it stays off until watched again)
      if (act === 'hide') showActionToast(MARKED.hide(), t('vmark.undo', 'Undo'), () => doMark(paths, 'unhide'));
      else showToast(MARKED[act](), 'success');
      refresh();
    } catch (err) {
      showToast(
        t('vmark.failed', "That couldn't be saved: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  }

  async function doList(id, paths, act) {
    try {
      await changeList(id, paths, act);
      const list = (st.lists || []).find((l) => String(l.id) === String(id));
      const name = listName(list || { family: id !== 'mine' });
      showToast(
        act === 'add'
          ? t('vlist.added', 'Added to {name}.', { name })
          : t('vlist.removed', 'Removed from {name}.', { name }),
        'success'
      );
      st.lists = null;
      refresh();
    } catch (err) {
      showToast(
        t('vlist.failed', "The list couldn't be changed: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  }

  function newList() {
    showPromptToast(
      t('vlist.new_title', 'New family list'),
      t('vlist.new_prompt', 'Its name (everyone in the household sees it):'),
      '',
      async (name) => {
        const clean = String(name || '').trim();
        if (!clean) return;
        try {
          const made = await api.post('/api/videos/lists', { name: clean });
          st.lists = null;
          go('list', String(made.id));
        } catch (err) {
          showToast(
            t('vlist.failed', "The list couldn't be changed: {error}", {
              error: /** @type {any} */ (err)?.message || '',
            }),
            'error'
          );
        }
      }
    );
  }

  function renameList(id) {
    const list = st.data;
    showPromptToast(
      t('vlist.rename', 'Rename'),
      t('vlist.rename_prompt', 'The list’s new name:'),
      list ? list.name : '',
      async (name) => {
        const clean = String(name || '').trim();
        if (!clean) return;
        try {
          await api.patch(`/api/videos/lists/${enc(id)}`, { name: clean });
          refresh();
        } catch (err) {
          showToast(
            t('vlist.failed', "The list couldn't be changed: {error}", {
              error: /** @type {any} */ (err)?.message || '',
            }),
            'error'
          );
        }
      }
    );
  }

  function deleteList(id) {
    const name = st.data ? st.data.name : '';
    showDangerConfirm(
      t('vlist.delete_title', 'Delete {name}?', { name }),
      t('vlist.delete_text', 'The list goes for everyone in the household. The videos stay where they are.'),
      async () => {
        try {
          await api.delete(`/api/videos/lists/${enc(id)}`);
          st.lists = null;
          back();
        } catch (err) {
          showToast(
            t('vlist.failed', "The list couldn't be changed: {error}", {
              error: /** @type {any} */ (err)?.message || '',
            }),
            'error'
          );
        }
      },
      null,
      { okText: t('vlist.delete', 'Delete list') }
    );
  }

  // ---- copies to watch offline (P3-5) -----------------------------------------------------------

  async function offline(act) {
    const d = st.data;
    if (act === 'download') return downloadCopy(d.item.path);
    const my = st.seq;
    try {
      const fresh = await offlineAct(act, d.item.path);
      if (my !== st.seq) return;
      d.offline = fresh;
      drawOffline();
      pollOffline(my);
    } catch (err) {
      showToast(errorText(/** @type {any} */ (err)?.error, /** @type {any} */ (err)?.message || ''), 'error');
    }
  }

  function drawOffline() {
    const slot = host.body.querySelector('[data-vapp-offline-slot]');
    if (slot && st.data) slot.outerHTML = String(offlineLine(st.data.offline)) || '<div data-vapp-offline-slot></div>';
  }

  /** While the copy is waiting or being made, the page asks again every few seconds. */
  function pollOffline(my) {
    clearTimeout(st.offTimer);
    if (!offlineActive(st.data && st.data.offline)) return;
    st.offTimer = setTimeout(async () => {
      const path = st.data.item.path;
      const fresh = await get(`/api/videos/offline/item?path=${enc(path)}`).catch(() => null);
      if (my !== st.seq || !fresh) return;
      st.data.offline = fresh;
      drawOffline();
      pollOffline(my);
    }, POLL_MS);
  }

  // ---- the ⋯ menu -------------------------------------------------------------------------------

  async function itemMenu(path, anchor) {
    const item = st.byPath.get(path) || { path, name: lastPart(path) };
    const row = anchor?.closest?.('[data-vapp-row]')?.getAttribute('data-vapp-row') || '';
    const lists = await listsNow().catch(() => []);
    const inLists = lists.filter((l) => (l.items || []).some((i) => i.path === path)).map((l) => String(l.id));
    const where = row === 'up' ? 'continue' : st.cur.view === 'list' ? 'list' : '';
    const entries = menuEntries({ item, where, listId: st.cur.arg, lists, inLists });
    openMenu(root(), anchor, entries, cardTitle(item), (act, arg) => runMenu(item, act, arg));
  }

  function runMenu(item, act, arg) {
    if (act === 'play') play(item.path, item.name);
    else if (act === 'details') go('detail', item.path);
    else if (act === 'show') go('show', item.show_key);
    else if (act === 'watched' || act === 'unwatched' || act === 'hide') doMark([item.path], act);
    else if (act === 'list-add') doList(arg, [item.path], 'add');
    else if (act === 'list-remove') doList(arg, [item.path], 'remove');
    else if (act === 'files') host.files(item.path.split('/').slice(0, -1).join('/') || null);
  }

  function familyMenu(anchor) {
    const d = st.data;
    const inLists = new Set((d.lists || []).map(String));
    const entries = (st.lists || [])
      .filter((l) => l.family && l.can_edit)
      .map((l) =>
        inLists.has(String(l.id))
          ? {
              act: 'list-remove',
              arg: String(l.id),
              label: t('vlist.remove_from', 'Remove from {name}', { name: l.name }),
            }
          : { act: 'list-add', arg: String(l.id), label: t('vlist.add_to', 'Add to {name}', { name: l.name }) }
      );
    openMenu(root(), anchor, entries, t('vlist.family_lists', 'Family lists'), (act, arg) => runMenu(d.item, act, arg));
  }

  /** The detail page's ⋯: what is not one of its three buttons (videos-detail.js detailEntries). */
  function detailMenu(anchor) {
    const d = st.data;
    if (!d || !d.item) return;
    openMenu(root(), anchor, detailEntries(d, st.lists || []), cardTitle(d.item), (act) => runDetail(act, anchor));
  }

  const OFFLINE_ACTS = {
    'off-save': 'save',
    'off-cancel': 'cancel',
    'off-delete': 'delete',
    'off-download': 'download',
  };

  function runDetail(act, anchor) {
    const it = st.data.item;
    if (act === 'watched' || act === 'unwatched') doMark([it.path], act);
    else if (act === 'family') familyMenu(anchor);
    else if (act === 'files') host.files(st.data.folder || null);
    else if (act === 'download') host.download?.(it.path, it.name);
    else if (act === 'subs') findSubs(anchor);
    else if (act === 'intro') markIntro(anchor);
    else if (OFFLINE_ACTS[act]) offline(OFFLINE_ACTS[act]);
  }

  /** The show page's ⋯: marking the season shown as watched or not. */
  function showMenu(anchor) {
    const d = st.data;
    if (!d) return;
    const entries = showEntries(d, st.season ?? firstSeason(d));
    openMenu(root(), anchor, entries, d.name || '', (act) => doMark(seasonPaths(), act.replace('season-', '')));
  }

  /** The section toolbar's Filter: genres and decades, each picked from its own group. */
  function filtersMenu(anchor) {
    const d = st.data || {};
    const all = (st.cur.view === 'shows' ? d.shows : d.items) || [];
    openMenu(root(), anchor, filterEntries(all, st.look), t('vsec.filter', 'Filter'), (act, arg) =>
      setLook(act === 'genre' ? { genre: arg } : { decade: arg }, '[data-vapp-filters]')
    );
  }

  /** The library line's details as a sheet (phones and narrow windows show only its button). */
  function statusSheet(anchor) {
    const d = st.data || {};
    const w = statusWords(d.status);
    const entries = d.can_manage ? [{ act: 'folders', label: t('kibs.choose', 'Choose folders') }] : [];
    const lines = [
      w.counts,
      w.reading,
      w.sleep,
      d.can_manage ? '' : t('vhome.ask_admin', 'Ask an admin to add folders'),
    ];
    openMenu(
      root(),
      anchor,
      entries,
      t('vhome.status_label', 'Library status'),
      () => go('settings'),
      lines.filter(Boolean)
    );
  }

  // ---- events -----------------------------------------------------------------------------------

  /** @type {[string, (v: string, d: DOMStringMap, el: HTMLElement) => unknown][]} */
  const CLICKS = [
    ['vappPlay', (v) => play(st.data.item.path, st.data.item.name, v)],
    ['vappOpen', (v, d) => play(v, d.vappName)],
    ['vappDetail', (v) => go('detail', v)],
    ['vappShow', (v) => go('show', v)],
    ['vappFolder', (v) => go('folder', v)],
    ['vappGo', (v) => (v.startsWith('list:') ? go('list', v.slice(5)) : go(v, ''))],
    ['vappMore', (v, _d, el) => itemMenu(v, el)],
    ['vappList', (v, d) => doList(v, [st.data.item.path], d.vappListAct || 'add')],
    ['vappDetailMore', (_v, _d, el) => detailMenu(el)],
    ['vappShowMore', (_v, _d, el) => showMenu(el)],
    ['vappSeasonMark', (v) => doMark(seasonPaths(), v)],
    ['vappSeason', (v) => pickSeason(v)],
    ['vappLetter', (v) => jumpTo(host.body, v)],
    ['vappFilter', (v) => setLook({ show: v }, `[data-vapp-filter="${v}"]`)],
    ['vappFilters', (_v, _d, el) => filtersMenu(el)],
    [
      'vappDensity',
      () => setLook({ density: st.look.density === 'compact' ? 'comfortable' : 'compact' }, '[data-vapp-density]'),
    ],
    ['vappNewList', () => newList()],
    ['vappListRename', (v) => renameList(v)],
    ['vappListDelete', (v) => deleteList(v)],
    ['vappFiles', (v) => host.files(v || null)],
    ['vappStatusOpen', (_v, _d, el) => statusSheet(el)],
  ];
  const CLICK_SEL = CLICKS.map(([k]) => `[data-${k.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}]`).join(',');

  function onClick(e) {
    const el = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest(CLICK_SEL));
    if (!el || !(host.body.contains(el) || host.status?.contains(el))) return;
    const d = el.dataset;
    const hit = CLICKS.find(([k]) => k in d);
    if (hit) hit[1](d[hit[0]] || '', d, el);
  }

  function pickSeason(n) {
    st.season = n;
    paint();
    /** @type {HTMLElement | null} */ (
      host.body.querySelector(`[data-vapp-season="${CSS.escape(String(n))}"]`)
    )?.focus();
  }

  function seasonPaths() {
    const seasons = (st.data && st.data.seasons) || [];
    const cur = seasons.find((s) => String(s.season) === String(st.season ?? firstSeason(st.data))) || seasons[0];
    return cur ? cur.episodes.map((e) => e.path) : [];
  }

  function setLook(patch, focusSel = '') {
    st.look = { ...st.look, ...patch };
    if (['sort', 'show', 'density', 'spoilers'].some((k) => k in patch)) saveView(st.look);
    const top = host.body.scrollTop;
    paint();
    host.body.scrollTop = 'decade' in patch || 'show' in patch || 'genre' in patch ? 0 : top;
    if (focusSel) /** @type {HTMLElement | null} */ (host.body.querySelector(focusSel))?.focus();
  }

  function onChange(e) {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (el.matches?.('[data-vapp-sort]')) setLook({ sort: el.value }, '[data-vapp-sort]');
    else if (el.matches?.('[data-vapp-spoilers]'))
      setLook(
        { spoilers: /** @type {HTMLInputElement} */ (/** @type {unknown} */ (el)).checked },
        '[data-vapp-spoilers]'
      );
    else if (el.matches?.('[data-vapp-letter-pick]') && el.value) jumpTo(host.body, el.value);
  }

  function onKey(e) {
    const chip = chipKeys(e);
    if (chip) {
      chip.focus();
      chip.click();
      return;
    }
    const tab = /** @type {HTMLElement} */ (e.target).closest?.('.vapp-season');
    if (tab && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
      e.preventDefault();
      const all = /** @type {HTMLElement[]} */ ([...host.body.querySelectorAll('.vapp-season')]);
      const next = all[(all.indexOf(tab) + (e.key === 'ArrowRight' ? 1 : all.length - 1)) % all.length];
      if (next) pickSeason(next.dataset.vappSeason);
      return;
    }
    const card = /** @type {HTMLElement} */ (e.target).closest?.('[data-vapp-item]');
    if (card && (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10'))) {
      e.preventDefault();
      itemMenu(/** @type {HTMLElement} */ (card).dataset.vappItem || '', card.querySelector('[data-vapp-more]'));
    }
  }

  function onContext(e) {
    const card = /** @type {HTMLElement} */ (e.target).closest?.('[data-vapp-item]');
    if (!card) return;
    e.preventDefault();
    itemMenu(/** @type {HTMLElement} */ (card).dataset.vappItem || '', card.querySelector('[data-vapp-more]'));
  }

  function onInput() {
    clearTimeout(st.timer);
    st.timer = setTimeout(() => search(host.search.value), SEARCH_DELAY_MS);
  }

  function onSearchKey(e) {
    if (e.key === 'Escape' && host.search.value) {
      e.stopPropagation();
      host.search.value = '';
      home();
    }
  }

  // the detail page's Details section stays as the person left it when the page is drawn again
  function onToggle(e) {
    const el = /** @type {HTMLDetailsElement} */ (e.target);
    if (el && el.matches?.('[data-vapp-facts]')) st.factsOpen = el.open;
  }

  // a poster the NAS could not give (its drive sleeps): the plain card shows instead
  function onImgError(e) {
    const img = /** @type {HTMLElement} */ (e.target);
    if (img && img.tagName === 'IMG') img.closest('.vapp-poster')?.classList.add('is-plain');
  }

  // a poster in a wide tile (no wide picture cached) is shown whole, not cropped to a sliver, over a
  // blurred copy of itself that fills the tile (the browser has the picture already)
  function onImgLoad(e) {
    const img = /** @type {HTMLImageElement} */ (e.target);
    if (!img || img.tagName !== 'IMG' || img.naturalHeight <= img.naturalWidth) return;
    const tile = img.closest('.vapp-poster.is-wide');
    if (!tile || tile.classList.contains('is-tall-art')) return;
    tile.classList.add('is-tall-art');
    const fill = /** @type {HTMLImageElement} */ (img.cloneNode(false));
    fill.className = 'vapp-img-fill';
    fill.alt = '';
    img.before(fill);
  }

  function onTab(e) {
    const b = /** @type {HTMLElement} */ (e.target).closest?.('[data-vapp-tab]');
    if (!b) return;
    host.search.value = '';
    go(/** @type {HTMLElement} */ (b).dataset.vappTab || 'home', '', 'root');
  }

  function home() {
    return go('home', '', 'root');
  }

  function search(q) {
    const words = String(q || '').trim();
    if (!words) return home();
    return go('search', words, st.cur.view === 'search' ? 'replace' : 'push');
  }

  const unpress = bindLongPress(host.body, (card) =>
    itemMenu(card.dataset.vappItem || '', card.querySelector('[data-vapp-more]'))
  );
  host.body.addEventListener('click', onClick);
  host.body.addEventListener('change', onChange);
  host.body.addEventListener('keydown', onKey);
  host.body.addEventListener('contextmenu', onContext);
  host.body.addEventListener('toggle', onToggle, true);
  host.body.addEventListener('error', onImgError, true);
  host.body.addEventListener('load', onImgLoad, true);
  host.search.addEventListener('input', onInput);
  host.search.addEventListener('keydown', onSearchKey);
  host.tabs?.addEventListener('click', onTab);
  host.status?.addEventListener('click', onClick);
  host.findOpen?.addEventListener('click', toggleFind);
  host.settings?.addEventListener('click', () => (st.cur.view === 'settings' ? back() : go('settings')));
  host.back.addEventListener('click', () => {
    if (st.cur.view === 'search') host.search.value = '';
    back();
  });

  return {
    home,
    search,
    back,
    syncPhoneHeader,
    folder: (path) => go('folder', path),
    section: (kind) => go(kind, '', 'root'),
    show: (key) => go('show', key),
    detail: (path) => go('detail', path),
    settings: () => go('settings'),
    list: (id) => go('list', id),
    get view() {
      return st.cur.view;
    },
    get items() {
      return st.items;
    },
    get trail() {
      return st.stack.map((s) => s.view);
    },
    get hasContent() {
      return st.rendered !== null;
    },
    destroy() {
      st.unrows?.();
      clearTimeout(st.timer);
      clearTimeout(st.offTimer);
      st.seq++;
      st.lib?.destroy();
      unpress();
      /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(host.root?.id || 'videos-window');
    },
  };
}
