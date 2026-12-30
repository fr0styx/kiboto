/**
 * Mission Control: Security Advisor and the HTTPS guide.
 * Split out of management.js (ARCH-1); management.js re-exports everything here.
 */
import { bringToFront } from '../dock.js';
import { api } from '../../api.js';
import { showToast } from '../../toast.js';
import { escapeHtml, scrollMotion } from '../../utils.js';
import { t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';

// =========================================================================
// Security Advisor Hardening Checklist & HTTPS Guidance Modal
// =========================================================================

export function openHttpsGuideModal() {
  const overlay = document.getElementById('modal-https-guide-overlay');
  if (!overlay) return;
  const statusBanner = document.getElementById('https-guide-status-banner');
  if (statusBanner) {
    const isHttps = typeof window !== 'undefined' && window.location.protocol === 'https:';
    statusBanner.classList.toggle('kb-note--ok', isHttps);
    statusBanner.classList.toggle('kb-note--warn', !isHttps);
    statusBanner.innerHTML = isHttps
      ? `<svg class="ic ic-14" aria-hidden="true"><use href="#i-shield"/></svg> <span>${t('sec.https_status_secure', 'Active session is encrypted via HTTPS (TLS)')}</span>`
      : `<svg class="ic ic-14" aria-hidden="true"><use href="#i-activity"/></svg> <span>${t('sec.https_status_insecure', 'Active session is plaintext HTTP (unencrypted)')}</span>`;
  }
  overlay.classList.add('open');
  if (typeof HTMLDialogElement !== 'undefined' && overlay instanceof HTMLDialogElement) {
    openCanvasDialog(overlay, { onClose: () => overlay.classList.remove('open') });
  } else {
    overlay.style.display = 'flex';
    const win = overlay.querySelector('.smart-modal-window');
    if (win) bringToFront(win);
  }
}

export function closeHttpsGuideModal() {
  const overlay = document.getElementById('modal-https-guide-overlay');
  if (!overlay) return;
  overlay.classList.remove('open');
  if (typeof HTMLDialogElement !== 'undefined' && overlay instanceof HTMLDialogElement) {
    closeCanvasDialog(overlay);
  } else {
    overlay.style.display = 'none';
  }
}

export function handleSecurityAdvisorClick(checkId) {
  if (!checkId) return;

  switch (checkId) {
    case 'default_password':
    case 'sec_default_password': {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-system-group', 'mgmt-pane-account'); // the form is on My account
      }
      setTimeout(() => {
        const pwdForm = document.getElementById('acc-pwd-form'); // opens in place (My account)
        if (pwdForm) pwdForm.hidden = false;
        const newPwdInput = document.getElementById('sec-new-pwd');
        const confirmPwdInput = document.getElementById('sec-confirm-pwd');
        if (newPwdInput) {
          try {
            newPwdInput.scrollIntoView({ behavior: scrollMotion(), block: 'center' });
          } catch (_) {
            newPwdInput.scrollIntoView();
          }
          newPwdInput.focus();
          newPwdInput.classList.remove('element-focus-pulse');
          void newPwdInput.offsetWidth;
          newPwdInput.classList.add('element-focus-pulse');
          setTimeout(() => newPwdInput.classList.remove('element-focus-pulse'), 1500);
        }
        if (confirmPwdInput) {
          confirmPwdInput.classList.remove('element-focus-pulse');
          void confirmPwdInput.offsetWidth;
          confirmPwdInput.classList.add('element-focus-pulse');
          setTimeout(() => confirmPwdInput.classList.remove('element-focus-pulse'), 1500);
        }
        showToast(t('sec.toast_password_focus', 'Configure your new administrator password below.'), 'info');
      }, 100);
      break;
    }

    case 'admin_mfa':
    case 'sec_superadmin_mfa':
    case 'mfa_admins': {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-system-group', 'mgmt-pane-account');
      }
      setTimeout(() => {
        const mfaCard = document.getElementById('mfa-status-card') || document.getElementById('users-pane-2fa');
        if (mfaCard) {
          try {
            mfaCard.scrollIntoView({ behavior: scrollMotion(), block: 'center' });
          } catch (_) {
            mfaCard.scrollIntoView();
          }
          mfaCard.classList.remove('element-focus-pulse');
          void mfaCard.offsetWidth;
          mfaCard.classList.add('element-focus-pulse');
          setTimeout(() => mfaCard.classList.remove('element-focus-pulse'), 1500);
        }
      }, 150);
      break;
    }

    case 'https_transport': {
      openHttpsGuideModal();
      break;
    }

    case 'smb_guest_access': {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-shares', 'mgmt-pane-storage-shares');
      }
      setTimeout(() => {
        const sharesMount =
          document.getElementById('mgmt-storage-shares-mount') || document.getElementById('mgmt-pane-storage-shares');
        if (sharesMount) {
          try {
            sharesMount.scrollIntoView({ behavior: scrollMotion(), block: 'start' });
          } catch (_) {
            sharesMount.scrollIntoView();
          }
          sharesMount.classList.remove('element-focus-pulse');
          void sharesMount.offsetWidth;
          sharesMount.classList.add('element-focus-pulse');
          setTimeout(() => sharesMount.classList.remove('element-focus-pulse'), 1500);
        }
        showToast(
          t('sec.toast_shares_focus', 'Inspect and manage network share permissions and guest access settings.'),
          'info'
        );
      }, 150);
      break;
    }

    case 'stale_api_tokens': {
      // the tokens live on Connections, its own page (SET-23)
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-system-group', 'mgmt-pane-connections');
      }
      setTimeout(() => {
        const tokensList = document.getElementById('api-tokens-list');
        const tokenNameInput = document.getElementById('new-token-name');
        if (tokenNameInput) {
          try {
            tokenNameInput.scrollIntoView({ behavior: scrollMotion(), block: 'center' });
          } catch (_) {
            tokenNameInput.scrollIntoView();
          }
          tokenNameInput.focus();
          tokenNameInput.classList.remove('element-focus-pulse');
          void tokenNameInput.offsetWidth;
          tokenNameInput.classList.add('element-focus-pulse');
          setTimeout(() => tokenNameInput.classList.remove('element-focus-pulse'), 1500);
        }
        if (tokensList) {
          tokensList.classList.remove('element-focus-pulse');
          void tokensList.offsetWidth;
          tokensList.classList.add('element-focus-pulse');
          setTimeout(() => tokensList.classList.remove('element-focus-pulse'), 1500);
        }
        showToast(t('sec.toast_tokens_focus', 'Manage and rotate active API integration tokens below.'), 'info');
      }, 100);
      break;
    }

    case 'sec_default_admin': {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-system-group', 'mgmt-pane-security');
      }
      setTimeout(() => {
        const disableContainer = document.getElementById('sec-disable-admin-container');
        const disableBtn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-disable-default-admin'));
        if (disableContainer) {
          try {
            disableContainer.scrollIntoView({ behavior: scrollMotion(), block: 'center' });
          } catch (_) {
            disableContainer.scrollIntoView();
          }
          disableContainer.classList.remove('element-focus-pulse');
          void disableContainer.offsetWidth;
          disableContainer.classList.add('element-focus-pulse');
          setTimeout(() => disableContainer.classList.remove('element-focus-pulse'), 1500);
        }
        if (disableBtn && !disableBtn.disabled) {
          disableBtn.focus();
        }
      }, 100);
      break;
    }

    case 'sec_superadmin_redundancy': {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-system-group', 'mgmt-pane-users', 'users-pane-list');
      }
      setTimeout(() => {
        const btnAdd = document.getElementById('btn-add-user');
        if (btnAdd) {
          btnAdd.focus();
          btnAdd.classList.add('element-focus-pulse');
          setTimeout(() => btnAdd.classList.remove('element-focus-pulse'), 1500);
        }
      }, 150);
      break;
    }

    default: {
      // ten kinds of row did nothing here (SET-14): a row with a one-click fix offers it (the
      // server asks first), the others open the place where they are dealt with
      if (FIXABLE.includes(checkId)) {
        applySecurityFix(checkId);
      } else {
        const [section, pane] = PLACES[checkId] || ['mgmt-sec-system-group', 'mgmt-pane-security'];
        /** @type {any} */ (window).openManagementWindow?.(section, pane);
      }
      break;
    }
  }
}

/** A row's state: passed, a suggestion (costs no points, e.g. a second administrator), or a finding. */
export function checkState(c) {
  if (c.passed) return 'ok';
  return Number(c.penalty) === 0 ? 'tip' : 'look';
}
/** A row's name in the reader's language (the server's English when there is no text for it). */
export function checkName(c) {
  return t(`sec.check.${c.id}`, c.name || c.id || 'Check');
}

/** A row's sentence: translated when the server said what goes into it (`params`), else its own. */
export function checkDetails(c) {
  if (!c.params || typeof c.params !== 'object') return c.details || '';
  const fallback = c.details || c.name || c.id || '';
  if (!fallback) return '';
  // `variant` names a third sentence (plain HTTP at home, SET-23)
  return t(`sec.check.${c.id}.${c.variant || (c.passed ? 'ok' : 'look')}`, fallback, c.params);
}

/** [sentence, tone] for the top of the security check, in words (SET-23, Settings decision 4). */
export function checkVerdict(checks = []) {
  const looks = checks.filter((c) => checkState(c) === 'look');
  const tips = checks.filter((c) => checkState(c) === 'tip').length;
  if (looks.length) {
    const tone = looks.some((c) => c.severity === 'critical') ? 'bad' : 'warn';
    return [
      t('sec.verdict_look', '{n, plural, one {# thing needs a look} other {# things need a look}}', {
        n: looks.length,
      }),
      tone,
    ];
  }
  if (tips)
    return [
      t('sec.verdict_ok_tips', 'Everything is fine · {n, plural, one {# suggestion} other {# suggestions}}', {
        n: tips,
      }),
      'ok',
    ];
  return [t('sec.verdict_ok', 'Everything is fine'), 'ok'];
}

const ORDER = { look: 0, tip: 1, ok: 2 };

const STATE_WORD = {
  ok: () => t('sec.state_ok', 'Passed'),
  tip: () => t('sec.state_tip', 'Suggestion'),
  look: () => t('sec.state_look', 'Needs a look'),
};

// the safe-defaults findings that carry a fix of the same name (backend/services/safe_defaults_advisor.py)
export const FIXABLE = [
  'share_access_family',
  'nfs_open_exports',
  'auditor_reads_everything',
  'ai_search_family',
  'snapshots_off',
];
const PLACES = {
  ai_runtime_exposure: ['mgmt-sec-ai', 'mgmt-pane-ai-rag'],
};

/** One-click fix for a setting looser than the safe defaults (B11). The server asks the person to confirm first. */
export async function applySecurityFix(fixId, btn = null) {
  if (!fixId) return;
  if (btn) btn.disabled = true;
  try {
    const res = await api.post(`/api/system/security-posture/fix/${encodeURIComponent(fixId)}`, {});
    showToast(serverSaid(res, res?.message || t('sec.fix_done', 'Fixed.')), 'success');
    await fetchAndRenderSecurityPosture();
  } catch (err) {
    if (err?.error === 'cancelled') return; // the person chose not to apply it
    showToast(t('sec.fix_failed', 'That fix did not apply: {error}', { error: err?.message || '' }), 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

/** One row of the security check: its state, name, sentence and what to do. */
function advisorRow(c) {
  const state = checkState(c);
  const passIcon = { ok: '✔', tip: 'ℹ', look: '✖' }[state];
  // colours come from .sec-advisor-item[data-state]; a suggestion stays neutral (SET-23)
  const actionText = c.passed ? t('sec.action_review', 'Review') : t('sec.action_configure', 'Set up');
  return `
          <div class="sec-advisor-item kb-box ${c.passed ? 'passed' : 'needs-action'}" data-check-id="${escapeHtml(c.id)}" data-state="${state}">
            <div style="display:flex; align-items:center; gap:10px; flex:1; min-width:0;">
              <span class="sec-advisor-item-icon" style="font-weight: 800; font-size: var(--kb-fs-sm); line-height: 1;">${passIcon}</span>
              <div style="min-width:0;">
                <div style="font-weight: 600; font-size: var(--kb-fs-sm); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">${escapeHtml(checkName(c))}</div>
                <div class="sec-advisor-detail" style="font-size: var(--kb-fs-xs); margin-top: 2px;">${escapeHtml(checkDetails(c))}</div>
              </div>
            </div>
            <div style="display:flex; align-items:center; gap:8px; flex-shrink:0;">
              <span class="sec-advisor-status-badge" style="font-size: var(--kb-fs-xs); font-weight: 600;">${escapeHtml(STATE_WORD[state]())}</span>
              ${c.fix ? `<button type="button" class="sec-advisor-fix-btn btn-pill-toggle is-small" data-fix="${escapeHtml(c.fix)}">${escapeHtml(t(`sec.fix.${c.fix}`, c.fix_label || t('sec.fix_btn', 'Fix it')))}</button>` : ''}
              <button type="button" class="sec-advisor-action-pill" aria-label="${escapeHtml(`${actionText.replace(/\s*[➔→]\s*$/, '')}: ${checkName(c)}`)}">${escapeHtml(actionText)}</button>
            </div>
          </div>
        `;
}

// Passed checks fold under one line, so what needs a look is what you see; this browser remembers
// whether you opened them.
const PASSED_OPEN = 'kiboto_sec_passed_open';

function passedOpen() {
  try {
    return localStorage.getItem(PASSED_OPEN) === '1';
  } catch {
    return false;
  }
}

/** The passed rows behind a Show / Hide line ('' when none passed). */
export function passedFold(passed, open = passedOpen()) {
  if (!passed.length) return '';
  const label = t('sec.passed_n', '{n, plural, one {# check passed} other {# checks passed}}', { n: passed.length });
  return `
    <button type="button" class="sec-passed-toggle" id="sec-passed-toggle" aria-expanded="${open}" aria-controls="sec-passed-rows">
      <span class="sec-passed-icon" aria-hidden="true">✔</span>
      <span class="sec-passed-label">${escapeHtml(label)}</span>
      <span class="sec-passed-action">${escapeHtml(open ? t('sec.passed_hide', 'Hide') : t('sec.passed_show', 'Show'))}</span>
    </button>
    <div class="sec-col-xs sec-passed-rows" id="sec-passed-rows"${open ? '' : ' hidden'}>${passed.map(advisorRow).join('')}</div>`;
}

/** Opens or folds the passed rows, and remembers it here. */
function wirePassedFold(container) {
  const btn = container.querySelector('#sec-passed-toggle');
  const box = container.querySelector('#sec-passed-rows');
  if (!btn || !box) return;
  btn.addEventListener('click', () => {
    const open = btn.getAttribute('aria-expanded') !== 'true';
    btn.setAttribute('aria-expanded', String(open));
    box.hidden = !open;
    const action = btn.querySelector('.sec-passed-action');
    if (action) action.textContent = open ? t('sec.passed_hide', 'Hide') : t('sec.passed_show', 'Show');
    try {
      localStorage.setItem(PASSED_OPEN, open ? '1' : '0');
    } catch {
      /* a private window: it folds again next time */
    }
  });
}

export async function fetchAndRenderSecurityPosture() {
  import('./mfa-policy.js')
    .then((m) => m.renderMfaPolicy())
    .then(() => import('./outside-checks.js'))
    .then((m) => m.renderOutsideChecks())
    .then(() => import('./login-chooser.js')) // the people on the sign-in page, off by default (D10)
    .then((m) => m.renderLoginChooser()) // your own scripts: System › Services (setui-b)
    .catch(() => {});
  import('./malware-scan.js')
    .then((m) => m.renderMalwareScan()) // NFEAT-11
    .then(() => import('./app-scan.js')) // known weaknesses in app images (ADR 0009), below it
    .then((m) => m.renderAppScan())
    .catch(() => {});
  const badge = document.getElementById('sec-advisor-score-badge');
  const container = document.getElementById('sec-advisor-items');
  if (!badge && !container) return;

  try {
    const data = await api.get('/api/system/security-posture');
    if (!data) return;

    if (badge) {
      const [sentence, tone] = checkVerdict(data.checks || []);
      badge.textContent = sentence;
      badge.dataset.tone = tone;
    }

    if (container && Array.isArray(data.checks)) {
      const rows = [...data.checks].sort((x, y) => ORDER[checkState(x)] - ORDER[checkState(y)]);
      const open = rows.filter((c) => checkState(c) !== 'ok');
      const passed = rows.filter((c) => checkState(c) === 'ok');
      container.innerHTML = open.map(advisorRow).join('') + passedFold(passed);

      wirePassedFold(container);
      container.querySelectorAll('.sec-advisor-fix-btn').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          applySecurityFix(btn.dataset.fix, btn);
        });
      });

      // a row is not a button around buttons (screen readers lose the inner ones, SET-14): its
      // "Review" / "Configure" is a real button, and a click anywhere else on the row does the same
      container.querySelectorAll('.sec-advisor-item').forEach((item) => {
        const checkId = item.dataset.checkId;
        item.addEventListener('click', () => handleSecurityAdvisorClick(checkId));
      });
    }
  } catch (err) {
    console.warn('[SecurityPosture] Failed to fetch posture:', err);
  }
}

if (typeof window !== 'undefined') {
  window.handleSecurityAdvisorClick = handleSecurityAdvisorClick;
  window.fetchAndRenderSecurityPosture = fetchAndRenderSecurityPosture;
  window.openHttpsGuideModal = openHttpsGuideModal;
  window.closeHttpsGuideModal = closeHttpsGuideModal;
}
