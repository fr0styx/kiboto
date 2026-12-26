/**
 * Albums shared with friends' boxes (Friends' Kiboto F9, ADR 0028), in Photos. Loaded only while
 * Friends' Kiboto is on; its words are a part of their own (locale-parts.mjs "fedalb").
 *
 * The sharing side: an album's maker shares it from the album's page (With a friend's box): with one
 * friend's box at a time, to view or to view and add; with add, the folder added photos go to (each
 * box gets its own "From <box>'s box" folder there) and how much it may add.
 *
 * The receiving side: "From friends' boxes" on Albums; an album's page shows the small pictures kept on
 * this box (no metadata), opens a screen-size copy asked of the friend's box, adds photos of this box
 * (a job in the Jobs centre) and takes out the ones this box added. Administrators pick who here sees
 * each album and whether they may add (each person gets the lower of both boxes' levels).
 */
import { api } from '../../api.js';
import { formatBytes } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';
import { showDangerConfirm, showToast } from '../../toast.js';

await loadTexts('fedalb');

const BASE = '/api/photos/friends';
const enc = encodeURIComponent;
const ROOM_KEYS = ['small', 'medium', 'large'];

export const friendsApi = {
  albums: () => api.get(`${BASE}/albums`),
  album: (/** @type {string} */ id) => api.get(`${BASE}/albums/${enc(id)}`),
  people: (/** @type {string} */ id, /** @type {any} */ body) => api.patch(`${BASE}/albums/${enc(id)}`, body),
  add: (/** @type {string} */ id, /** @type {string[]} */ paths) =>
    api.post(`${BASE}/albums/${enc(id)}/add`, { paths }),
  remove: (/** @type {string} */ id, /** @type {string[]} */ items) =>
    api.post(`${BASE}/albums/${enc(id)}/remove`, { items }),
  shares: (/** @type {string} */ album) => api.get(`${BASE}/shares?album=${enc(album)}`),
  share: (/** @type {any} */ body) => api.post(`${BASE}/shares`, body),
  stop: (/** @type {string} */ id) => api.delete(`${BASE}/shares/${enc(id)}`),
};

/** What went wrong, in the reader's language for the reasons only friends' albums give. */
export function why(/** @type {any} */ err) {
  const code = err?.body?.error || err?.error || '';
  const known = /** @type {Record<string, () => string>} */ ({
    fedalb_folder: () => t('fedalb.err_folder', 'Pick a folder in a shared folder that you may change.'),
    fedalb_many: () =>
      t('fedalb.err_many', 'This Kiboto shares as many albums with friends as it keeps. Stop one first.'),
    fedalb_away: () => t('fedalb.err_away', 'The friend’s box can’t be reached just now. Try again later.'),
    fedalb_gone: () => t('fedalb.err_gone', 'This photo is no longer in the album.'),
    fedalb_not_allowed: () => t('fedalb.err_not_allowed', 'The friend’s box no longer shares this album.'),
    fedalb_view_only: () => t('fedalb.err_view_only', 'This album is shared to look at only.'),
    fedalb_none: () => t('fedalb.err_none', 'None of these are photos you may send.'),
    fedalb_held: () => t('fedalb.err_held', 'The friend’s box holds back changes just now. Try again later.'),
    fed_off: () => t('fedalb.err_off', 'Friends’ Kiboto is off.'),
    fed_no_sharing: () =>
      t(
        'fedalb.allow_first',
        'First let a friend’s box see what is shared with it: Settings › Away from home › Friends’ Kiboto.'
      ),
    album_link_role: () => t('fedalb.err_role', 'Kids and guests can’t share albums outside this Kiboto.'),
  });
  if (known[code]) return known[code]();
  return String(err?.message || err?.body?.detail || t('fedalb.err_unknown', 'Something went wrong.'));
}

/** A photo's small picture, kept on this box (signed for the browser). */
export const thumbSrc = (/** @type {string} */ album, /** @type {string} */ item) =>
  signedUrl(`${BASE}/albums/${enc(album)}/thumb/${enc(item)}`);
/** A screen-size copy, asked of the friend's box when opened. */
export const photoSrc = (/** @type {string} */ album, /** @type {string} */ item) =>
  signedUrl(`${BASE}/albums/${enc(album)}/photo/${enc(item)}`);

const icon = (/** @type {string} */ name, cls = 'pa-al-chip-ic') =>
  html`<svg class="zi ${cls}" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;
const photos = (/** @type {number} */ n) => t('fedalb.n_photos', 'Photos: {n}', { n });

/** "Up to 500 photos, 2 GB" for a room. */
export function roomText(/** @type {any} */ r) {
  return t('fedalb.room_opt', 'Up to {photos, plural, one {# photo} other {# photos}}, {size}', {
    photos: Number(r.photos),
    size: formatBytes(r.bytes),
  });
}

/** What a person here may do with a friend's album, in words. */
export function levelText(/** @type {any} */ a) {
  if (!a.sees) return t('fedalb.nobody_yet', 'Nobody here sees its photos yet');
  return a.level === 'add'
    ? t('fedalb.you_add', 'You can look and add photos')
    : t('fedalb.you_view', 'You can look at the photos');
}

/** An empty album, drawn like Photos' other empty views. */
const emptyHtml = (/** @type {string} */ text) =>
  html`<div class="empty-state pa-empty" role="status">${icon('image', 'empty-state-icon')}<div class="empty-state-body">${text}</div></div>`;

/** The same, short, for an album's card. */
export function chipText(/** @type {any} */ a) {
  if (!a.sees) return t('fedalb.chip_pick', 'Pick who sees it');
  return a.level === 'add' ? t('fedalb.chip_add', 'Look and add') : t('fedalb.shared_view', 'Look only');
}

// ---------- Albums: "From friends' boxes" ----------

/** One friend's album card (opens its page). */
export function cardHtml(/** @type {any} */ a) {
  const pics = (a.covers || []).slice(0, 3);
  const mosaic = pics.length
    ? html`<span class="pa-al-mosaic is-${pics.length}" aria-hidden="true">${pics.map(
        (/** @type {string} */ c) => html`<img class="pa-al-pic" src="${thumbSrc(a.id, c)}" alt="" loading="lazy" />`
      )}</span>`
    : html`<span class="pa-al-mosaic is-blank" aria-hidden="true">${icon('image', 'pa-al-blank-ic')}</span>`;
  return html`<li class="pa-al-card"><button type="button" class="pa-al-open" data-fa-album="${a.id}">
    ${mosaic}
    <span class="pa-al-name">${a.name}</span>
    <span class="pa-al-meta">${photos(a.count || 0)} · ${t('fedalb.from_box', 'From {box}', { box: a.box })}</span>
    <span class="pa-al-chip">${icon(a.sees ? 'users' : 'info')}<span>${chipText(a)}</span></span>
    ${a.away_since ? html`<span class="pa-al-hidden">${icon('moon')}<span>${t('fedalb.away_short', '{box} is away', { box: a.box })}</span></span>` : ''}
  </button></li>`;
}

/** The section of Albums for friends' albums, or '' when there are none. */
export function sectionHtml(/** @type {any[]} */ list) {
  if (!list.length) return '';
  return html`<section class="pa-al-sec" data-fa-sec>
    <h3 class="pa-al-h">${t('fedalb.section', 'From friends’ boxes')} <span class="pa-al-hnote">${t('fedalb.section_note', 'Albums friends share with this Kiboto. You see small copies; the originals stay on their box.')}</span></h3>
    <ul class="pa-al-grid" role="list">${list.map(cardHtml)}</ul>
  </section>`;
}

/** Draws the section into `host` and opens an album's page when a card is chosen. */
export async function drawSection(/** @type {any} */ ctx, /** @type {HTMLElement} */ host, /** @type {string} */ back) {
  const list = await friendsApi
    .albums()
    .then((r) => r?.albums || [])
    .catch(() => []);
  if (!host.isConnected) return list;
  host.innerHTML = String(sectionHtml(list));
  // a small picture not kept here (yet): its place stays plain, never a broken picture
  host.querySelectorAll('img.pa-al-pic').forEach((img) =>
    img.addEventListener(
      'error',
      () => img.replaceWith(Object.assign(document.createElement('span'), { className: 'pa-al-pic' })),
      {
        once: true,
      }
    )
  );
  host.addEventListener('click', (e) => {
    const card = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-fa-album]'));
    if (card) ctx.setView(back, () => renderFriendAlbum(ctx, card.dataset.faAlbum || '', { back }));
  });
  return list;
}

// ---------- a friend's album ----------

function roomNote(/** @type {any} */ a) {
  const r = a.room || {};
  if (a.level !== 'add' || !r.max_photos) return '';
  return html`<p class="pa-note">${t(
    'fedalb.room_used',
    'Room for added photos: {n} of {photos, plural, one {# photo} other {# photos}}, {used} of {size}.',
    {
      n: String(r.photos || 0),
      photos: Number(r.max_photos),
      used: formatBytes(r.bytes || 0),
      size: formatBytes(r.max_bytes),
    }
  )}</p>`;
}

function tilesHtml(/** @type {any} */ a) {
  return html`<div class="pa-grid">${a.items.map(
    (/** @type {any} */ p, /** @type {number} */ i) =>
      html`<button type="button" class="pa-tile${p.thumb ? '' : ' is-plain'}" data-fa-i="${i}" aria-label="${p.mine ? t('fedalb.tile_mine', 'Photo {n}, added from this Kiboto', { n: i + 1 }) : t('fedalb.tile', 'Photo {n}', { n: i + 1 })}">
        ${p.thumb ? html`<img src="${thumbSrc(a.id, p.id)}" alt="" loading="lazy" decoding="async" />` : ''}<svg class="zi pa-tile-ph" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-image" /></svg>
      </button>`
  )}</div>`;
}

function headHtml(/** @type {any} */ a) {
  const words = [t('fedalb.from_box', 'From {box}', { box: a.box }), levelText(a)].join(' · ');
  const btn = (/** @type {string} */ act, /** @type {string} */ label, cls = '') =>
    html`<button type="button" class="btn-pill-toggle is-small ${cls}" data-fa-act="${act}">${label}</button>`;
  return html`<div class="pa-head">
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-fa-back>${t('fedalb.back', 'Back')}</button>
      <h2 class="pa-title">${a.name}</h2>
    </div>
    <p class="pa-note">${words}</p>
    ${
      a.away_since
        ? html`<p class="pa-asleep-note" role="status">${icon('moon', 'pa-asleep-ic')}<span>${t('fedalb.away', '{box} can’t be reached just now. You see the small pictures kept on this Kiboto; photos open when it is back.', { box: a.box })}</span></p>`
        : ''
    }
    <div class="pa-actions">
      ${a.level === 'add' ? btn('add', t('fedalb.add', 'Add photos'), 'is-primary') : ''}
      ${a.can_manage ? btn('people', t('fedalb.who', 'Who sees it…')) : ''}
    </div>
    <div data-sa-slot></div>
    ${roomNote(a)}`;
}

/**
 * Draws one friend's album. `back` is the view Back returns to (Albums unless given).
 * @param {any} ctx @param {string} id @param {{back?: string}} [opts]
 */
export async function renderFriendAlbum(ctx, id, opts = {}) {
  const back = opts.back || 'albums';
  const my = ctx.turn?.();
  const current = () => !ctx.isCurrent || ctx.isCurrent(my);
  const box = /** @type {HTMLElement} */ (ctx.main);
  let a;
  try {
    a = await friendsApi.album(id);
  } catch (err) {
    if (current()) box.innerHTML = String(html`<p class="pa-note" role="alert">${why(err)}</p>`);
    return null;
  }
  if (!current()) return null;
  const body = a.sees
    ? a.items.length
      ? tilesHtml(a)
      : emptyHtml(t('fedalb.empty', 'No photos in this album yet.'))
    : html`<p class="pa-note">${t('fedalb.pick_first', 'Nobody here sees this album’s photos until you pick its people.')}</p>`;
  box.innerHTML = String(html`<div class="pa-fa-page">${headHtml(a)}${body}</div>`);
  const slot = /** @type {HTMLElement} */ (box.querySelector('[data-sa-slot]'));
  const again = () => renderFriendAlbum(ctx, id, { back });
  ctx.syncPhoneHeader?.(a.title);
  box.querySelector('[data-fa-back]')?.addEventListener('click', () => ctx.setView(back));
  box
    .querySelectorAll('.pa-tile img')
    .forEach((img) =>
      img.addEventListener('error', () => img.closest('.pa-tile')?.classList.add('is-plain'), { once: true })
    );
  box
    .querySelectorAll('[data-fa-i]')
    .forEach((el) =>
      el.addEventListener('click', () =>
        openFriendViewer(a, Number(/** @type {HTMLElement} */ (el).dataset.faI), () => ctx.setView(back, again))
      )
    );
  const acts = /** @type {Record<string, () => any>} */ ({
    add: () =>
      ctx.pick(
        t('fedalb.pick_for', 'Choose photos for {name} on {box}', { name: a.name, box: a.box }),
        async (/** @type {string[]} */ paths) => {
          try {
            await friendsApi.add(a.id, paths);
            showToast(
              t('fedalb.sending', 'Sending the photos to {box}. The Tasks window shows how it goes.', { box: a.box }),
              'success'
            );
          } catch (err) {
            showToast(why(err), 'error');
          }
          ctx.setView(back, again);
        }
      ),
    people: () => openPeople(a, slot, again),
  });
  box
    .querySelectorAll('[data-fa-act]')
    .forEach((el) => el.addEventListener('click', () => acts[/** @type {HTMLElement} */ (el).dataset.faAct || '']?.()));
  return a;
}

/** Who here sees a friend's album and whether they may add (administrators). */
export async function openPeople(/** @type {any} */ a, /** @type {HTMLElement} */ slot, /** @type {() => any} */ done) {
  const who = await api.get('/api/photos/invitees').catch(() => ({ users: [] }));
  const members = new Set(a.members || []);
  const tick = (/** @type {string} */ attr, /** @type {string} */ value, /** @type {string} */ label, on = false) =>
    html`<label class="kb-toggle"><input type="checkbox" ${raw(attr)}="${value}"${raw(on ? ' checked' : '')} /> ${label}</label>`;
  const level = (/** @type {string} */ v, /** @type {string} */ label, off = false) =>
    html`<label class="kb-toggle"><input type="radio" name="level" value="${v}"${raw(a.ours === v ? ' checked' : '')}${raw(off ? ' disabled' : '')} /> ${label}</label>`;
  slot.innerHTML = String(html`<form class="pa-form" data-fa-people>
    <fieldset class="pa-who"><legend>${t('fedalb.who_legend', 'Who here sees it')}</legend>
      ${tick('data-fa-everyone', '1', t('fedalb.everyone', 'Everyone at home (guests only when named)'), a.everyone)}
      ${(who.users || []).map((/** @type {any} */ u) => tick('data-fa-user', u.username, u.name || u.username, members.has(u.username)))}
    </fieldset>
    <fieldset class="pa-who"><legend>${t('fedalb.may_legend', 'What they may do')}</legend>
      ${level('view', t('fedalb.lvl_view', 'Look at the photos'))}
      ${level('add', t('fedalb.lvl_add', 'Look and add photos'), a.theirs !== 'add')}
    </fieldset>
    <p class="pa-note">${
      a.theirs === 'add'
        ? t('fedalb.lower', 'Each person gets the lower of both boxes’ rights: kids only look, guests only when named.')
        : t('fedalb.view_only', '{box} shares this album to look at only.', { box: a.box })
    }</p>
    <div class="pa-actions">
      <button type="submit" class="btn-pill-toggle is-primary is-small">${t('fedalb.save', 'Save')}</button>
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-fa-cancel>${t('fedalb.cancel', 'Cancel')}</button>
    </div>
  </form>`);
  const form = /** @type {HTMLFormElement} */ (slot.querySelector('form'));
  form.querySelector('[data-fa-cancel]')?.addEventListener('click', () => {
    slot.innerHTML = '';
  });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const ticked = [...form.querySelectorAll('[data-fa-user]')]
      .filter((c) => /** @type {HTMLInputElement} */ (c).checked)
      .map((c) => c.getAttribute('data-fa-user'));
    const everyone = /** @type {HTMLInputElement} */ (form.querySelector('[data-fa-everyone]')).checked;
    const picked = /** @type {HTMLInputElement|null} */ (form.querySelector('[name="level"]:checked'));
    try {
      await friendsApi.people(a.id, { members: ticked, everyone, level: picked?.value || 'view' });
      done();
    } catch (err) {
      showToast(why(err), 'error');
    }
  });
}

// ---------- a friend's photo, opened ----------

/**
 * A screen-size copy over the Photos window: ‹ › and the strip move, Esc goes back; a photo this box
 * added can be taken out (it goes to the friend's box's Recycle Bin).
 * @param {any} a the album @param {number} start @param {() => any} changed
 */
export function openFriendViewer(a, start, changed, host = document.getElementById('photos-window')) {
  if (!host || !a.items[start]) return null;
  const list = a.items;
  let i = start;
  const back = /** @type {HTMLElement|null} */ (document.activeElement);
  const root = document.createElement('div');
  root.className = 'pa-vw pa-fa-vw';
  root.tabIndex = -1;
  root.setAttribute('role', 'dialog');
  root.setAttribute('aria-modal', 'true');
  const round = (/** @type {string} */ act, /** @type {string} */ label, d = 'M15 18l-6-6 6-6', cls = '') =>
    html`<button type="button" class="pa-vw-round ${cls}" data-fv="${act}" title="${label}" aria-label="${label}"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="${d}"/></svg></button>`;
  root.innerHTML = String(html`<div class="pa-vw-main">
      <div class="pa-vw-top">
        ${round('close', t('fedalb.back', 'Back'))}
        <div class="pa-vw-title"><span class="pa-vw-when" data-fv-when></span><span class="pa-vw-where">${t('fedalb.from_box', 'From {box}', { box: a.box })}</span></div>
      </div>
      <div class="pa-vw-acts" role="toolbar" aria-label="${a.name}">
        ${a.level === 'add' ? html`<button type="button" class="pa-vw-act" data-fv="out" hidden>${icon('trash-2', 'pa-vw-ic')}<span>${t('fedalb.take_out', 'Take out')}</span></button>` : ''}
      </div>
      <div class="pa-vw-stage">
        <img class="pa-vw-img" data-fv-img alt="" decoding="async" draggable="false" />
        ${round('prev', t('fedalb.prev', 'Previous'), 'M15 18l-6-6 6-6', 'pa-vw-arrow is-prev')}
        ${round('next', t('fedalb.next', 'Next'), 'M9 18l6-6-6-6', 'pa-vw-arrow is-next')}
      </div>
      <div class="pa-vw-strip" data-fv-strip></div>
    </div>`);
  host.appendChild(root);
  host.classList.add('pa-has-viewer');
  const img = /** @type {HTMLImageElement} */ (root.querySelector('[data-fv-img]'));
  const stage = /** @type {HTMLElement} */ (root.querySelector('.pa-vw-stage'));
  const fit = () => {
    const r = stage.getBoundingClientRect();
    const nw = img.naturalWidth || 4;
    const nh = img.naturalHeight || 3;
    const f = Math.min((r.width - 32) / nw, (r.height - 32) / nh, 1);
    img.style.setProperty('width', `${Math.max(1, Math.round(nw * f))}px`);
    img.style.setProperty('height', `${Math.max(1, Math.round(nh * f))}px`);
    img.style.setProperty('transform', 'translate(-50%, -50%)');
  };
  img.addEventListener('load', fit);
  img.addEventListener('error', () =>
    showToast(t('fedalb.cant_open', '{box} can’t send this photo just now.', { box: a.box }), 'error')
  );
  const show = (/** @type {number} */ n) => {
    i = Math.max(0, Math.min(list.length - 1, n));
    img.src = photoSrc(a.id, list[i].id);
    img.alt = t('fedalb.tile', 'Photo {n}', { n: i + 1 });
    /** @type {HTMLElement} */ (root.querySelector('[data-fv-when]')).textContent = t('fedalb.n_of', '{n} of {total}', {
      n: String(i + 1),
      total: String(list.length),
    });
    const out = /** @type {HTMLElement|null} */ (root.querySelector('[data-fv="out"]'));
    if (out) out.hidden = !list[i].mine;
    root.querySelector('[data-fv="prev"]')?.toggleAttribute('hidden', i === 0);
    root.querySelector('[data-fv="next"]')?.toggleAttribute('hidden', i === list.length - 1);
    const from = Math.max(0, i - 12);
    const strip = /** @type {HTMLElement} */ (root.querySelector('[data-fv-strip]'));
    strip.innerHTML = String(
      html`${list
        .slice(from, from + 25)
        .map(
          (/** @type {any} */ p, /** @type {number} */ k) =>
            html`<button type="button" class="pa-vw-thumb${from + k === i ? ' is-current' : ''}" data-fv-go="${from + k}" aria-label="${t('fedalb.tile', 'Photo {n}', { n: from + k + 1 })}"${raw(from + k === i ? ' aria-current="true"' : '')}>${p.thumb ? html`<img src="${thumbSrc(a.id, p.id)}" alt="" loading="lazy" decoding="async" />` : ''}</button>`
        )}`
    );
    strip
      .querySelectorAll('.pa-vw-thumb')
      .forEach((el) => /** @type {HTMLElement} */ (el).style.setProperty('width', '64px'));
  };
  const close = () => {
    root.remove();
    host.classList.remove('pa-has-viewer');
    window.removeEventListener('resize', fit);
    back?.focus?.();
  };
  root.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    const go = /** @type {HTMLElement|null} */ (el.closest('[data-fv-go]'));
    if (go) return show(Number(go.dataset.fvGo));
    const act = /** @type {HTMLElement|null} */ (el.closest('[data-fv]'))?.dataset.fv;
    if (act === 'close') return close();
    if (act === 'prev') return show(i - 1);
    if (act === 'next') return show(i + 1);
    if (act === 'out') return takeOut(a, list[i], () => (close(), changed()));
    return null;
  });
  root.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      close();
    } else if (e.key === 'ArrowLeft') show(i - 1);
    else if (e.key === 'ArrowRight') show(i + 1);
  });
  window.addEventListener('resize', fit);
  show(start);
  root.focus();
  return { close, show };
}

function takeOut(/** @type {any} */ a, /** @type {any} */ p, /** @type {() => any} */ done) {
  showDangerConfirm(
    t('fedalb.out_title', 'Take this photo out?'),
    t('fedalb.out_text', 'It goes to the Recycle Bin on {box}.', { box: a.box }),
    async () => {
      try {
        await friendsApi.remove(a.id, [p.id]);
      } catch (err) {
        showToast(why(err), 'error');
      }
      done();
    }
  );
}

// ---------- sharing one of this box's albums ----------

/** The album page's button that opens the sharing panel. */
export const shareButtonHtml = () =>
  html`<button type="button" class="btn-pill-toggle is-small" data-fa-share>${t('fedalb.share_btn', 'With a friend’s box')}</button>`;

function shareRow(/** @type {any} */ s) {
  const what =
    s.level === 'add'
      ? t('fedalb.shared_add', 'Look and add · photos added: {n}', { n: String(s.added || 0) })
      : t('fedalb.shared_view', 'Look only');
  const off = s.allowed ? '' : t('fedalb.not_allowed', 'Sharing with this box is off for now');
  const label = t('fedalb.stop_label', 'Stop sharing with {box}', { box: s.box });
  return html`<li class="pa-fa-row"><span class="pa-fa-rowt"><strong>${s.box}</strong><span class="pa-note">${[what, off].filter(Boolean).join(' · ')}</span></span>
    <button type="button" class="btn-pill-toggle is-small is-danger" data-fa-stop="${s.id}" aria-label="${label}" title="${label}">${t('fedalb.stop', 'Stop sharing')}</button></li>`;
}

/** The folder a new share suggests for added photos: where the album's newest photo is. */
export function suggestedFolder(/** @type {any} */ album) {
  const items = (album?.days || []).flatMap((/** @type {any} */ d) => d.items || []);
  const path = String(items[0]?.path || '');
  return path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '';
}

/** The sharing panel in the album page's slot: its shares, then a form for another box. */
export async function openShare(/** @type {any} */ album, /** @type {HTMLElement} */ slot) {
  let d;
  try {
    d = await friendsApi.shares(album.id);
  } catch (err) {
    showToast(why(err), 'error');
    return;
  }
  const boxes = (d.friends || []).filter((/** @type {any} */ f) => f.sharing);
  const rooms = d.rooms || [];
  const opt = (/** @type {string} */ v, /** @type {string} */ words, on = false) =>
    html`<option value="${v}"${raw(on ? ' selected' : '')}>${words}</option>`;
  slot.innerHTML = String(html`<div class="pa-fa-share" data-fa-panel>
    <h3 class="pa-al-h">${t('fedalb.share_h', 'Share with a friend’s box')}</h3>
    ${d.shares.length ? html`<ul class="pa-fa-rows" role="list">${d.shares.map(shareRow)}</ul>` : ''}
    ${
      boxes.length
        ? html`<form class="pa-form" data-fa-form>
      <label class="pa-field">${t('fedalb.which_box', 'Friend’s box')}<select class="pa-input" name="peer">${boxes.map((/** @type {any} */ f) => opt(f.id, f.name))}</select></label>
      <fieldset class="pa-who"><legend>${t('fedalb.may_legend', 'What they may do')}</legend>
        <label class="kb-toggle"><input type="radio" name="level" value="view" checked /> ${t('fedalb.lvl_view', 'Look at the photos')}</label>
        <label class="kb-toggle"><input type="radio" name="level" value="add" /> ${t('fedalb.lvl_add', 'Look and add photos')}</label>
      </fieldset>
      <div class="pa-form" data-fa-addpart hidden>
        <label class="pa-field">${t('fedalb.folder', 'Added photos go to (a folder you may change)')}<input type="text" class="pa-input" name="folder" value="${suggestedFolder(album)}" /></label>
        <label class="pa-field">${t('fedalb.room', 'Room for added photos')}<select class="pa-input" name="room">${rooms.map((/** @type {any} */ r) => opt(r.id, roomText(r), r.id === 'medium'))}</select></label>
        <p class="pa-note">${t('fedalb.folder_note', 'Each friend’s box gets its own folder there, named after it. Only photos are taken; they can take out only what they added.')}</p>
      </div>
      <p class="pa-note">${t('fedalb.privacy', 'They see screen-size copies without places, camera details or people’s names. The originals and your other folders stay on this Kiboto.')}</p>
      <div class="pa-actions">
        <button type="submit" class="btn-pill-toggle is-primary is-small">${t('fedalb.share', 'Share')}</button>
        <button type="button" class="btn-pill-toggle is-ghost is-small" data-fa-cancel>${t('fedalb.cancel', 'Cancel')}</button>
      </div>
    </form>`
        : html`<p class="pa-note">${t('fedalb.allow_first', 'First let a friend’s box see what is shared with it: Settings › Away from home › Friends’ Kiboto.')}</p>`
    }
  </div>`);
  bindShare(album, slot);
}

function bindShare(/** @type {any} */ album, /** @type {HTMLElement} */ slot) {
  const form = /** @type {HTMLFormElement|null} */ (slot.querySelector('[data-fa-form]'));
  const part = /** @type {HTMLElement|null} */ (slot.querySelector('[data-fa-addpart]'));
  slot.querySelectorAll('[data-fa-stop]').forEach((el) =>
    el.addEventListener('click', async () => {
      try {
        await friendsApi.stop(/** @type {HTMLElement} */ (el).dataset.faStop || '');
      } catch (err) {
        showToast(why(err), 'error');
      }
      openShare(album, slot);
    })
  );
  slot.querySelector('[data-fa-cancel]')?.addEventListener('click', () => {
    slot.innerHTML = '';
  });
  form?.addEventListener('change', () => {
    if (part)
      part.hidden =
        /** @type {HTMLInputElement|null} */ (form.querySelector('[name="level"]:checked'))?.value !== 'add';
  });
  form?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const value = (/** @type {string} */ name) =>
      /** @type {HTMLInputElement} */ (form.elements.namedItem(name))?.value || '';
    const level = /** @type {HTMLInputElement|null} */ (form.querySelector('[name="level"]:checked'))?.value || 'view';
    const body = { album: album.id, peer: value('peer'), level, folder: level === 'add' ? value('folder') : '' };
    try {
      await friendsApi.share({ ...body, room: ROOM_KEYS.includes(value('room')) ? value('room') : 'medium' });
      showToast(t('fedalb.shared', 'Shared. The friend’s box sees it within a minute.'), 'success');
      openShare(album, slot);
    } catch (err) {
      showToast(why(err), 'error');
    }
  });
}
