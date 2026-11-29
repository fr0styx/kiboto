/**
 * OS root resilience & pre-upgrade boot environments dialog (Batch 5.1 UI).
 * Backed by GET /api/system/machine/boot-environments; loaded on demand from This machine.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

const DLG_ID = 'machine-boot-envs-dialog';

/** Formats the OS root resilience and pre-upgrade boot snapshots summary markup. */
export function renderBootEnvironmentsBox(env) {
  if (!env || typeof env !== 'object' || !env.root_fs) return '';
  const badges = [
    html`<span class="kb-bundle-pill">${t('hbe.root_fs', 'Root: {fs}', { fs: String(env.root_fs).toUpperCase() })}</span>`,
    env.mirrored
      ? html`<span class="kb-bundle-pill kb-bundle-pill--ok">${t('hbe.mirrored', 'Mirrored RAID1')}</span>`
      : null,
    env.encrypted_root
      ? html`<span class="kb-bundle-pill kb-bundle-pill--ok">${t('hbe.encrypted', 'Encrypted root')}</span>`
      : null,
    env.offline_cache_present
      ? html`<span class="kb-bundle-pill">${t('hbe.offline_iso', 'Offline bundle ready')}</span>`
      : null,
  ];
  const snaps = Array.isArray(env.snapshots) ? env.snapshots : [];
  const snapList = env.supports_boot_envs
    ? snaps.length
      ? snaps.map(
          (s) => html`<div class="cpool-box">
            <p><code>${s.name}</code>${s.created ? ` · ${s.created}` : ''}</p>
          </div>`
        )
      : html`<p class="cpool-xs-bold-muted">${t('hbe.snaps_none', 'No pre-upgrade boot snapshots yet.')}</p>`
    : html`<p class="cpool-xs-bold-muted">
        ${t('hbe.snaps_unsupported', 'Boot snapshots require a ZFS or Btrfs OS root.')}
      </p>`;

  return html`<div class="cpool-box" id="hbt-boot-envs-box">
      <div class="kb-bundle-pills">${badges}</div>
      ${env.root_source ? html`<p class="cpool-xs-bold-muted"><code>${env.root_source}</code></p>` : ''}
    </div>
    ${snapList}`;
}

/** Opens the OS boot environments & root resilience dialog. */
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
      ${t('hbe.heading', 'OS root resilience & boot environments')}
    </h2>
    <p class="dr-intro">
      ${t(
        'hbe.intro',
        'Inspect root filesystem redundancy, LUKS encryption, offline ISO cache, and pre-upgrade ZFS/Btrfs boot snapshots.'
      )}
    </p>
    <div id="hbe-body"><p class="dr-intro">${t('hbe.loading', 'Reading OS boot environment status…')}</p></div>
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
      const msg = err instanceof Error ? err.message : String(err);
      body.innerHTML = html`<p class="fw-error" role="alert">${msg}</p>`;
    }
  };

  dlg.querySelector('#hbe-refresh')?.addEventListener('click', () => {
    load();
  });

  if (typeof dlg.showModal === 'function') dlg.showModal();
  await load();
  return dlg;
}
