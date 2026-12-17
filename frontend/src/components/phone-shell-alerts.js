import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { ROUTES } from '../router.js';

const overview = () => import('./management/overview.js');

/** Fallback Needs attention page when Notification Center has not mounted yet. */
export async function renderAlertsPage(schedule) {
  let page = document.getElementById('phone-alerts-page');
  if (!page) {
    page = document.createElement('section');
    page.id = 'phone-alerts-page';
    page.className = 'phone-alerts-page';
    page.setAttribute('aria-labelledby', 'phone-alerts-title');
    page.innerHTML = html`<header class="phone-alerts-head"><h2 id="phone-alerts-title">${t('phone.attention', 'Needs attention')}</h2>
      <button type="button" class="close-btn phone-alerts-close" aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">×</button></header>
      <div class="phone-alerts-body"></div>
      <button type="button" class="btn-pill-toggle phone-alerts-log" data-phone-log>${t('phone.all_activity', 'All activity')}</button>`;
    document.body.appendChild(page);
    page.addEventListener('click', (e) => {
      const target = /** @type {HTMLElement} */ (e.target);
      if (target.closest('.phone-alerts-close')) {
        page.hidden = true;
      } else if (target.closest('[data-phone-log]')) {
        ROUTES.events?.();
      } else {
        const open = /** @type {HTMLElement | null} */ (target.closest('[data-ov-open]'));
        if (open && ROUTES[open.dataset.ovOpen]) ROUTES[open.dataset.ovOpen]();
      }
      schedule();
    });
  }
  page.hidden = false;
  const body = page.querySelector('.phone-alerts-body');
  try {
    const [ov, summary] = await Promise.all([overview(), api.get('/api/system/status-summary')]);
    body.innerHTML = ov.statusHtml(summary);
  } catch {
    body.textContent = t('phone.attention_unreadable', "The status couldn't be read just now.");
  }
  schedule();
  return page;
}
