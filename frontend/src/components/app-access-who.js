/**
 * "Who can open it" for a public link (per-app access): only administrators, everyone with a
 * Kiboto account, or administrators and the people and groups picked here. Administrators can
 * always open it. The people and groups come with the access answer, for someone who may read the
 * people list; the server checks every pick again.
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

/** The sentence under a public link. */
export function whoLine(who) {
  if (who.mode === 'everyone')
    return t('appaccess.who_line_everyone', 'Who can open it: everyone with a Kiboto account, after signing in.');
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

function pickedHtml(choices, picked) {
  if (!picked.size)
    return html`<p class="aa-help">${t('appaccess.picked_none', 'Nobody picked yet: only administrators can open it.')}</p>`;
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

/** The fieldset; shown only while "Public link" is chosen. */
export function whoFieldHtml(view, visible) {
  const who = whoOf(view);
  const opt = (value, text) =>
    html`<label class="aa-who-opt"
      ><input type="radio" name="aa-who" value="${value}" ${who.mode === value ? 'checked' : ''} /> ${text}</label
    >`;
  return html`<fieldset class="aa-who" ${visible ? '' : 'hidden'}>
    <legend>${t('appaccess.who', 'Who can open it after signing in')}</legend>
    ${opt('admins', t('appaccess.who_admins', 'Only administrators'))}
    ${opt('everyone', t('appaccess.who_everyone', 'Everyone with a Kiboto account'))}
    ${opt('some', t('appaccess.who_some', 'Administrators and the people or groups I pick'))}
    <div class="aa-pick" data-aa-pick ${who.mode === 'some' ? '' : 'hidden'}>
      <p class="aa-help">${t('appaccess.admins_always', 'Administrators can always open it.')}</p>
      <div data-aa-picked></div>
      ${
        view.people
          ? html`<input
              type="search"
              class="aa-pick-search"
              data-aa-search
              autocomplete="off"
              aria-label="${t('appaccess.pick_search', 'Find a person or group')}"
              data-i18n-aria-label="appaccess.pick_search"
              placeholder="${t('appaccess.pick_search', 'Find a person or group')}"
            />
            <div data-aa-results></div>`
          : html`<p class="aa-help">
            ${t('appaccess.no_list', "You can't see the list of people here. Ask someone who manages people.")}
          </p>`
      }
    </div>
  </fieldset>`;
}

/**
 * Wires the fieldset inside `root`; returns a function that reads the choice as the server wants it.
 * @param {ParentNode} root
 * @param {any} view
 */
export function wireWho(root, view) {
  const who = whoOf(view);
  const choices = choicesOf(view);
  const picked = new Set([...who.people.map((id) => `p:${id}`), ...who.groups.map((g) => `g:${g}`)]);
  const q = (sel) => /** @type {any} */ (root.querySelector(sel));
  const search = q('[data-aa-search]');
  const redraw = () => {
    q('[data-aa-picked]').innerHTML = pickedHtml(choices, picked);
    if (q('[data-aa-results]')) q('[data-aa-results]').innerHTML = resultsHtml(choices, picked, search?.value);
  };
  root.querySelectorAll('input[name="aa-who"]').forEach((r) =>
    r.addEventListener('change', () => {
      q('[data-aa-pick]').hidden = /** @type {HTMLInputElement} */ (r).value !== 'some';
    })
  );
  search?.addEventListener('input', redraw);
  q('.aa-who')?.addEventListener('click', (e) => {
    const target = /** @type {Element} */ (e.target);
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
    const mode = q('input[name="aa-who"]:checked')?.value || who.mode;
    if (mode !== 'some') return { mode, people: [], groups: [] };
    const keys = [...picked];
    return {
      mode,
      people: keys.filter((k) => k.startsWith('p:')).map((k) => k.slice(2)),
      groups: keys.filter((k) => k.startsWith('g:')).map((k) => k.slice(2)),
    };
  };
}
