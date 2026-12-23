// Photo rules (later-bursts, the PhotosSettings and PhotosSettingsPhone boards' Bursts and rules
// card): each person's own short list of "when … then …" rules for their new photos
// (backend/services/photo_rules.py). When a photo is a screenshot, is in a folder, came from a person's
// phone or shows a person, then add it to a shared album, mark it as a favourite or hide it from the
// Library. Each rule says how many photos it matched; none is made until the person makes one, and
// none ever deletes a photo. Words of its own (phrules); settings.js gives it the card's slot.
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showDangerConfirm, showToast } from '../../toast.js';

await loadTexts('phrules');

/** @typedef {{id: string, when: string, value: string, value_name?: string, then: string, target: string,
 *   target_name?: string, matched: number, note?: string}} Rule */
/** @typedef {{folders: {path: string, name: string}[], albums: {id: string, title: string}[],
 *   people: {person_id: number, name: string}[], users: {username: string, name: string}[], me: string}} Choices */

const chevron = raw(
  '<svg class="pa-set-chev" viewBox="0 0 24 24" width="14" height="14" stroke="currentColor" stroke-width="2.5" fill="none" aria-hidden="true" focusable="false"><path d="M6 9l6 6 6-6"/></svg>'
);
const icon = (/** @type {string} */ name) =>
  html`<svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;
const folderName = (/** @type {string} */ p) =>
  String(p || '')
    .split('/')
    .filter(Boolean)
    .pop() || p;

export const WHEN = () => [
  ['screenshot', t('phrules.w_screenshot', 'It is a screenshot')],
  ['folder', t('phrules.w_folder', 'It is in a folder')],
  ['phone', t('phrules.w_phone', 'It came from a phone')],
  ['person', t('phrules.w_person', 'It shows a person')],
];
export const THEN = () => [
  ['album', t('phrules.t_album', 'Add it to an album')],
  ['favourite', t('phrules.t_fav', 'Mark it as a favourite')],
  ['hide', t('phrules.t_hide', 'Hide it from the Library')],
];

/** "When it is in Trips → add it to Holiday": one rule in words. */
export function ruleText(/** @type {Rule} */ r, me = '') {
  const when =
    r.when === 'screenshot'
      ? t('phrules.l_screenshot', 'A screenshot')
      : r.when === 'folder'
        ? t('phrules.l_folder', 'In {folder}', { folder: folderName(r.value) })
        : r.when === 'phone'
          ? r.value === me
            ? t('phrules.l_my_phone', 'From my phone')
            : t('phrules.l_phone', 'From {name}’s phone', { name: r.value })
          : r.value_name
            ? t('phrules.l_person', 'Shows {name}', { name: r.value_name })
            : t('phrules.l_someone', 'Shows a person');
  const then =
    r.then === 'album'
      ? t('phrules.l_album', 'add to {album}', { album: r.target_name || t('phrules.gone_album', 'an album') })
      : r.then === 'favourite'
        ? t('phrules.l_fav', 'mark as favourite')
        : t('phrules.l_hide', 'hide from the Library');
  return `${when} → ${then}`;
}

/** What a rule's note says (an album gone, favourites full), or ''. */
export function noteText(/** @type {Rule} */ r) {
  if (r.note === 'album_gone') return t('phrules.n_album', 'Its album is not there any more, or you left it.');
  if (r.note === 'favourites_full')
    return t('phrules.n_full', 'Your favourites are full: it waits until there is room.');
  return '';
}

/** The list of rules (and the line when there is none). */
export function listHtml(/** @type {Rule[]} */ rules, me = '') {
  if (!rules.length)
    return html`<p class="pa-set-note pa-rules-none">${t('phrules.none', 'No rules yet. A rule acts on new photos only and never deletes one.')}</p>`;
  return html`<ul class="pa-rules" role="list">${rules.map((r) => {
    const note = noteText(r);
    const text = ruleText(r, me);
    return html`<li class="pa-set-row pa-rule"><span class="pa-set-what"><span class="pa-set-label">${text}</span>
      <span class="pa-set-note">${t('phrules.matched', '{n, plural, one {# photo matched} other {# photos matched}}', { n: r.matched })}</span>
      ${note ? html`<span class="pa-set-note pa-rule-warn">${note}</span>` : ''}</span>
      <button type="button" class="pa-icon-btn" data-rule-del="${r.id}" title="${t('phrules.delete', 'Delete rule')}" aria-label="${t('phrules.delete_one', 'Delete rule: {rule}', { rule: text })}">${icon('trash-2')}</button></li>`;
  })}</ul>`;
}

const pick = (
  /** @type {string} */ attr,
  /** @type {any} */ label,
  /** @type {[string, string][]} */ opts,
  value = ''
) =>
  html`<label class="pa-set-row is-pick"><span class="pa-set-what"><span class="pa-set-label">${label}</span></span>
    <span class="pa-set-pick"><select class="pa-set-select" ${raw(attr)}>${opts.map(
      ([v, words]) => html`<option value="${v}"${v === value ? raw(' selected') : ''}>${words}</option>`
    )}</select>${chevron}</span></label>`;

/** The choices one "when" needs: a folder, whose phone or which person; none for a screenshot. */
export function valueOptions(/** @type {string} */ when, /** @type {Choices} */ c) {
  if (when === 'folder') return c.folders.map((f) => /** @type {[string, string]} */ ([f.path, f.name]));
  if (when === 'phone')
    return [
      /** @type {[string, string]} */ ([c.me, t('phrules.me', 'Me')]),
      ...c.users.map((u) => /** @type {[string, string]} */ ([u.username, u.name || u.username])),
    ];
  if (when === 'person')
    return c.people.filter((p) => p.name).map((p) => /** @type {[string, string]} */ ([String(p.person_id), p.name]));
  return [];
}

/** The form for a new rule; `form` holds what is chosen so far. */
export function formHtml(
  /** @type {Choices} */ c,
  /** @type {{when: string, value: string, then: string, target: string}} */ f
) {
  const values = valueOptions(f.when, c);
  const valueLabel =
    f.when === 'folder'
      ? t('phrules.folder', 'Folder')
      : f.when === 'phone'
        ? t('phrules.whose', 'Whose phone')
        : t('phrules.person', 'Person');
  const empty =
    f.when === 'folder'
      ? t('phrules.no_folders', 'Photos reads no folder you can open yet.')
      : f.when === 'person'
        ? t('phrules.no_people', 'Name someone in People first.')
        : '';
  const albums = c.albums.map((a) => /** @type {[string, string]} */ ([a.id, a.title]));
  const ready = (f.when === 'screenshot' || values.length) && (f.then !== 'album' || albums.length);
  return html`<form class="pa-rule-form" data-rule-form>
    ${pick('data-rule-when', t('phrules.when', 'When a new photo…'), /** @type {any} */ (WHEN()), f.when)}
    ${f.when === 'screenshot' ? '' : values.length ? pick('data-rule-value', valueLabel, values, f.value) : html`<p class="pa-set-note">${empty}</p>`}
    ${pick('data-rule-then', t('phrules.then', 'Then'), /** @type {any} */ (THEN()), f.then)}
    ${
      f.then !== 'album'
        ? ''
        : albums.length
          ? pick('data-rule-target', t('phrules.album', 'Album'), albums, f.target)
          : html`<p class="pa-set-note">${t('phrules.no_albums', 'No shared albums yet. Make one in Shared albums first.')}</p>`
    }
    <div class="pa-rawask-btns">
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-rule-cancel>${t('common.cancel', 'Cancel')}</button>
      <button type="submit" class="btn-pill-toggle is-primary is-small"${ready ? '' : raw(' disabled')}>${t('phrules.save', 'Make rule')}</button>
    </div>
  </form>`;
}

/** Why a rule was refused, in the person's language. */
export function refusedText(/** @type {any} */ e) {
  const code = e?.body?.error || e?.error || '';
  if (code === 'rule_album') return t('phrules.e_album', 'Choose one of your shared albums.');
  if (code === 'rule_folder') return t('phrules.e_folder', 'Choose a folder you can open.');
  if (code === 'rule_too_many') return t('phrules.e_many', 'You can keep up to 20 rules. Delete one first.');
  if (code === 'rule_guest') return t('phrules.e_guest', "Guests can't make photo rules.");
  return e?.message || t('phrules.e_bad', 'This rule could not be made.');
}

/** Everything the form can offer, read once when it opens (what fails to load offers nothing). */
async function loadChoices() {
  const get = (/** @type {string} */ url) => api.get(url, { dedupe: false }).catch(() => null);
  const [ov, top, albums, people, invitees] = await Promise.all([
    get('/api/photos/overview'),
    get('/api/photos/folders?limit=1'),
    get('/api/photos/shared-albums'),
    get('/api/photos/people'),
    get('/api/photos/invitees'),
  ]);
  const tops = (top?.folders || []).map((/** @type {any} */ f) => ({ path: f.path, name: f.name }));
  const below = await Promise.all(
    tops
      .slice(0, 8)
      .map((/** @type {any} */ f) => get(`/api/photos/folders?path=${encodeURIComponent(f.path)}&limit=1`))
  );
  const folders = [...tops];
  below.forEach((b, i) => {
    for (const f of b?.folders || []) folders.push({ path: f.path, name: `${tops[i].name} › ${f.name}` });
  });
  return /** @type {Choices} */ ({
    me: String(ov?.me || ''),
    folders,
    albums: (albums?.albums || []).map((/** @type {any} */ a) => ({ id: a.id, title: a.title })),
    people: people?.people || [],
    users: invitees?.users || [],
  });
}

/** Fills the card's slot with the person's rules and Add a rule; draws itself again after each change. */
export async function fillRules(/** @type {HTMLElement} */ slot) {
  /** @type {Rule[]} */ let rules = [];
  /** @type {Choices|null} */ let choices = null;
  /** @type {{when: string, value: string, then: string, target: string}|null} */ let form = null;
  let me = ''; // the person's own name: their own phone's rule reads 'From my phone'
  try {
    const got = await api.get('/api/photos/rules', { dedupe: false });
    rules = got.rules || [];
    me = String(got.me || '');
  } catch (e) {
    slot.innerHTML = String(html`<p class="pa-set-note" role="alert">${/** @type {any} */ (e)?.message || ''}</p>`);
    return;
  }
  const draw = (/** @type {string} */ focus = '') => {
    if (!slot.isConnected) return;
    slot.innerHTML = String(html`${listHtml(rules, me)}
      ${form && choices ? formHtml(choices, form) : html`<div class="pa-set-line"><button type="button" class="pa-set-link is-go" data-rule-add>${icon('plus')}<span>${t('phrules.add', 'Add a rule')}</span></button></div>`}`);
    bind();
    if (focus) /** @type {HTMLElement|null} */ (slot.querySelector(focus))?.focus();
  };
  const firstValue = (/** @type {string} */ when) => valueOptions(when, /** @type {Choices} */ (choices))[0]?.[0] || '';
  const bind = () => {
    slot.querySelectorAll('[data-rule-del]').forEach((b) =>
      b.addEventListener('click', () => {
        const id = /** @type {HTMLElement} */ (b).dataset.ruleDel || '';
        const r = rules.find((x) => x.id === id);
        showDangerConfirm(
          t('phrules.del_title', 'Delete this rule?'),
          r?.then === 'hide'
            ? t('phrules.del_hide', 'The photos it hid show in the Library again. No photo is deleted.')
            : t('phrules.del_text', 'Photos it already changed stay as they are.'),
          async () => {
            try {
              rules = (await api.delete(`/api/photos/rules/${encodeURIComponent(id)}`)).rules || [];
            } catch (e) {
              showToast(refusedText(e), 'error');
            }
            draw('[data-rule-add]');
          }
        );
      })
    );
    slot.querySelector('[data-rule-add]')?.addEventListener('click', async () => {
      choices ||= await loadChoices();
      form = { when: 'screenshot', value: '', then: 'hide', target: choices.albums[0]?.id || '' };
      draw('[data-rule-when]');
    });
    const f = /** @type {HTMLFormElement|null} */ (slot.querySelector('[data-rule-form]'));
    if (!f || !form) return;
    const now = /** @type {NonNullable<typeof form>} */ (form);
    f.querySelector('[data-rule-when]')?.addEventListener('change', (e) => {
      now.when = /** @type {HTMLSelectElement} */ (e.target).value;
      now.value = firstValue(now.when);
      draw('[data-rule-when]');
    });
    f.querySelector('[data-rule-then]')?.addEventListener('change', (e) => {
      now.then = /** @type {HTMLSelectElement} */ (e.target).value;
      draw('[data-rule-then]');
    });
    f.querySelector('[data-rule-value]')?.addEventListener('change', (e) => {
      now.value = /** @type {HTMLSelectElement} */ (e.target).value;
    });
    f.querySelector('[data-rule-target]')?.addEventListener('change', (e) => {
      now.target = /** @type {HTMLSelectElement} */ (e.target).value;
    });
    f.querySelector('[data-rule-cancel]')?.addEventListener('click', () => {
      form = null;
      draw('[data-rule-add]');
    });
    f.addEventListener('submit', async (e) => {
      e.preventDefault();
      const body = { ...now, value: now.value || firstValue(now.when), target: now.then === 'album' ? now.target : '' };
      try {
        rules = (await api.post('/api/photos/rules', body)).rules || [];
        form = null;
        showToast(t('phrules.made', 'Rule made. It acts on new photos from now on.'), 'success');
        draw('[data-rule-add]');
      } catch (err) {
        showToast(refusedText(err), 'error');
      }
    });
  };
  draw();
}
