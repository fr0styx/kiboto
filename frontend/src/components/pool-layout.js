/**
 * The layout a new pool starts on. It is one the free drives can make: a mirror cannot be made of one
 * drive, nor RAIDZ2 of three (backend/hardware/pal/pool_rules.py has the drives each layout needs).
 * What the person picks by hand stays, also over a change of the file system when it has that layout.
 */
import { t } from '../i18n.js';

// the same layout under another name, as the server reads them (pool_rules.py)
const ELSEWHERE = { raid1: 'mirror', mirror: 'raid1', raid0: 'single' };

/** The best layout for this many free drives; 0 is "not known yet", or none. */
export function bestLayout(fs, free) {
  if (fs === 'zfs') return free === 1 ? 'single' : free === 2 || free === 3 ? 'mirror' : 'raidz2';
  if (fs === 'btrfs') return free === 1 ? 'single' : 'raid1';
  return 'single';
}

/** The line under the layout for a single drive (made once, hidden). */
function noteUnder(profileSelect) {
  let note = document.getElementById('create-pool-one-drive');
  if (!note) {
    note = document.createElement('p');
    note.id = 'create-pool-one-drive';
    note.className = 'cpool-one-drive';
    note.setAttribute('role', 'status');
    note.hidden = true;
    profileSelect.closest('.cpool-grid-box')?.append(note);
    profileSelect.setAttribute('aria-describedby', note.id);
  }
  return note;
}

/**
 * Wires the layout choice, once per opening of the sheet. `choose()` picks after the choices were
 * written anew for a file system; `drives(n)` says how many free drives the list has.
 */
export function wireLayout(fsSelect, profileSelect) {
  if (!profileSelect) return { choose() {}, drives() {} };
  const note = noteUnder(profileSelect);
  let free = 0;
  let picked = '';
  const say = () => {
    note.hidden = !(free === 1 && profileSelect.value === 'single');
    note.textContent = note.hidden
      ? ''
      : t('chassis.p_one_drive', 'A single drive has no second copy: if it fails, its files are lost.');
  };
  const choose = () => {
    const offered = [...profileSelect.options].map((o) => o.value);
    const kept = [picked, ELSEWHERE[picked]].find((v) => v && offered.includes(v));
    profileSelect.value = kept || bestLayout(fsSelect?.value || 'btrfs', free);
    say();
  };
  profileSelect.onchange = () => {
    picked = profileSelect.value;
    say();
  };
  return {
    choose,
    drives(n) {
      free = n;
      choose();
    },
  };
}
