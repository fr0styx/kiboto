/**
 * Drives of different sizes (mkt-t): the guided path of the new-pool sheet makes a btrfs pool that keeps
 * two copies of every file (data and metadata RAID1), with Kiboto's usual pool creation. Before anything
 * is made the sheet says how much space the chosen drives give, that any one of them may fail, and how
 * much of the largest drive stays unused. "Add a drive" on such a pool says the space it gives after.
 */
import { formatNumber } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import '../styles/pool-mixed-lazy.css'; // tokens only

/**
 * The space of a btrfs RAID1 pool on these drives (bytes): every block goes on two different drives, so
 * it holds min(total / 2, total - largest). `unused` is the part of the largest drive with no partner.
 */
export function mirrorSpace(sizes) {
  const list = (sizes || []).map((n) => Number(n) || 0).filter((n) => n > 0);
  const total = list.reduce((a, b) => a + b, 0);
  const largest = list.length ? Math.max(...list) : 0;
  if (list.length < 2) return { drives: list.length, total, largest, usable: 0, unused: 0 };
  const rest = total - largest;
  return {
    drives: list.length,
    total,
    largest,
    usable: Math.min(Math.floor(total / 2), rest),
    unused: Math.max(0, largest - rest),
  };
}

/** Drive-maker sizes (1 TB = 10^12 bytes), as on the drive's label: 12 TB, 1.5 TB, 500 GB. */
export function sizeText(bytes) {
  const gb = (Number(bytes) || 0) / 1e9;
  return gb >= 1000
    ? `${formatNumber(gb / 1000, { maximumFractionDigits: 1 })} TB`
    : `${formatNumber(Math.round(gb))} GB`;
}

/** The sheet's words for the ticked drives' sizes: what the pool gives, or what is still missing. */
export function spaceLines(sizes) {
  const space = mirrorSpace(sizes);
  if (space.drives < 2) return [t('pmx.pick_two', 'Choose at least two drives: every file is kept on two of them.')];
  const lines = [
    t(
      'pmx.space',
      'These drives give about {space} of space. Every file is kept on two drives, so any one drive may fail without losing a file.',
      { space: sizeText(space.usable) }
    ),
  ];
  if (space.unused > 0)
    lines.push(
      t('pmx.unused', '{unused} of the {drive} drive stays unused until you add another drive.', {
        unused: sizeText(space.unused),
        drive: sizeText(space.largest),
      })
    );
  return lines;
}

/** "Add a drive" on a RAID1 pool: the space with the ticked drive, beside the space now. */
export function growLines(sizes, added) {
  const now = mirrorSpace(sizes);
  const after = mirrorSpace([...(sizes || []), ...(added || [])]);
  const lines = [
    t('pmx.grow', 'With this drive the pool gives about {after} of space (now {now}). Any one drive may still fail.', {
      after: sizeText(after.usable),
      now: sizeText(now.usable),
    }),
  ];
  if (after.unused > 0)
    lines.push(
      t('pmx.unused', '{unused} of the {drive} drive stays unused until you add another drive.', {
        unused: sizeText(after.unused),
        drive: sizeText(after.largest),
      })
    );
  return lines;
}

/** Writes lines into a box as paragraphs (text only), and shows it. */
export function showLines(box, lines) {
  if (!box) return;
  box.replaceChildren(
    ...lines.map((line) => {
      const p = document.createElement('p');
      p.textContent = line;
      return p;
    })
  );
  box.hidden = !lines.length;
}

/** The sheet's path choice and space line, put in once (the sheet's HTML stays as it was): the file
 *  system and layout fields are marked to hide on the guided path. */
export function addParts(modal) {
  const form = modal.querySelector('#create-pool-form');
  if (!form) return;
  if (!form.querySelector('#create-pool-path'))
    form.insertAdjacentHTML(
      'afterbegin',
      html`<fieldset class="pmx-path" id="create-pool-path">
        <legend class="cpool-xs-bold-muted" data-i18n="pmx.path_legend">${t('pmx.path_legend', 'Your drives')}</legend>
        <label class="pmx-choice"
          ><input type="radio" name="create-pool-path" value="same" checked />
          <span data-i18n="pmx.path_same">${t('pmx.path_same', 'All the same size: choose the file system and layout')}</span></label
        >
        <label class="pmx-choice"
          ><input type="radio" name="create-pool-path" value="mixed" />
          <span data-i18n="pmx.path_mixed"
            >${t('pmx.path_mixed', 'Drives of different sizes: two copies of every file, set up for you')}</span
          ></label
        >
        <label class="pmx-choice"
          ><input type="radio" name="create-pool-path" value="media" />
          <span
            ><span data-i18n="mpl.path_media"
              >${t('mpl.path_media', 'Media pool: drives of any size, one drive keeps the safety copy')}</span
            >
            <span class="pmx-os-only" id="create-pool-media-os" data-i18n="mpl.os_only" hidden
              >${t('mpl.os_only', 'Available on Kiboto OS')}</span
            ></span
          ></label
        >
      </fieldset>`
    );
  const list = modal.querySelector('#create-pool-disks-container');
  if (list && !modal.querySelector('#create-pool-mixed-sum'))
    list.insertAdjacentHTML(
      'afterend',
      html`<div class="pmx-sum" id="create-pool-mixed-sum" aria-live="polite" hidden></div>`
    );
  const fsBox = modal.querySelector('#create-pool-fs')?.parentElement;
  if (fsBox && fsBox !== form) fsBox.classList.add('pmx-same-only');
  const layoutBox = modal.querySelector('#create-pool-profile')?.closest('.cpool-grid-box');
  if (layoutBox) layoutBox.classList.add('pmx-same-only');
  // a media pool's folder is its name in the storage folder, and it is not encrypted (mkt-v2)
  modal.querySelector('#create-pool-mountpoint')?.closest('.cpool-box')?.classList.add('pmx-not-media');
  modal.querySelector('#create-pool-encryption-box')?.classList.add('pmx-not-media');
}

/**
 * Wires the new-pool sheet's choice "Drives of the same size" / "Drives of different sizes" / "Media
 * pool". The sheet opens on the same-size path, as before; the guided path hides the file system and
 * layout (btrfs, two copies) and keeps the space line under the drives current; the media pool's own
 * part is media-pools.js (mkt-v2). Returns `mixed()` and `media()`: whether that path is chosen.
 */
export function wireMixedPath(modal, { fsSelect, profileSelect, updateProfiles }) {
  addParts(modal);
  const form = modal.querySelector('#create-pool-form');
  const box = /** @type {HTMLElement | null} */ (modal.querySelector('#create-pool-mixed-sum'));
  const path = modal.querySelector('#create-pool-path');
  const same = /** @type {HTMLInputElement | null} */ (
    modal.querySelector('input[name="create-pool-path"][value="same"]')
  );
  const chosen = (value) =>
    Boolean(
      /** @type {HTMLInputElement | null} */ (modal.querySelector(`input[name="create-pool-path"][value="${value}"]`))
        ?.checked
    );
  const mixed = () => chosen('mixed');
  const media = () => chosen('media');
  const sizes = () =>
    [...modal.querySelectorAll('input[name="pool-disk"]:checked')].map(
      (el) => Number(/** @type {HTMLElement} */ (el).dataset.size) || 0
    );
  const follow = () => {
    const on = mixed();
    form?.classList.toggle('is-mixed', on);
    form?.classList.toggle('is-media', media());
    if (on && fsSelect && profileSelect) {
      fsSelect.value = 'btrfs';
      updateProfiles();
      profileSelect.value = 'raid1';
    }
    if (on) showLines(box, spaceLines(sizes()));
    else if (box) box.hidden = true;
  };
  if (same) same.checked = true; // a new sheet starts where it always did
  if (path) /** @type {HTMLElement} */ (path).onchange = follow;
  const list = /** @type {HTMLElement | null} */ (modal.querySelector('#create-pool-disks-container'));
  if (list) list.onchange = () => mixed() && showLines(box, spaceLines(sizes()));
  follow();
  return { mixed, media, sizes, follow };
}
