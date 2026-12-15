/**
 * "Who can open it" (per-app access, ADR 0010): only administrators, everyone with a Kiboto
 * account, or administrators and the people and groups picked here. Through a public link, kids
 * and guests get in only when picked by name (app_access.may_open): "everyone" is adults there. They see the app in their own
 * Apps and get past Kiboto's sign-in in front of it. "Who can look after it" (kind "team") is the
 * same picker without "everyone": those people may also restart it, read its logs and update it.
 * Administrators can always do both. The people and groups come with the access answer, for
 * someone who may read the people list; the server checks every pick again.
 */
import { html } from '../html.js';
import { t } from '../i18n.js';

const MAX_SHOWN = 8;

/** who as the server keeps it, from an old plain string too. */
export function whoOf(view) {
  const w = view?.who;
  if (typeof w === 'string') return { mode: w, people: [], groups: [] };
  return { mode: w?.mode || 'admins', people: [...(w?.people || [])], groups: [...(w?.groups || [])] };
}

/** Who may look after it, as the server keeps it ({people, groups}), in the picker's shape. */
export function teamOf(view) {
  const people = [...(view?.look_after?.people || [])];
  const groups = [...(view?.look_after?.groups || [])];
  return { mode: people.length || groups.length ? 'some' : 'admins', people, groups };
}

/** The sentence under a public link. */
export function whoLine(who) {
  if (who.mode === 'everyone')
    return t(
      'appaccess.who_line_everyone',
      'Who can open it: everyone with a Kiboto account except kids and guests, after signing in.'
    );
  if (who.mode === 'some')
    return t(
      'appaccess.who_line_some',
      'Who can open it: administrators and {count, plural, one {# person or group} other {# people and groups}} you picked, after signing in.',
      { count: who.people.length + who.groups.length }
    );
  return t('appaccess.who_line_admins', 'Who can open it: administrators, after signing in.');
}

const groupLabel = (g) =>
  t('appaccess.group_label', '{name} (group, {n, plural, one {# person} other {# people}})', {
    name: g.name,
    n: g.members || 0,
  });

/** What can be picked: people who are not administrators, and groups. Keys "p:<id>" and "g:<name>". */
export function choicesOf(view) {
  const people = (view.people || [])
    .filter((p) => !p.admin)
    .map((p) => ({ key: `p:${p.id}`, label: p.name || p.username, find: `${p.name} ${p.username}` }));
  const groups = (view.groups || []).map((g) => ({ key: `g:${g.id}`, label: groupLabel(g), find: g.name }));
  return [...people, ...groups];
}

/** The matches for a search, not yet picked, at most MAX_SHOWN. */
export function matches(choices, picked, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return choices.filter((c) => !picked.has(c.key) && (!q || c.find.toLowerCase().includes(q))).slice(0, MAX_SHOWN);
}

function pickedHtml(choices, picked, kind = 'who') {
  if (!picked.size)
    return html`<p class="aa-help">
      ${
        kind === 'team'
          ? t('appaccess.team_none', 'Nobody picked yet: only administrators can look after it.')
          : t('appaccess.picked_none', 'Nobody picked yet: only administrators can open it.')
      }
    </p>`;
  const label = (key) => choices.find((c) => c.key === key)?.label || key.slice(2);
  return html`<ul class="aa-chips" role="list">
    ${[...picked].map(
      (key) =>
        html`<li class="aa-chip">
          <span>${label(key)}</span
          ><button
            type="button"
            class="aa-chip-x"
            data-aa-drop="${key}"
            aria-label="${t('appaccess.pick_remove', 'Remove {name}', { name: label(key) })}"
          >
            ×
          </button>
        </li>`
    )}
  </ul>`;
}

function resultsHtml(choices, picked, query) {
  const found = matches(choices, picked, query);
  if (!found.length) return html`<p class="aa-help">${t('appaccess.pick_none', 'Nobody matches.')}</p>`;
  return html`<ul class="aa-pick-list" role="list">
    ${found.map(
      (c) => html`<li><button type="button" class="aa-pick-add" data-aa-add="${c.key}">${c.label}</button></li>`
    )}
  </ul>`;
}

/** The legend and the line under the choices, by kind; `use`: the newer dialog, where the list also
 *  decides who sees the app in their own Apps. Looking after it is worded in the row above its list. */
function headText(kind, use) {
  if (kind === 'team') return [t('appaccess.team', 'Who can look after it'), ''];
  if (use)
    return [
      t('appaccess.who_use', 'Who can open it'),
      t('appaccess.who_note', 'They see it in their own Apps. Administrators always can.'),
    ];
  return [t('appaccess.who', 'Who can open it after signing in'), ''];
}

/**
 * The fieldset; `visible` false hides it. kind "who" (who can open it) or "team" (who can look
 * after it); `use`: the server knows who sees the app in their Apps (ADR 0010). The picked ones
 * show as chips; "+ Person or group" opens the search (board AppsAddOwn).
 */
export function whoFieldHtml(view, visible, kind = 'who', use = false) {
  const who = kind === 'team' ? teamOf(view) : whoOf(view);
  const name = kind === 'team' ? 'aa-team' : 'aa-who';
  const [legend, note] = headText(kind, use);
  const opt = (value, text) =>
    html`<label class="aa-who-opt"
      ><input type="radio" name="${name}" value="${value}" ${who.mode === value ? 'checked' : ''} /> ${text}</label
    >`;
  return html`<fieldset class="aa-who" data-aa-kind="${kind}" ${visible ? '' : 'hidden'}>
    <legend class="${kind === 'team' ? 'aa-sr' : ''}">${legend}</legend>
    ${opt('admins', t('appaccess.who_admins', 'Only administrators'))}
    ${kind === 'team' ? '' : opt('everyone', t('appaccess.who_everyone', 'Everyone with a Kiboto account (through a public link: adults only)'))}
    ${opt('some', t('appaccess.who_some', 'Administrators and people I pick'))}
    <div class="aa-pick" data-aa-pick ${who.mode === 'some' ? '' : 'hidden'}>
      ${
        kind === 'team'
          ? html`<p class="aa-help">${t('appaccess.team_admins', 'Administrators can always look after it.')}</p>`
          : use
            ? ''
            : html`<p class="aa-help">${t('appaccess.admins_always', 'Administrators can always open it.')}</p>`
      }
      ${
        kind === 'team'
          ? ''
          : html`<p class="aa-help" data-aa-outside>
            ${t(
              'appaccess.pick_outside',
              'Through a public link, kids and guests get in only when you pick them by name, not through a group.'
            )}
          </p>`
      }
      <div data-aa-picked></div>
      ${
        view.people
          ? html`<button type="button" class="aa-pick-add aa-pick-more" data-aa-more>${t('appaccess.pick_more', '+ Person or group')}</button>
            <div class="aa-find" data-aa-find hidden>
              <input
                type="search"
                class="aa-pick-search"
                data-aa-search
                autocomplete="off"
                aria-label="${t('appaccess.pick_search', 'Find a person or group')}"
                data-i18n-aria-label="appaccess.pick_search"
                placeholder="${t('appaccess.pick_search', 'Find a person or group')}"
              />
              <div data-aa-results></div>
            </div>`
          : html`<p class="aa-help">
            ${t('appaccess.no_list', "You can't see the list of people here. Ask someone who manages people.")}
          </p>`
      }
    </div>
    ${note ? html`<p class="aa-help aa-who-line">${note}</p>` : ''}
  </fieldset>`;
}

/**
 * Wires the fieldset of that kind inside `root`; returns a function that reads the choice as the
 * server wants it: who {mode, people, groups}, or for "team" {people, groups}.
 * @param {ParentNode} root
 * @param {any} view
 * @param {'who' | 'team'} [kind]
 */
export function wireWho(root, view, kind = 'who') {
  const box = root.querySelector(`.aa-who[data-aa-kind="${kind}"]`) || root.querySelector('.aa-who');
  const scope = /** @type {ParentNode} */ (box || root);
  const who = kind === 'team' ? teamOf(view) : whoOf(view);
  const name = kind === 'team' ? 'aa-team' : 'aa-who';
  const choices = choicesOf(view);
  const picked = new Set([...who.people.map((id) => `p:${id}`), ...who.groups.map((g) => `g:${g}`)]);
  const q = (sel) => /** @type {any} */ (scope.querySelector(sel));
  const search = q('[data-aa-search]');
  const redraw = () => {
    q('[data-aa-picked]').innerHTML = pickedHtml(choices, picked, kind);
    if (q('[data-aa-results]')) q('[data-aa-results]').innerHTML = resultsHtml(choices, picked, search?.value);
  };
  scope.querySelectorAll(`input[name="${name}"]`).forEach((r) =>
    r.addEventListener('change', () => {
      q('[data-aa-pick]').hidden = /** @type {HTMLInputElement} */ (r).value !== 'some';
    })
  );
  search?.addEventListener('input', redraw);
  box?.addEventListener('click', (e) => {
    const target = /** @type {Element} */ (e.target);
    if (target.closest('[data-aa-more]')) {
      q('[data-aa-more]').hidden = true;
      q('[data-aa-find]').hidden = false;
      return search?.focus();
    }
    const add = target.closest('[data-aa-add]');
    const drop = target.closest('[data-aa-drop]');
    if (add) picked.add(add.getAttribute('data-aa-add') || '');
    else if (drop) picked.delete(drop.getAttribute('data-aa-drop') || '');
    else return;
    redraw();
    (add ? search : q('[data-aa-search]'))?.focus();
  });
  redraw();
  return () => {
    const mode = q(`input[name="${name}"]:checked`)?.value || who.mode;
    const keys = mode === 'some' ? [...picked] : [];
    const people = keys.filter((k) => k.startsWith('p:')).map((k) => k.slice(2));
    const groups = keys.filter((k) => k.startsWith('g:')).map((k) => k.slice(2));
    return kind === 'team' ? { people, groups } : { mode, people, groups };
  };
}
