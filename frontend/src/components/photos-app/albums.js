// Albums (the board PhotosAlbums): the albums people made (the person's own and the ones they are
// invited to) as cover cards with the last three photos added, who made it, who is in it, its live
// link for outsiders and a ⋯ menu with the album's own actions, then a "New album" card; below them
// the year albums (when the person turned them on in Photo settings) as photo cover cards, the
// oldest folded into "Earlier years". The order (last added to, A to Z, newest photo) is kept with
// the person. "Shared albums" in the sidebar is the same list kept to albums shared with others.
// Every picture is the index's own small one: a year whose newest photos have none and sleep shows
// a plain tile with a moon, and no drive wakes for this page. Smart albums (smart-albums.js) sit among
// the albums people made with a "Smart" mark and their rules in words; they fill themselves.
import { formatDate } from '../../format.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { dropMenu, liftMenu } from '../lift-menu.js';
import { coverUrl, errorText, photosApi } from './api.js';
import { emptyHtml } from './grid.js';
import { label } from './nav.js';
import { openForm, renderAlbum } from './shared-albums.js';
import { askDeleteSmart, openSmart, openSmartForm, smartMenuItems, summaryText as rulesText } from './smart-albums.js';

const SORTS = ['added', 'name', 'newest'];
/** Year cards shown before the oldest fold into "Earlier years" (when there are more than one more). */
export const YEARS_SHOWN = 9;
/** The ⋯ of a card's menu (the icon set has no such icon). */
export const DOTS = raw(
  '<svg class="pa-dots" viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true" focusable="false"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>'
);
const icon = (/** @type {string} */ name, cls = '') =>
  html`<svg class="zi ${cls}" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;
const photos = (/** @type {number} */ n) => t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n });

/** Whether an album is shared with anyone besides the person who made it. */
export const sharedWithOthers = (/** @type {any} */ a) => (a.users || []).length + (a.groups || []).length > 0;

/** The albums in the person's order: last added to (the default), A to Z, or newest photo. */
export function sortAlbums(/** @type {any[]} */ list, /** @type {string} */ how) {
  const by = /** @type {Record<string, (a: any, b: any) => number>} */ ({
    name: (a, b) => String(a.title).localeCompare(String(b.title), undefined, { sensitivity: 'base' }),
    newest: (a, b) => (b.newest ?? -Infinity) - (a.newest ?? -Infinity),
    added: (a, b) => (b.added_at || 0) - (a.added_at || 0),
  });
  return [...list].sort(by[how] || by.added);
}

/** The people an album is with, as the person reads it: its maker (unless it is them), "you" when
 *  they were invited, the others invited and the groups. Names come from the invitation list. */
export function peopleOf(
  /** @type {any} */ a,
  /** @type {string} */ me,
  /** @type {Record<string, string>} */ names = {}
) {
  const name = (/** @type {string} */ u) => names[u] || u;
  const out = [];
  if (a.owner && a.owner !== me) out.push(name(a.owner));
  if ((a.users || []).includes(me) && a.owner !== me) out.push(t('wtg.g_you', 'you'));
  for (const u of a.users || []) if (u !== me && u !== a.owner) out.push(name(u));
  return [...out, ...(a.groups || [])];
}

/** "with Alex, Den" (or "only you") and a round initial for the first two. */
function whoHtml(/** @type {any} */ a, /** @type {string} */ me, /** @type {Record<string, string>} */ names) {
  const who = peopleOf(a, me, names);
  if (!who.length) return html`<span class="pa-al-who"><span>${t('phal.only_you', 'only you')}</span></span>`;
  const you = t('wtg.g_you', 'you');
  const faces = who
    .filter((w) => w !== you) // the person's own initial is not drawn
    .slice(0, 2)
    .map(
      (w, i) => html`<span class="pa-al-face is-${i}" aria-hidden="true">${String(w).slice(0, 1).toUpperCase()}</span>`
    );
  const others = who.filter((w) => w !== you).length;
  const more = others > 2 ? html`<span class="pa-al-face is-more" aria-hidden="true">+${others - 2}</span>` : '';
  return html`<span class="pa-al-who"><span class="pa-al-faces">${faces}${more}</span><span>${t('photos.shared_with', 'with {who}', { who: who.join(', ') })}</span></span>`;
}

/** The link chip: when the live link for outsiders ends, or that it asks a password. */
export function linkText(/** @type {any} */ link) {
  if (!link) return '';
  return link.expires_at
    ? t('phal.link_ends', 'Link · ends {date}', {
        date: formatDate(link.expires_at, { day: 'numeric', month: 'short' }),
      })
    : t('phal.link_pw', 'Link · password');
}

/** An album's three newest pictures: one large, two stacked beside it (a plain tile without any). */
function mosaicHtml(/** @type {any[]} */ covers) {
  const pic = (/** @type {any} */ c) =>
    html`<img class="pa-al-pic" src="${coverUrl(c.file_id, c.edge)}" alt="" loading="lazy" />`;
  if (!covers.length)
    return html`<span class="pa-al-mosaic is-blank" aria-hidden="true">${icon('image', 'pa-al-blank-ic')}</span>`;
  return html`<span class="pa-al-mosaic is-${Math.min(covers.length, 3)}" aria-hidden="true">${covers.slice(0, 3).map(pic)}</span>`;
}

/** One card of "Albums people made": opens the album; its ⋯ menu sits beside it, never inside. */
export function albumCardHtml(
  /** @type {any} */ a,
  /** @type {string} */ me,
  /** @type {Record<string, string>} */ names = {},
  menu = true
) {
  const maker =
    a.owner === me
      ? t('photos.made_by_you', 'Made by you')
      : t('photos.made_by', 'Made by {who}', { who: names[a.owner] || a.owner });
  const chip = linkText(a.link);
  return html`<li class="pa-al-card${a.smart ? ' is-smart' : ''}">
    <button type="button" class="pa-al-open" data-album="${a.id}">
      ${mosaicHtml(a.covers || (a.cover_id ? [{ file_id: a.cover_id, edge: a.cover_edge }] : []))}
      ${a.smart ? html`<span class="pa-al-smart">${icon('sparkles', 'pa-al-chip-ic')}<span>${t('phsm.mark', 'Smart')}</span></span>` : ''}
      <span class="pa-al-name">${a.title}</span>
      <span class="pa-al-meta">${photos(a.count || 0)} · ${maker}</span>
      ${a.smart ? html`<span class="pa-al-rules">${icon('sliders-horizontal', 'pa-al-chip-ic')}<span>${rulesText(a)}</span></span>` : ''}
      ${whoHtml(a, me, names)}
      ${chip ? html`<span class="pa-al-chip">${icon('link', 'pa-al-chip-ic')}<span>${chip}</span></span>` : ''}
      ${
        a.hidden
          ? html`<span class="pa-al-hidden">${icon('info', 'pa-al-chip-ic')}<span>${t('photos.album_hidden', '{n, plural, one {# photo is} other {# photos are}} in folders you can’t open.', { n: a.hidden })}</span></span>`
          : ''
      }
    </button>
    ${
      menu
        ? html`<button type="button" class="pa-al-more" data-al-menu="${a.id}" aria-haspopup="menu" aria-expanded="false"
          title="${t('phal.more', 'More for {name}', { name: a.title })}" aria-label="${t('phal.more', 'More for {name}', { name: a.title })}">${DOTS}</button>`
        : ''
    }
  </li>`;
}

/** The ⋯ menu of one album: the same actions as on its page, for whoever may do them there. */
export function menuHtml(/** @type {any} */ a, /** @type {any} */ ov) {
  const writes = ov?.can_album !== false;
  const item = (/** @type {string} */ act, /** @type {string} */ words, cls = '') =>
    html`<button type="button" role="menuitem" class="pa-al-mi ${cls}" data-al-act="${act}">${words}</button>`;
  if (a.smart) {
    const { items, del } = smartMenuItems(a, item);
    return del
      ? html`<div class="pa-al-menu" role="menu" data-al-for="${a.id}" aria-label="${a.title}">${items}<hr class="pa-al-sep" />${del}</div>`
      : '';
  }
  const items = [
    writes ? item('add', t('photos.album_add', 'Add photos')) : '',
    writes ? item('remove', t('photos.album_remove', 'Take photos out')) : '',
    a.can_manage ? item('change', t('photos.album_change', 'Name and people')) : '',
    a.can_manage && ov?.can_link ? item('link', t('photos.album_link', 'Link for outsiders')) : '',
  ].filter(Boolean);
  const del = a.can_manage ? item('delete', t('phal.delete', 'Delete album…'), 'is-danger') : '';
  if (!items.length && !del) return '';
  return html`<div class="pa-al-menu" role="menu" data-al-for="${a.id}" aria-label="${a.title}">${items}${
    del ? html`${items.length ? html`<hr class="pa-al-sep" />` : ''}${del}` : ''
  }</div>`;
}

/** The year albums: cover cards, the oldest folded into one "Earlier years" card. */
export function yearsHtml(/** @type {any[]} */ years, open = false) {
  const fold = !open && years.length > YEARS_SHOWN + 1;
  const shown = fold ? years.slice(0, YEARS_SHOWN) : years;
  const card = (/** @type {any} */ y) => {
    const pic = y.cover?.thumb
      ? html`<img class="pa-yr-pic" src="${coverUrl(y.cover.file_id, y.cover.edge)}" alt="" loading="lazy" />`
      : '';
    const asleep = !pic && y.asleep;
    return html`<li><button type="button" class="pa-yr${pic ? '' : ' is-plain'}" data-year="${y.year}">
      ${pic}
      ${asleep ? html`<span class="pa-yr-asleep">${icon('moon')}<span>${t('phal.cover_asleep', 'Cover asleep')}</span></span>` : ''}
      <span class="pa-yr-year">${y.year}</span><span class="pa-yr-count">${photos(y.count)}</span>
    </button></li>`;
  };
  const rest = years.slice(YEARS_SHOWN);
  const earlier = fold
    ? html`<li><button type="button" class="pa-yr is-earlier" data-years-more>
        <span class="pa-yr-name">${t('phal.earlier', 'Earlier years')}</span>
        <span class="pa-yr-count">${t('phal.earlier_sub', '{year} and before · {years}', {
          year: rest[0].year,
          years: t('dh.n_years', '{n, plural, one {# year} other {# years}}', { n: rest.length }),
        })}</span>
      </button></li>`
    : '';
  return html`<ul class="pa-yr-grid" role="list">${shown.map(card)}${earlier}</ul>`;
}

/** The toolbar: the title with how many, the order and New album (not for guests). */
function headHtml(/** @type {string} */ title, /** @type {string} */ sum, /** @type {string} */ sort, writes = true) {
  const opt = (/** @type {string} */ v, /** @type {string} */ words) =>
    html`<option value="${v}"${raw(v === sort ? ' selected' : '')}>${words}</option>`;
  return html`<div class="pa-head pa-al-head">
    <h2 class="pa-title">${title}${sum ? html` <span class="pa-al-sum">${sum}</span>` : ''}</h2>
    <label class="pa-al-sortl"><span>${t('vsec.sort_label', 'Sort')}</span>
      <select class="pa-input pa-al-sort" data-al-sort>
        ${opt('added', t('phal.sort_added', 'Last added to'))}${opt('name', t('phal.sort_name', 'A to Z'))}${opt('newest', t('phal.sort_newest', 'Newest photo'))}
      </select></label>
    ${writes ? html`<button type="button" class="btn-pill-toggle pa-al-new" data-sm-new>${icon('sparkles')}<span>${t('phsm.new', 'New smart album')}</span></button>` : ''}
    ${writes ? html`<button type="button" class="btn-pill-toggle is-primary pa-al-new" data-sa-new>${icon('plus')}<span>${t('photos.album_new', 'New album')}</span></button>` : ''}
  </div>`;
}

/** How many albums and years the page shows, in one line ("4 albums · 9 years"). */
export function summaryText(/** @type {number} */ albums, /** @type {number|null} */ years) {
  const a = t('phal.n_albums', '{n, plural, one {# album} other {# albums}}', { n: albums });
  return years ? `${a} · ${t('dh.n_years', '{n, plural, one {# year} other {# years}}', { n: years })}` : a;
}

/** Closes any open ⋯ menu of the page (its button gets the focus back when asked). */
function closeMenus(/** @type {HTMLElement} */ box, focus = false) {
  box.querySelectorAll('.pa-al-menu').forEach((m) => {
    const btn = /** @type {HTMLElement|null} */ (
      box.querySelector(`[data-al-menu="${m.getAttribute('data-al-for')}"]`)
    );
    btn?.setAttribute('aria-expanded', 'false');
    if (focus) btn?.focus();
    dropMenu(/** @type {HTMLElement} */ (m));
    m.remove();
  });
}

/**
 * Draws Albums (or, `only` "shared", Shared albums: the albums shared with other people) into
 * ctx.main; `edit` opens the form of that smart album over it. Resolves with the albums shown.
 * @param {any} ctx @param {{only?: string, edit?: string}} [opts]
 */
export async function renderAlbums(ctx, opts = {}) {
  const my = ctx.turn?.();
  const current = () => !ctx.isCurrent || ctx.isCurrent(my);
  const box = /** @type {HTMLElement} */ (ctx.main);
  const shared = opts.only === 'shared';
  const view = shared ? 'shared' : 'albums';
  const prefs = ctx.prefs?.() || ctx.overview?.prefs || {};
  const writes = ctx.overview?.can_album !== false;
  box.innerHTML = String(html`<p class="pa-note" role="status">${t('photos.loading', 'Reading…')}</p>`);
  /** @type {any[]} */ let albums;
  /** @type {any[]} */ let smart;
  /** @type {any} */ let otd;
  /** @type {any} */ let who;
  try {
    [albums, smart, otd, who] = await Promise.all([
      photosApi.shared().then((r) => r?.albums || []),
      // smart albums that can't be read leave the others shown
      photosApi
        .smart()
        .then((r) => r?.albums || [])
        .catch(() => []),
      !shared && prefs.year_albums ? photosApi.onThisDay() : null,
      writes ? photosApi.invitees().catch(() => null) : null, // the names of the people invited
    ]);
  } catch (err) {
    if (current()) box.innerHTML = String(html`<p class="pa-note" role="alert">${errorText(err)}</p>`);
    return [];
  }
  if (!current()) return []; // another view was picked while these loaded
  /** @type {Record<string, string>} */ const names = {};
  for (const u of who?.users || []) if (u?.username) names[u.username] = u.name || u.username;
  const me = ctx.overview?.me || '';
  const sort = SORTS.includes(prefs.album_sort) ? prefs.album_sort : 'added';
  const all = [...albums, ...smart];
  const list = sortAlbums(shared ? all.filter(sharedWithOthers) : all, sort);
  const years = otd?.year_albums || [];
  const newCard = writes
    ? html`<li class="pa-al-card"><button type="button" class="pa-al-open pa-al-newcard" data-sa-new-card>
        <span class="pa-al-plus" aria-hidden="true">${icon('plus')}</span>
        <span class="pa-al-name">${t('photos.album_new', 'New album')}</span>
        <span class="pa-al-meta">${t('phal.new_note', 'Name it and invite family, then add photos')}</span>
      </button></li>`
    : '';
  const made =
    list.length || writes
      ? html`<section class="pa-al-sec">
        ${shared ? '' : html`<h3 class="pa-al-h">${t('phal.made_h', 'Albums people made')} <span class="pa-al-hnote">${t('phal.made_note', 'Yours and the ones you were invited to. Everyone invited can add photos.')}</span></h3>`}
        <ul class="pa-al-grid" role="list">${list.map((a) => albumCardHtml(a, me, names, Boolean(menuHtml(a, ctx.overview))))}${newCard}</ul>
      </section>`
      : '';
  const yearPart = years.length
    ? html`<section class="pa-al-sec"><h3 class="pa-al-h">${t('phs.year_albums_h', 'Years')} <span class="pa-al-hnote">${t('phal.years_note', 'Every photo you may open, by the year it was taken. Made by Kiboto; turn them off in Photo settings.')}</span></h3>
        <div data-al-years>${yearsHtml(years)}</div></section>`
    : '';
  const empty =
    !list.length && !years.length
      ? emptyHtml(
          shared || !prefs.year_albums
            ? t(
                'photos.shared_none',
                'No shared albums yet. Make one and invite your family: everyone invited can add photos.'
              )
            : t('phb.albums_none', 'No year albums yet: they show once Kib has read photos with a date.')
        )
      : '';
  // the page is one element of its own: its listeners go with it when another view is drawn
  box.innerHTML =
    String(html`<div class="pa-al-page" data-al-page>${headHtml(label(view), summaryText(list.length, years.length || null), sort, writes)}
    <div data-sa-slot></div>
    ${empty}${made}<div data-fa-host></div>${yearPart}</div>`);
  const page = /** @type {HTMLElement} */ (box.querySelector('[data-al-page]'));
  const edit = bindAlbums(ctx, page, { list, years, view, names });
  // albums friends' boxes share with this one (F9): only while Friends' Kiboto is on, loaded apart
  const host = /** @type {HTMLElement|null} */ (page.querySelector('[data-fa-host]'));
  if (ctx.overview?.friends && !shared && host)
    import('./friend-albums.js').then((m) => (current() ? m.drawSection(ctx, host, view) : null)).catch(() => null);
  const asked = opts.edit ? list.find((a) => a.id === opts.edit && a.smart) : null;
  if (asked) edit(asked);
  return list;
}

/** Wires the page: the order, New album, the cards and their menus, the years. Returns what opens a
 *  smart album's form. */
function bindAlbums(
  /** @type {any} */ ctx,
  /** @type {HTMLElement} */ box,
  /** @type {{list: any[], years: any[], view: string, names: Record<string, string>}} */ page
) {
  const { list, years, view, names } = page;
  const slot = /** @type {HTMLElement} */ (box.querySelector('[data-sa-slot]'));
  const back = view;
  const open = (/** @type {string} */ id, /** @type {string} */ act = '') =>
    ctx.setView ? ctx.setView(view, () => renderAlbum(ctx, id, { back, act })) : renderAlbum(ctx, id, { back, act });
  const again = () =>
    ctx.setView ? ctx.setView(view) : renderAlbums(ctx, { only: view === 'shared' ? 'shared' : '' });
  box.querySelector('[data-al-sort]')?.addEventListener('change', (e) => {
    const how = /** @type {HTMLSelectElement} */ (e.target).value;
    ctx.savePrefs?.({ album_sort: how });
    const grid = box.querySelector('.pa-al-grid');
    if (!grid) return;
    const me = ctx.overview?.me || '';
    const newCard = grid.querySelector('[data-sa-new-card]')?.closest('li');
    grid.innerHTML = String(
      html`${sortAlbums(list, how).map((a) => albumCardHtml(a, me, names, Boolean(menuHtml(a, ctx.overview))))}`
    );
    if (newCard) grid.appendChild(newCard);
  });
  const newAlbum = () => openForm(ctx, slot, null, (/** @type {any} */ made) => open(made.id));
  /** the smart album's own view: Back comes here, its Change button opens the form here */
  const openOne = (/** @type {any} */ a) =>
    openSmart(ctx, a, view, () =>
      ctx.setView(view, () => renderAlbums(ctx, { only: view === 'shared' ? 'shared' : '', edit: a.id }))
    );
  const smartForm = (/** @type {any} */ a) => openSmartForm(slot, a, (/** @type {any} */ made) => openOne(made));
  box.querySelector('[data-sa-new]')?.addEventListener('click', newAlbum);
  box.querySelector('[data-sm-new]')?.addEventListener('click', () => smartForm(null));
  box.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.closest('[data-sa-new-card]')) return newAlbum();
    const card = /** @type {HTMLElement|null} */ (el.closest('[data-album]'));
    const smart = card ? list.find((x) => x.id === card.dataset.album && x.smart) : null;
    if (smart) return openOne(smart);
    if (card) return open(card.dataset.album || '');
    const more = /** @type {HTMLElement|null} */ (el.closest('[data-al-menu]'));
    if (more) return toggleMenu(ctx, box, more, list);
    const act = /** @type {HTMLElement|null} */ (el.closest('[data-al-act]'));
    if (act) {
      const id = act.closest('.pa-al-menu')?.getAttribute('data-al-for') || '';
      const a = list.find((x) => x.id === id);
      closeMenus(box);
      if (!a) return null;
      if (act.dataset.alAct === 'smart-edit') return smartForm(a);
      if (act.dataset.alAct === 'smart-delete') return askDeleteSmart(a, again);
      if (act.dataset.alAct === 'delete') return askDelete(a, again);
      return open(id, act.dataset.alAct || '');
    }
    if (!el.closest('.pa-al-menu')) closeMenus(box);
    const year = /** @type {HTMLElement|null} */ (el.closest('[data-year]'));
    if (year) {
      const y = year.dataset.year || '';
      return ctx.showList(y, (/** @type {number} */ o) => photosApi.album('year', y, o), { back: 'albums' });
    }
    if (el.closest('[data-years-more]')) {
      const host = box.querySelector('[data-al-years]');
      if (host) host.innerHTML = String(yearsHtml(years, true));
      /** @type {HTMLElement|null} */ (box.querySelector(`[data-year="${years[YEARS_SHOWN]?.year}"]`))?.focus();
    }
    return null;
  });
  box.addEventListener('keydown', (e) => {
    const menu = box.querySelector('.pa-al-menu');
    if (e.key === 'Escape' && menu) {
      e.stopPropagation();
      closeMenus(box, true);
    } else if (menu && menu.contains(/** @type {Node} */ (e.target)) && MOVES[e.key]) {
      e.preventDefault(); // the arrows, Home and End move between the menu's items
      const items = /** @type {HTMLElement[]} */ ([...menu.querySelectorAll('[role="menuitem"]')]);
      const at = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
      items[MOVES[e.key](at, items.length)]?.focus();
    }
  });
  return smartForm;
}

/** @type {Record<string, (at: number, n: number) => number>} the next item for each key */
const MOVES = {
  ArrowDown: (at, n) => (at + 1) % n,
  ArrowUp: (at, n) => (at - 1 + n) % n,
  Home: () => 0,
  End: (_at, n) => n - 1,
};

/** Opens (or closes) one album's ⋯ menu under its button; the first item takes the focus. */
function toggleMenu(
  /** @type {any} */ ctx,
  /** @type {HTMLElement} */ box,
  /** @type {HTMLElement} */ btn,
  /** @type {any[]} */ list
) {
  const id = btn.dataset.alMenu || '';
  const was = btn.getAttribute('aria-expanded') === 'true';
  closeMenus(box);
  if (was) return null;
  const a = list.find((x) => x.id === id);
  const menu = a ? menuHtml(a, ctx.overview) : '';
  if (!menu) return null;
  btn.insertAdjacentHTML('afterend', String(menu));
  btn.setAttribute('aria-expanded', 'true');
  const el = /** @type {HTMLElement|null} */ (btn.nextElementSibling);
  const up = el ? liftMenu(el, btn, () => closeMenus(box)) : false; // not cut off by the card or the list
  /** @type {HTMLElement|null} */ (el?.querySelector('[role="menuitem"]'))?.focus(
    up ? { preventScroll: true } : undefined
  );
  return a;
}

/** Delete album…: the album page's own confirm; the photos stay where they are. */
function askDelete(/** @type {any} */ a, /** @type {() => any} */ again) {
  showDangerConfirm(
    t('photos.album_delete_title', 'Delete this album?'),
    t('photos.album_delete_text', 'The album and its links go; the photos stay where they are.'),
    async () => {
      try {
        await photosApi.deleteShared(a.id);
      } catch (err) {
        showToast(errorText(err), 'error');
      }
      again();
    }
  );
  return null;
}

/** Albums' count in the sidebar is every album the person sees; Shared albums' only those shared. */
export function albumCounts(/** @type {any[]|null|undefined} */ albums) {
  if (!Array.isArray(albums)) return { albums: undefined, shared: undefined };
  return { albums: albums.length, shared: albums.filter(sharedWithOthers).length };
}
