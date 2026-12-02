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
            b.sso_ready ? t('bundles.sso_ready', 'Pocket ID SSO ready') : t('bundles.sso_supported', 'Pocket ID SSO')
          )}</span>`
        );
      }
      if (b.uses_gpu) {
        badges.push(`<span class="kb-bundle-pill">${escapeHtml(t('bundles.gpu', 'GPU accelerated'))}</span>`);
      }
      const actionLabel = b.installed ? t('bundles.manage_app', 'Configure') : t('bundles.setup_now', 'Set up');
      return `<article class="kb-bundle-card" data-bundle-id="${escapeHtml(b.id)}">
        <div class="kb-bundle-card-head">
          <h4 class="kb-bundle-title">${escapeHtml(title)}</h4>
          <div class="kb-bundle-pills">${badges.join('')}</div>
        </div>
        <p class="kb-bundle-summary">${escapeHtml(summary)}</p>
        <div class="kb-bundle-footer">
          <span class="kb-bundle-share">${escapeHtml(
            b.recommended_share ? t('bundles.share_hint', 'Folder: {share}', { share: b.recommended_share }) : ''
          )}</span>
          ${
            primaryApp
              ? `<button type="button" class="btn-pill-toggle is-small${b.installed ? '' : ' is-primary'}" data-bundle-deploy="${escapeHtml(primaryApp)}">${escapeHtml(actionLabel)}</button>`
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

/** Render bundles into a container element and bind 1-click deploy buttons. */
export function renderConsumerBundles(mount, bundles, onDeploy) {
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
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const appId = /** @type {HTMLElement} */ (btn).dataset.bundleDeploy;
      if (appId && typeof onDeploy === 'function') onDeploy(appId);
    });
  });
  return true;
}

/** Fetch GET /api/docker/catalog/bundles and populate the hero strip. */
export async function loadConsumerBundles(mount, onDeploy) {
  if (!mount) return false;
  try {
    const res = await api.get('/api/docker/catalog/bundles');
    const list = Array.isArray(res?.bundles) ? res.bundles : Array.isArray(res) ? res : [];
    return renderConsumerBundles(mount, list, onDeploy);
  } catch {
    mount.innerHTML = '';
    mount.hidden = true;
    mount.dataset.hasBundles = '0';
    return false;
  }
}
