/**
 * "Protect this Kiboto" (FEAT-01): a copy of the shares outside this box in one step. Pick where
 * it goes (a USB disk, another NAS, another Kiboto, or the cloud), keep or narrow the shares, and
 * it becomes an off-site backup (restic: versions, encrypted) that runs every night at 2:00; the
 * first run starts right away and the recovery kit is offered.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { showToast } from '../toast.js';
import { openCanvasDialog, closeCanvasDialog } from './kb-dialog.js';
import { offerRecoveryKit } from './offsite-backup.js';
import { appsEntryHtml } from './apps-in-backup.js';
import { addLateIcons } from '../icons/late-icons.js';

addLateIcons();

const KINDS = [
  {
    kind: 'usb',
    icon: '#i-disk',
    label: () => t('protect.usb', 'A USB disk'),
    help: () => t('protect.usb_help', 'Plugged into this Kiboto. Keep it somewhere else between backups if you can.'),
    short: () => t('protect.usb_short', 'Plug in and mount a USB drive on this Kiboto.'),
    setupTarget: ['mgmt-sec-storage', 'mgmt-pane-chassis-twin'],
  },
  {
    kind: 'nas',
    icon: '#i-storage',
    label: () => t('protect.nas', 'Another NAS'),
    help: () => t('protect.nas_help', 'A share of another NAS mounted here, best in another building.'),
    short: () => t('protect.nas_short', 'Mount a shared folder from another NAS in Remote storage.'),
    setupTarget: ['mgmt-sec-storage', 'mgmt-pane-storage-remotes'],
  },
  {
    kind: 'kiboto',
    icon: '#i-shield',
    label: () => t('protect.kiboto', 'Another Kiboto'),
    help: () =>
      t(
        'protect.kiboto_help',
        "A Kiboto paired with this one, best in another home. The copy is encrypted: the other Kiboto can't read it."
      ),
    short: () => t('protect.kiboto_short', 'Pair another Kiboto under Away from home.'),
    setupTarget: ['mgmt-sec-away', 'mgmt-pane-network-wireguard'],
  },
  {
    kind: 'cloud',
    icon: '#i-cloud',
    label: () => t('protect.cloud', 'The cloud'),
    help: () => t('protect.cloud_help', 'A cloud storage account set up in Remote storage.'),
    short: () => t('protect.cloud_short', 'Connect a cloud storage account in Remote storage.'),
    setupTarget: ['mgmt-sec-storage', 'mgmt-pane-storage-remotes'],
  },
];

/** Shares left unticked at first: Docker's image and VM disks (system), installers (isos). They
 * are large, change all the time or can be downloaded again; anyone can still tick them. */
export const UNTICKED_SHARES = new Set(['system', 'isos']);

/** Where the backup goes inside the chosen destination. */
export function locationFor(kind, target) {
  return kind === 'cloud' ? `rclone:${target}:kiboto-backup` : `${String(target).replace(/\/+$/, '')}/kiboto-backup`;
}

/** A place to pick: a path or remote name, or {value, label} (a paired Kiboto: its id and name). */
const option = (o) => (typeof o === 'string' ? { value: o, label: o } : o);

export function guideHtml(dest, shares, apps = null) {
  const readyCards = [];
  const setupRows = [];
  for (const k of KINDS) {
    const options = ((dest && dest[k.kind]) || []).map(option);
    if (options.length) {
      for (const o of options) {
        readyCards.push(
          html`<label class="protect-dest-card">
            <input type="radio" name="target" value="${k.kind}|${o.value}" class="protect-dest-radio" />
            <span class="protect-dest-icon" aria-hidden="true"><svg class="ic"><use href="${k.icon}" /></svg></span>
            <span class="protect-dest-info">
              <span class="protect-dest-title">${o.label}</span>
              <span class="protect-dest-sub">${k.label()} — ${k.help()}</span>
            </span>
            <span class="protect-ready-badge">${t('protect.ready', 'Ready')}</span>
          </label>`
        );
      }
    } else {
      setupRows.push(
        html`<li class="protect-setup-row">
          <span class="protect-setup-icon" aria-hidden="true"><svg class="ic"><use href="${k.icon}" /></svg></span>
          <span class="protect-setup-info">
            <span class="protect-setup-title">${k.label()}</span>
            <span class="protect-setup-sub">${k.short()}</span>
          </span>
          <button type="button" class="protect-setup-link" data-protect-setup="${k.kind}">${t('protect.setup_link', 'Set up ›')}</button>
        </li>`
      );
    }
  }

  const readyBlock = readyCards.length ? html`<div class="protect-ready-list">${readyCards}</div>` : '';
  const setupBlock = setupRows.length
    ? html`<ul class="protect-setup-list" aria-label="${t('protect.setup_list_label', 'Destination types to set up')}">${setupRows}</ul>`
    : '';

  const folderRows = (shares || []).map((s) => {
    const on = !UNTICKED_SHARES.has(String(s.name).toLowerCase());
    return html`<label class="protect-folder-row">
      <span class="protect-folder-label">
        <svg class="ic ic-14 protect-folder-ic" aria-hidden="true"><use href="#i-folder" /></svg>
        <span class="protect-folder-name">${s.name}</span>
      </span>
      <input type="checkbox" role="switch" class="sth-switch" name="paths" value="${s.path}" ${on ? html`checked` : ''} />
    </label>`;
  });
  const appsMarkup = appsEntryHtml(apps);

  const more = html`<details class="protect-more">
    <summary><span class="protect-more-title">${t('protect.more', 'More options')}</span><span class="protect-more-summary">${t('protect.more_summary', '7 daily · 4 weekly · 12 monthly')}</span></summary>
    <div class="protect-more-body">
      <label class="protect-field">
        <span>${t('protect.hour', 'Every night at (hour, 0–23)')}</span>
        <input name="hour" type="number" min="0" max="23" value="2" class="tz-select-input" />
      </label>
      <div class="protect-keep">
        <span class="protect-keep-label">${t('protect.keep', 'Versions kept')}</span>
        <div class="protect-keep-grid">
          <label class="protect-field"><span>${t('offsite.daily', 'Daily versions')}</span><input name="daily" type="number" min="0" max="1000" value="7" class="tz-select-input" /></label>
          <label class="protect-field"><span>${t('offsite.weekly', 'Weekly')}</span><input name="weekly" type="number" min="0" max="1000" value="4" class="tz-select-input" /></label>
          <label class="protect-field"><span>${t('offsite.monthly', 'Monthly')}</span><input name="monthly" type="number" min="0" max="1000" value="12" class="tz-select-input" /></label>
        </div>
      </div>
      <label class="protect-field">
        <span>${t('protect.custom', 'Somewhere else (a folder under /mnt, or rclone:account:folder)')}</span>
        <input name="custom" maxlength="300" placeholder="/mnt/disks/usb/kiboto" class="tz-select-input" />
      </label>
      <p class="offsite-meta">${t('protect.custom_help', 'Used when no place above is picked. A backup server with a user name and password is set up under Backup › Copies elsewhere.')}</p>
    </div>
  </details>`;

  return html`<form class="kb-dialog-form protect-form" data-protect-form>
    <div class="kb-dialog-body protect-body">
      <p class="protect-intro" id="protect-nas-sub">${t('protect.intro', 'A copy of your shares outside this Kiboto, with versions and encryption, every night at 2:00.')}</p>
      <section class="protect-sec" aria-labelledby="protect-where-heading">
        <h3 class="protect-sec-title" id="protect-where-heading">${t('protect.where_heading', 'Where to keep the copy')}</h3>
        ${readyBlock}
        ${setupBlock}
      </section>
      <section class="protect-sec" aria-labelledby="protect-folders-heading">
        <h3 class="protect-sec-title" id="protect-folders-heading">${t('protect.folders_heading', 'Folders to protect')}</h3>
        <div class="protect-folder-list">${folderRows}${raw(appsMarkup)}</div>
      </section>
      ${more}
    </div>
    <footer class="kb-dialog-foot">
      <button type="button" class="btn-pill-toggle is-small" data-dialog-close>${t('common.cancel', 'Cancel')}</button>
      <button type="submit" class="btn-pill-toggle is-primary is-small">${t('protect.title', 'Protect this Kiboto')}</button>
    </footer>
  </form>`;
}

/** The More options: the hour and the versions kept (empty fields keep the defaults). */
export function scheduleOf(f) {
  const n = (k, d) => (f.get(k) === null || f.get(k) === '' ? d : Math.max(0, Math.round(Number(f.get(k)))));
  return {
    hour: Math.min(23, n('hour', 2)),
    keep: { daily: n('daily', 7), weekly: n('weekly', 4), monthly: n('monthly', 12) },
  };
}

/** Turns the form into an off-site backup; returns its id. A paired Kiboto gives the space first. */
export async function protect(form, names = {}) {
  const f = new FormData(form);
  const custom = String(f.get('custom') || '').trim();
  const target = String(f.get('target') || '') || (custom ? `custom|${custom}` : '');
  const paths = f.getAll('paths').map(String);
  const apps = f.get('apps') === 'on'; // "Apps and their data" (ADR 0008)
  if (!target) throw new Error(t('protect.pick', 'Pick where the copy goes.'));
  if (!paths.length && !apps) throw new Error(t('protect.pick_shares', 'Pick at least one share.'));
  const [kind, place] = [target.slice(0, target.indexOf('|')), target.slice(target.indexOf('|') + 1)];
  const { hour, keep } = scheduleOf(f);
  let id;
  if (kind === 'kiboto') {
    // the paired box gives space and the backup is made there (the buddy flow); then the schedule
    await api.post(`/api/fleet/peers/${encodeURIComponent(place)}/backup`, { paths });
    id = `buddy-${place.slice(0, 8)}`;
    const repo = ((await api.get('/api/offsite'))?.repos || []).find((r) => r.id === id);
    if (repo)
      await api.put('/api/offsite/repos', { id, name: repo.name, location: repo.location, paths, keep, hour, apps });
  } else {
    id = `protect-${kind}-${Date.now().toString(36)}`;
    const label =
      kind === 'custom' ? t('protect.custom_name', 'Backup') : (KINDS.find((k) => k.kind === kind) || KINDS[0]).label();
    await api.put('/api/offsite/repos', {
      id,
      name: `${label}: ${names[place] || place}`,
      location: kind === 'custom' ? place : locationFor(kind, place),
      paths,
      keep,
      hour,
      apps,
    });
    await api.post(`/api/offsite/repos/${encodeURIComponent(id)}/init`, {});
  }
  await api.post(`/api/offsite/repos/${encodeURIComponent(id)}/backup`, {});
  return id;
}

/** Native Canvas <dialog class="kb-dialog kb-dialog--lg"> for Protect this Kiboto. */
function guideDialog() {
  let dlg = /** @type {HTMLDialogElement | null} */ (document.getElementById('protect-nas'));
  if (!dlg || dlg.tagName !== 'DIALOG') {
    dlg?.remove();
    dlg = document.createElement('dialog');
    dlg.id = 'protect-nas';
    dlg.className = 'kb-dialog kb-dialog--lg protect-dialog';
    dlg.setAttribute('aria-labelledby', 'protect-nas-title');
    dlg.setAttribute('aria-describedby', 'protect-nas-sub');
    dlg.innerHTML = html`<header class="kb-dialog-head">
      <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic"><use href="#i-shield" /></svg></span>
      <div class="kb-dialog-titles">
        <h2 class="kb-dialog-title" id="protect-nas-title">${t('protect.title', 'Protect this Kiboto')}</h2>
      </div>
      <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">×</button>
    </header>
    <div class="protect-content"></div>`;
    document.body.appendChild(dlg);
  }
  return dlg;
}

export function closeGuide(host = document.getElementById('protect-nas')) {
  if (!host) return;
  if (host.tagName === 'DIALOG') {
    closeCanvasDialog(/** @type {HTMLDialogElement} */ (host));
  } else {
    host.classList.remove('open');
    host.style.display = 'none';
  }
}

export async function openProtectGuide(preselect = '') {
  const dlg = guideDialog();
  let names = {};
  const slot = /** @type {HTMLElement} */ (dlg.querySelector('.protect-content'));
  slot.innerHTML = html`<div class="kb-dialog-body"><p class="offsite-meta">${t('ui.loading', 'Loading…')}</p></div>`;
  openCanvasDialog(dlg);
  try {
    const [dest, sh, fleet, offsite] = await Promise.all([
      api.get('/api/offsite/destinations'),
      api.get('/api/storage/shares').catch(() => ({ shares: [] })),
      Promise.resolve()
        .then(() => api.get('/api/fleet'))
        .catch(() => null), // only who may set the system up reads it
      api.get('/api/offsite').catch(() => null), // the apps there are, for "Apps and their data"
    ]);
    const shares = (sh.shares || []).filter((s) => s.mountpoint).map((s) => ({ name: s.name, path: s.mountpoint }));
    const peers = (fleet?.peers || []).map((p) => ({
      value: p.id,
      label: p.name || t('protect.kiboto', 'Another Kiboto'),
    }));
    names = Object.fromEntries(peers.map((p) => [p.value, p.label]));
    slot.innerHTML = guideHtml({ ...dest, kiboto: peers }, shares, offsite?.apps);
    // a disk just plugged in comes chosen (Backup 5); when no preselect is passed, default to the
    // first ready destination; an explicit preselect that is not offered chooses nothing.
    const radios = /** @type {HTMLInputElement[]} */ ([...slot.querySelectorAll('input[name="target"]')]);
    const chosen = preselect ? radios.find((r) => r.value === preselect) : radios[0];
    if (chosen) chosen.checked = true;
  } catch (err) {
    slot.innerHTML = html`<div class="kb-dialog-body"><p class="fw-error" role="alert">${err.message || String(err)}</p></div>
      <footer class="kb-dialog-foot"><button type="button" class="btn-pill-toggle is-small" data-dialog-close>${t('common.close', 'Close')}</button></footer>`;
    return dlg;
  }
  slot.querySelectorAll('[data-protect-setup]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const kind = /** @type {HTMLElement} */ (btn).dataset.protectSetup;
      const spec = KINDS.find((k) => k.kind === kind);
      closeGuide(dlg);
      if (spec) {
        /** @type {any} */ (window).openManagementSection?.(spec.setupTarget[0], spec.setupTarget[1]);
      }
    });
  });
  slot.querySelector('[data-protect-form]')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const id = await protect(e.target, names);
      closeGuide(dlg);
      showToast(
        t(
          'protect.done',
          'Protection is set up and the first backup has started; it shows in Tasks. Save the recovery kit now.'
        ),
        'success'
      );
      await offerRecoveryKit({ id });
    } catch (err) {
      showToast(err.message || String(err), 'error');
    }
  });
  return dlg;
}
