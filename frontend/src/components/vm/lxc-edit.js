/**
 * A light machine's settings window (lxcset-1), laid out as a machine's settings: the sections in a
 * side list (a picker on phones) and one section beside it. Opened from a light machine's menu, and by
 * a double-click (or Enter) on one that is off (lxc-cards.js). Saving sends only what changed; turning
 * Privileged on or giving a device asks the administrator's password (the server answers 409 until
 * it has it). The sections are drawn by lxc-edit-parts.js; its words are a part of their own ("lxcset").
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
// the machines' helpers come through the Machines window's first module, so that their words stay in its part
import { bindBridgeLink, bridgeNoteHtml, openVmDialog } from '../vm-manager.js';
import { bindRanges, bindShares, memoryOf } from './lxc-new.js';
import { refusalWords } from './lxc-form.js';
import {
  changeList,
  changesOf,
  headLine,
  navHtml,
  netChoices,
  risky,
  sectionHtml,
  settingsProblem,
  settingsState,
  takeField,
} from './lxc-edit-parts.js';

// this module's words, before anything of it draws (frontend/scripts/locale-parts.mjs "lxcset")
await loadTexts('lxcset');

/** The footer's line: when the saved settings are used. */
export function whenWords(ct) {
  return ct?.state === 'running'
    ? t('lxcs.when_running', 'Changes apply the next time it starts. A disk’s size and a new disk change at once.')
    : t('lxcs.when_off', 'Saved settings are used when it starts. A disk’s size and a new disk change at once.');
}

/** Sends the changes; Privileged or a device asks the administrator's password first. */
async function send(name, changes, ct) {
  const url = `/api/containers/${encodeURIComponent(name)}`;
  if (!risky(changes, ct)) return api.patch(url, changes);
  const { withElevationPassword } = await import('../elevation-password.js');
  return withElevationPassword((extra) => api.patch(url, { ...changes, ...extra }), {
    title: t('lxcs.pw_title', 'Give {name} part of this Kiboto?', { name }),
    body: t(
      'lxcs.pw_body',
      'Privileged and devices weaken the wall between this light machine and this Kiboto. Type your password to allow it. It is noted in Activity.'
    ),
    allow: t('lxcs.pw_allow', 'Allow and save'),
  });
}

/** Reads the shared folders' rows back (as the new machine's form does). */
function takeShares(root, s) {
  s.shares = [...root.querySelectorAll('[data-share-row]')]
    .filter((row) => /** @type {HTMLInputElement} */ (row.querySelector('[data-share-on]'))?.checked)
    .map((row) => ({
      path: /** @type {HTMLElement} */ (row).dataset.path || '',
      target: String(/** @type {HTMLInputElement} */ (row.querySelector('[data-share-target]'))?.value || '').trim(),
      read_only: !!(/** @type {HTMLInputElement} */ (row.querySelector('[data-share-ro]'))?.checked),
    }));
}

/**
 * Opens a light machine's settings.
 * @param {{ ct: any, section?: string, onDone?: (ct: any) => void }} o
 */
export async function openLightSettings(o) {
  const ct = o.ct;
  const choices = await api.get('/api/containers/choices').catch((err) => {
    showToast(
      t('lxcs.choices_failed', 'The choices for light machines could not be read: {error}', {
        error: refusalWords(err),
      }),
      'error'
    );
    return null;
  });
  if (!choices) return null;
  const s = settingsState(ct);
  const ui = { open: new Set(), bridgeNote: bridgeNoteHtml(netChoices(s, choices)) };
  let current = o.section || 'overview';
  const { modal, close } = openVmDialog({
    id: 'modal-vm-lxc-settings',
    title: t('lxcs.title', 'Settings of {name}', { name: ct.name }),
    wide: true,
    body: html`${headLine(ct)}<div class="lxs-layout"><div class="lxs-side"></div><section class="lxs-sec" aria-labelledby="lxs-sec-h"></section></div>
      <p class="vmx-note is-warn lxs-problem" role="alert" hidden></p>`,
    footer: html`<span class="lxs-when">${whenWords(ct)}</span>
      <button type="button" class="btn-pill-toggle is-small" data-lxs="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-lxs="save">${t('lxcs.save', 'Save changes')}</button>`,
  });
  modal.classList.add('vmlx-dlg', 'lxs-dlg');
  const side = /** @type {HTMLElement} */ (modal.querySelector('.lxs-side'));
  const sec = /** @type {HTMLElement} */ (modal.querySelector('.lxs-sec'));
  const problem = /** @type {HTMLElement} */ (modal.querySelector('.lxs-problem'));
  const say = (words) => {
    problem.textContent = words;
    problem.hidden = !words;
  };
  bindRanges(sec);
  bindShares(sec);
  bindBridgeLink(sec);
  const draw = (focus = false) => {
    side.innerHTML = String(navHtml(current));
    sec.innerHTML = String(sectionHtml(current, s, ct, choices, ui));
    sec.dataset.sec = current;
    if (focus) /** @type {HTMLElement | null} */ (sec.querySelector('#lxs-sec-h'))?.focus();
  };
  const show = (id) => {
    if (!id || id === current) return;
    current = id;
    draw(true);
  };
  const save = async () => {
    const bad = settingsProblem(s);
    if (bad) {
      show(bad.section);
      return say(bad.words);
    }
    const changes = changesOf(s, ct);
    if (!Object.keys(changes).length) return close();
    const btn = /** @type {HTMLButtonElement | null} */ (modal.querySelector('[data-lxs="save"]'));
    if (btn) btn.disabled = true;
    try {
      const got = await send(ct.name, changes, ct);
      showToast(t('lxcs.saved', 'The settings of {name} are saved.', { name: ct.name }), 'success');
      close();
      o.onDone?.(got);
    } catch (err) {
      if (btn) btn.disabled = false;
      if (/** @type {any} */ (err)?.body?.error === 'cancelled' || /** @type {any} */ (err)?.error === 'cancelled')
        return;
      say(refusalWords(err));
    }
  };
  side.addEventListener('click', (e) => {
    const b = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-sec]'));
    if (b) show(b.dataset.sec);
  });
  side.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (el.id === 'lxs-pick') show(el.value);
  });
  const edit = (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.id === 'vmlx-cpu') s.cpus = Number(/** @type {HTMLInputElement} */ (el).value) || s.cpus;
    else if (el.id === 'vmlx-mem') s.memory_mb = memoryOf(el) || s.memory_mb;
    else if (el.closest('[data-share-row]')) takeShares(sec, s);
    else if (el.dataset.k || el.dataset.f) {
      if (takeField(s, el) && e.type === 'change') {
        draw();
        /** @type {HTMLElement | null} */ (el.id ? sec.querySelector(`#${el.id}`) : null)?.focus();
      }
    }
    say('');
  };
  sec.addEventListener('input', edit);
  sec.addEventListener('change', edit);
  sec.addEventListener('click', (e) => {
    const b = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest('[data-act], [data-go]')
    );
    if (!b) return;
    if (b.dataset.go) return show(b.dataset.go);
    const list = b.dataset.l || '';
    const i = Number(b.dataset.i);
    if (b.dataset.act === 'toggle') {
      if (ui.open.has(i)) ui.open.delete(i);
      else ui.open.add(i);
    } else {
      changeList(s, list, b.dataset.act, i, choices);
      if (list === 'nics') {
        ui.open = new Set(b.dataset.act === 'add' ? [s.nics.length - 1] : []);
      }
    }
    draw();
    /** @type {HTMLElement | null} */ (
      sec.querySelector(
        b.dataset.act === 'add' ? `[data-l="${list}"][data-i="${(s[list] || []).length - 1}"]` : '.lxs-add'
      )
    )?.focus();
  });
  modal.addEventListener('click', (e) => {
    const act = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-lxs]'))?.dataset
      .lxs;
    if (act === 'cancel') close();
    if (act === 'save') void save();
  });
  draw();
  /** @type {HTMLElement | null} */ (side.querySelector('[aria-current="true"]'))?.focus();
  return modal;
}
