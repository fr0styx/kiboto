/**
 * Replace a drive (Storage, a ZFS or btrfs pool that keeps a second copy, where Kiboto manages
 * the pools): choose the drive to replace and an empty one; the pool's own tool rebuilds onto it
 * while the pool stays in use. Loaded on demand from the pool's button.
 */
import { api } from '../api.js';
import { formatFixed, formatNumber } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { editionLine } from '../edition-line.js';

const POLL_MS = 5000;

/** Why a pool cannot rebuild, in words. */
export function whyNot(why) {
  if (why === 'pending_change')
    return t(
      'pg.pending_change',
      'Kiboto hasn’t verified the last drive change. Check the pool and leave all drives connected.'
    );
  if (why === 'no_copy')
    return t(
      'dr.why_no_copy',
      'This pool keeps no second copy of its files, so it cannot rebuild onto a new drive. Its files come back from a backup.'
    );
  if (why === 'one_drive')
    return t('dr.why_one_drive', 'This pool is on one drive. Its files come back from a backup onto a new pool.');
  if (why === 'luks_working')
    return t(
      'dr.why_luks_working',
      'On an encrypted pool a drive is replaced once it is gone: take it out (or restart without it), then replace it.'
    );
  return t('dr.why_other', "Kiboto cannot read this pool's drives right now.");
}

/** The line about a rebuild that runs now, or "" when none does. */
export function progressText(progress) {
  if (!progress || !progress.running) return '';
  return typeof progress.percent === 'number'
    ? t('dr.running', 'Rebuilding: {percent}% done. The pool stays in use; keep the server on.', {
        percent: Math.floor(progress.percent),
      })
    : t('dr.running_unknown', 'Rebuilding. The pool stays in use; keep the server on.');
}

function size(bytes) {
  const gb = (Number(bytes) || 0) / 1e9;
  return gb >= 1000 ? `${formatFixed(gb / 1000, 1)} TB` : `${formatNumber(Math.round(gb))} GB`;
}

/** The dialog's body for a plan from GET /api/storage/pools/{id}/replace. */
export function bodyHtml(plan) {
  const running = progressText(plan.progress);
  if (running)
    return html`${spareCopyHtml(plan)}<p class="dr-progress" id="dr-progress" aria-live="polite">${running}</p>`;
  if (!plan.can) return html`<p class="dr-why">${whyNot(plan.why)}</p>`;
  const members = plan.members || [];
  const broken = members.find((m) => m.state !== 'ONLINE');
  const oldRows = members.map(
    (m, i) =>
      html`<label class="dr-choice"
        ><input type="radio" name="dr-old" value="${m.id}" ${(broken ? m === broken : i === 0) ? 'checked' : ''} />
        <span translate="no">${m.label}</span> <span class="dr-state" translate="no">${m.state}</span>
        ${m.model || m.serial ? html`<span class="dr-who" translate="no">${[m.model, m.serial].filter(Boolean).join(' · ')}</span>` : ''}</label
      >`
  );
  const newRows = (plan.drives || []).map(
    (d, i) =>
      html`<label class="dr-choice"
        ><input type="radio" name="dr-new" value="${d.path}" ${i === 0 ? 'checked' : ''} />
        <span translate="no">${[d.model, d.serial].filter(Boolean).join(' ') || d.dev}</span> ${size(d.size_bytes)}</label
      >`
  );
  return html`<p class="dr-intro">
      ${t(
        'dr.intro',
        "The pool rebuilds onto the new drive while it stays in use. Keep the server on until it has finished; don't take out the old drive before."
      )}
    </p>
    <section class="dr-set">
      <h3 class="dr-set-title">${t('dr.old', 'Drive to replace')}</h3>
      ${oldRows}
    </section>
    <section class="dr-set">
      <h3 class="dr-set-title">${t('dr.new', 'New drive (empty, at least as large)')}</h3>
      ${
        newRows.length
          ? newRows
          : html`<p class="dr-none">
            ${t('dr.none', 'No empty drive large enough is connected. Put the new drive in, then open this again.')}
          </p>`
      }
    </section>
    ${keyHtml(plan)}
    ${usedHtml(plan.used || [])}`;
}

/** A failing drive being copied to a spare (ADR 0018) is this same rebuild: both drives by serial. */
export function spareCopyHtml(plan) {
  const c = plan.spare_copy;
  if (!c) return '';
  return html`<p class="dr-intro">
    ${t('dr.spare_copy', 'The failing drive {failing} is being copied onto the spare {spare}. The old drive stays in until it has finished.', { failing: c.failing, spare: c.spare })}
  </p>`;
}

/** An encrypted pool (B3-10): the new drive is encrypted with the pool's key, typed when the machine
 * keeps none for it; a drive is replaced once it is gone. */
export function keyHtml(plan) {
  if (!plan.luks) return '';
  const note = html`<p class="dr-intro">
    ${t('dr.luks_note', 'This pool is encrypted: the new drive is encrypted with the pool’s key before it is filled. A drive is replaced here once it is gone.')}
  </p>`;
  if (!plan.needs_key) return note;
  return html`${note}<label class="dr-set"
      ><span>${t('dr.luks_key', 'The pool’s recovery key')}</span>
      <input id="dr-key" type="password" autocomplete="off" spellcheck="false" maxlength="128"
    /></label>`;
}

/** Drives that hold something but that nothing uses: each can be erased first, after its serial is typed. */
export function usedHtml(used) {
  if (!used.length) return '';
  const rows = used.map(
    (d) =>
      html`<div class="dr-used" data-dr-used="${d.path}">
        <div class="dr-used-head">
          <span translate="no">${[d.model, d.serial].filter(Boolean).join(' ') || d.dev}</span> ${size(d.size_bytes)}
          <span class="dr-who">${t('dr.holds', 'holds {what}', { what: (d.holds || []).join(', ') || '?' })}</span>
          <button type="button" class="btn-pill-toggle" data-dr-erase-open="${d.path}">${t('dr.erase', 'Erase it first')}</button>
        </div>
        <div class="dr-erase" data-dr-erase-box="${d.path}" hidden>
          <label
            >${t('dr.erase_type', 'Type {confirm} to erase this drive. Everything on it is gone for good.', { confirm: d.confirm })}
            <input type="text" autocomplete="off" spellcheck="false" data-dr-erase-input="${d.path}"
          /></label>
          <button type="button" class="btn-pill-toggle is-danger" data-dr-erase-go="${d.path}" data-confirm="${d.confirm}" disabled>
            ${t('dr.erase_go', 'Erase')}
          </button>
        </div>
      </div>`
  );
  return html`<section class="dr-set">
    <h3 class="dr-set-title">${t('dr.used', 'Drives that hold something (nothing uses them)')}</h3>
    ${rows}
  </section>`;
}

/** The erase step: its box opens, its button waits for the exact serial, then erases and reads again. */
export function wireErase(dlg, again) {
  dlg.querySelectorAll('[data-dr-erase-open]').forEach((b) =>
    b.addEventListener('click', () => {
      const box = /** @type {HTMLElement | null} */ (
        dlg.querySelector(`[data-dr-erase-box="${CSS.escape(b.getAttribute('data-dr-erase-open') || '')}"]`)
      );
      if (box) box.hidden = !box.hidden;
    })
  );
  dlg.querySelectorAll('[data-dr-erase-input]').forEach((input) =>
    input.addEventListener('input', () => {
      const path = input.getAttribute('data-dr-erase-input') || '';
      const go = /** @type {HTMLButtonElement | null} */ (
        dlg.querySelector(`[data-dr-erase-go="${CSS.escape(path)}"]`)
      );
      if (go) go.disabled = /** @type {HTMLInputElement} */ (input).value.trim() !== go.dataset.confirm;
    })
  );
  dlg.querySelectorAll('[data-dr-erase-go]').forEach((go) =>
    go.addEventListener('click', async () => {
      const path = go.getAttribute('data-dr-erase-go') || '';
      const input = /** @type {HTMLInputElement | null} */ (
        dlg.querySelector(`[data-dr-erase-input="${CSS.escape(path)}"]`)
      );
      /** @type {HTMLButtonElement} */ (go).disabled = true;
      try {
        await api.post('/api/storage/drives/erase', { path, confirm: input ? input.value.trim() : '' });
        await again();
      } catch (e) {
        if (/** @type {any} */ (e)?.error === 'cancelled') {
          /** @type {HTMLButtonElement} */ (go).disabled = false;
          return;
        }
        const box = /** @type {HTMLElement | null} */ (dlg.querySelector('#dr-error'));
        if (box) {
          box.textContent = e instanceof Error ? e.message : String(e);
          box.hidden = false;
        }
        /** @type {HTMLButtonElement} */ (go).disabled = false;
      }
    })
  );
}

/** Opens the dialog for a pool; `done` runs after a rebuild was started. Returns the dialog. */
export async function openDriveReplace(poolId, poolName = '', done = () => {}) {
  document.getElementById('drive-replace-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'drive-replace-dialog';
  dlg.className = 'drive-guide kb-dialog';
  dlg.setAttribute('aria-labelledby', 'dr-title');
  const url = `/api/storage/pools/${encodeURIComponent(poolId)}/replace`;
  let timer = null;
  const close = () => {
    if (timer) clearTimeout(timer);
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  const draw = (plan, error = '') => {
    const canStart = plan && plan.can && !progressText(plan.progress) && (plan.drives || []).length > 0;
    dlg.innerHTML = html`<header class="kb-dialog-head">
        <div class="kb-dialog-titles">
          <h2 id="dr-title" class="drive-guide-title kb-dialog-title">
            ${t('dr.title', 'Replace a drive of {pool}', { pool: poolName || poolId })}
          </h2>
        </div>
        <button type="button" class="kb-dialog-close" data-dr-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      <div class="kb-dialog-body">
        ${plan && editionLine(plan.edition) ? html`<p class="dr-edition">${editionLine(plan.edition)}</p>` : ''}
        ${plan ? bodyHtml(plan) : ''}
        <p class="fw-error" id="dr-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      </div>
      <footer class="kb-dialog-foot drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" data-dr-close>${t('dg.close', 'Close')}</button>
        ${
          canStart
            ? html`<button type="button" class="btn-pill-toggle is-danger is-small" id="dr-start">${t('dr.start', 'Replace')}</button>`
            : ''
        }
      </footer>`;
    dlg.querySelectorAll('[data-dr-close]').forEach((b) => b.addEventListener('click', close));
    dlg.querySelector('#dr-start')?.addEventListener('click', start);
    wireErase(dlg, refresh);
    if (plan && progressText(plan.progress)) timer = setTimeout(refresh, POLL_MS);
  };
  const refresh = async () => {
    timer = null;
    if (!dlg.isConnected) return;
    try {
      draw(await api.get(url));
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };
  async function start() {
    const old = /** @type {HTMLInputElement | null} */ (dlg.querySelector('input[name="dr-old"]:checked'))?.value;
    const fresh = /** @type {HTMLInputElement | null} */ (dlg.querySelector('input[name="dr-new"]:checked'))?.value;
    if (!old || !fresh) return;
    const button = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#dr-start'));
    if (button) button.disabled = true;
    try {
      const key = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#dr-key'))?.value.trim() || '';
      await api.post(url, key ? { old, new: fresh, key } : { old, new: fresh });
      done();
      await refresh();
    } catch (e) {
      if (/** @type {any} */ (e)?.error === 'cancelled') {
        if (button) button.disabled = false;
        return;
      }
      const box = /** @type {HTMLElement | null} */ (dlg.querySelector('#dr-error'));
      if (box) {
        box.textContent = e instanceof Error ? e.message : String(e);
        box.hidden = false;
      }
      if (button) button.disabled = false;
    }
  }
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });
  document.body.append(dlg);
  draw(null);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  await refresh();
  return dlg;
}
