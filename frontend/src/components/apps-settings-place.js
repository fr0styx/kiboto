/**
 * App Center → Settings → Where app data lives (appcv-g). "Change…" picks the pool apps installed
 * from now on keep their data on (Kiboto's own place until one is picked); apps already installed
 * stay where they are. "Offered at install" lists the shared folders an install offers new apps,
 * each read only or read and write; an administrator changes that list. Both are administrators'
 * (the server refuses everyone else, and the buttons are drawn for administrators only).
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { formatBytes } from '../format.js';
import { iconSvg } from './apps-icons.js';

/** "Media (read only)" or "Downloads", as the board writes the offered list. */
function offeredItem(o) {
  return o.read_only ? html`<b>${o.name}</b> ${t('apsplace.ro_paren', '(read only)')}` : html`<b>${o.name}</b>`;
}

/** "Offered at install: Media (read only) and Downloads." (none: "Offered at install: nothing.") */
export function offeredHtml(list) {
  const items = (list || []).map(offeredItem);
  if (!items.length) return html`${t('apsplace.offered_none', 'Offered at install: no shared folders.')}`;
  const joined = [];
  items.forEach((item, i) => {
    if (i) joined.push(i === items.length - 1 ? ` ${t('apsplace.and', 'and')} ` : ', ');
    joined.push(item);
  });
  return html`${t('apsplace.offered', 'Offered at install:')} ${joined}.`;
}

/** The line under the place's name: its free space while it is known (the folder is the name's
 *  tooltip), else the folder it is in. */
export function placeNote(s, where) {
  return typeof s.new_data_free === 'number'
    ? t('apsplace.free', '{size} free', { size: formatBytes(s.new_data_free, { decimals: 0 }) })
    : where;
}

/** The pools to pick from, Kiboto's own place first; the one picked now is checked. */
export function pickerHtml(places) {
  const pick = places.picked || '';
  const choice = (value, name, note) =>
    html`<label class="aps-set-choice"><input type="radio" name="aps-set-place" value="${value}" ${value === pick ? 'checked' : ''}><span><span class="aps-set-name">${name}</span><span class="aps-set-note">${note}</span></span></label>`;
  const pools = (places.pools || []).filter((p) => p.folder !== places.kiboto_folder);
  return html`<div role="radiogroup" class="aps-set-choices" aria-labelledby="aps-set-data">
      ${choice('', t('apsplace.kiboto', 'Kiboto’s choice'), places.kiboto_folder || '')}
      ${pools.map((p) =>
        choice(
          p.folder,
          p.name,
          `${t('apsplace.free', '{size} free', { size: formatBytes(p.free_bytes, { decimals: 0 }) })} · ${p.folder}`
        )
      )}
    </div>
    ${pools.length ? '' : html`<p class="aps-set-note">${t('apsplace.no_pools', 'No other pool can take apps.')}</p>`}
    <p class="aps-set-note">${t('apsplace.pick_note', 'Only for apps installed from now on. Nothing is copied or moved.')}</p>
    <div class="aps-set-btns"><button type="button" class="aps-pill" data-aps-place-save>${t('common.save', 'Save')}</button><button type="button" class="aps-pill" data-aps-place-cancel>${t('common.cancel', 'Cancel')}</button></div>`;
}

/** One row per shared folder here and each one already offered: not offered, read only, or read and write. */
export function offeredEditorHtml(shares, list) {
  const now = new Map((list || []).map((o) => [o.name.toLowerCase(), o]));
  const names = [...new Set([...(shares || []), ...(list || []).map((o) => o.name)])];
  const rows = names.map((name, i) => {
    const o = now.get(name.toLowerCase());
    const v = !o ? '' : o.read_only ? 'ro' : 'rw';
    const opt = (value, words) => html`<option value="${value}" ${value === v ? 'selected' : ''}>${words}</option>`;
    return html`<label class="aps-set-line" for="aps-set-offer-${i}"><span class="aps-set-words"><span class="aps-set-name">${name}</span></span>
      <span class="aps-select"><select id="aps-set-offer-${i}" class="aps-set-select" data-aps-offer="${name}">${opt('', t('apsplace.not_offered', 'Not offered'))}${opt('ro', t('apsplace.ro', 'Read only'))}${opt('rw', t('apsplace.rw', 'Read and write'))}</select>${iconSvg('chevron', 'aps-select-ic')}</span></label>`;
  });
  return html`${rows.length ? rows : html`<p class="aps-set-note">${t('apsplace.no_shares', 'No shared folders yet.')}</p>`}
    <p class="aps-set-note">${t('apsplace.offer_note', 'Each install shows what the app gets, and any of it can be unticked. Apps already here keep theirs.')}</p>
    <div class="aps-set-btns"><button type="button" class="aps-pill" data-aps-offer-save>${t('common.save', 'Save')}</button><button type="button" class="aps-pill" data-aps-offer-cancel>${t('common.cancel', 'Cancel')}</button></div>`;
}

/** The offered list as the editor has it now: [{name, read_only}] in the editor's order. */
export function offeredFrom(box) {
  const out = [];
  for (const sel of /** @type {NodeListOf<HTMLSelectElement>} */ (box.querySelectorAll('select[data-aps-offer]')))
    if (sel.value) out.push({ name: sel.dataset.apsOffer || '', read_only: sel.value === 'ro' });
  return out;
}

/** Opens (or closes) a part of the card: the pool picker or the offered list's editor. */
async function toggle(win, btn, id, fill) {
  const box = /** @type {HTMLElement | null} */ (win.querySelector(`#${id}`));
  if (!box) return;
  if (!box.hidden) return close(win, id);
  try {
    const places = await api.get('/api/docker/app-center/places');
    box.innerHTML = String(fill(places || {}));
    box.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

function close(win, id) {
  const box = /** @type {HTMLElement | null} */ (win.querySelector(`#${id}`));
  if (box) box.hidden = true;
  win.querySelector(`[aria-controls="${id}"]`)?.setAttribute('aria-expanded', 'false');
}

async function save(win, id, path, body, onSaved) {
  try {
    const s = await api.put(path, body);
    close(win, id);
    onSaved(s);
    showToast(t('apset.saved', 'Saved.'), 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

/**
 * The card's clicks: Change…, the picker's Save and Cancel, and the offered list's editor.
 * @param {HTMLElement} win
 * @param {HTMLElement} panel
 * @param {(s: any) => unknown} onSaved draws the household's settings again from the answer
 */
export function bindPlace(win, panel, onSaved) {
  const clicks = {
    '[data-aps-place-change]': (b) => toggle(win, b, 'aps-set-place-pick', pickerHtml),
    '[data-aps-offered]': (b) => toggle(win, b, 'aps-set-offer-edit', (p) => offeredEditorHtml(p.shares, b._offered)),
    '[data-aps-place-cancel]': () => close(win, 'aps-set-place-pick'),
    '[data-aps-offer-cancel]': () => close(win, 'aps-set-offer-edit'),
    '[data-aps-place-save]': () => {
      const on = /** @type {HTMLInputElement | null} */ (panel.querySelector('input[name="aps-set-place"]:checked'));
      return save(
        win,
        'aps-set-place-pick',
        '/api/docker/app-center/new-place',
        { folder: on ? on.value : '' },
        onSaved
      );
    },
    '[data-aps-offer-save]': () => {
      const box = /** @type {HTMLElement} */ (panel.querySelector('#aps-set-offer-edit'));
      return save(win, 'aps-set-offer-edit', '/api/docker/app-center/offered', { folders: offeredFrom(box) }, onSaved);
    },
  };
  panel.addEventListener('click', (e) => {
    if (!(e.target instanceof Element)) return;
    for (const [sel, fn] of Object.entries(clicks)) {
      const hit = e.target.closest(sel);
      if (hit) return fn(/** @type {any} */ (hit));
    }
  });
}
