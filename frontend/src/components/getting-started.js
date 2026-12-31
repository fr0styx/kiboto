/**
 * Getting started (UX-1): what a new owner still has to do, from /api/setup/checklist, with a
 * button that opens the right place. Shown on the desktop until everything is done or it is
 * hidden; window.openGettingStarted() brings it back.
 */
import '../styles/53-getting-started.css';
import { api } from '../api.js';
import { isPhone } from '../device.js';
import { canOpen, currentUser } from '../route-access.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';

const HIDDEN_KEY = 'kiboto_getting_started_hidden'; // gitleaks:allow (a storage key name)
const ITEMS = {
  password: ['gs.password', 'Choose your own password', 'gs.password_desc', 'Replace the first-time password.'],
  two_factor: [
    'gs.two_factor',
    'Turn on two-factor sign-in',
    'gs.two_factor_desc',
    'A code from your phone, on top of the password.',
  ],
  pool: [
    'gs.pool',
    'Create a storage pool',
    'gs.pool_desc',
    'Set up your drives so you can create shared folders and install apps.',
  ],
  share: [
    'gs.share',
    'Create a share',
    'gs.share_desc',
    'A folder your computers and phones can open over the network.',
  ],
  share_host: [
    'gs.share_host',
    'Make a shared folder in {host}',
    'gs.share_host_desc',
    '{host} creates shared folders; Kiboto lists them under Shares.',
  ],
  invite: [
    'gs.invite',
    'Invite someone',
    'gs.invite_desc',
    'Add the people in your home, each with their own folder and sign-in.',
  ],
  app: ['gs.app', 'Install an app', 'gs.app_desc', 'Photos, media, home automation and more from the app catalog.'],
  backup: [
    'gs.backup',
    'Set up a backup',
    'gs.backup_desc',
    'Copy your files, and Kiboto settings, somewhere else on a schedule.',
  ],
  alerts: [
    'gs.alerts',
    'Get alerts',
    'gs.alerts_desc',
    'Hear about failing disks and power cuts on your phone or by email.',
  ],
  away: [
    'gs.away',
    'Use Kiboto away from home',
    'gs.away_desc',
    'Reach your files and photos from your phone anywhere, without opening your router.',
  ],
  ai_folder: [
    'gs.ai_folder',
    'Let AI learn a folder',
    'gs.ai_folder_desc',
    'Search and ask questions about your own documents, privately.',
  ],
  phone_backup: [
    'gs.phone_backup',
    'Back up your phone',
    'gs.phone_backup_desc',
    'Photos from your phone copied here automatically, with Immich.',
  ],
};

function isHidden() {
  try {
    return localStorage.getItem(HIDDEN_KEY) === '1';
  } catch (e) {
    return false;
  }
}

function setHidden(v) {
  try {
    if (v) localStorage.setItem(HIDDEN_KEY, '1');
    else localStorage.removeItem(HIDDEN_KEY);
  } catch (e) {
    /* storage blocked */
  }
}

const hostName = (h) => {
  const s = String(h || '');
  return s === 'truenas' ? 'TrueNAS' : s.charAt(0).toUpperCase() + s.slice(1);
};

// Keep the server's permission-filtered set. A shared folder can be assigned while
// inviting a person, and a copy elsewhere comes before optional apps.
const FIRST = ['password', 'two_factor', 'pool', 'share', 'share_host', 'invite', 'backup', 'alerts'];
function order(item) {
  const i = FIRST.indexOf(item.id);
  return item.done ? FIRST.length + 1 : i < 0 ? FIRST.length : i;
}

export function checklistHtml(data) {
  const items = [...(data.items || [])].sort((a, b) => order(a) - order(b));
  const rows = items.map((item, i) => {
    const destination = ['password', 'two_factor'].includes(item.id) ? 'settings/you/account' : item.open;
    const [tk, tf, dk, df] = ITEMS[item.id] || [item.id, item.id, '', ''];
    const title = t(tk, tf, { host: hostName(item.host) });
    const label = i === 0 ? t('gs.next', 'Next') : t('gs.open', 'Open');
    const action = item.done
      ? `<span class="gs-done" role="img" aria-label="${escapeHtml(t('gs.done', 'Done'))}" data-i18n-aria-label="gs.done">✓</span>`
      : `<button type="button" class="btn-pill-toggle${i === 0 ? ' is-primary' : ''} is-small gs-open" aria-label="${escapeHtml(label)} · ${escapeHtml(title)}" data-gs-open="${escapeHtml(destination)}">${escapeHtml(label)}</button>`;
    return `<li class="gs-item${item.done ? ' is-done' : ''}">
      <div class="gs-text"><span class="gs-title">${escapeHtml(title)}</span><span class="gs-desc">${escapeHtml(t(dk, df, { host: hostName(item.host) }))}</span></div>
      ${action}</li>`;
  });
  return `<div class="gs-head">
      <h2 class="gs-heading" id="gs-heading">${escapeHtml(t('gs.title', 'Getting started'))}</h2>
      <span class="gs-progress">${escapeHtml(t('gs.progress', '{done} of {total} done', { done: data.done, total: data.total }))}</span>
      <button type="button" class="btn-pill-toggle is-ghost is-small gs-hide" data-gs-hide>${escapeHtml(t('gs.hide', 'Hide'))}</button>
    </div>
    <ul class="gs-list">${rows.join('')}</ul>
    <div class="gs-refresh">
      <button type="button" class="btn-pill-toggle is-small" data-gs-check>${escapeHtml(t('gs.check', 'Check progress'))}</button>
      <span role="status" class="gs-desc" data-gs-status></span>
    </div>`;
}

let _lastChecklist = null;
// drawn 1.5 s after load: on a slow connection the language came later and the list stayed English
window.addEventListener('kiboto:lang-changed', () => {
  const card = document.getElementById('getting-started-card');
  if (card && !card.hidden && _lastChecklist) card.innerHTML = checklistHtml(_lastChecklist);
});

async function showPhoneSteps(button) {
  const row = button.closest('li');
  const guide = row.querySelector('[data-gs-guide]') || document.createElement('div');
  guide.dataset.gsGuide = '';
  guide.tabIndex = -1;
  row.append(guide);
  guide.textContent = t('appaccess.loading', 'Reading…');
  try {
    const { renderPhoneBackup } = await import('./phone-backup.js');
    await renderPhoneBackup(guide, true);
  } catch {
    guide.textContent = t('gs.check_failed', 'Could not refresh. Check your connection and try again.');
  }
  guide.focus();
}

export async function showGettingStarted({ force = false } = {}) {
  if (!force && isHidden()) return null;
  let data;
  try {
    data = await api.get('/api/setup/checklist');
  } catch (e) {
    return null;
  }
  if (!data || (data.complete && !force) || isHidden()) return data;
  const mobile = isPhone() || document.body.classList.contains('phone-shell');
  let card = document.getElementById('getting-started-card');
  if (card && mobile !== (card.tagName === 'DIALOG')) {
    card.remove();
    card = null;
  }
  if (!card) {
    card = document.createElement(mobile ? 'dialog' : 'section');
    card.id = 'getting-started-card';
    card.className = mobile ? 'gs-phone' : 'getting-started-card';
    card.setAttribute('aria-labelledby', 'gs-heading');
    document.body.appendChild(card);
    const dismiss = () => {
      const dialog = /** @type {HTMLDialogElement} */ (card);
      if (dialog.close) dialog.close();
      else dialog.removeAttribute('open');
    };
    card.addEventListener('click', (e) => {
      const check = /** @type {HTMLElement} */ (e.target).closest('[data-gs-check]');
      if (check) {
        check.setAttribute('disabled', '');
        showGettingStarted({ force: true }).then((updated) => {
          check.removeAttribute('disabled');
          const status = card.querySelector('[data-gs-status]');
          if (status)
            status.textContent = updated
              ? t('gs.progress', '{done} of {total} done', { done: updated.done, total: updated.total })
              : t('gs.check_failed', 'Could not refresh. Check your connection and try again.');
          if (!card.hidden) /** @type {HTMLElement | null} */ (card.querySelector('[data-gs-check]'))?.focus();
        });
        return;
      }
      const open = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-gs-open]'));
      if (open?.dataset.gsOpen === 'settings/backup/devices' && !canOpen('backup', currentUser())) {
        showPhoneSteps(open);
        return;
      }
      if (mobile && open) dismiss();
      if (open && typeof window.openManagementSection === 'function') {
        window.openManagementSection(open.dataset.gsOpen);
      } else if (open && typeof window.openManagementWindow === 'function') {
        window.openManagementWindow(open.dataset.gsOpen);
      }
      if (/** @type {HTMLElement} */ (e.target).closest('[data-gs-hide]')) {
        setHidden(true);
        if (mobile) dismiss();
        card.hidden = true;
      }
    });
  }
  _lastChecklist = data;
  card.innerHTML = checklistHtml(data);
  card.hidden = false;
  const dialog = /** @type {HTMLDialogElement} */ (card);
  if (mobile && !dialog.open) {
    if (dialog.showModal) dialog.showModal();
    else dialog.setAttribute('open', '');
  }
  return data;
}

export function openChecklist() {
  setHidden(false);
  return showGettingStarted({ force: true });
}

export function initGettingStarted() {
  window.openGettingStarted = openChecklist;
  setTimeout(() => showGettingStarted(), 1500);
}
