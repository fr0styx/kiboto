// Smart albums (backend/services/photo_smart_albums.py): saved searches that fill themselves. An album
// is a name, rules (who is in the photo, the place, dates, the camera, RAW or not, favourites, words,
// things Kib saw, a folder; every rule or any of them) and the people invited, as a shared album. The
// NAS reads the rules against each viewer's own library every time, so it lists only photos that
// person may open, and no photo is copied, kept or deleted with it. Albums shows them among the albums
// people made with a "Smart" mark and the rules in words ("People: Sam · 2025 · Favourites").
import { formatDate } from '../../format.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { errorText, photosApi } from './api.js';
import { inviteHtml, readForm } from './shared-albums.js';

export const KINDS = ['person', 'place', 'thing', 'date', 'camera', 'format', 'favourite', 'words', 'folder'];
const PICKED = ['person', 'place', 'thing', 'camera', 'folder']; // a value chosen from the person's library

const icon = (/** @type {string} */ name, cls = '') =>
  html`<svg class="zi ${cls}" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;

/** A rule's kind, as the form's list names it. */
export function kindLabel(/** @type {string} */ kind) {
  const words = /** @type {Record<string, () => string>} */ ({
    person: () => t('phsm.k_person', 'Person in it'),
    place: () => t('phsm.k_place', 'Place'),
    thing: () => t('phsm.k_thing', 'Thing in it'),
    date: () => t('phsm.k_date', 'Dates'),
    camera: () => t('phsm.k_camera', 'Camera'),
    format: () => t('phsm.k_format', 'File kind'),
    favourite: () => t('phb.favourites', 'Favourites'),
    words: () => t('phsm.k_words', 'Words'),
    folder: () => t('phsm.k_folder', 'Folder'),
  });
  return words[kind]?.() || kind;
}

const day = (/** @type {string} */ iso) =>
  formatDate(`${iso}T12:00:00Z`, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }, iso);

/** A date rule in words: a whole year as the year, else its first and last day. */
export function datesText(/** @type {any} */ r) {
  const from = String(r.from || '');
  const to = String(r.to || '');
  if (from && to && from.endsWith('-01-01') && to === `${from.slice(0, 4)}-12-31`) return from.slice(0, 4);
  if (from && to) return `${day(from)} – ${day(to)}`;
  return from
    ? t('phsm.s_from', 'From {date}', { date: day(from) })
    : t('phsm.s_until', 'Until {date}', { date: day(to) });
}

/** One rule in words (people and things are put together by summaryText). */
export function ruleText(/** @type {any} */ r) {
  switch (r.kind) {
    case 'place':
      return String(r.label || r.key || '');
    case 'camera':
      return String(r.key || '');
    case 'date':
      return datesText(r);
    case 'format':
      return r.key === 'raw' ? t('phsm.raw', 'With RAW') : t('phsm.plain', 'Without RAW');
    case 'favourite':
      return t('phb.favourites', 'Favourites');
    case 'words':
      return `“${r.q || ''}”`;
    case 'folder':
      return r.label
        ? t('phsm.s_folder', 'Folder: {name}', { name: r.label })
        : t('phsm.s_folder_hidden', 'A folder you can’t open');
    default:
      return '';
  }
}

/** An album's rules in words, in their order: "People: Sam · 2025 · Favourites" (any rule: "Any of: …"). */
export function summaryText(/** @type {any} */ album) {
  const rules = Array.isArray(album?.rules) ? album.rules : [];
  /** @type {string[]} */ const parts = [];
  const together = (/** @type {string} */ kind, /** @type {(names: string) => string} */ words) => {
    const names = rules
      .filter((/** @type {any} */ r) => r.kind === kind)
      .map((/** @type {any} */ r) => (kind === 'person' ? r.label || t('phsm.someone', 'someone') : r.key));
    return words(names.join(', '));
  };
  const said = new Set();
  for (const r of rules) {
    if (r.kind === 'person' || r.kind === 'thing') {
      if (said.has(r.kind)) continue;
      said.add(r.kind);
      parts.push(
        r.kind === 'person'
          ? together('person', (names) => t('phsm.s_people', 'People: {names}', { names }))
          : together('thing', (names) => t('phsm.s_things', 'Things: {names}', { names }))
      );
    } else parts.push(ruleText(r));
  }
  const text = parts.filter(Boolean).join(' · ');
  return album?.match === 'any' && rules.length > 1 ? t('phsm.s_any', 'Any of: {rules}', { rules: text }) : text;
}

/** The ⋯ menu's items for a smart album: change it and delete it, for whoever made it (or an administrator). */
export function smartMenuItems(
  /** @type {any} */ a,
  /** @type {(act: string, words: string, cls?: string) => any} */ item
) {
  return a.can_manage
    ? {
        items: [item('smart-edit', t('phsm.edit', 'Change rules and people'))],
        del: item('smart-delete', t('phal.delete', 'Delete album…'), 'is-danger'),
      }
    : { items: [], del: '' };
}

/** Delete album… for a smart album: its rules go; no photo is touched. */
export function askDeleteSmart(/** @type {any} */ a, /** @type {() => any} */ again) {
  showDangerConfirm(
    t('photos.album_delete_title', 'Delete this album?'),
    t('phsm.delete_text', 'The smart album and its rules go. No photo is moved or deleted.'),
    async () => {
      try {
        await photosApi.deleteSmart(a.id);
      } catch (err) {
        showToast(errorText(err), 'error');
      }
      again();
    }
  );
  return null;
}

/** Opens a smart album: its photos a page at a time, its rules in words under its name; `edit` opens
 *  its form (for whoever may change it). */
export function openSmart(
  /** @type {any} */ ctx,
  /** @type {any} */ a,
  /** @type {string} */ back,
  /** @type {() => any} */ edit
) {
  return ctx.showList(a.title, (/** @type {number} */ o) => photosApi.smartOne(a.id, o), {
    back,
    note: summaryText(a),
    empty: t('phsm.empty', 'No photos match these rules yet. New photos that match show here by themselves.'),
    tool: a.can_manage ? { label: t('phsm.edit', 'Change rules and people'), run: edit } : null,
  });
}

// ---------- the form ----------

/** The options of a picked rule's list: the library's own, and the album's current value when it has gone. */
function optionsFor(/** @type {string} */ kind, /** @type {any} */ choices, /** @type {any} */ r) {
  const list = /** @type {any[]} */ (
    choices?.[
      { person: 'people', place: 'places', thing: 'things', camera: 'cameras', folder: 'folders' }[kind] || ''
    ] || []
  );
  const value = (/** @type {any} */ c) => String(kind === 'person' ? c.id : c.key);
  const name = (/** @type {any} */ c) => String(kind === 'person' ? c.name : c.name || c.key);
  const opts = list.map((c) => ({ value: value(c), name: name(c), title: kind === 'folder' ? c.key : '' }));
  const have = kind === 'person' ? r?.id : kind === 'folder' ? r?.path : r?.key;
  if (have !== undefined && have !== null && !opts.some((o) => o.value === String(have)))
    opts.unshift({ value: String(have), name: String(r.label || have), title: '' });
  return opts;
}

/** The part of a rule's row that holds its value, for the rule's kind. */
export function valueHtml(/** @type {string} */ kind, /** @type {any} */ choices, /** @type {any} */ r = {}) {
  const label = kindLabel(kind);
  if (PICKED.includes(kind)) {
    const opts = optionsFor(kind, choices, r);
    if (!opts.length) return html`<span class="pa-sm-none">${t('phsm.none', 'None in your photos yet')}</span>`;
    const have = String((kind === 'person' ? r.id : kind === 'folder' ? r.path : r.key) ?? '');
    return html`<select class="pa-input pa-sm-v" data-sm-v aria-label="${label}">${opts.map(
      (o) =>
        html`<option value="${o.value}" title="${o.title}"${raw(o.value === have ? ' selected' : '')}>${o.name}</option>`
    )}</select>`;
  }
  if (kind === 'date')
    return html`<label class="pa-sm-date">${t('phsm.from', 'From')} <input type="date" class="pa-input" data-sm-from value="${r.from || ''}" /></label>
      <label class="pa-sm-date">${t('phsm.to', 'To')} <input type="date" class="pa-input" data-sm-to value="${r.to || ''}" /></label>`;
  if (kind === 'format')
    return html`<select class="pa-input pa-sm-v" data-sm-v aria-label="${label}">
      <option value="raw"${raw(r.key === 'plain' ? '' : ' selected')}>${t('phsm.raw', 'With RAW')}</option>
      <option value="plain"${raw(r.key === 'plain' ? ' selected' : '')}>${t('phsm.plain', 'Without RAW')}</option></select>`;
  if (kind === 'words')
    return html`<input type="text" class="pa-input pa-sm-v" data-sm-v maxlength="200" aria-label="${label}" value="${r.q || ''}" />`;
  return html`<span class="pa-sm-none">${t('phsm.fav_note', 'Each person’s own favourites')}</span>`;
}

/** One rule's row: its kind, its value and a button that takes it out. */
export function ruleHtml(/** @type {any} */ r, /** @type {any} */ choices) {
  const kind = KINDS.includes(r?.kind) ? r.kind : 'date';
  return html`<li class="pa-sm-rule" data-sm-rule>
    <select class="pa-input pa-sm-kind" data-sm-kind data-i18n-aria-label="phsm.rule" aria-label="${t('phsm.rule', 'Rule')}">${KINDS.map(
      (k) => html`<option value="${k}"${raw(k === kind ? ' selected' : '')}>${kindLabel(k)}</option>`
    )}</select>
    <span class="pa-sm-value" data-sm-value>${valueHtml(kind, choices, r)}</span>
    <button type="button" class="pa-sm-x" data-sm-x data-i18n-title="phsm.remove" data-i18n-aria-label="phsm.remove"
      title="${t('phsm.remove', 'Take this rule out')}" aria-label="${t('phsm.remove', 'Take this rule out')}">${icon('x')}</button>
  </li>`;
}

/** The form: the name, every rule or any, the rules, the people and groups invited. */
export function smartFormHtml(/** @type {any} */ who, /** @type {any} */ choices, /** @type {any} */ album = null) {
  const any = album?.match === 'any';
  const rules = album?.rules?.length ? album.rules : [{ kind: 'favourite' }];
  return html`<form class="pa-form pa-sm-form" data-sm-form>
    <label class="pa-field">${t('photos.album_name', 'Album name')}
      <input type="text" class="pa-input" name="title" maxlength="80" required value="${album?.title || ''}" />
    </label>
    <fieldset class="pa-who pa-sm-match"><legend>${t('phsm.match', 'Photos that match')}</legend>
      <label class="kb-toggle"><input type="radio" name="match" value="all"${raw(any ? '' : ' checked')} /> ${t('phsm.match_all', 'every rule')}</label>
      <label class="kb-toggle"><input type="radio" name="match" value="any"${raw(any ? ' checked' : '')} /> ${t('phsm.match_any', 'any rule')}</label>
    </fieldset>
    <fieldset class="pa-who"><legend>${t('phsm.rules', 'Rules')}</legend>
      <ul class="pa-sm-list" role="list" data-sm-rules>${rules.map((/** @type {any} */ r) => ruleHtml(r, choices))}</ul>
      <button type="button" class="btn-pill-toggle is-small pa-sm-add" data-sm-add>${icon('plus')}<span>${t('phsm.add', 'Add a rule')}</span></button>
    </fieldset>
    ${inviteHtml(who, album)}
    <div class="pa-actions">
      <button type="submit" class="btn-pill-toggle is-primary is-small">${album ? t('photos.save', 'Save') : t('phsm.make', 'Make the smart album')}</button>
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-sa-cancel>${t('photos.cancel', 'Cancel')}</button>
    </div>
  </form>`;
}

/** One row's rule as the NAS takes it. */
export function readRule(/** @type {HTMLElement} */ row) {
  const kind = /** @type {HTMLSelectElement} */ (row.querySelector('[data-sm-kind]')).value;
  const v = /** @type {HTMLInputElement|null} */ (row.querySelector('[data-sm-v]'))?.value ?? '';
  const val = (/** @type {string} */ sel) => /** @type {HTMLInputElement|null} */ (row.querySelector(sel))?.value || '';
  if (kind === 'person') return { kind, id: Number(v) || 0 };
  if (kind === 'date') return { kind, from: val('[data-sm-from]'), to: val('[data-sm-to]') };
  if (kind === 'words') return { kind, q: v };
  if (kind === 'folder') return { kind, path: v };
  if (kind === 'favourite') return { kind };
  return { kind, key: v };
}

/** What the form says: its name, every rule or any, the rules and the people and groups ticked. */
export function readSmartForm(/** @type {HTMLFormElement} */ form) {
  const match =
    /** @type {HTMLInputElement|null} */ (form.querySelector('input[name="match"]:checked'))?.value || 'all';
  const rules = [...form.querySelectorAll('[data-sm-rule]')].map((r) => readRule(/** @type {HTMLElement} */ (r)));
  return { ...readForm(form), match, rules };
}

/** The form for a new smart album (or for changing one) in `slot`; `done` gets the album the NAS made or changed. */
export async function openSmartForm(
  /** @type {HTMLElement} */ slot,
  /** @type {any} */ album,
  /** @type {(made: any) => any} */ done
) {
  const [who, choices] = await Promise.all([
    photosApi.invitees().catch(() => ({ users: [], groups: [] })),
    photosApi.smartChoices().catch(() => ({})),
  ]);
  slot.innerHTML = String(smartFormHtml(who, choices, album));
  const form = /** @type {HTMLFormElement} */ (slot.querySelector('form'));
  /** @type {HTMLInputElement} */ (form.elements.namedItem('title')).focus();
  form.querySelector('[data-sa-cancel]')?.addEventListener('click', () => {
    slot.innerHTML = '';
  });
  const list = /** @type {HTMLElement} */ (form.querySelector('[data-sm-rules]'));
  form.addEventListener('change', (e) => {
    const kind = /** @type {HTMLSelectElement} */ (e.target);
    if (!kind.matches('[data-sm-kind]')) return;
    const host = kind.closest('[data-sm-rule]')?.querySelector('[data-sm-value]');
    if (host) host.innerHTML = String(valueHtml(kind.value, choices));
  });
  form.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.closest('[data-sm-add]')) {
      list.insertAdjacentHTML('beforeend', String(ruleHtml({ kind: 'date' }, choices)));
      /** @type {HTMLElement|null} */ (list.lastElementChild?.querySelector('[data-sm-kind]'))?.focus();
    } else if (el.closest('[data-sm-x]') && list.children.length > 1) {
      el.closest('[data-sm-rule]')?.remove();
      /** @type {HTMLElement|null} */ (form.querySelector('[data-sm-add]'))?.focus();
    }
  });
  let busy = false;
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (busy) return; // a second press while the first is on its way would make a second album
    busy = true;
    const go = /** @type {HTMLButtonElement|null} */ (form.querySelector('[type="submit"]'));
    if (go) go.disabled = true;
    try {
      const body = readSmartForm(form);
      done(album ? await photosApi.changeSmart(album.id, body) : await photosApi.newSmart(body));
    } catch (err) {
      const code = /** @type {any} */ (err)?.body?.error || /** @type {any} */ (err)?.error;
      showToast(
        code === 'smart_bad_rule'
          ? t('phsm.err_rule', 'Every rule needs a value Photos can search by.')
          : errorText(err),
        'error'
      );
    } finally {
      busy = false;
      if (go) go.disabled = false;
    }
  });
}
