/**
 * Opening a backup without Kiboto (later-backup-guide): a copy outside this Kiboto is a restic
 * repository, which the free restic program reads on any Windows, Mac or Linux computer. Settings ›
 * Backup gets an "Open without Kiboto" button on each copy: the steps for the computer at hand, with
 * this copy's address already in the commands, where its key is kept, and a recovery sheet to print.
 * The sheet never holds the key unless the person ticks that it should. docs/OPEN_A_BACKUP.md is the
 * same guide in full. Its words are a locale part of their own (bkguide), loaded when Backup lists
 * its copies.
 */
import { api } from '../api.js';
import { formatDateTime } from '../format.js';
import { loadTexts, t } from '../i18n.js';
import { escapeHtml } from '../utils.js';

await loadTexts('bkguide');

const FILE_TAG = 'kiboto'; // offsite_backup.FILE_TAG: every file backup carries it
const DOCTYPE = '<!DOCTYPE html>';
/** @typedef {'windows' | 'mac' | 'linux'} Os */
/** @type {Os[]} */
export const SYSTEMS = ['windows', 'mac', 'linux'];
const esc = (v) => escapeHtml(String(v ?? ''));

/** The computer this page is open on, as a first guess for the steps. */
export function guessOs(ua = typeof navigator === 'undefined' ? '' : navigator.userAgent || '') {
  if (/Windows/i.test(ua)) return 'windows';
  if (/Mac OS X|Macintosh/i.test(ua) && !/iPhone|iPad/i.test(ua)) return 'mac';
  return 'linux';
}

/** One literal argument for the shell of that system. @param {Os} os */
export function quote(value, os) {
  const v = String(value);
  return os === 'windows' ? `'${v.replace(/'/g, "''")}'` : `'${v.replace(/'/g, "'\\''")}'`;
}

/**
 * Where the copy is, as the other computer sees it. A USB disk under /mnt/disks/<name> shows up as a
 * drive letter, under /Volumes or under /media; a network or cloud address stays the same.
 * @param {string} location
 * @param {Os} os
 * @returns {{ repo: string, kind: 'disk' | 'network-disk' | 'here' | 'rest' | 'cloud' | 'other', disk: string }}
 */
export function whereOn(location, os) {
  const loc = String(location || '');
  if (loc.startsWith('rest:')) return { repo: loc, kind: 'rest', disk: '' };
  if (loc.startsWith('rclone:')) return { repo: loc, kind: 'cloud', disk: '' };
  const m = /^\/mnt\/(disks|remotes|addons)\/([^/]+)(?:\/(.*))?$/.exec(loc);
  if (m) {
    const [, root, disk, rest = ''] = m;
    const inside = rest.replace(/\/+$/, '');
    const kind = root === 'disks' ? 'disk' : 'network-disk';
    if (os === 'windows') return { repo: `D:\\${inside.replace(/\//g, '\\')}`, kind, disk };
    if (os === 'mac') return { repo: `/Volumes/${disk}${inside ? `/${inside}` : ''}`, kind, disk };
    return { repo: `/media/$USER/${disk}${inside ? `/${inside}` : ''}`, kind, disk };
  }
  if (loc.startsWith('/')) return { repo: loc, kind: 'here', disk: '' };
  return { repo: loc, kind: 'other', disk: '' };
}

/** The repository argument: $USER must stay outside the quotes on Linux. */
function repoArg(where, os) {
  if (os === 'linux' && where.repo.startsWith('/media/$USER/')) {
    return `"/media/$USER/${where.repo.slice('/media/$USER/'.length).replace(/(["\\$`])/g, '\\$1')}"`;
  }
  return quote(where.repo, os);
}

/** @param {Os} os */
function installLines(os, cloud) {
  if (os === 'windows') {
    return [
      t('bkg.win_install', 'Open PowerShell and install restic:'),
      `winget install --exact --id restic.restic${cloud ? '\nwinget install --exact --id Rclone.Rclone' : ''}`,
      t('bkg.win_install_alt', 'Without winget: download restic for Windows from restic.net and unzip it.'),
    ];
  }
  if (os === 'mac') {
    return [
      t('bkg.mac_install', 'Open Terminal and install restic with Homebrew:'),
      `brew install restic${cloud ? ' rclone' : ''}`,
      t('bkg.mac_install_alt', 'Without Homebrew: download restic for macOS from restic.net.'),
    ];
  }
  return [
    t('bkg.linux_install', 'Open a terminal and install restic (Debian and Ubuntu; Fedora: sudo dnf install):'),
    `sudo apt install restic${cloud ? ' rclone' : ''}`,
    '',
  ];
}

/** @param {Os} os */
function envLine(os, name, value) {
  return os === 'windows' ? `$env:${name} = ${quote(value, os)}` : `export ${name}=${quote(value, os)}`;
}

/**
 * The steps for one system, each a sentence and an optional command.
 * @param {any} repo a copy as /api/offsite lists it
 * @param {Os} os
 * @returns {{ text: string, code: string, note: string }[]}
 */
export function stepsFor(repo, os) {
  const where = whereOn(repo.location, os);
  const r = repoArg(where, os);
  const [installText, installCode, installNote] = installLines(os, where.kind === 'cloud');
  const steps = [{ text: installText, code: installCode, note: installNote }];
  steps.push(reachStep(repo, where, os));
  const target = os === 'windows' ? '"$HOME\\Restored"' : '~/Restored';
  steps.push({
    text: t('bkg.step_list', 'List the versions in the copy. restic asks for the password: paste the recovery key.'),
    code: `restic -r ${r} snapshots --tag ${FILE_TAG}`,
    note: t('bkg.step_list_note', 'The key does not show while you paste it. Nothing is written to the copy.'),
  });
  steps.push({
    text: t('bkg.step_restore', 'Bring back the newest version into a new folder:'),
    code: `restic -r ${r} restore latest --tag ${FILE_TAG} --target ${target}`,
    note: t(
      'bkg.step_restore_note',
      'The files keep their folders from the NAS, for example Restored{sep}mnt{sep}user{sep}Documents. For one folder only, add --include and its path.',
      { sep: os === 'windows' ? '\\' : '/' }
    ),
  });
  const first = (repo.paths || [])[0];
  if (first) {
    steps.push({
      text: t('bkg.step_one', 'Only one folder, for example {folder}:', { folder: first }),
      code: `restic -r ${r} restore latest --tag ${FILE_TAG} --target ${target} --include ${quote(first, os)}`,
      note: '',
    });
  }
  return steps;
}

/** The step that makes the copy reachable from the other computer. */
function reachStep(repo, where, os) {
  if (where.kind === 'disk') {
    return {
      text: t('bkg.reach_disk', 'Plug in the backup disk “{disk}”.', { disk: where.disk }),
      code: '',
      note:
        os === 'windows'
          ? t(
              'bkg.reach_disk_win',
              'Use its drive letter in place of D: below. Windows can’t read a disk formatted for Linux: use a Mac or Linux computer then.'
            )
          : t('bkg.reach_disk_unix', 'If the disk shows up under another name, use that name in the commands below.'),
    };
  }
  if (where.kind === 'network-disk') {
    return {
      text: t('bkg.reach_share', 'Connect the network folder “{disk}” on this computer.', { disk: where.disk }),
      code: '',
      note: t('bkg.reach_share_note', 'Use the place where it shows up in the commands below.'),
    };
  }
  if (where.kind === 'cloud') {
    return {
      text: t(
        'bkg.reach_cloud',
        'Save the cloud settings from the recovery kit as rclone.conf, then point rclone to it:'
      ),
      code:
        os === 'windows'
          ? '$env:RCLONE_CONFIG = "$HOME\\Downloads\\rclone.conf"'
          : 'export RCLONE_CONFIG=~/Downloads/rclone.conf',
      note: t('bkg.reach_cloud_note', 'The cloud settings are a key too: delete the file when you are done.'),
    };
  }
  if (where.kind === 'rest' && repo.rest_user) {
    return {
      text: t('bkg.reach_rest', 'The backup server asks who you are. Its password is in the recovery kit:'),
      code: `${envLine(os, 'RESTIC_REST_USERNAME', repo.rest_user)}\n${envLine(os, 'RESTIC_REST_PASSWORD', '<…>')}`,
      note: t('bkg.reach_rest_note', 'Put the password from the kit in place of <…>.'),
    };
  }
  if (where.kind === 'here') {
    return {
      text: t(
        'bkg.reach_here',
        'This copy is on this Kiboto’s own disks. Connect those disks to the other computer first.'
      ),
      code: '',
      note: '',
    };
  }
  return { text: t('bkg.reach_net', 'Make sure this computer can reach the backup server.'), code: '', note: '' };
}

function stepsHtml(steps) {
  return `<ol class="bkg-steps">${steps
    .map(
      (s) =>
        `<li><span>${esc(s.text)}</span>${s.code ? `<pre class="bkg-code"><code>${esc(s.code)}</code></pre>` : ''}${
          s.note ? `<span class="bkg-note">${esc(s.note)}</span>` : ''
        }</li>`
    )
    .join('')}</ol>`;
}

/** Where the key is kept, in one sentence. */
export function keyWhere(repo) {
  return repo.kit_saved_at
    ? t('bkg.key_saved', 'The key is in the recovery kit you saved on {date}, and in this Kiboto.', {
        date: formatDateTime(repo.kit_saved_at * 1000, { dateStyle: 'medium' }, ''),
      })
    : t('bkg.key_not_saved', 'The key is only in this Kiboto so far. Save the recovery kit now, outside this Kiboto.');
}

// the systems' own names, the same in every language
const OS_NAMES = { windows: 'Windows', mac: 'Mac', linux: 'Linux' };
const osName = (os) => OS_NAMES[os] || os;

/**
 * The guide in its dialog: the copy, where its key is, the steps for one system, and the sheet.
 * @param {any} repo
 * @param {Os} os
 */
export function guideHtml(repo, os) {
  return `<header class="snap-head"><h2 id="bkg-title">${esc(t('bkg.title', 'Open “{name}” without Kiboto', { name: repo.name }))}</h2>
    <button type="button" class="btn-pill-toggle is-small" data-bkg="close">${esc(t('bkg.close', 'Close'))}</button></header>
    <div class="snap-body bkg-body">
      <p class="snap-help">${esc(
        t(
          'bkg.intro',
          'This copy is a restic repository. restic is a free program that reads it on any Windows, Mac or Linux computer, so your files come back even if this Kiboto is gone.'
        )
      )}</p>
      <p class="bkg-key ${repo.kit_saved_at ? '' : 'is-warn'}">${esc(keyWhere(repo))}</p>
      <div class="bkg-os" role="group" aria-label="${esc(t('bkg.os_pick', 'The other computer'))}">${SYSTEMS.map(
        (s) =>
          `<button type="button" class="btn-pill-toggle is-small${s === os ? ' is-primary' : ''}" data-bkg-os="${s}" aria-pressed="${s === os}">${esc(osName(s))}</button>`
      ).join('')}</div>
      ${stepsHtml(stepsFor(repo, os))}
    </div>
    <section class="bkg-sheet" aria-labelledby="bkg-sheet-title">
        <h3 id="bkg-sheet-title">${esc(t('bkg.sheet_title', 'Recovery sheet'))}</h3>
        <p class="snap-help">${esc(
          t(
            'bkg.sheet_help',
            'A page to print or keep as a PDF: where the copy is, which folders it holds, where the key is kept, and these steps for all three systems.'
          )
        )}</p>
        <label class="bkg-check"><input type="checkbox" data-bkg-key> <span>${esc(t('bkg.with_key', 'Put the recovery key on the sheet'))}</span></label>
        <p class="bkg-warn" data-bkg-key-warn hidden>${esc(
          t(
            'bkg.with_key_warn',
            'Anyone who finds a sheet with the key can read the whole backup. Keep it locked away.'
          )
        )}</p>
        <div class="bkg-acts">
          <button type="button" class="btn-pill-toggle is-primary" data-bkg="sheet">${esc(t('bkg.save_sheet', 'Save your recovery sheet'))}</button>
          <button type="button" class="btn-pill-toggle" data-bkg="kit">${esc(t('bkg.kit', 'Recovery kit'))}</button>
        </div>
      </section>`;
}

/**
 * The recovery sheet as a page to print. The key is on it only when given.
 * @param {any} repo
 * @param {{ key?: string, now?: number }} [opts]
 */
export function sheetHtml(repo, { key = '', now = Date.now() } = {}) {
  const rows = [
    [t('bkg.s_name', 'Backup'), repo.name],
    [t('bkg.s_where', 'Where it is'), repo.location],
    [t('bkg.s_folders', 'Folders in it'), (repo.paths || []).join(', ')],
    [t('bkg.s_format', 'Format'), t('bkg.s_format_v', 'restic repository (restic.net), encrypted')],
  ];
  const keyPart = key
    ? `<p class="key"><strong>${esc(t('bkg.s_key', 'Recovery key'))}:</strong> <code>${esc(key)}</code></p>
       <p><strong>${esc(t('bkg.with_key_warn', 'Anyone who finds a sheet with the key can read the whole backup. Keep it locked away.'))}</strong></p>`
    : `<p>${esc(t('bkg.s_no_key', 'The recovery key is not on this sheet.'))} ${esc(keyWhere(repo))}</p>
       <p>${esc(t('bkg.s_kept', 'Where I keep the recovery kit:'))} ________________________________</p>`;
  const style = `body { font: 11pt/1.45 system-ui, sans-serif; color: black; margin: 24px; }
    h1 { font-size: 17pt; margin: 0 0 4px; } h2 { font-size: 12pt; margin: 18px 0 6px; border-bottom: 1px solid silver; }
    table { border-collapse: collapse; width: 100%; } th, td { text-align: left; padding: 3px 8px 3px 0; vertical-align: top; border-bottom: 1px solid gainsboro; }
    pre { white-space: pre-wrap; word-break: break-all; font-size: 9pt; border: 1px solid silver; padding: 6px; margin: 4px 0; }
    code { font-size: 10pt; word-break: break-all; } .muted, .bkg-note { color: dimgray; font-size: 9pt; display: block; }
    .key { border: 2px solid black; padding: 8px; } ol { padding-left: 20px; } li { margin-bottom: 6px; } section { break-inside: avoid-page; }
    @page { margin: 16mm; }`;
  return `${DOCTYPE}<html><head><meta charset="utf-8"><title>${esc(t('bkg.sheet_title', 'Recovery sheet'))}</title><style>${style}</style></head><body>
    <h1>${esc(t('bkg.sheet_title', 'Recovery sheet'))}: ${esc(repo.name)}</h1>
    <p class="muted">${esc(t('bkg.s_made', 'Made by Kiboto on {date}', { date: formatDateTime(now, { dateStyle: 'long' }, '') }))}</p>
    <table>${rows
      .filter(([, v]) => v)
      .map(([k, v]) => `<tr><th scope="row">${esc(k)}</th><td>${esc(v)}</td></tr>`)
      .join('')}</table>
    ${keyPart}
    ${SYSTEMS.map((s) => `<section><h2>${esc(osName(s))}</h2>${stepsHtml(stepsFor(repo, s))}</section>`).join('')}
    <p class="muted">${esc(t('bkg.s_more', 'The full guide: “Open a backup without Kiboto” (OPEN_A_BACKUP.md) in Kiboto’s documentation.'))}</p>
  </body></html>`;
}

/** Prints the sheet from a hidden frame (the print dialog offers "Save as PDF"). */
export function printSheet(html, doc = document) {
  doc.getElementById('bkg-print-frame')?.remove();
  const frame = doc.createElement('iframe');
  frame.id = 'bkg-print-frame';
  frame.className = 'bkg-print-frame';
  frame.title = t('bkg.sheet_title', 'Recovery sheet');
  frame.setAttribute('aria-hidden', 'true');
  frame.tabIndex = -1;
  frame.addEventListener('load', () => {
    const win = frame.contentWindow;
    if (!win) return;
    win.addEventListener('afterprint', () => frame.remove());
    win.focus();
    win.print();
  });
  frame.srcdoc = html;
  doc.body.append(frame);
  return frame;
}

/**
 * Opens the guide for one copy.
 * @param {any} repo
 * @param {{ onKit?: () => void, os?: Os }} [opts]
 */
export function openBackupGuide(repo, { onKit, os = /** @type {Os} */ (guessOs()) } = {}) {
  let dlg = /** @type {HTMLDialogElement | null} */ (document.getElementById('bkg-dialog'));
  if (!dlg) {
    dlg = document.createElement('dialog');
    dlg.id = 'bkg-dialog';
    dlg.className = 'snapshot-browser bkg-dialog';
    dlg.setAttribute('aria-labelledby', 'bkg-title');
    document.body.appendChild(dlg);
  }
  const box = dlg;
  let current = os;
  const draw = () => {
    box.innerHTML = guideHtml(repo, current);
  };
  box.onclose = () => document.getElementById('bkg-print-frame')?.remove();
  box.onchange = (e) => {
    const tick = /** @type {HTMLInputElement} */ (e.target);
    if (!tick.matches?.('[data-bkg-key]')) return;
    const warn = /** @type {HTMLElement | null} */ (box.querySelector('[data-bkg-key-warn]'));
    if (warn) warn.hidden = !tick.checked;
  };
  box.onclick = async (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    const pick = /** @type {HTMLElement | null} */ (el.closest('[data-bkg-os]'));
    if (pick) {
      current = /** @type {Os} */ (pick.dataset.bkgOs);
      draw();
      /** @type {HTMLElement | null} */ (box.querySelector(`[data-bkg-os="${current}"]`))?.focus();
      return;
    }
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-bkg]'))?.dataset.bkg;
    if (act === 'close') {
      if (typeof box.close === 'function') box.close();
      else box.removeAttribute('open');
    } else if (act === 'kit') onKit?.();
    else if (act === 'sheet') await saveSheet(repo, box);
  };
  draw();
  if (typeof box.showModal === 'function') box.showModal();
  else box.setAttribute('open', '');
  return box;
}

async function saveSheet(repo, box) {
  const withKey = /** @type {HTMLInputElement | null} */ (box.querySelector('[data-bkg-key]'))?.checked;
  let key = '';
  if (withKey) {
    try {
      key = (await api.get(`/api/offsite/repos/${encodeURIComponent(repo.id)}/key`))?.key || '';
    } catch (err) {
      const { showToast } = await import('../toast.js');
      showToast(/** @type {any} */ (err)?.message || t('bkg.key_failed', 'Could not read the key.'), 'error');
      return;
    }
  }
  printSheet(sheetHtml(repo, { key }));
}

/**
 * Adds "Open without Kiboto" to each copy Backup lists (offsite-backup.js loads this module then).
 * @param {HTMLElement} mount
 * @param {any[]} repos
 * @param {(repo: any) => void} onKit
 */
export function addGuideButtons(mount, repos, onKit) {
  for (const repo of repos || []) {
    if (!repo.initialized) continue;
    const kit = /** @type {HTMLElement | null} */ (
      mount.querySelector(`[data-off="kit"][data-id="${CSS.escape(String(repo.id))}"]`)
    );
    const repoRow = kit?.closest('.offsite-repo');
    const menu = repoRow?.querySelector('.offsite-more-menu');
    const host = menu || kit?.parentElement;
    if (!kit || host?.querySelector('[data-off-guide]')) continue;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = menu ? 'offsite-more-item' : 'btn-pill-toggle is-small';
    if (menu) btn.setAttribute('role', 'menuitem');
    btn.dataset.offGuide = repo.id;
    btn.textContent = t('bkg.open_without', 'Open without Kiboto');
    btn.title = t('bkg.open_without_title', 'How to get the files back on any computer, and a recovery sheet to print');
    btn.addEventListener('click', () => {
      menu?.closest('details.offsite-more')?.removeAttribute('open');
      openBackupGuide(repo, { onKit: () => onKit(repo) });
    });
    if (menu) {
      const forget = menu.querySelector('[data-off="forget"]');
      if (forget) menu.insertBefore(btn, forget);
      else menu.appendChild(btn);
    } else {
      kit.after(btn);
    }
  }
}
