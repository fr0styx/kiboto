/**
 * Copies of the system kept before updates (boot environments), from This machine.
 * Backed by GET /api/system/machine/boot-environments; loaded on demand.
 */
import { api } from '../../api.js';
import { formatDateTime } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';

const DLG_ID = 'machine-boot-envs-dialog';

function when(seconds, fallback) {
  const n = Number(seconds) || 0;
  return n ? formatDateTime(new Date(n * 1000), undefined, fallback || '') : fallback || '';
}

/** A filesystem by the name people know it by (U14): "btrfs" read as a typo, "zfs" as a code. */
export function fsName(fs) {
  const names = { btrfs: 'Btrfs', zfs: 'ZFS', xfs: 'XFS', ext4: 'ext4', ext3: 'ext3' };
  return names[String(fs).toLowerCase()] || String(fs);
}

function copyTitle(s) {
  if (s.kind === 'kiboto' && s.before) return t('hbe.copy_kiboto', 'Before Kiboto {version}', { version: s.before });
  if (s.kind === 'apt') return t('hbe.copy_apt', 'Before package updates');
  return t('hbe.copy_other', 'A copy of the system'); // its snapshot path says nothing to a person
}

/** The dialog's body: the system disk, whether this start is from a copy, and the copies kept. */
export function renderBootEnvironmentsBox(env) {
  if (!env || typeof env !== 'object' || !env.root_fs) return '';
  const raw = String(env.root_fs).toLowerCase();
  const fs = fsName(raw);
  const badges = [
    html`<span class="kb-bundle-pill">${t('hbe.root_fs', 'System disk: {fs}', { fs })}</span>`,
    env.mirrored ? html`<span class="kb-bundle-pill kb-bundle-pill--ok">${t('hbe.mirrored', 'Mirrored')}</span>` : null,
    env.encrypted_root
      ? html`<span class="kb-bundle-pill kb-bundle-pill--ok">${t('hbe.encrypted', 'Encrypted system disk')}</span>`
      : null,
    env.offline_cache_present
      ? html`<span class="kb-bundle-pill">${t('hbe.offline_iso', 'Offline bundle on the disk')}</span>`
      : null,
  ];
  const from = env.started_from
    ? html`<p class="hbe-notice" role="status" id="hbe-started-from">
        ${t('hbe.started_from', 'This start is from the copy made {when}. Restart to return to the current system.', {
          when: when(env.started_from.made_at, env.started_from.name),
        })}
      </p>`
    : '';
  let note = '';
  if (env.supports_boot_envs && raw === 'zfs') {
    note = html`<p class="cpool-xs-bold-muted">
      ${t('hbe.no_menu_zfs', 'ZFS system disk: the copies are kept as snapshots; the start menu does not list them.')}
    </p>`;
  } else if (env.supports_boot_envs && env.menu_entries === false) {
    note = html`<p class="cpool-xs-bold-muted">
      ${t(
        'hbe.no_menu_boot',
        'The kernels are on a separate /boot partition, so the start menu cannot list these copies.'
      )}
    </p>`;
  }
  const snaps = Array.isArray(env.snapshots) ? env.snapshots : [];
  let list;
  if (!env.supports_boot_envs) {
    list = html`<p class="cpool-xs-bold-muted">
      ${t(
        'hbe.snaps_unsupported',
        "This system disk is {fs}, which keeps no such copies. Machines newly installed from Kiboto's current install image have a btrfs system disk that does.",
        { fs }
      )}
    </p>`;
  } else if (!snaps.length) {
    list = html`<p class="cpool-xs-bold-muted">
      ${t('hbe.snaps_none', 'No copy yet: the first is kept before the next update.')}
    </p>`;
  } else {
    list = snaps.map(
      (s) => html`<div class="cpool-box">
        <p><strong>${copyTitle(s)}</strong> · ${when(s.made_at, s.created)}</p>
      </div>`
    );
  }
  return html`<div class="cpool-box" id="hbt-boot-envs-box">
      <div class="kb-bundle-pills">${badges}</div>
    </div>
    ${from}${note}${list}`;
}

/** Opens the dialog of copies kept before updates. */
export async function openBootEnvironmentsDialog() {
  document.getElementById(DLG_ID)?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = DLG_ID;
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hbe-dlg-title');

  const close = () => {
    try {
      dlg.close();
    } catch {
      /* already closed */
    }
    dlg.remove();
  };

  dlg.innerHTML = html`<h2 id="hbe-dlg-title" class="drive-guide-title">
      ${t('hbe.heading', 'Starting from before an update')}
    </h2>
    <p class="dr-intro" id="hbe-intro">
      ${t(
        'hbe.intro',
        'Before each Kiboto update and before Debian’s packages change, this machine keeps a copy of its system; the newest {n} are kept. If an update leaves it unable to start, choose “Kiboto: start from before an update” in the start menu, then a copy. It runs the system, Kiboto and its settings as they were then; apps keep their current data. The next ordinary start is the current system again.',
        { n: 5 }
      )}
    </p>
    <div id="hbe-body"><p class="dr-intro">${t('hbe.loading', 'Reading the copies…')}</p></div>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-small" id="hbe-refresh">${t('hbt.refresh', 'Refresh')}</button>
      <button type="button" class="btn-pill-toggle is-primary" id="hbe-close">${t('dg.close', 'Close')}</button>
    </div>`;

  document.body.append(dlg);
  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) close();
  });
  dlg.querySelector('#hbe-close')?.addEventListener('click', close);

  const load = async () => {
    const body = dlg.querySelector('#hbe-body');
    if (!body) return;
    try {
      const env = await api.get('/api/system/machine/boot-environments');
      body.innerHTML = renderBootEnvironmentsBox(env);
    } catch (err) {
      // what went wrong, in the reader's language when the server said how; never a bare code
      const why = serverSaid(err?.body, err instanceof Error ? err.message : String(err));
      body.innerHTML = html`<p class="fw-error" role="alert">
        ${t('hbe.read_failed', "Couldn't read the copies: {why}", { why })}
      </p>`;
    }
  };

  dlg.querySelector('#hbe-refresh')?.addEventListener('click', () => {
    load();
  });

  if (typeof dlg.showModal === 'function') dlg.showModal();
  await load();
  return dlg;
}
