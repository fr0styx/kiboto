/**
 * The old versions an update kept to go back to (ui-kept-copies). An update keeps the app's old
 * container, stopped and renamed "<name>.backup.<unix seconds>" (way_back_names.py), for the
 * household's days (App Center › Settings › Keep the old version). Installed listed each one as an
 * app of its own; now none is a row, a card, a count, a filter's app or a bulk choice. Each shows as
 * one line under its app, "Old version kept until <date>", with Go back (the app's way back, when the
 * server remembers it: /api/docker/apps/way-back) and Remove (the copy's own delete). A copy whose
 * app is gone keeps a row of its own that says so, so it can still be removed.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { formatDate } from '../format.js';
import { showDangerConfirm, showToast } from '../toast.js';

await loadTexts('appkept');

const KEPT = /^(.+)\.backup\.(\d{9,11})$/;
const DAY = 86400;

/** The container a kept copy belongs to and when it was kept, or null for any other name. */
export function keptOf(name) {
  const m = KEPT.exec(String(name || '').replace(/^\//, ''));
  return m ? { base: m[1], ts: Number(m[2]) } : null;
}

const sameId = (a, b) => Boolean(a && b && a.length >= 12 && b.length >= 12 && (a.startsWith(b) || b.startsWith(a)));

/** One copy as the line needs it: its id and name, its app's way back (by name) and until when (ms). */
function describe(c, kept, wayBack, keepDays) {
  const name = String(c.name || '').replace(/^\//, '');
  const id = String(c.id || '');
  const hit = Object.entries(wayBack || {}).find(
    ([, r]) =>
      (r?.kept || []).includes(name) || (r?.kept_ids || []).some((/** @type {string} */ x) => sameId(String(x), id))
  );
  // one no way back remembers goes at the daily look once its days are over (app_way_back._drop_stray_copies)
  const until = hit ? Number(hit[1].until) * 1000 : (kept.ts + keepDays * DAY) * 1000;
  return { id, name, base: kept.base, app: hit ? hit[0] : '', until };
}

/**
 * The containers without their kept copies, and the copies by the container they were kept for. A
 * copy whose container is gone stays in the list, marked `kept_orphan`.
 * @param {any[]} list
 * @param {Record<string, any>} [wayBack] /api/docker/apps/way-back's apps
 * @param {number} [keepDays]
 * @returns {{ rows: any[], byBase: Map<string, any[]> }}
 */
export function splitKept(list, wayBack = {}, keepDays = 7) {
  const here = new Set(list.filter((c) => c && !keptOf(c.name)).map((c) => c.name));
  const rows = [];
  const byBase = new Map();
  for (const c of list) {
    const kept = c && keptOf(c.name);
    if (!kept) {
      rows.push(c);
      continue;
    }
    const copy = describe(c, kept, wayBack, keepDays || 7);
    if (here.has(kept.base)) {
      if (!byBase.has(kept.base)) byBase.set(kept.base, []);
      byBase.get(kept.base).push(copy);
    } else rows.push({ ...c, kept_orphan: copy });
  }
  return { rows, byBase };
}

/** The copies kept for a row's containers (an app of several parts: its parts'). */
export function copiesFor(row, byBase) {
  const names = row?.__app ? (row.parts || []).map((/** @type {any} */ p) => p.name) : [row?.name];
  return names.flatMap((n) => byBase.get(n) || []);
}

const dateOf = (ms) => formatDate(ms, { day: 'numeric', month: 'short' });

/**
 * The line under an app with kept copies (or on a copy's own row when its app is gone). Its buttons
 * only for someone who may manage apps: going back and removing need that on the server too.
 * @param {any} row
 * @param {any[]} copies
 * @param {boolean} canManage
 */
export function keptLineHtml(row, copies, canManage) {
  if (!copies.length) return '';
  const until = Math.min(...copies.map((c) => c.until));
  const app = copies.find((c) => c.app)?.app || '';
  const ids = copies.map((c) => c.id).join(' ');
  const orphan = Boolean(row.kept_orphan);
  const name = orphan ? copies[0].base : row.name;
  const words = orphan
    ? t('akept.orphan', 'Old version of {name}, kept until {date}. {name} itself is no longer installed.', {
        name,
        date: dateOf(until),
      })
    : t('akept.until', 'Old version kept until {date}', { date: dateOf(until) });
  const back =
    canManage && app && !orphan
      ? html`<button type="button" class="btn-pill-toggle is-small cw-kept-act" data-kept-act="back" data-app="${app}" data-name="${name}" aria-label="${t('akept.back_named', 'Go back to the old version of {name}', { name })}">${t('akept.back', 'Go back')}</button>`
      : '';
  const remove = canManage
    ? html`<button type="button" class="btn-pill-toggle is-small is-danger cw-kept-act" data-kept-act="remove" data-ids="${ids}" data-name="${name}" aria-label="${t('akept.remove_named', 'Remove the old version of {name}', { name })}">${t('akept.remove', 'Remove')}</button>`
    : '';
  return String(
    html`<div class="cw-kept-line"><span class="cw-kept-text">${words}</span>${back || remove ? html`<span class="cw-kept-acts">${back}${remove}</span>` : ''}</div>`
  );
}

/**
 * A click on a kept line's button: Go back runs the app's way back (its own question first); Remove
 * asks in red, then deletes the copies, without the copy of the folders a removal makes (the app
 * itself keeps its folders).
 * @param {HTMLElement} btn
 * @param {{ goBack: (app: {name: string, stack: string}) => unknown, reload: () => unknown }} ctx
 */
export function onKeptAct(btn, ctx) {
  const name = btn.dataset.name || '';
  if (btn.dataset.keptAct === 'back') return ctx.goBack({ name, stack: btn.dataset.app || '' });
  const ids = String(btn.dataset.ids || '')
    .split(' ')
    .filter(Boolean);
  if (!ids.length) return undefined;
  return showDangerConfirm(
    t('akept.remove_title', 'Remove the old version of “{name}”?', { name }),
    t(
      'akept.remove_msg',
      'The copy kept from before its last update is deleted, and going back to that version is no longer possible. {name} itself stays as it is.',
      { name }
    ),
    () => removeCopies(ids, name, ctx.reload),
    null,
    { okText: t('akept.remove', 'Remove') }
  );
}

async function removeCopies(ids, name, reload) {
  try {
    for (const id of ids)
      await api.delete(`/api/docker/containers/${encodeURIComponent(id)}?force=true&archive_data=false`, {
        confirmed: true,
      });
    showToast(t('akept.removed', 'The old version of {name} is removed.', { name }), 'success');
  } catch (err) {
    showToast(
      t('akept.remove_failed', 'The old version of {name} was not removed: {error}', {
        name,
        error: /** @type {Error} */ (err).message,
      }),
      'error'
    );
  }
  await reload();
}
