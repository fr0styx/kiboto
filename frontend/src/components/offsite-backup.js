/**
 * Offsite backup with restic: versioned, deduplicated, encrypted (Batch 6).
 */
import { applyNeeds } from './backup-needs.js';
import { api } from '../api.js';
import { escapeHtml, copyTextToClipboard } from '../utils.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast, showDangerConfirm } from '../toast.js';
import { formatBytes, formatDateTime } from '../format.js';
import { openRestoreBox } from './restore-box.js';
import { issueText } from './backup-verdict.js';
import { appsEntryHtml, appsLine, appsStopHtml, databaseMessages } from './apps-in-backup.js';

const when = (ts) => (ts ? formatDateTime(ts * 1000) : t('offsite.never', 'never'));

export function coverageMessages(r, { compact = false } = {}) {
  const reasons = new Set(r.backup_gaps || []);
  if (r.check_failed) reasons.add('check_failed');
  if (r.apps_outside?.length) reasons.add('excluded');
  if (compact && r.database_exports?.some((d) => d.ok === false)) reasons.delete('database');
  const messages = Array.from(reasons, (kind) => issueText({ kind, name: r.name }));
  messages.push(...databaseMessages(r.database_exports));
  if (
    (r.backup_gaps?.length ||
      r.apps_outside?.length ||
      r.check_failed ||
      r.last_unreadable ||
      r.last_result?.startsWith('failed')) &&
    r.last_complete_backup
  )
    messages.push(
      t('offsite.last_complete', 'Last backup without warnings on {when}', { when: when(r.last_complete_backup) })
    );
  return messages;
}

function coverageLine(r) {
  const messages = coverageMessages(r);
  return messages.length ? `<span class="offsite-meta">${escapeHtml(messages.join(' '))}</span>` : '';
}

export function reposHtml(data) {
  if (!data.available) {
    return `<p class="offsite-note">${escapeHtml(t('offsite.unavailable', 'This image has no restic; update Kiboto to use offsite backups.'))}</p>`;
  }
  const rows = (data.repos || [])
    .map(
      (r) => `<li class="offsite-repo">
      <div class="offsite-repo-main">
        <span class="offsite-repo-name">${escapeHtml(r.name)}</span>
        <span class="offsite-meta">${escapeHtml(r.location)} · ${escapeHtml(t('offsite.folders_n', '{n} folders', { n: r.paths.length }))} · ${escapeHtml(
          t('offsite.keep_rule', 'keeps {d} daily, {w} weekly, {m} monthly', {
            d: r.keep.daily,
            w: r.keep.weekly,
            m: r.keep.monthly,
          })
        )}</span>
        <span class="offsite-meta">${escapeHtml(t('offsite.last', 'Last backup {b} · last check {c}', { b: when(r.last_backup), c: when(r.last_check) }))}${
          r.last_result && r.last_result !== 'ok' ? ` · <strong>${escapeHtml(r.last_result)}</strong>` : ''
        }${r.initialized && !r.kit_saved_at ? ` · <strong class="offsite-kit-missing">${escapeHtml(t('offsite.kit_missing', 'Recovery kit not saved'))}</strong>` : ''}${
          r.last_unreadable
            ? ` · <strong>${escapeHtml(t('offsite.unreadable', '{n} files could not be read', { n: r.last_unreadable }))}</strong>`
            : ''
        }</span>
        ${coverageLine(r)}
        ${lockLine(r)}
        ${appsLine(r, data.apps)}
        ${r.append_only ? `<span class="offsite-meta">${escapeHtml(t('offsite.append_only', 'The backup server only adds versions (append-only), so old ones stay there until its owner removes them.'))}</span>` : ''}
        ${r.plain_http ? `<span class="offsite-meta"><strong>${escapeHtml(t('offsite.plain_http', 'This address is outside your network and uses plain http: the backup password travels in the clear. Reach it over Tailscale, or use rest:https://.'))}</strong></span>` : ''}
        ${r.same_disk ? `<span class="offsite-meta"><strong>${escapeHtml(t('offsite.same_disk', 'Same storage as the folders it protects: a failed disk, a theft or a fire takes both. Use a USB disk, another NAS or the cloud.'))}</strong></span>` : ''}
      </div>
      <div class="offsite-actions">
        ${r.initialized && !r.kit_saved_at ? `<button type="button" class="btn-pill-toggle is-small is-warn offsite-kit-cta" data-off="kit" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.kit_download', 'Download recovery kit'))}</button>` : ''}
        <button type="button" class="btn-pill-toggle is-small" data-off="backup" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.backup_now', 'Back up now'))}</button>
        <button type="button" class="btn-pill-toggle is-small" data-off="versions" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.restore_versions', 'Restore / Versions'))}</button>
        <details class="offsite-more">
          <summary class="btn-pill-toggle is-small is-ghost offsite-more-btn" aria-label="${escapeHtml(t('common.more_actions', 'More actions'))}">⋯</summary>
          <div class="offsite-more-menu" role="menu">
            <button type="button" class="offsite-more-item" role="menuitem" data-off="check" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.verify', 'Verify'))}</button>
            ${r.lock_days ? `<button type="button" class="offsite-more-item" role="menuitem" data-off="lockcheck" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.lock_check', 'Check the lock'))}</button>` : ''}
            ${!(r.initialized && !r.kit_saved_at) ? `<button type="button" class="offsite-more-item" role="menuitem" data-off="kit" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.kit', 'Recovery kit'))}</button>` : ''}
            <button type="button" class="offsite-more-item" role="menuitem" data-off="everything" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.restore_everything', 'Bring back everything'))}</button>
            <button type="button" class="offsite-more-item is-danger" role="menuitem" data-off="forget" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.forget', 'Forget'))}</button>
          </div>
        </details>
      </div>
    </li>`
    )
    .join('');
  return `<ul class="offsite-list">${rows || `<li class="offsite-note">${escapeHtml(t('offsite.none', 'No offsite backup yet.'))}</li>`}</ul>`;
}

export function formHtml(shares, apps = null) {
  return `<form class="offsite-form" data-off-form>
    <label>${escapeHtml(t('offsite.name', 'Name'))}<input name="name" required maxlength="80" placeholder="${escapeHtml(t('offsite.name_ph', 'USB disk at the office'))}"></label>
    <label>${escapeHtml(t('offsite.destination', 'Destination'))}<input name="location" required placeholder="/mnt/disks/usb/kiboto · rclone:mycloud:kiboto · rest:http://friend-nas:8000/backup/"></label>
    <div class="offsite-rest" data-off-rest hidden>
      <label>${escapeHtml(t('offsite.rest_user', 'User name on the backup server'))}<input name="rest_user" maxlength="64" autocomplete="off"></label>
      <label>${escapeHtml(t('offsite.rest_password', 'Password on the backup server'))}<input name="rest_password" type="password" maxlength="256" autocomplete="new-password"></label>
    </div>
    <div class="offsite-folders-sec" role="group" aria-labelledby="offsite-folders-heading">
      <div class="offsite-sec-title" id="offsite-folders-heading">${escapeHtml(t('offsite.what', 'Folders to back up'))}</div>
      <div class="offsite-folder-list">${shares
        .map(
          (s) =>
            `<label class="offsite-folder-row offsite-folder-chip"><span class="protect-folder-name">${escapeHtml(s.name)}</span><input type="checkbox" role="switch" class="sth-switch" name="paths" value="${escapeHtml(s.path)}"></label>`
        )
        .join('')}${appsEntryHtml(apps)}</div>
    </div>
    <label>${escapeHtml(t('offsite.daily', 'Daily versions'))}<input name="daily" type="number" min="0" max="1000" value="7"></label>
    <label>${escapeHtml(t('offsite.weekly', 'Weekly'))}<input name="weekly" type="number" min="0" max="1000" value="4"></label>
    <label>${escapeHtml(t('offsite.monthly', 'Monthly'))}<input name="monthly" type="number" min="0" max="1000" value="12"></label>
    <label>${escapeHtml(t('offsite.hour', 'Every day at'))}<input name="hour" type="number" min="0" max="23" value="2"></label>
    <div class="offsite-lock" data-off-lock hidden>
      <details class="offsite-lock-more">
        <summary>${escapeHtml(t('offsite.lock_more', 'Lock each copy in the bucket (for experts)'))}</summary>
        <div class="offsite-lock-body">
          <p class="offsite-note">${escapeHtml(t('offsite.lock_intro', "To lock a cloud copy so nobody can delete it, not even with this Kiboto's keys:"))}</p>
          <ol class="offsite-lock-steps">
            <li>${escapeHtml(t('offsite.lock_step1', 'Create the bucket with Object Lock on (Backblaze calls it File Lock).'))}</li>
            <li>${escapeHtml(t('offsite.lock_step2', 'Set a default retention in Compliance mode, for example 30 days.'))}</li>
            <li>${escapeHtml(t('offsite.lock_step3', 'Add a lifecycle rule that removes old versions once the lock ends.'))}</li>
            <li>${escapeHtml(t('offsite.lock_step4', 'Enter the same number of days here.'))}</li>
          </ol>
          <label>${escapeHtml(t('offsite.lock_days', 'Days the bucket locks each copy (0 = not locked)'))}<input name="lock_days" type="number" min="0" max="3650" value="0"></label>
          <p class="offsite-note">${escapeHtml(t('offsite.lock_works', 'Works with Backblaze B2, Wasabi, Amazon S3 and other S3 services.'))}</p>
        </div>
      </details>
    </div>
    <button type="submit" class="btn-pill-toggle is-primary">${escapeHtml(t('offsite.add', 'Add the copy'))}</button>
  </form>`;
}

/** The lock of a cloud copy (FEAT-03): how long the newest copy is locked, and what the bucket said. */
export function lockLine(r) {
  if (!r.lock_days) return '';
  const parts = [
    r.locked_until
      ? t('offsite.locked_until', 'Cloud copy locked until {date}', { date: formatDateTime(r.locked_until * 1000) })
      : t('offsite.locked_days_after', 'Each copy is locked for {n, plural, one {# day} other {# days}}', {
          n: r.lock_days,
        }),
  ];
  const c = r.lock_check;
  let warn = false;
  if (!c) parts.push(t('offsite.lock_not_checked', "the bucket's lock is not checked yet"));
  else if (c.error || !c.ok) {
    warn = true;
    parts.push(
      t('offsite.lock_failed', 'the bucket is not confirmed as locked: {why}', {
        why: c.error || c.note || t('offsite.lock_off', 'Object Lock is off'),
      })
    );
  } else if (c.days < r.lock_days) {
    warn = true;
    parts.push(
      t('offsite.lock_short', 'but the bucket locks for only {n, plural, one {# day} other {# days}}', { n: c.days })
    );
  } else
    parts.push(
      t('offsite.lock_ok', 'bucket checked {when}: {mode}, {n, plural, one {# day} other {# days}}', {
        when: when(c.at),
        mode: c.mode || '',
        n: c.days,
      })
    );
  const text = escapeHtml(parts.join(' · '));
  return `<span class="offsite-meta">${warn ? `<strong>${text}</strong>` : text}</span>`;
}

/** What happens when a USB disk with a backup on it is plugged in (FEAT-07). */
export function usbSettingsHtml(settings, usb = null) {
  if (!settings) return '';
  const autoSupported = usb?.auto_backup_supported !== false;
  const autoReason =
    usb?.auto_backup_reason ||
    t(
      'usb.auto_unsupported',
      'Automatic backup on USB plug-in is not available on Kiboto OS because USB drives are only mounted when you open them.'
    );
  // each a row with its switch at the end (the SettingsBackupCopies board), not bare checkboxes
  const row = (name, on, words, disabled = false, describedBy = '') =>
    `<label class="offsite-usb-row${disabled ? ' is-disabled' : ''}"><span>${escapeHtml(words)}</span><input type="checkbox" role="switch" class="sth-switch" name="${name}"${on && !disabled ? ' checked' : ''}${disabled ? ' disabled' : ''}${describedBy ? ` aria-describedby="${describedBy}"` : ''}></label>`;
  return `<div class="offsite-usb" data-off-usb>
    ${row('usb_offer', settings.offer, t('usb.setting_offer', 'When a USB disk is plugged in, offer to back up to it or import its photos'))}
    ${row('usb_auto_backup', autoSupported ? settings.auto_backup : false, t('usb.setting_auto', 'Back up to a USB disk by itself as soon as it is plugged in'), !autoSupported, autoSupported ? '' : 'usb-auto-unsupported')}
    ${autoSupported ? '' : `<p class="offsite-meta" id="usb-auto-unsupported" data-usb-auto-note>${escapeHtml(autoReason)}</p>`}
  </div>`;
}

/** The USB disks card: its switches and the disks plugged in; '' when there is neither. */
export function usbCardHtml(settings, usb) {
  const inner = usbSettingsHtml(settings, usb) + usbDisksHtml(usb);
  if (!inner) return '';
  return `<section class="offsite-usb-card" aria-labelledby="offsite-usb-title"><h4 class="offsite-usb-title" id="offsite-usb-title">${escapeHtml(
    t('usb.card_title', 'USB disks')
  )}</h4>${inner}</section>`;
}

/** On a machine set up for Kiboto, the USB disks it opens and ejects itself (hardware/usb_mount.py). */
export function usbDisksHtml(usb) {
  if (!usb || !usb.opens_disks) return '';
  const open = (usb.disks || []).map(
    (
      d
    ) => `<li class="offsite-usb-disk"><span>${escapeHtml(d.name || d.path)} <span class="offsite-meta">${escapeHtml(d.path)}</span></span>
      <button type="button" class="btn-pill-toggle is-small" data-usb-eject="${escapeHtml(d.path)}">${escapeHtml(t('usb.eject', 'Eject'))}</button></li>`
  );
  const closed = (usb.can_open || []).map(
    (
      d
    ) => `<li class="offsite-usb-disk"><span>${escapeHtml(d.label || d.device)} <span class="offsite-meta">${escapeHtml(`${d.fs} · ${formatBytes(d.size_bytes)}`)}</span></span>
      <button type="button" class="btn-pill-toggle is-small" data-usb-open="${escapeHtml(d.device)}">${escapeHtml(t('usb.open', 'Use this disk'))}</button></li>`
  );
  const none = !open.length && !closed.length;
  return `<div class="offsite-usb-disks" data-usb-disks>
    <div class="offsite-meta">${escapeHtml(none ? t('usb.none', 'No USB disk is plugged in.') : t('usb.disks_help', 'USB disks plugged into this machine. Eject a disk before you unplug it.'))}</div>
    ${none ? '' : `<ul class="offsite-usb-list">${open.join('')}${closed.join('')}</ul>`}
  </div>`;
}

/** Opens or ejects the disk a button names, then draws the backups again. */
export async function usbDiskAction(btn, redraw) {
  const device = btn.getAttribute('data-usb-open');
  const path = btn.getAttribute('data-usb-eject');
  btn.setAttribute('disabled', '');
  try {
    if (device) {
      const res = await api.post('/api/usb/open', { device });
      showToast(t('usb.opened', 'The disk is open at {path}.', { path: res.path }), 'success');
    } else if (path) {
      await api.post('/api/usb/eject', { path });
      showToast(t('usb.ejected', 'The disk can be unplugged now.'), 'success');
    }
    await redraw();
  } catch (err) {
    btn.removeAttribute('disabled');
    showToast(err.message || String(err), 'error');
  }
}

export function isLockable(value) {
  return String(value || '')
    .trim()
    .startsWith('rclone:');
}

export function isRestLocation(value) {
  return String(value || '')
    .trim()
    .startsWith('rest:');
}

/** The REST server's user and password, sent only for a rest: destination. */
export function restSignIn(f) {
  if (!isRestLocation(f.get('location'))) return {};
  return { rest_user: String(f.get('rest_user') || '').trim(), rest_password: String(f.get('rest_password') || '') };
}

function slug(name) {
  return (
    String(name)
      .toLowerCase()
      .normalize('NFKD')
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 40) || `backup-${Date.now()}`
  );
}

/** REL-17: without its key nobody can read the backup, so the full kit leaves the NAS right away,
 * and the Overview keeps asking until it has been saved. */
export async function offerRecoveryKit(repo, onSaved = null) {
  let kit;
  try {
    kit = await api.get(`/api/offsite/repos/${encodeURIComponent(repo.id)}/kit`);
  } catch (e) {
    showToast(t('offsite.added', 'Offsite backup ready. Keep a copy of its recovery key somewhere safe.'), 'success');
    return;
  }
  const saved = async () => {
    await api.post(`/api/offsite/repos/${encodeURIComponent(repo.id)}/kit-saved`, {}).catch(() => {});
    if (onSaved) onSaved();
  };
  showConfirmToast(
    t('offsite.kit_title', 'Save the recovery key now'),
    t(
      'offsite.kit_msg_full',
      'Without this kit nobody can read the backup, not even you, if this Kiboto is lost or broken. It holds the key, where the backup is and how to restore it. Keep it outside this Kiboto: in a password manager, on a USB stick or printed.'
    ),
    async () => {
      downloadText(kit.filename || `kiboto-recovery-${repo.id}.txt`, kit.text);
      await saved();
    },
    // Closing the window (its Cancel slot, Escape, the × and a click outside) saves nothing and
    // marks nothing (SET-06). "Copy the kit" sat in that slot, so each of them copied the kit,
    // marked it saved, and the Overview stopped reminding.
    null,
    {
      okText: t('offsite.kit_download', 'Download recovery kit'),
      cancelText: t('offsite.kit_later', 'Not now'),
      ejectText: escapeHtml(t('offsite.kit_copy_all', 'Copy the kit')),
      ejectClass: 'btn-pill-toggle is-small',
      destructive: false,
      onEject: async () => {
        await copyTextToClipboard(kit.text);
        showToast(t('offsite.kit_copied', 'Recovery kit copied. Paste it into your password manager.'), 'info');
        await saved();
      },
    }
  );
}

function downloadText(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Settings' "Where to" picker (mkt-e) for each mount it was given to, kept for the redraws below. */
const pickers = new WeakMap();

/**
 * @param {HTMLElement | null} mount
 * @param {(() => Promise<any>) | null} [where] loads the "Where to" picker (offsite-presets.js); only
 *   Settings gives it, so its words stay that window's
 */
export async function renderOffsite(mount, where = null) {
  if (!mount) return;
  if (where) pickers.set(mount, where);
  where = pickers.get(mount) || null;
  let data;
  let shares;
  let usb;
  try {
    data = await api.get('/api/offsite');
    const sh = await api.get('/api/storage/shares').catch(() => ({ shares: [] }));
    usb = await api.get('/api/usb/disks').catch(() => null);
    shares = (sh.shares || []).filter((s) => s.mountpoint).map((s) => ({ name: s.name, path: s.mountpoint }));
  } catch (e) {
    mount.textContent = e.message || String(e);
    return;
  }
  mount.innerHTML =
    reposHtml(data) +
    (data.available ? connectKitHtml() + formHtml(shares, data.apps) + appsStopHtml(data.apps) : '') +
    usbCardHtml(data.available ? usb && usb.settings : null, usb);
  if ((data.repos || []).some((r) => r.initialized)) {
    // "Open without Kiboto" on each copy (later-backup-guide): a module with words of its own
    import('./backup-guide.js')
      .then((m) => m.addGuideButtons(mount, data.repos, (repo) => offerRecoveryKit(repo, () => renderOffsite(mount))))
      .catch(() => {});
  }
  mount
    .querySelectorAll('[data-usb-open], [data-usb-eject]')
    .forEach((btn) =>
      btn.addEventListener('click', () => usbDiskAction(/** @type {HTMLElement} */ (btn), () => renderOffsite(mount)))
    );
  applyNeeds(mount);
  mount.querySelector('[data-off-stop]')?.addEventListener('change', async (e) => {
    const box = /** @type {HTMLInputElement} */ (e.target);
    const name = box.getAttribute('data-app-stop');
    if (!name) return;
    try {
      await api.put(`/api/offsite/apps/${encodeURIComponent(name)}/stop`, { stop: box.checked });
    } catch (err) {
      box.checked = !box.checked;
      showToast(err.message || String(err), 'error');
    }
  });
  mount.querySelector('[data-off-usb]')?.addEventListener('change', async (e) => {
    const box = /** @type {HTMLInputElement} */ (e.target);
    const key = box.name === 'usb_auto_backup' ? 'auto_backup' : 'offer';
    try {
      await api.put('/api/usb/settings', { [key]: box.checked });
    } catch (err) {
      box.checked = !box.checked;
      showToast(err.message || String(err), 'error');
    }
  });
  const form = mount.querySelector('[data-off-form]');
  const location = /** @type {HTMLInputElement | null} */ (form?.querySelector('[name="location"]') || null);
  const restBox = /** @type {HTMLElement | null} */ (form?.querySelector('[data-off-rest]') || null);
  const lockBox = /** @type {HTMLElement | null} */ (form?.querySelector('[data-off-lock]') || null);
  if (location && restBox && lockBox) {
    // FEAT-08: a restic REST server (another Kiboto's backup-target app) takes a sign-in;
    // FEAT-03: a cloud remote can be a locked bucket
    location.addEventListener('input', () => {
      restBox.hidden = !isRestLocation(location.value);
      lockBox.hidden = !isLockable(location.value);
    });
  }
  let picker = null; // set below, once its module and the places are in
  form?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const el = /** @type {HTMLFormElement} */ (e.target);
    const f = new FormData(el);
    const send = /** @type {HTMLButtonElement | null} */ (el.querySelector('button[type="submit"]'));
    try {
      if (send) send.disabled = true;
      // a ready-made place is tried and made on the server first; null keeps the form's own fields
      const placed = picker ? await picker.placeOf(el) : null;
      const dest = placed ? placed.location : f.get('location');
      const body = {
        id: slug(f.get('name')),
        name: f.get('name'),
        location: dest,
        paths: f.getAll('paths'),
        keep: { daily: Number(f.get('daily')), weekly: Number(f.get('weekly')), monthly: Number(f.get('monthly')) },
        hour: Number(f.get('hour')),
        ...(placed ? placed.signIn : restSignIn(f)),
        lock_days: (placed ? placed.lockable : isLockable(dest)) ? Number(f.get('lock_days') || 0) : 0,
        apps: f.get('apps') === 'on',
      };
      await api.put('/api/offsite/repos', body);
      await api.post(`/api/offsite/repos/${encodeURIComponent(body.id)}/init`, {});
      renderOffsite(mount);
      await offerRecoveryKit(body);
    } catch (err) {
      if (send) send.disabled = false;
      showToast(err.message || String(err), 'error');
    }
  });
  mount.onclick = async (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const b = /** @type {HTMLElement | null} */ (target.closest('[data-off]'));
    if (!b) {
      mount.querySelectorAll('details.offsite-more[open]').forEach((d) => {
        if (!d.contains(target)) d.removeAttribute('open');
      });
      return;
    }
    b.closest('details.offsite-more')?.removeAttribute('open');
    const id = encodeURIComponent(b.dataset.id);
    const act = b.dataset.off;
    try {
      if (act === 'backup') {
        await api.post(`/api/offsite/repos/${id}/backup`, {});
        showToast(t('offsite.started', 'Backup started; it shows in Tasks.'), 'info');
      } else if (act === 'check') {
        await api.post(`/api/offsite/repos/${id}/check`, {});
        showToast(t('offsite.verified', 'The backup is readable and complete.'), 'success');
      } else if (act === 'lockcheck') {
        const c = await api.post(`/api/offsite/repos/${id}/lock-check`, {});
        showToast(
          c.ok
            ? t(
                'offsite.lock_confirmed',
                'The bucket locks every copy for {n, plural, one {# day} other {# days}} ({mode}).',
                { n: c.days, mode: c.mode || '' }
              )
            : c.error || c.note || t('offsite.lock_off', 'Object Lock is off'),
          c.ok ? 'success' : 'error'
        );
      } else if (act === 'apps-add' || act === 'apps-no') {
        await api.post(`/api/offsite/repos/${id}/apps`, { apps: act === 'apps-add' });
        if (act === 'apps-add')
          showToast(t('offsite.apps_added', 'Your apps are in this copy from the next backup on.'), 'success');
      } else if (act === 'kit') {
        await offerRecoveryKit({ id: b.dataset.id }, () => renderOffsite(mount));
        return;
      } else if (act === 'forget') {
        showDangerConfirm(
          t('offsite.forget_confirm', 'Forget this backup in Kiboto? The backup itself stays where it is.'),
          async () => {
            await api.delete(`/api/offsite/repos/${id}`);
            renderOffsite(mount);
          }
        );
        return;
      } else if (act === 'connect') {
        openRestoreBox(null, () => renderOffsite(mount)); // RES-7
        return;
      } else if (act === 'everything') {
        openRestoreBox(b.dataset.id);
        return;
      } else if (act === 'versions') {
        openVersions(b.dataset.id);
        return;
      }
      renderOffsite(mount);
    } catch (err) {
      showToast(err.message || String(err), 'error');
    }
  };
  if (form && where) {
    picker = await where().catch(() => null);
    await picker?.mountWhereTo(form, { shares, restBox, lockBox });
  }
}

/** RES-7: a backup made by another (or a lost) Kiboto, added from its recovery kit. */
export function connectKitHtml() {
  return `<p class="offsite-connect">${escapeHtml(t('offsite.connect_kit_help', 'Moving to new hardware? Add the backup of your old Kiboto from its recovery kit.'))}
    <button type="button" class="btn-pill-toggle is-small" data-off="connect">${escapeHtml(t('offsite.connect_kit', 'Connect from a recovery kit'))}</button></p>`;
}

export function versionsHtml(versions) {
  return `<ul class="offsite-list">${versions
    .map(
      (
        v
      ) => `<li class="offsite-version"><span>${escapeHtml(formatDateTime(v.time))}</span><span class="offsite-meta">${escapeHtml(v.paths.join(', '))}</span>
        <button type="button" class="btn-pill-toggle is-small" data-ver="${escapeHtml(v.id)}" data-path="${escapeHtml(v.paths[0] || '/')}">${escapeHtml(t('offsite.open', 'Open'))}</button>
        <button type="button" class="btn-pill-toggle is-small is-ghost" data-apps="${escapeHtml(v.full_id || v.id)}">${escapeHtml(t('aro.apps_in', 'Apps in it'))}</button></li>`
    )
    .join('')}</ul>`;
}

/** The apps a version holds, each restorable on its own (mkt-a). */
export function versionAppsHtml(found) {
  if (found?.found === false)
    return `<p class="snap-help">${escapeHtml(t('restorebox.apps_unlisted', 'No matching app list was found for these files. Start the apps from their folders under Apps.'))}</p>`;
  const apps = (found?.apps || []).filter((a) => a.in_version);
  if (!apps.length) return `<p class="snap-help">${escapeHtml(t('aro.no_apps', 'This version holds no apps.'))}</p>`;
  const warnings = databaseMessages((found.database_exports || []).filter((db) => !db.ok));
  const gaps = (app) => {
    const notes = [];
    if (app.volumes?.length)
      notes.push(
        t(
          'restorebox.check_volumes',
          'Check these volumes before starting the app. Their data may be missing. {volumes}',
          { volumes: app.volumes.join(', ') }
        )
      );
    if (app.outside?.length)
      notes.push(
        t('restorebox.app_outside', 'Also uses {folders}, which this copy does not hold.', {
          folders: app.outside.join(', '),
        })
      );
    return notes.map((note) => `<span class="offsite-meta">${escapeHtml(note)}</span>`).join('');
  };
  return (
    warnings.map((note) => `<p class="ag-warn">${escapeHtml(note)}</p>`).join('') +
    `<ul class="offsite-list">${apps
      .map(
        (a) => `<li class="offsite-version"><span>${escapeHtml(a.name)}${gaps(a)}</span>
        <button type="button" class="btn-pill-toggle is-small" data-offsite-version data-aro="${escapeHtml(a.name)}">${escapeHtml(t('aro.restore_app', 'Restore this app…'))}</button></li>`
      )
      .join('')}</ul>`
  );
}

export function filesHtml(entries, path) {
  const parent = path.split('/').slice(0, -1).join('/') || '/';
  return `<p class="offsite-meta">${escapeHtml(path)}</p><ul class="offsite-list">
    <li><button type="button" class="btn-pill-toggle is-small is-ghost" data-open="${escapeHtml(parent)}">↩ ${escapeHtml(t('snap.up', 'Up one folder'))}</button></li>
    ${entries
      .map(
        (e) => `<li class="offsite-file">${
          e.is_dir
            ? `<button type="button" class="snap-entry is-dir" data-open="${escapeHtml(e.path)}">${escapeHtml(e.name)}/</button>`
            : `<span class="snap-entry">${escapeHtml(e.name)} <span class="offsite-meta">${escapeHtml(formatBytes(e.size))}</span></span>`
        }
        <button type="button" class="btn-pill-toggle is-small" data-offsite-version data-restore="${escapeHtml(e.path)}">${escapeHtml(t('offsite.restore', 'Restore'))}</button></li>`
      )
      .join('')}</ul>`;
}

export async function openVersions(repoId) {
  let dlg = document.getElementById('offsite-versions');
  if (!dlg) {
    dlg = document.createElement('dialog');
    dlg.id = 'offsite-versions';
    dlg.className = 'snapshot-browser';
    document.body.appendChild(dlg);
  }
  const id = encodeURIComponent(repoId);
  let version = null;
  dlg.innerHTML = `<header class="snap-head"><h2>${escapeHtml(t('offsite.versions_title', 'Backup versions'))}</h2>
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-close>${escapeHtml(t('diagnostics.close_btn', 'Close'))}</button></header>
    <p class="snap-help">${escapeHtml(t('offsite.restore_help', 'Restored files go into a “Restored from backup” folder next to the originals; nothing is overwritten.'))}</p>
    <div class="snap-body">${escapeHtml(t('ui.loading', 'Loading…'))}</div>`;
  const panel = dlg.querySelector('.snap-body');
  const showFiles = async (path) => {
    const { entries } = await api.get(
      `/api/offsite/repos/${id}/snapshots/${encodeURIComponent(version)}/browse?path=${encodeURIComponent(path)}`
    );
    panel.innerHTML = filesHtml(entries, path);
    applyNeeds(panel);
  };
  dlg.onclick = async (e) => {
    try {
      if (/** @type {HTMLElement} */ (e.target).closest('[data-close]')) return dlg.close();
      const ver = /** @type {HTMLElement} */ (e.target).closest('[data-ver]');
      const open = /** @type {HTMLElement} */ (e.target).closest('[data-open]');
      const rest = /** @type {HTMLElement} */ (e.target).closest('[data-restore]');
      const apps = /** @type {HTMLElement} */ (e.target).closest('[data-apps]');
      const one = /** @type {HTMLElement} */ (e.target).closest('[data-aro]');
      if (apps) {
        version = apps.dataset.apps;
        panel.textContent = t('ui.loading', 'Loading…');
        panel.innerHTML = versionAppsHtml(
          await api.get(`/api/offsite/repos/${id}/snapshots/${encodeURIComponent(version)}/apps`)
        );
        applyNeeds(panel);
      } else if (one) {
        const source = `offsite:${repoId}:${version}`;
        import('./app-restore-one.js').then((m) => m.openAppRestoreOne(one.dataset.aro, { source }));
      } else if (ver) {
        version = ver.dataset.ver;
        panel.textContent = t('ui.loading', 'Loading…');
        await showFiles(ver.dataset.path);
      } else if (open) await showFiles(open.dataset.open);
      else if (rest) {
        const path = rest.dataset.restore;
        const dir = path.split('/').slice(0, -1).join('/');
        const target = `${dir || ''}/Restored from backup ${new Date().toISOString().slice(0, 10)}`;
        const r = await api.post(`/api/offsite/repos/${id}/snapshots/${encodeURIComponent(version)}/restore`, {
          path,
          target,
        });
        showToast(
          t('offsite.restore_started', 'Restoring into {path}; it shows in Tasks.', { path: r.restored_to }),
          'info'
        );
      }
    } catch (err) {
      if (!panel.firstElementChild)
        panel.textContent = t('rd.read_error', 'Kiboto couldn’t load this list. Try again or check another backup.');
      showToast(err.message || String(err), 'error');
    }
  };
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  try {
    const { snapshots } = await api.get(`/api/offsite/repos/${id}/snapshots`);
    panel.innerHTML = snapshots.length
      ? versionsHtml(snapshots)
      : escapeHtml(t('offsite.no_versions', 'No versions yet: run a backup first.'));
  } catch (err) {
    panel.textContent = err.message || String(err);
  }
}
