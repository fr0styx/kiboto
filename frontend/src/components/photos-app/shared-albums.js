// Shared family albums in the Photos app: everyone invited (people and groups) adds photos; each
// person sees the photos in folders they may open. The maker can make a share link for outsiders
// with today's share links (listed in File Explorer under "Shared by me").
import { html, raw } from '../../html.js';
import { getLanguage, t } from '../../i18n.js';
import { showToast, showDangerConfirm, showPromptToast } from '../../toast.js';
import { photosApi, errorText } from './api.js';
import { asleepNoteHtml, daysHtml, emptyHtml, flatten, openPhoto, paintTiles } from './grid.js';
import { tvButtonHtml } from './later-words.js';
import { playOnTv } from './select.js';

/** Who an album is shared with, in one line. */
export function membersText(/** @type {any} */ a, /** @type {string} */ me) {
  const others = [...(a.users || []), ...(a.groups || [])];
  const maker =
    a.owner === me ? t('photos.made_by_you', 'Made by you') : t('photos.made_by', 'Made by {who}', { who: a.owner });
  return others.length ? `${maker} · ${t('photos.shared_with', 'with {who}', { who: others.join(', ') })}` : maker;
}

/** The people and groups an album can be shared with, ticked as the album has them (readForm reads them). */
export function inviteHtml(/** @type {any} */ who, /** @type {any} */ album = null) {
  const users = new Set(album?.users || []);
  const groups = new Set(album?.groups || []);
  const box = (/** @type {string} */ kind, /** @type {string} */ value, /** @type {string} */ label, on = false) =>
    html`<label class="kb-toggle"><input type="checkbox" data-${raw(kind)}="${value}"${raw(on ? ' checked' : '')} /> ${label}</label>`;
  return html`${
    (who.users || []).length
      ? html`<fieldset class="pa-who"><legend>${t('photos.invite_people', 'Invite people')}</legend>
          ${who.users.map((/** @type {any} */ u) => box('sa-user', u.username, u.name, users.has(u.username)))}
        </fieldset>`
      : ''
  }
    ${
      (who.groups || []).length
        ? html`<fieldset class="pa-who"><legend>${t('photos.invite_groups', 'Invite groups')}</legend>
          ${who.groups.map((/** @type {string} */ g) => box('sa-group', g, g, groups.has(g)))}
        </fieldset>`
        : ''
    }`;
}

/** The form for a new album, or for changing one: its name, the people and groups invited. */
export function formHtml(/** @type {any} */ who, /** @type {any} */ album = null) {
  return html`<form class="pa-form" data-sa-form>
    <label class="pa-field">${t('photos.album_name', 'Album name')}
      <input type="text" class="pa-input" name="title" maxlength="80" required value="${album?.title || ''}" />
    </label>
    ${inviteHtml(who, album)}
    <div class="pa-actions">
      <button type="submit" class="btn-pill-toggle is-primary is-small">
        ${album ? t('photos.save', 'Save') : t('photos.album_make', 'Make the album')}
      </button>
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-sa-cancel>${t('photos.cancel', 'Cancel')}</button>
    </div>
  </form>`;
}

/** What the form says: the name and the ticked people and groups. */
export function readForm(/** @type {HTMLFormElement} */ form) {
  const ticked = (/** @type {string} */ attr) =>
    [...form.querySelectorAll(`[${attr}]`)]
      .filter((c) => /** @type {HTMLInputElement} */ (c).checked)
      .map((c) => /** @type {string} */ (c.getAttribute(attr)));
  return {
    title: /** @type {HTMLInputElement} */ (form.elements.namedItem('title')).value,
    users: ticked('data-sa-user'),
    groups: ticked('data-sa-group'),
  };
}

/** The form for a new album (or for changing one) in `slot`; `done` gets the album the NAS made or changed. */
export async function openForm(
  /** @type {any} */ ctx,
  /** @type {HTMLElement} */ slot,
  /** @type {any} */ album,
  /** @type {(made: any) => any} */ done
) {
  const who = await photosApi.invitees().catch(() => ({ users: [], groups: [] }));
  slot.innerHTML = formHtml(who, album);
  const form = /** @type {HTMLFormElement} */ (slot.querySelector('form'));
  /** @type {HTMLInputElement} */ (form.elements.namedItem('title')).focus();
  form.querySelector('[data-sa-cancel]')?.addEventListener('click', () => {
    slot.innerHTML = '';
  });
  let busy = false;
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (busy) return; // a second press while the first is on its way would make a second album
    busy = true;
    const go = /** @type {HTMLButtonElement|null} */ (form.querySelector('[type="submit"]'));
    if (go) go.disabled = true;
    try {
      const body = readForm(form);
      const res = album ? await photosApi.changeShared(album.id, body) : await photosApi.newShared(body);
      done(res);
    } catch (err) {
      showToast(errorText(err), 'error');
    } finally {
      busy = false;
      if (go) go.disabled = false;
    }
  });
}

/** "The link shows 3 of 10 photos …" when a link leaves some of the album's photos out. */
export function reachNote(/** @type {any} */ link) {
  const n = Number(link?.count);
  const total = Number(link?.album_count);
  if (!Number.isFinite(n) || !Number.isFinite(total) || n >= total) return '';
  return html`<p class="pa-note">${t('photos.link_reach', 'The link shows {n} of {total, plural, one {# photo} other {# photos}}: only photos you added and may change are shown.', { n, total })}</p>`;
}

/**
 * How long a new link lasts (the person's default, 30 days unless they chose): 0 is never, unless the
 * household's link rules (Files' Settings) say links always end: then the household's default.
 */
export function linkDays(/** @type {any} */ prefs, /** @type {any} */ rules = null) {
  const days = [0, 7, 30].includes(prefs?.link_days) ? prefs.link_days : 30;
  return !days && rules?.allow_no_end === false ? Number(rules.default_days) || 7 : days;
}

/**
 * A link for outsiders. One that never ends, or when the person or the household asks for one,
 * gets a password first (the server checks the same household rules).
 */
function makeLink(
  /** @type {any} */ a,
  /** @type {HTMLElement} */ slot,
  /** @type {any} */ prefs = {},
  /** @type {any} */ rules = null
) {
  const days = linkDays(prefs, rules);
  if (!days || prefs?.link_password || rules?.always_password) {
    showPromptToast(
      t('phs.link_pw_title', 'A password for this link'),
      t('phs.link_pw_text', 'People need this password to open the link.'),
      '',
      (/** @type {string} */ pw) => {
        const word = String(pw || '').trim();
        if (word) sendLink(a, slot, days, word);
      },
      null,
      { inputType: 'password', okText: t('phs.link_make', 'Make the link') }
    );
    return null;
  }
  return sendLink(a, slot, days, '');
}

async function sendLink(
  /** @type {any} */ a,
  /** @type {HTMLElement} */ slot,
  /** @type {number} */ days,
  /** @type {string} */ password
) {
  try {
    // the outsiders' page is written in the maker's language
    const body = { expires_hours: days * 24, language: getLanguage(), ...(password ? { password } : {}) };
    const link = await photosApi.linkShared(a.id, body);
    const url = link.public_url || `${location.origin}${link.url}`;
    const made = days
      ? t(
          'phs.link_made_days',
          'Anyone with this link sees the photos you added to this album. Days before it stops working: {n}. Stop it sooner in Files under Shared by me.',
          { n: days }
        )
      : t(
          'phs.link_made_never',
          'Anyone with this link and its password sees the photos you added to this album until you stop it in Files under Shared by me.'
        );
    slot.innerHTML = html`<div class="pa-link" role="status">
      <p class="pa-note">${made}</p>
      ${reachNote(link)}
      <input type="text" class="pa-input" readonly value="${url}" data-i18n-aria-label="photos.link_label" aria-label="${t('photos.link_label', 'Album link')}" />
      <button type="button" class="btn-pill-toggle is-small" data-sa-copy>${t('photos.copy', 'Copy')}</button>
    </div>`;
    slot.querySelector('[data-sa-copy]')?.addEventListener('click', () => {
      navigator.clipboard?.writeText(url).then(
        () => showToast(t('photos.copied', 'Copied'), 'success'),
        () => {}
      );
    });
  } catch (err) {
    showToast(errorText(err), 'error');
  }
}

/** The album's photos this person may take out: any when they manage it, else their own additions. */
export function removable(/** @type {any} */ a, /** @type {any[]} */ items, /** @type {string} */ me) {
  return a.can_manage ? items : items.filter((p) => Boolean(me) && p.added_by === me);
}

function albumActions(/** @type {any} */ a, /** @type {any} */ ctx, /** @type {any[]} */ mine) {
  const btn = (/** @type {string} */ act, /** @type {string} */ words, cls = '') =>
    html`<button type="button" class="btn-pill-toggle is-small ${cls}" data-sa-act="${act}">${words}</button>`;
  // a guest (no write) can neither add nor take out: the buttons would end in a refusal
  const writes = ctx.overview?.can_album !== false;
  return html`<div class="pa-actions">
    ${writes ? btn('add', t('photos.album_add', 'Add photos'), 'is-primary') : ''}
    ${writes && mine.length ? btn('remove', t('photos.album_remove', 'Take photos out')) : ''}
    ${a.can_manage && ctx.overview?.can_link ? btn('link', t('photos.album_link', 'Link for outsiders')) : ''}
    ${a.can_manage ? btn('change', t('photos.album_change', 'Name and people')) : ''}
    ${a.can_manage ? btn('delete', t('photos.album_delete', 'Delete album'), 'is-danger') : ''}
    <span data-fa-share-host></span>
  </div>`;
}

const canWrite = (/** @type {any} */ ctx) => ctx.overview?.can_album !== false;

/** Adds *With a friend's box* to the album's buttons when this person may share it (loaded apart). */
async function friendShare(/** @type {any} */ a, /** @type {HTMLElement} */ box, /** @type {HTMLElement} */ slot) {
  try {
    const m = await import('./friend-albums.js');
    const ok = await m.friendsApi.shares(a.id);
    const host = box.querySelector('[data-fa-share-host]');
    if (!ok?.can_share || !host?.isConnected) return;
    host.outerHTML = String(m.shareButtonHtml());
    box.querySelector('[data-fa-share]')?.addEventListener('click', () => m.openShare(a, slot));
  } catch {
    // Friends' Kiboto unreachable here: the album page stays as it is
  }
}

/**
 * Draws one album: who it is shared with, what you can do, its photos by day. `back` is the view
 * Back returns to (Albums unless given); `act` runs one of its actions at once (a card's ⋯ menu),
 * only when the album's own page offers it to this person.
 * @param {any} ctx @param {string} id @param {{back?: string, act?: string}} [opts]
 */
export async function renderAlbum(ctx, id, opts = {}) {
  const back = opts.back || 'albums';
  const leave = () => ctx.setView?.(back);
  const my = ctx.turn?.();
  const current = () => !ctx.isCurrent || ctx.isCurrent(my);
  const box = /** @type {HTMLElement} */ (ctx.main);
  let a;
  try {
    a = await photosApi.sharedOne(id);
  } catch (err) {
    if (current()) box.innerHTML = html`<p class="pa-note" role="alert">${errorText(err)}</p>`;
    return null;
  }
  if (!current()) return null; // another view was picked while the album loaded
  const items = flatten(a.days || []);
  const mine = removable(a, items, ctx.overview?.me || '');
  box.innerHTML = html`<div class="pa-head">
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-sa-back>${t('photos.back', 'Back')}</button>
      <h2 class="pa-title">${a.title}</h2>
      ${tvButtonHtml(ctx.overview, items.length)}
    </div>
    <p class="pa-note">${membersText(a, ctx.overview?.me || '')}</p>
    ${
      a.hidden
        ? html`<p class="pa-note">${t('photos.album_hidden', '{n, plural, one {# photo is} other {# photos are}} in folders you can’t open.', { n: a.hidden })}</p>`
        : ''
    }
    ${albumActions(a, ctx, mine)}
    <div data-sa-slot></div>
    ${asleepNoteHtml(items)}
    ${items.length ? daysHtml(a.days) : emptyHtml(t('photos.album_empty', 'No photos in this album yet.'))}`;
  paintTiles(box, items);
  const slot = /** @type {HTMLElement} */ (box.querySelector('[data-sa-slot]'));
  ctx.syncPhoneHeader?.(a.title);
  box.querySelector('[data-sa-back]')?.addEventListener('click', leave);
  box.querySelector('[data-pa-tv]')?.addEventListener('click', () =>
    playOnTv(
      items.map((/** @type {any} */ p) => p.path),
      a.title
    )
  );
  box
    .querySelectorAll('.pa-tile[data-i]')
    .forEach((el) =>
      el.addEventListener('click', () => openPhoto(items, Number(/** @type {HTMLElement} */ (el).dataset.i)))
    );
  const acts = {
    add: () =>
      ctx.pick(
        t('photos.pick_for', 'Choose photos for {name}', { name: a.title }),
        async (/** @type {string[]} */ paths) => {
          try {
            const res = await photosApi.addToShared(a.id, paths);
            showToast(
              t('photos.added', '{n, plural, one {# photo added} other {# photos added}}', { n: res.added.length }),
              'success'
            );
          } catch (err) {
            showToast(errorText(err), 'error');
          }
          ctx.setView(back, () => renderAlbum(ctx, a.id, { back }));
        }
      ),
    remove: () =>
      ctx.pickFrom(
        mine,
        t('photos.pick_out', 'Choose photos to take out of {name}', { name: a.title }),
        async (/** @type {string[]} */ paths) => {
          try {
            const res = await photosApi.removeFromShared(a.id, paths);
            if ((res?.removed || []).length < paths.length)
              showToast(
                t(
                  'photos.removed_some',
                  "Some photos stayed in the album: only the person who added a photo, or the album's maker, can take it out."
                ),
                'warn'
              );
          } catch (err) {
            showToast(errorText(err), 'error');
          }
          renderAlbum(ctx, a.id, { back });
        }
      ),
    link: () => makeLink(a, slot, ctx.overview?.prefs, ctx.overview?.link_rules),
    change: () => openForm(ctx, slot, a, () => renderAlbum(ctx, a.id, { back })),
    delete: () =>
      showDangerConfirm(
        t('photos.album_delete_title', 'Delete this album?'),
        t('photos.album_delete_text', 'The album and its links go; the photos stay where they are.'),
        async () => {
          try {
            await photosApi.deleteShared(a.id);
          } catch (err) {
            showToast(errorText(err), 'error');
          }
          leave();
        }
      ),
  };
  box.querySelectorAll('[data-sa-act]').forEach((el) =>
    el.addEventListener('click', () => {
      const act = /** @type {keyof typeof acts} */ (/** @type {HTMLElement} */ (el).dataset.saAct);
      acts[act]?.();
    })
  );
  // the album's maker shares it with a friend's box (F9), while Friends' Kiboto is on
  if (ctx.overview?.friends && a.owner === ctx.overview?.me && canWrite(ctx)) friendShare(a, box, slot);
  // asked from a card's menu: the page's own button, so the album decides who may (Take photos out
  // only with photos this person may take out)
  if (opts.act) /** @type {HTMLElement|null} */ (box.querySelector(`[data-sa-act="${opts.act}"]`))?.click();
  return a;
}
