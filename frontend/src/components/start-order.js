/**
 * One start order for apps and virtual machines (ADR 0012). Each entry starts after the ones above
 * it, once the one above is healthy (or a number of seconds after it started). Docker still starts
 * every app by itself; an app that started before the one above was ready is restarted once, in
 * turn. Machines in the list start at their turn. Empty (the default), nothing changes.
 */
import '../styles/app-git-lazy.css';
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { serverSaid } from '../server-text.js';

const URL_ORDER = '/api/start-order';
const errText = (err) => serverSaid(err?.body, err instanceof Error ? err.message : String(err));

/** An entry's name in words: an app by its name, a machine by its own name. */
export function entryName(entry, vms) {
  if (entry.kind === 'vm') return (vms || []).find((v) => v.id === entry.name)?.name || entry.name;
  return entry.name;
}

/** What can still be added: apps and machines not in the list. */
export function addable(picture, entries) {
  const has = (kind, name) => entries.some((e) => e.kind === kind && e.name === name);
  return [
    ...(picture.apps || []).filter((a) => !has('app', a)).map((a) => ({ kind: 'app', name: a, label: a })),
    ...(picture.vms || [])
      .filter((v) => !has('vm', v.id))
      .map((v) => ({
        kind: 'vm',
        name: v.id,
        label: t('sorder.vm_label', '{name} (virtual machine)', { name: v.name }),
      })),
  ];
}

/** Moves entry i by step (-1 up, +1 down); a new list. */
export function moved(entries, i, step) {
  const j = i + step;
  if (j < 0 || j >= entries.length) return entries;
  const out = entries.slice();
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

function rowHtml(entry, i, n, vms) {
  const kind = entry.kind === 'vm' ? t('sorder.kind_vm', 'Machine') : t('sorder.kind_app', 'App');
  const name = entryName(entry, vms);
  return html`<li class="so-row" data-i="${i}">
    <span class="so-num" aria-hidden="true">${i + 1}</span>
    <span class="so-name"><strong>${name}</strong> <span class="so-kind">${kind}</span></span>
    <label class="so-wait"><span class="so-sr">${t('sorder.wait_label', 'Before the next one starts')}</span>
      <select data-act="wait" aria-label="${t('sorder.wait_for', 'Before the next one starts, after {name}', { name })}">
        <option value="healthy" ${entry.wait !== 'seconds' ? 'selected' : ''}>${entry.kind === 'vm' ? t('sorder.wait_agent', 'wait until its guest agent answers') : t('sorder.wait_healthy', 'wait until it is healthy (or runs)')}</option>
        <option value="seconds" ${entry.wait === 'seconds' ? 'selected' : ''}>${t('sorder.wait_seconds', 'wait a number of seconds')}</option>
      </select></label>
    <input class="so-secs" data-act="seconds" type="number" min="0" max="600" value="${entry.seconds || 0}" ${entry.wait === 'seconds' ? '' : 'hidden'}
      aria-label="${t('sorder.seconds_for', 'Seconds to wait after {name}', { name })}" />
    <span class="so-btns">
      <button type="button" class="btn-pill-toggle is-small" data-act="up" ${i === 0 ? 'disabled' : ''} title="${i === 0 ? t('sorder.first', 'Already the first one') : t('sorder.up', 'Move {name} up', { name })}" aria-label="${t('sorder.up', 'Move {name} up', { name })}">↑</button>
      <button type="button" class="btn-pill-toggle is-small" data-act="down" ${i === n - 1 ? 'disabled' : ''} title="${i === n - 1 ? t('sorder.last', 'Already the last one') : t('sorder.down', 'Move {name} down', { name })}" aria-label="${t('sorder.down', 'Move {name} down', { name })}">↓</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-act="remove" aria-label="${t('sorder.remove', 'Take {name} out of the list', { name })}">✕</button>
    </span>
  </li>`;
}

/** The dialog's body for a list. */
export function orderHtml(picture, entries) {
  const add = addable(picture, entries);
  const rows = entries.map((e, i) => rowHtml(e, i, entries.length, picture.vms));
  return html`<h2 class="ag-title" id="so-title">${t('sorder.title', 'Start order of apps and machines')}</h2>
    <p class="ag-help">${t('sorder.intro', 'Each one starts after the ones above it, once the one above is ready. Docker still starts every app by itself, so they start even without Kiboto; an app that started too early is restarted once, in turn. Machines in this list start at their turn.')}</p>
    ${entries.length ? html`<ol class="so-list">${rows}</ol>` : html`<p class="ag-help">${t('sorder.empty', 'The list is empty: apps and machines start as they always did.')}</p>`}
    <div class="ag-row">
      <label class="so-sr" for="so-add">${t('sorder.add_label', 'Add to the list')}</label>
      <select id="so-add" ${add.length ? '' : 'disabled'}>${add.map((a) => html`<option value="${a.kind}:${a.name}">${a.label}</option>`)}</select>
      <button type="button" class="btn-pill-toggle" id="so-add-btn" ${add.length ? '' : 'disabled'} title="${add.length ? t('sorder.add_label', 'Add to the list') : t('sorder.all_in', 'Every app and machine is in the list already')}">${t('sorder.add', 'Add')}</button>
    </div>
    <p class="ag-msg" id="so-msg" role="status"></p>
    <div class="ag-actions">
      <button type="button" class="btn-pill-toggle" id="so-close">${t('common.close', 'Close')}</button>
      <button type="submit" class="btn-pill-toggle is-primary" id="so-save">${t('appgit.save', 'Save')}</button>
    </div>`;
}

/** Applies one row button or field to the list; a new list. */
export function changed(entries, i, act, value) {
  if (act === 'up') return moved(entries, i, -1);
  if (act === 'down') return moved(entries, i, 1);
  if (act === 'remove') return entries.filter((_, k) => k !== i);
  const out = entries.slice();
  if (act === 'wait') out[i] = { ...out[i], wait: value === 'seconds' ? 'seconds' : 'healthy' };
  if (act === 'seconds') out[i] = { ...out[i], seconds: Math.max(0, Math.min(600, Math.round(Number(value) || 0))) };
  return out;
}

/** Opens the dialog. @returns {Promise<HTMLDialogElement>} */
export async function openStartOrder() {
  document.getElementById('start-order-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'start-order-dialog';
  dlg.className = 'ag-dialog';
  dlg.setAttribute('aria-labelledby', 'so-title');
  dlg.innerHTML = html`<form method="dialog" class="ag-form"><p class="ag-help">${t('appaccess.loading', 'Reading…')}</p></form>`;
  document.body.appendChild(dlg);
  const form = /** @type {HTMLFormElement} */ (dlg.querySelector('form'));
  const shut = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  dlg.addEventListener('close', () => dlg.remove());
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  const q = (sel) => /** @type {any} */ (form.querySelector(sel));
  let picture = { entries: [], apps: [], vms: [] };
  let entries = [];

  const draw = (focus = '') => {
    form.innerHTML = orderHtml(picture, entries);
    q('#so-close').addEventListener('click', shut);
    q('#so-add-btn')?.addEventListener('click', () => {
      const [kind, ...rest] = String(q('#so-add').value || '').split(':');
      if (!kind) return;
      entries = [...entries, { kind, name: rest.join(':'), wait: 'healthy', seconds: 0, limit: 180 }];
      draw('#so-add');
    });
    form.querySelectorAll('.so-row [data-act]').forEach((el) => {
      const field = /** @type {any} */ (el);
      const row = field.closest('.so-row');
      const i = Number(row.dataset.i);
      if (field.tagName === 'BUTTON') {
        field.addEventListener('click', () => {
          entries = changed(entries, i, field.dataset.act, field.value);
          draw('#so-save');
        });
        return;
      }
      // A field changes the list in place, without a redraw: a redraw on "change" (which fires as the
      // field loses focus to a press on Save) replaced Save under the pointer and the press was lost.
      const update = () => {
        entries = changed(entries, i, field.dataset.act, field.value);
        if (field.dataset.act === 'wait') row.querySelector('.so-secs').hidden = entries[i].wait !== 'seconds';
      };
      field.addEventListener('change', update);
      if (field.tagName === 'INPUT') field.addEventListener('input', update);
    });
    if (focus) q(focus)?.focus();
  };

  form.onsubmit = async (e) => {
    e.preventDefault();
    q('#so-save').disabled = true;
    try {
      const out = await api.put(URL_ORDER, { entries });
      entries = out.entries || entries;
      draw();
      q('#so-msg').textContent = t('appaccess.saved', 'Saved');
      showToast(t('sorder.saved', 'The start order is saved; it acts from the next start on.'), 'success');
    } catch (err) {
      q('#so-msg').textContent = errText(err);
      q('#so-save').disabled = false;
    }
  };

  try {
    picture = await api.get(URL_ORDER);
    entries = (picture.entries || []).map((x) => ({ ...x }));
    draw();
  } catch (err) {
    form.innerHTML = html`<p class="ag-msg" role="alert">${errText(err)}</p>
      <div class="ag-actions"><button type="button" class="btn-pill-toggle" id="so-close">${t('common.close', 'Close')}</button></div>`;
    q('#so-close')?.addEventListener('click', shut);
  }
  return dlg;
}
