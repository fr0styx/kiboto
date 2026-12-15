// People in the Photos app: faces grouped by person on the NAS, off until an administrator turns it
// on. Names are the household's (one name per person for everyone); photos in kids' private
// folders are left out unless an administrator allows it per kid. "Forget every face" deletes
// every face and name and turns People off; the downloaded face model has one way out of its
// own, its Delete button
// (face-model.js), so there are never two ways to delete it.
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast, showDangerConfirm } from '../../toast.js';
import { coverUrl, photosApi, errorText } from './api.js';
import { askToDownload, bindModel, followDownload, modelHtml, startDownload } from './face-model.js';
import { emptyHtml } from './grid.js';

/**
 * How a face fills a round picture: background size and position from its box (fractions).
 * @param {number[]|null|undefined} box left, top, width, height
 */
export function faceFit(box) {
  if (!Array.isArray(box) || box.length !== 4) return { size: 'cover', pos: '50% 50%' };
  const [x, y, w, h] = box.map(Number);
  const zoom = Math.max(1, Math.min(8, 1 / (Math.max(w, h, 0.01) * 1.6)));
  const at = (/** @type {number} */ c) =>
    zoom <= 1 ? 50 : Math.round(Math.min(1, Math.max(0, (c * zoom - 0.5) / (zoom - 1))) * 100);
  return { size: `${Math.round(zoom * 100)}%`, pos: `${at(x + w / 2)}% ${at(y + h / 2)}%` };
}

/** The people as cards: a face, the name (or "Name this person"), how many photos. A person this
 *  person hid (hidden_by_me, shown only after "Show hidden people") says so and has "Show again". */
export function peopleHtml(/** @type {any[]} */ people, canName = true, allHidden = false) {
  if (!people.length)
    return emptyHtml(
      allHidden
        ? t('photos.people_all_hidden', 'Everyone found is hidden from your People.')
        : t('photos.people_none', 'No people yet. Faces are grouped as photos are read.')
    );
  return html`<ul class="pa-people" role="list">
    ${people.map(
      (p) => html`<li class="pa-person${p.hidden_by_me ? ' is-hidden-by-me' : ''}">
        <button type="button" class="pa-person-open" data-pid="${p.person_id}">
          <span class="pa-face" data-face="${p.cover?.file_id || ''}" aria-hidden="true"></span>
          <span class="pa-person-name">${p.name || t('photos.unnamed', 'Unnamed')}</span>
          <span class="pa-person-count">${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: p.count })}</span>
          ${p.hidden_by_me ? html`<span class="pa-person-count">${t('photos.hidden_mark', 'Hidden from your People')}</span>` : ''}
        </button>
        ${
          p.hidden_by_me
            ? html`<button type="button" class="btn-pill-toggle is-small" data-unhide-pid="${p.person_id}">${t('photos.unhide', 'Show again')}</button>`
            : ''
        }
        ${
          canName
            ? html`<button type="button" class="btn-pill-toggle is-ghost is-small" data-name-pid="${p.person_id}">
              ${p.name ? t('photos.rename', 'Rename') : t('photos.name_person', 'Add a name')}
            </button>`
            : ''
        }
      </li>`
    )}
  </ul>`;
}

/** The people People shows: without the ones this person hid, unless they asked to see them. */
export function shownPeople(/** @type {any[]} */ people, showHidden = false) {
  return showHidden ? people : people.filter((p) => !p.hidden_by_me);
}

/** The switch over People when this person hid someone: show them, or leave them out again. */
export function hiddenSwitchHtml(/** @type {number} */ n, showHidden = false) {
  if (!n) return '';
  return html`<button type="button" class="btn-pill-toggle is-ghost is-small" data-people-hidden aria-pressed="${String(showHidden)}">
    ${showHidden ? t('photos.leave_hidden', 'Leave hidden people out') : t('photos.show_hidden', 'Show hidden people: {n}', { n })}
  </button>`;
}

/** "Show again": the person leaves this person's hidden list (the rest of the list stays). */
async function unhide(/** @type {any} */ ctx, /** @type {number} */ pid, /** @type {any[]} */ people) {
  try {
    // the whole list as saved; when it can't be read, the people hidden here are the list
    const now = (await photosApi.settings().catch(() => null))?.me?.hidden_people;
    const list = Array.isArray(now) ? now : people.filter((p) => p.hidden_by_me).map((p) => p.person_id);
    const res = await photosApi.setMine({ hidden_people: list.filter((/** @type {number} */ id) => id !== pid) });
    if (res?.me) ctx.applyPrefs?.(res.me);
  } catch (err) {
    showToast(errorText(err), 'error');
  }
}

/** @type {IntersectionObserver | null} */
let _faceWatch = null;

/**
 * Puts each face's small picture in its circle, zoomed to the face. A circle gets its picture when it
 * comes near the screen (A11-PERF-10): a background picture is never loaded lazily by the browser, and
 * People at its 500-people cap fetched every face at once.
 */
export function paintFaces(/** @type {HTMLElement} */ root, /** @type {any[]} */ people) {
  const byId = new Map(people.map((p) => [String(p.cover?.file_id || ''), p]));
  const paint = (/** @type {HTMLElement} */ el) => {
    const id = el.dataset.face || '';
    const p = byId.get(id);
    if (!id || !p) return;
    const fit = faceFit(p.cover?.box);
    const s = el.style;
    // the box in the address: a face box turned with its photo brings the upright picture, not a cached one
    s.setProperty('background-image', `url("${coverUrl(id, (p.cover?.box || []).join(','))}")`);
    s.setProperty('background-size', fit.size);
    s.setProperty('background-position', fit.pos);
  };
  _faceWatch?.disconnect();
  _faceWatch = null;
  const faces = /** @type {HTMLElement[]} */ ([...root.querySelectorAll('.pa-face[data-face]')]);
  if (typeof IntersectionObserver === 'undefined') {
    faces.forEach(paint);
    return;
  }
  const watch = new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        watch.unobserve(e.target);
        paint(/** @type {HTMLElement} */ (e.target));
      }
    },
    { rootMargin: '600px 0px' } // a screen or so ahead, so a face is there by the time it scrolls in
  );
  _faceWatch = watch;
  faces.forEach((el) => watch.observe(el));
}

/** The administrators' part: the switch, the face model, the kids allowed, what was found, Forget. */
export function settingsHtml(/** @type {any} */ st) {
  const kids = st.kids || [];
  const allowed = new Set(st.kids_allowed || []);
  const check = (/** @type {boolean} */ on) => raw(on ? ' checked' : '');
  return html`<details class="pa-faces-admin"${raw(st.enabled ? '' : ' open')}>
    <summary>${t('photos.faces_admin', 'People in photos: settings for administrators')}</summary>
    <div class="pa-admin-body">
      <label class="kb-toggle pa-switch"><input type="checkbox" role="switch" data-faces-on${check(st.enabled)} />
        <span>${t('photos.faces_switch', 'Group faces by person, on this NAS only')}</span></label>
      <p class="pa-note">
        ${t(
          'photos.faces_how',
          'Faces are read on this NAS from the small pictures Kib keeps, so no drive wakes and nothing is sent anywhere. It is off until you turn it on.'
        )}
      </p>
      ${modelHtml(st)}
      ${
        kids.length
          ? html`<fieldset class="pa-kids">
            <legend>${t('photos.faces_kids', "Photos in kids' private folders are left out. Allow them for:")}</legend>
            ${kids.map(
              (/** @type {string} */ k) =>
                html`<label class="kb-toggle"><input type="checkbox" data-faces-kid="${k}"${check(allowed.has(k))} /> <span>${k}</span></label>`
            )}
          </fieldset>`
          : ''
      }
      <p class="pa-note">
        ${t('photos.faces_found', 'Photos read: {photos}, faces: {faces}, people: {people}.', {
          photos: st.scanned || 0,
          faces: st.faces || 0,
          people: st.people || 0,
        })}
      </p>
      <div class="pa-actions">
        <button type="button" class="btn-pill-toggle is-danger is-small" data-faces-forget>
          ${t('photos.faces_forget', 'Forget every face and turn People off')}
        </button>
      </div>
    </div>
  </details>`;
}

/** The line over People: off, on without a face model, or working. An administrator, who has the
 *  switch and the download right below, is not told to ask an administrator. */
export function stateText(/** @type {any} */ st, admin = false) {
  if (!st?.enabled)
    return admin
      ? t('photos.faces_off_admin', 'People in photos is off. You can turn it on below.')
      : t('photos.faces_off', 'People in photos is off. An administrator can turn it on.');
  if (!st.model && admin && st.fetch?.state === 'failed')
    return t(
      'photos.faces_model_failed_admin',
      'People in photos is on, but the face model is not working, so no faces are found. What went wrong is shown below.'
    );
  if (!st.model)
    return admin
      ? t(
          'photos.faces_no_model_admin',
          'People in photos is on, but the face model is not on this NAS yet, so no faces are found. Download it below to start grouping.'
        )
      : t(
          'photos.faces_no_model',
          'People in photos is on, but the face model is not on this NAS yet, so no faces are found. Grouping starts once an administrator downloads it.'
        );
  return st.running ? t('photos.faces_running', 'Reading faces in photos…') : '';
}

/**
 * The household's face switch (People's settings and Photo settings › Faces): off, or on with the
 * face model on this NAS, saves at once; on without the model first asks to download it once.
 * @param {HTMLInputElement} input @param {any} fetch the face model's state (faces' `fetch`)
 * @param {(body: any) => any} save @param {() => any} again draws the part again when done
 */
export function switchFaces(input, fetch, save, again) {
  if (!input.checked || !['absent', 'failed'].includes(fetch?.state)) return save({ enabled: input.checked });
  return askToDownload(
    fetch,
    async () => {
      await photosApi.setFaces({ enabled: true }).catch((/** @type {any} */ err) => showToast(errorText(err), 'error'));
      await startDownload();
      again();
    },
    () => {
      input.checked = false;
    }
  );
}

function bindSettings(/** @type {HTMLElement} */ box, /** @type {any} */ ctx, /** @type {() => any} */ again) {
  const save = async (/** @type {any} */ body) => {
    try {
      await photosApi.setFaces(body);
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    again();
  };
  box
    .querySelector('[data-faces-on]')
    ?.addEventListener('change', (e) =>
      switchFaces(/** @type {HTMLInputElement} */ (e.target), ctx.faces?.fetch, save, again)
    );
  box.querySelectorAll('[data-faces-kid]').forEach((el) =>
    el.addEventListener('change', () => {
      const kids = [...box.querySelectorAll('[data-faces-kid]')]
        .filter((c) => /** @type {HTMLInputElement} */ (c).checked)
        .map((c) => /** @type {HTMLElement} */ (c).dataset.facesKid);
      save({ kids_allowed: kids });
    })
  );
  box.querySelector('[data-faces-forget]')?.addEventListener('click', () =>
    showDangerConfirm(
      t('photos.faces_forget_title', 'Forget every face?'),
      t(
        'photos.faces_forget_text',
        'Every face, person and name found in photos is deleted and People in photos is turned off. Your photos stay as they are, and so does the face model: delete it above if you want it gone.'
      ),
      async () => {
        try {
          await photosApi.forgetFaces();
          showToast(t('photos.faces_forgotten', 'Every face and name is forgotten.'), 'success');
        } catch (err) {
          showToast(errorText(err), 'error');
        }
        again();
      }
    )
  );
}

/** The name form's birthday: a full date the date field shows ("" for none, or a day kept without
 *  its year, which the field can't show and Save then leaves as it is). */
export const birthdayValue = (/** @type {any} */ who) =>
  String(who?.birthday || '').length === 10 ? who.birthday : '';

async function namePerson(
  /** @type {() => any} */ again,
  /** @type {number} */ pid,
  /** @type {HTMLElement} */ btn,
  /** @type {any} */ who = null
) {
  const li = btn.closest('.pa-person');
  if (!li || li.querySelector('form')) return;
  const day = birthdayValue(who);
  li.insertAdjacentHTML(
    'beforeend',
    html`<form class="pa-name-form">
      <input type="text" maxlength="60" class="pa-input" data-i18n-aria-label="photos.name_label" aria-label="${t('photos.name_label', 'Name for everyone on this NAS')}"
        placeholder="${t('photos.name_label', 'Name for everyone on this NAS')}" value="${who?.name || ''}" />
      <label class="pa-bday"><span>${t('phm.birthday_label', 'Birthday, for memories (optional)')}</span>
        <input type="date" class="pa-input" data-bday value="${day}" /></label>
      <button type="submit" class="btn-pill-toggle is-primary is-small">${t('photos.save', 'Save')}</button>
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-name-cancel>${t('photos.cancel', 'Cancel')}</button>
    </form>`
  );
  const box = li.closest('ul')?.parentElement;
  const form = /** @type {HTMLFormElement} */ (li.querySelector('form'));
  const input = /** @type {HTMLInputElement} */ (form.querySelector('input'));
  const close = () => {
    form.remove();
    btn.focus();
  };
  input.focus();
  form.querySelector('[data-name-cancel]')?.addEventListener('click', close);
  form.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation(); // the window stays open
    close();
  });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    let keep = pid;
    const bday = /** @type {HTMLInputElement} */ (form.querySelector('[data-bday]')).value;
    try {
      // the birthday only when it changed: a day kept without its year stays as it is
      const res = await photosApi.setPerson(pid, { name: input.value, ...(bday !== day ? { birthday: bday } : {}) });
      if (res?.merged) showToast(t('photos.merged', 'Put together with {name}.', { name: res.name }), 'success');
      keep = Number(res?.person_id) || pid;
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    await again();
    // focus stays with the person just named, not on the page
    /** @type {HTMLElement|null|undefined} */ (box?.querySelector(`[data-pid="${keep}"]`))?.focus();
  });
}

// While faces are being read, the line and the people refresh now and then, for a while at most
export const RUN_MS = 15000;
export const RUN_ROUNDS = 40;
let runTimer = 0;
let runRounds = 0;

function followRun(/** @type {HTMLElement} */ box, /** @type {any} */ st, /** @type {() => any} */ again) {
  clearTimeout(runTimer);
  if (!st?.running) {
    runRounds = 0;
    return;
  }
  if (runRounds >= RUN_ROUNDS) return;
  runRounds += 1;
  runTimer = window.setTimeout(() => {
    if (!box.isConnected) return;
    // a name being typed or the settings opened are not drawn over: look again later
    if (box.querySelector('.pa-name-form, details[open]')) followRun(box, st, again);
    else again();
  }, RUN_MS);
}

/** Draws People into ctx.main. */
export async function renderPeople(/** @type {any} */ ctx) {
  const my = ctx.turn?.();
  const current = () => !ctx.isCurrent || ctx.isCurrent(my);
  // a redraw after a change made here, unless another view was picked meanwhile
  const again = () => (current() ? renderPeople(ctx) : null);
  const box = /** @type {HTMLElement} */ (ctx.main);
  box.innerHTML = html`<p class="pa-note">${t('photos.loading', 'Reading…')}</p>`;
  let st;
  try {
    st = await photosApi.faces();
  } catch (err) {
    // the NAS did not answer: say so, never "off"
    if (current()) box.innerHTML = html`<p class="pa-note" role="alert">${errorText(err)}</p>`;
    return null;
  }
  const admin = Boolean(ctx.overview?.is_admin);
  const line = stateText(st, admin);
  let people = [];
  if (st.enabled) people = (await photosApi.people().catch(() => ({ people: [] }))).people || [];
  if (!current()) return null; // another view was picked while these loaded
  const hiddenCount = people.filter((p) => p.hidden_by_me).length;
  const shown = shownPeople(people, Boolean(ctx.showHidden));
  box.innerHTML = html`<div class="pa-head"><h2 class="pa-title">${t('photos.nav_people', 'People')}</h2>
      ${st.enabled ? hiddenSwitchHtml(hiddenCount, Boolean(ctx.showHidden)) : ''}</div>
    ${line ? html`<p class="pa-note" role="status">${line}</p>` : ''}
    ${st.enabled ? peopleHtml(shown, ctx.overview?.can_name !== false, hiddenCount > 0) : ''}
    ${admin ? settingsHtml(st) : ''}`;
  paintFaces(box, shown);
  ctx.faces = st;
  box.querySelector('[data-people-hidden]')?.addEventListener('click', () => {
    ctx.showHidden = !ctx.showHidden;
    again();
  });
  box.querySelectorAll('[data-unhide-pid]').forEach((el) =>
    el.addEventListener('click', async () => {
      await unhide(ctx, Number(/** @type {HTMLElement} */ (el).dataset.unhidePid), people);
      await again();
    })
  );
  if (admin) {
    bindSettings(box, ctx, again);
    bindModel(box, again);
    followDownload(box, st, again);
  }
  followRun(box, st, again);
  box.querySelectorAll('[data-pid]').forEach((el) =>
    el.addEventListener('click', () => {
      const pid = Number(/** @type {HTMLElement} */ (el).dataset.pid);
      const who = people.find((p) => p.person_id === pid);
      ctx.showList(who?.name || t('photos.unnamed', 'Unnamed'), (/** @type {number} */ o) => photosApi.person(pid, o), {
        back: 'people',
      });
    })
  );
  box.querySelectorAll('[data-name-pid]').forEach((el) =>
    el.addEventListener('click', () =>
      namePerson(
        again,
        Number(/** @type {HTMLElement} */ (el).dataset.namePid),
        /** @type {HTMLElement} */ (el),
        people.find((p) => p.person_id === Number(/** @type {HTMLElement} */ (el).dataset.namePid))
      )
    )
  );
  return { st, people: shown };
}
