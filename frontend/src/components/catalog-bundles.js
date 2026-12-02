/**
 * Consumer outcome bundles hero strip for the App Catalog (Batch 4.1).
 * Surfaces four curated family outcomes backed by GET /api/docker/catalog/bundles
 * and routes 1-click setup directly into Kiboto's app deploy flow.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import '../styles/bundles-lazy.css';

const BUNDLE_COPY = {
  replace_google_photos: {
    titleId: 'bundles.replace_google_photos_title',
    summaryId: 'bundles.replace_google_photos_summary',
  },
  home_cinema: {
    titleId: 'bundles.home_cinema_title',
    summaryId: 'bundles.home_cinema_summary',
  },
  private_drive: {
    titleId: 'bundles.private_drive_title',
    summaryId: 'bundles.private_drive_summary',
  },
  protect_home_pcs: {
    titleId: 'bundles.protect_home_pcs_title',
    summaryId: 'bundles.protect_home_pcs_summary',
  },
};

/** Build the HTML for the consumer outcome bundles strip. */
export function consumerBundlesHtml(bundles = []) {
  if (!Array.isArray(bundles) || bundles.length === 0) return '';
  const cards = bundles
    .map((b) => {
      const copy = BUNDLE_COPY[b.id];
      const title = copy ? t(copy.titleId, b.title || b.id) : b.title || b.id;
      const summary = copy ? t(copy.summaryId, b.summary || '') : b.summary || '';
      const apps = Array.isArray(b.apps) ? b.apps : [];
      const primaryApp = apps[0] || '';
      const hasSso = Array.isArray(b.sso_apps) && b.sso_apps.length > 0;
      const badges = [];
      if (b.installed) {
        badges.push(
          `<span class="kb-bundle-pill kb-bundle-pill--ok">${escapeHtml(t('bundles.installed', 'Installed'))}</span>`
        );
      }
      if (hasSso) {
        badges.push(
          `<span class="kb-bundle-pill">${escapeHtml(
            b.sso_ready
              ? t('bundles.sso_ready', 'One family sign-in ready')
              : t('bundles.sso_supported', 'One family sign-in')
          )}</span>`
        );
      }
      if (b.uses_gpu) {
        badges.push(`<span class="kb-bundle-pill">${escapeHtml(t('bundles.gpu', 'GPU accelerated'))}</span>`);
      }
      if (apps.length > 1) {
        badges.push(
          `<span class="kb-bundle-pill">${escapeHtml(t('bundles.app_count', '{count, plural, one {# app} other {# apps}}', { count: apps.length }))}</span>`
        );
      }
      const actionLabel = b.installed
        ? t('bundles.manage_app', 'Configure')
        : apps.length > 1
          ? t('bundles.setup_pack', 'Set up all ({count})', { count: apps.length })
          : t('bundles.setup_now', 'Set up');
      const appListHint = apps.length > 1 ? ` · ${apps.join(' + ')}` : '';
      return `<article class="kb-bundle-card" data-bundle-id="${escapeHtml(b.id)}">
        <div class="kb-bundle-card-head">
          <h4 class="kb-bundle-title">${escapeHtml(title)}</h4>
          <div class="kb-bundle-pills">${badges.join('')}</div>
        </div>
        <p class="kb-bundle-summary">${escapeHtml(summary)}</p>
        <div class="kb-bundle-footer">
          <span class="kb-bundle-share">${escapeHtml(
            (b.recommended_share ? t('bundles.share_hint', 'Folder: {share}', { share: b.recommended_share }) : '') +
              appListHint
          )}</span>
          ${
            primaryApp
              ? `<button type="button" class="btn-pill-toggle is-small${b.installed ? '' : ' is-primary'}" data-bundle-deploy="${escapeHtml(primaryApp)}" data-bundle-id="${escapeHtml(b.id)}" data-bundle-apps="${escapeHtml(apps.join(','))}">${escapeHtml(actionLabel)}</button>`
              : ''
          }
        </div>
      </article>`;
    })
    .join('');

  return `<section class="kb-bundles-section" data-i18n-aria-label="bundles.heading" aria-label="${escapeHtml(t('bundles.heading', 'Starter packs for your home'))}">
    <div class="kb-bundles-head">
      <div>
        <h3 class="kb-bundles-heading">${escapeHtml(t('bundles.heading', 'Starter packs for your home'))}</h3>
        <p class="kb-bundles-sub">${escapeHtml(
          t(
            'bundles.sub',
            'Pick a goal and Kiboto prepares the app, folder, hardware acceleration, and family sign-in.'
          )
        )}</p>
      </div>
    </div>
    <div class="kb-bundles-grid">${cards}</div>
  </section>`;
}

/** Render bundles into a container element and bind 1-click multi-app setup buttons. */
export function renderConsumerBundles(mount, bundles, onDeploy, onBundleSetup) {
  if (!mount) return false;
  const markup = consumerBundlesHtml(bundles);
  if (!markup) {
    mount.innerHTML = '';
    mount.hidden = true;
    mount.dataset.hasBundles = '0';
    return false;
  }
  mount.innerHTML = markup;
  mount.hidden = false;
  mount.dataset.hasBundles = '1';
  mount.querySelectorAll('[data-bundle-deploy]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const el = /** @type {HTMLElement} */ (btn);
      const appId = el.dataset.bundleDeploy || '';
      const bundleId = el.dataset.bundleId || '';
      const apps = (el.dataset.bundleApps || '').split(',').filter(Boolean);
      if (typeof onBundleSetup === 'function' && bundleId) {
        let prep = null;
        try {
          if (typeof api.post === 'function') {
            prep = await api.post(`/api/docker/catalog/bundles/${encodeURIComponent(bundleId)}/prepare`, {});
          }
        } catch {
          prep = null;
        }
        const queue = Array.isArray(prep?.missing_apps) && prep.missing_apps.length ? prep.missing_apps : apps;
        onBundleSetup({ bundleId, apps: queue.length ? queue : [appId], prep });
        return;
      }
      if (appId && typeof onDeploy === 'function') onDeploy(appId);
    });
  });
  return true;
}

/** Fetch GET /api/docker/catalog/bundles and populate the hero strip. */
/** The next app of a pack waits for the deploy window: open, or minimised to the dock while the
 *  app before it is still installing, it is not free (reusing it would take over that install).
 *  True once it is free; false if an install still runs after half an hour. */
export function deployWindowFree({ pollMs = 500, limitMs = 30 * 60 * 1000 } = {}) {
  const modal = /** @type {any} */ (
    document.getElementById('app-deploy-modal-overlay') || document.getElementById('app-deploy-modal')
  );
  const busy = () =>
    Boolean(
      modal &&
      modal.isConnected &&
      (modal._isDeploying || (modal.classList.contains('open') && modal.style.display !== 'none'))
    );
  if (!busy()) return Promise.resolve(true);
  return new Promise((resolve) => {
    const started = Date.now();
    const timer = setInterval(() => {
      if (!busy()) {
        clearInterval(timer);
        resolve(true);
      } else if (Date.now() - started > limitMs) {
        clearInterval(timer);
        resolve(false);
      }
    }, pollMs);
  });
}

export async function loadConsumerBundles(mount, onDeploy, onBundleSetup) {
  if (!mount) return false;
  try {
    const res = await api.get('/api/docker/catalog/bundles');
    const list = Array.isArray(res?.bundles) ? res.bundles : Array.isArray(res) ? res : [];
    return renderConsumerBundles(mount, list, onDeploy, onBundleSetup);
  } catch {
    mount.innerHTML = '';
    mount.hidden = true;
    mount.dataset.hasBundles = '0';
    return false;
  }
}

/** Run sequential multi-app deployment for a prepared starter pack. */
export async function runBundleSetupQueue({ apps, prep }, openAppModal, notify) {
  const list = Array.isArray(apps) && apps.length ? apps : [];
  if (typeof notify === 'function') {
    if (prep?.share_created && prep?.recommended_share) {
      notify(
        t('bundles.share_ready', 'Created folder {share} for this starter pack.', {
          share: prep.recommended_share,
        }),
        'success'
      );
    }
    if (Array.isArray(prep?.sso_wired) && prep.sso_wired.length) {
      notify(
        t('bundles.sso_wired_toast', 'One family sign-in prepared automatically for {apps}.', {
          apps: prep.sso_wired.join(', '),
        }),
        'success'
      );
    }
    if (list.length > 1) {
      notify(
        t('bundles.multi_app_queue', 'Installing {count, plural, one {# app} other {# apps}} in sequence: {apps}', {
          count: list.length,
          apps: list.join(' → '),
        }),
        'info'
      );
    }
  }
  if (!list.length || typeof openAppModal !== 'function') return [];
  const launched = [];
  for (let i = 0; i < list.length; i += 1) {
    if (i > 0 && !(await deployWindowFree())) break; // still installing after half an hour: don't take its window
    await openAppModal(list[i], prep?.recommended_share ? { recommendedShare: prep.recommended_share } : undefined);
    launched.push(list[i]);
  }
  return launched;
}
