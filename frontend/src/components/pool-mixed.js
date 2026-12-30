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

const MIB = 1024 * 1024;
const GIB = 1024 * MIB;
// copies of each piece kept on different drives; the striped kinds use every drive with room
// (rounded to `step`, at least `least`), `off` of them for copies or parity (raid10: half)
const COPIES = { raid1: 2, raid1c3: 3, raid1c4: 4 };
const STRIPED = { raid10: [2, 2, 'half'], raid5: [2, 1, 1], raid6: [3, 1, 2] };

/** Piece by piece on the drives with the most room, as btrfs fills the kinds that stripe. */
function striped(room, least, step, off) {
  let left = [...room];
  const quantum = Math.max(left.reduce((a, b) => a + b, 0) / 4096, MIB);
  let held = 0;
  for (let n = 0; n < 200000; n++) {
    left = left.filter((r) => r >= 1).sort((a, b) => b - a);
    const width = left.length - (left.length % step);
    if (width < least) break;
    const data = off === 'half' ? width / 2 : width - Number(off);
    let part = left[width - 1];
    if (left.length > width) {
      const gap = left[width - 1] - left[width];
      part = gap > 0 ? gap : Math.min(part, quantum);
    }
    for (let i = 0; i < width; i++) left[i] -= part;
    held += part * data;
  }
  return Math.floor(held);
}

/**
 * Bytes of files that fit in `free` (each drive's unused bytes) with this btrfs data profile, when
 * btrfs puts each piece on the drives with the most room: two copies need two different drives, so
 * a two-copy pool holds min(total / 2, total - largest). null for a profile not known here.
 */
export function fits(profile, free) {
  const room = (free || []).map((n) => Math.max(0, Number(n) || 0)).sort((a, b) => b - a);
  const sum = (list) => list.reduce((a, b) => a + b, 0);
  const kind = String(profile || '').toLowerCase();
  if (kind === 'single' || kind === 'raid0') return sum(room);
  if (kind === 'dup') return Math.floor(sum(room) / 2);
  if (COPIES[kind]) {
    const k = COPIES[kind];
    if (room.filter((r) => r > 0).length < k) return 0;
    return Math.floor(Math.min(...Array.from({ length: k }, (_, j) => sum(room.slice(j)) / (k - j))));
  }
  if (STRIPED[kind]) return striped(room, ...STRIPED[kind]);
  return null;
}

/**
 * The space a new btrfs pool on these drives gives (bytes): what fits after the first MiB of each
 * drive, which btrfs never uses, and the pieces it makes at once for its own records (256 MiB, or
 * 1 GiB on pools over 50 GiB, and 32 MiB), kept the same way as the files. `unused` is the part of
 * the largest drive with no partner in a two-copy pool.
 */
export function poolSpace(profile, sizes) {
  const list = (sizes || []).map((n) => Number(n) || 0).filter((n) => n > 0);
  const total = list.reduce((a, b) => a + b, 0);
  const largest = list.length ? Math.max(...list) : 0;
  const own = (total > 50 * GIB ? GIB : 256 * MIB) + 32 * MIB;
  const room = fits(
    profile,
    list.map((n) => n - MIB)
  );
  const rest = total - largest;
  return {
    drives: list.length,
    total,
    largest,
    usable: room ? Math.max(0, room - own) : 0,
    unused: list.length < 2 ? 0 : Math.max(0, largest - rest),
  };
}

/** The space of a btrfs RAID1 pool on these drives (bytes): every block goes on two different drives. */
export function mirrorSpace(sizes) {
  return poolSpace('raid1', sizes);
}

/** Drive-maker sizes (1 TB = 10^12 bytes), as on the drive's label: 12 TB, 1.5 TB, 500 GB, 2.4 GB. */
export function sizeText(bytes) {
  const gb = (Number(bytes) || 0) / 1e9;
  if (gb >= 1000) return `${formatNumber(gb / 1000, { maximumFractionDigits: 1 })} TB`;
  return gb < 10 ? `${formatNumber(gb, { maximumFractionDigits: 1 })} GB` : `${formatNumber(Math.round(gb))} GB`;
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
    (form.querySelector('.cpool-col') || form).insertAdjacentHTML(
      'afterbegin',
      html`<div class="pmx-path" id="create-pool-path" role="radiogroup" aria-labelledby="pmx-path-legend">
        <div class="cpool-xs-bold-muted" id="pmx-path-legend" data-i18n="pmx.path_legend">${t('pmx.path_legend', 'Your drives')}</div>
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
  let fsBefore = ''; // the file system chosen on the same-size path, back when that path is
  const follow = () => {
    const on = mixed();
    form?.classList.toggle('is-mixed', on);
    form?.classList.toggle('is-media', media());
    if (!on && fsBefore) {
      fsSelect.value = fsBefore;
      fsBefore = '';
      updateProfiles(); // and the layout that goes with it
    }
    if (on && fsSelect && profileSelect) {
      fsBefore = fsBefore || fsSelect.value;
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
