/**
 * Kiboto - First-Run Setup Wizard
 * Guides the user through initial onboarding: hardware verification,
 * setting a secure administrator password, host operating role,
 * UPS detection, and notification channels.
 */
import '../styles/setup-wizard-lazy.css';
import { grantShares } from './share-access.js';
import { giveNetworkName, sayAddress, setNetworkName, wireAddressLine } from './setup-network-name.js';
import { ensureManagementDom, onManagementDom } from '../management-dom.js';
import { api, auth } from '../api.js';
import { state } from '../state.js';
import { currentUser, hasScope } from '../route-access.js';
import { showToast } from '../toast.js';
import { bringToFront } from './dock.js';
import { zoneCatalog } from '../time-zones.js';
import { currentLocale } from '../format.js';
import { getLanguage, loadTexts, t } from '../i18n.js';
import { announceA11y } from '../a11y.js';
import { upsDescription, upsPresentation } from '../ups-reading.js';

await loadTexts('setup');

let _wizardInitialized = false;
let _wizardShown = false;
// this opening is the first setup: the account still has its first password (the statistics can come later)
let _firstSetup = false;

function setWizardError(msg, step = 2) {
  const errEl = document.getElementById('setup-wizard-err');
  if (errEl) {
    // the message sits under the step that has the problem
    const home =
      step === 2
        ? document.getElementById('setup-confirm-pwd')?.closest('[data-setup-step]')
        : document.querySelector(`#setup-wizard-modal [data-setup-step="${step}"]`);
    if (msg && home && !home.contains(errEl)) home.appendChild(errEl);
    errEl.textContent = msg;
    errEl.style.display = msg ? 'block' : 'none';
  }
}

/** The server's name in the browser tab (UX-17). */
export function applyServerName(name) {
  const clean = String(name || '').trim();
  document.title = clean ? `${clean} · Kiboto` : 'Kiboto';
  const drawer = document.getElementById('drawer-nas-name');
  if (drawer && clean) drawer.textContent = clean;
}

let _identityLoaded = false;
async function loadIdentity() {
  if (_identityLoaded) return null;
  _identityLoaded = true;
  try {
    const id = await api.get('/api/system/identity');
    applyServerName(id?.server_name);
    const nameInput = /** @type {HTMLInputElement} */ (document.getElementById('setup-server-name'));
    if (nameInput && id?.server_name && !nameInput.value) {
      nameInput.value = id.server_name;
      nameInput.dispatchEvent(new Event('input'));
    }
    fillTimezones(document.getElementById('setup-timezone'), id?.timezone || '');
    return id;
  } catch {
    _identityLoaded = false;
    return null;
  }
}

/** The password step's problem, or '' when it can be submitted. Passwords are sent as typed: sign-in
 * doesn't trim them, so a space a phone keyboard added at the end must stay part of it (OS9-UI-9). */
export function passwordStepProblem() {
  const currentPwd = /** @type {HTMLInputElement} */ (document.getElementById('setup-current-pwd'))?.value || '';
  const newPwd = /** @type {HTMLInputElement} */ (document.getElementById('setup-new-pwd'))?.value || '';
  const confirmPwd = /** @type {HTMLInputElement} */ (document.getElementById('setup-confirm-pwd'))?.value || '';
  if (!currentPwd.trim()) return t('setup.err_enter_current', 'Please enter your current password.');
  if (!newPwd.trim()) return t('setup.err_enter_pwd', 'Please enter a new password.');
  if (newPwd.length < 8) return t('setup.err_min_8', 'Password must be at least 8 characters long.');
  if (newPwd.trim().toLowerCase() === 'admin')
    return t('setup.err_not_admin', "Please choose a secure password other than 'admin'.");
  if (newPwd !== confirmPwd) return t('setup.err_no_match', 'New password and confirmation do not match.');
  return '';
}

/** The people step's problem, or '' (UX-17: a person is optional, but needs a password). */
export function personStepProblem() {
  const name = (/** @type {HTMLInputElement} */ (document.getElementById('setup-person-name'))?.value || '').trim();
  const pwd = /** @type {HTMLInputElement} */ (document.getElementById('setup-person-pwd'))?.value || '';
  if (!name) return '';
  if (!/^[a-zA-Z0-9_-][a-zA-Z0-9_.-]{1,31}$/.test(name))
    return t('setup.err_person_name', 'Use 2 to 32 letters, numbers, dots, dashes or underscores for the user name.');
  if (pwd.length < 8) return t('setup.err_person_pwd', 'Their password needs at least 8 characters.');
  return '';
}

/** The time zones to choose from, the server's (or this browser's) first. */
export function fillTimezones(select, current = '') {
  if (!select || select.options.length) return;
  const browser = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const chosen = current || browser;
  const zones = zoneCatalog(currentLocale()); // the same list as Settings, in the person's language (NUX-22)
  const list = zones.some((z) => z.id === chosen) ? zones : [{ id: chosen, name: chosen, country: '' }, ...zones];
  select.replaceChildren(
    ...list.map((z) => {
      const opt = document.createElement('option');
      opt.value = z.id;
      opt.textContent = z.country ? `${z.name} · ${z.country}` : z.name;
      opt.selected = z.id === chosen;
      return opt;
    })
  );
}

/** With no pool on a machine set up for Kiboto: a button that opens Storage's pool dialog here. */
function showMakePool(needed, request) {
  const btn = document.getElementById('setup-make-pool');
  if (!btn) return;
  btn.hidden = !needed;
  if (!needed) {
    btn.onclick = null;
    return;
  }
  // the dialog is part of Settings: its markup and its styles, which nothing has loaded yet in a first setup
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      const [m] = await Promise.all([
        import('./chassis-visualizer.js'),
        ensureManagementDom(),
        import('../styles/management-lazy.css'),
      ]);
      if (request !== storageRequest) return;
      await m.openCreateStoragePoolModal(() => request === storageRequest && loadStorageStep());
    } catch (e) {
      showToast(e?.message || t('err.internal_error', 'Something went wrong on the server.'), 'error');
    } finally {
      btn.disabled = false;
    }
  };
}

let storageRequest = 0;
let confirmedShare = null;

function usablePool(pool) {
  return (
    pool?.id &&
    pool.pool_type &&
    pool.share_eligible === true &&
    pool.mountpoint?.startsWith('/') &&
    pool.mountpoint.length > 1 &&
    !pool.mountpoint.split('/').some((part) => part === '.' || part === '..') &&
    ['HEALTHY', 'ONLINE', 'OK'].includes(pool.status) &&
    pool.locked === false &&
    pool.read_only === false &&
    Number.isFinite(pool.free_bytes) &&
    pool.free_bytes > 0
  );
}

/** Both steps start closed. Leaving the share step while its check is pending skips the optional folder. */
export async function loadStorageStep() {
  const request = ++storageRequest;
  const info = document.getElementById('setup-storage-info');
  const shareHost = document.getElementById('setup-share-host');
  const shareForm = document.getElementById('setup-share-form');
  confirmedShare = null;
  function show(storage, share, retry = false) {
    if (info) {
      info.removeAttribute('data-i18n'); // a late language pass must not restore the loading message
      info.textContent = storage;
    }
    if (shareHost) {
      shareHost.hidden = !share;
      shareHost.textContent = share;
    }
    if (shareForm) shareForm.hidden = Boolean(share);
    for (const id of ['setup-storage-retry', 'setup-share-retry']) {
      const button = document.getElementById(id);
      if (!button) continue;
      button.hidden = !retry;
      button.onclick = retry ? () => loadStorageStep() : null;
    }
  }
  const loading = t('setup.storage_loading', 'Looking at your drives…');
  show(loading, loading);
  showMakePool(false, request);
  try {
    const [platform, pools] = await Promise.all([api.get('/api/storage/platform'), api.get('/api/storage/pools')]);
    if (request !== storageRequest) return;
    const caps = platform?.capabilities;
    if (
      !platform?.platform ||
      typeof caps?.is_observer_mode !== 'boolean' ||
      typeof caps.can_manage_shares !== 'boolean' ||
      !Array.isArray(pools?.pools) ||
      typeof pools.system_disk_kept_free !== 'boolean' ||
      (pools.is_observer_mode != null && pools.is_observer_mode !== caps.is_observer_mode) ||
      (pools.platform && pools.platform !== platform.platform)
    )
      throw new Error('Incomplete storage check');
    const host = String(platform.platform).replace(/^\w/, (c) => c.toUpperCase());
    if (caps.is_observer_mode || !caps.can_manage_shares) {
      show(
        t('setup.storage_host', '{host} looks after the drives and storage; Kiboto shows and uses what it sets up.', {
          host,
        }),
        t('setup.share_host', 'Shared folders are made in {host} itself; Kiboto lists them under Shares.', { host })
      );
      return;
    }
    const scopes = currentUser()?.scopes;
    const list = pools.pools.filter((p) => !pools.system_disk_kept_free || p.pool_type !== 'os_boot');
    if (!list.length) {
      const needPool = pools.system_disk_kept_free;
      showMakePool(needPool && caps.can_create_pools === true && hasScope(scopes, 'storage:admin'), request);
      show(
        needPool
          ? t(
              'setup.storage_pool_needed',
              'No storage pool yet. Kiboto keeps no shared folders on the system disk, so make a pool from the drives first.'
            )
          : t('setup.storage_none', 'No storage pool yet. You can create one later in Storage.'),
        t(
          'setup.share_after_pool',
          'The shared folder is made on the first pool. Make one in the step before, or later in Storage.'
        ),
        true
      );
      return;
    }
    const ready = list.filter(usablePool);
    if (!ready.length) {
      const unavailable = t('kept.away', 'Pool not available');
      show(unavailable, unavailable, true);
      return;
    }
    const names = ready
      .slice(0, 4)
      .map((p) => p.name || p.id)
      .join(', ');
    // The default folder goes on the oldest mounted pool, which may be locked, full or read-only.
    if (shareForm && hasScope(scopes, 'shares:manage')) {
      confirmedShare = { form: shareForm, mount: ready[0].mountpoint.replace(/\/+$/, '') };
    }
    show(
      t('setup.storage_pools', 'Storage ready: {names}.', { names }),
      confirmedShare ? '' : t('err.forbidden', "You don't have permission to do that.")
    );
  } catch {
    if (request !== storageRequest) return;
    const failed = t('chassis.pools_failed', 'The storage pools could not be read.');
    show(failed, failed, true);
  }
}

/**
 * Shows the wizard one step at a time (UX-17): 1 welcome and name; 2 password; 3 storage;
 * 4 a first shared folder; 5 people; 6 time zone and alerts. Blocks say their step with
 * data-setup-step; this groups them and adds Back/Next.
 */
/** Focus the step's heading (or its first field) and say "Step n of m" (UX-34). */
export function focusStep(els, n, last) {
  const visible = (els || []).filter(Boolean);
  const target =
    visible.map((el) => el.querySelector('h2, h3, h4, legend, .setup-step-title, .setup-head')).find(Boolean) ||
    visible.map((el) => el.querySelector('input, select, textarea, button')).find(Boolean);
  if (target) {
    if (!/^(INPUT|SELECT|TEXTAREA|BUTTON)$/.test(target.tagName)) target.setAttribute('tabindex', '-1');
    target.focus({ preventScroll: false });
  }
  announceA11y(t('setup.step_of', 'Step {n} of {total}', { n, total: last }));
}

export function initWizardStepper(modal, { onStep2Advance = null, onStep2Back = null } = {}) {
  const body = modal.querySelector('.smart-modal-body');
  const blocks = body ? Array.from(body.children) : [];
  const footer = blocks[blocks.length - 1];
  const tagged = blocks.filter((b) => b.dataset && b.dataset.setupStep);
  const groups = {};
  if (tagged.length) {
    tagged.forEach((b) => {
      (groups[b.dataset.setupStep] ||= []).push(b);
    });
  } else {
    Object.assign(groups, { 1: [blocks[0], blocks[1], blocks[3]], 2: [blocks[2]], 3: [blocks[4]] });
  }
  const last = Math.max(...Object.keys(groups).map(Number));
  const allNames = [
    t('setup.step_welcome', 'Welcome'),
    t('setup.step_password', 'Password'),
    t('setup.step_storage', 'Storage'),
    t('setup.step_share', 'Share'),
    t('setup.step_people', 'People'),
    t('setup.step_finish', 'Time & alerts'),
  ];
  const names = last === 3 ? [allNames[0], allNames[1], t('setup.step_alerts', 'Alerts')] : allNames.slice(0, last);
  let current = 1;
  let restoreShortcut = false;
  const steps = document.createElement('ol');
  steps.className = 'setup-steps';
  steps.setAttribute('aria-label', t('setup.steps_label', 'Setup steps'));
  steps.setAttribute('data-i18n-aria-label', 'setup.steps_label');
  steps.innerHTML = names.map((n, i) => `<li data-step="${i + 1}">${n}</li>`).join('');
  if (body) body.insertBefore(steps, body.firstChild);
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'btn-pill-toggle setup-step-nav';
  back.id = 'setup-wizard-back';
  back.textContent = t('setup.back', 'Back');
  const next = document.createElement('button');
  next.type = 'button';
  next.className = 'btn-pill-toggle is-primary setup-step-nav';
  next.id = 'setup-wizard-next';
  next.textContent = t('setup.next', 'Next');
  const submit = document.getElementById('setup-wizard-submit');
  if (footer && submit) {
    footer.insertBefore(back, submit);
    footer.insertBefore(next, submit);
  }
  function show(step, moveFocus = true) {
    current = Math.max(1, Math.min(last, step));
    storageRequest++;
    if ((current === 3 || current === 4) && last > 3) loadStorageStep(); // a pool may be new since
    for (const [n, els] of Object.entries(groups)) {
      els.forEach((el) => {
        if (el) el.hidden = Number(n) !== current;
      });
    }
    steps.querySelectorAll('li').forEach((li) => {
      const n = Number(li.dataset.step);
      li.classList.toggle('is-current', n === current);
      li.classList.toggle('is-done', n < current);
      if (n === current) li.setAttribute('aria-current', 'step');
      else li.removeAttribute('aria-current');
    });
    back.hidden = current === 1;
    next.hidden = current === last;
    next.textContent =
      current === 2 && restoreShortcut
        ? t('setup.save_and_restore', 'Save & continue to restore')
        : t('setup.next', 'Next');
    if (submit) submit.hidden = current !== last;
    if (moveFocus) focusStep(groups[current], current, last); // UX-34
  }
  back.addEventListener('click', () => {
    if (current === 2) onStep2Back?.();
    show(current - 1);
  });
  next.addEventListener('click', async () => {
    const problem = current === 2 ? passwordStepProblem() : current === 5 && last > 3 ? personStepProblem() : '';
    setWizardError(problem, current);
    if (problem) return;
    if (current === 2 && typeof onStep2Advance === 'function') {
      back.disabled = next.disabled = true;
      const prevLabel = next.textContent;
      next.textContent = t('setup.saving', 'Saving…');
      try {
        const result = await onStep2Advance();
        if (result === 'done') return;
      } catch (err) {
        setWizardError(err?.message || 'Failed to update password. Check current password.', 2);
        return;
      } finally {
        back.disabled = next.disabled = false;
        if (current === 2) next.textContent = prevLabel;
      }
    }
    show(current + 1);
  });
  show(1, false);
  return {
    show,
    setRestoreShortcut(on) {
      restoreShortcut = Boolean(on);
      if (current === 2) {
        next.textContent = restoreShortcut
          ? t('setup.save_and_restore', 'Save & continue to restore')
          : t('setup.next', 'Next');
      }
    },
    get current() {
      return current;
    },
  };
}

const ALERT_FIELD_SCHEMAS = {
  mailto: {
    fields: [
      {
        id: 'email',
        type: 'email',
        label: () => t('setup.alert_email_addr', 'Email address'),
        placeholder: 'you@gmail.com',
      },
      {
        id: 'pass',
        type: 'password',
        label: () => t('setup.alert_app_pass', 'App password'),
        placeholder: 'xxxx-xxxx-xxxx-xxxx',
      },
    ],
    build: (v) => {
      const [user = '', host = ''] = (v.email || '').trim().split('@');
      return user && host
        ? `mailto://${encodeURIComponent(user)}:${encodeURIComponent((v.pass || '').trim())}@${host}`
        : '';
    },
  },
  ntfy: {
    fields: [
      {
        id: 'topic',
        type: 'password',
        label: () => t('setup.alert_ntfy_topic', 'Private topic name'),
        placeholder: 'my-home-nas-alerts',
      },
    ],
    build: (v) => ((v.topic || '').trim() ? `ntfy://${(v.topic || '').trim()}` : ''),
  },
  tgram: {
    fields: [
      {
        id: 'token',
        type: 'password',
        label: () => t('setup.alert_tg_token', 'Bot token'),
        placeholder: '000000:token',
      },
      { id: 'chat', type: 'text', label: () => t('setup.alert_tg_chat', 'Chat ID'), placeholder: '987654321' },
    ],
    build: (v) =>
      (v.token || '').trim() && (v.chat || '').trim()
        ? `tgram://${(v.token || '').trim()}/${(v.chat || '').trim()}`
        : '',
  },
  discord: {
    fields: [
      {
        id: 'hook',
        type: 'password',
        label: () => t('setup.alert_discord_url', 'Discord webhook URL'),
        placeholder: 'https://discord.com/api/webhooks/...',
      },
    ],
    build: (v) => {
      const raw = (v.hook || '').trim();
      const m = raw.match(/webhooks\/(\d+)\/([^/?\s]+)/i);
      return m ? `discord://${m[1]}/${m[2]}` : raw;
    },
  },
};

function clearAlertFields(structured, input) {
  if (structured) {
    for (const field of structured.querySelectorAll('input')) field.value = '';
    structured.replaceChildren();
    structured.hidden = true;
    delete structured.dataset.scheme;
  }
  if (input) {
    input.value = '';
    input.hidden = false;
  }
}

// Construct a credential-bearing address only for the save request, never in another field.
function setupAlertAddress() {
  const structured = document.getElementById('setup-alert-structured');
  if (!structured?.dataset.scheme) {
    return /** @type {HTMLInputElement} */ (document.getElementById('setup-notif-url'))?.value.trim() || '';
  }
  const values = {};
  for (const field of structured.querySelectorAll('input')) values[field.dataset.alertField] = field.value;
  return ALERT_FIELD_SCHEMAS[structured.dataset.scheme].build(values);
}

/** Bind guided consumer alert preset chips on Step 6 with structured consumer inputs. */
export function wireAlertPresets(root = document) {
  const wrap = root.getElementById ? root.getElementById('setup-alert-presets') : null;
  const input = /** @type {HTMLInputElement | null} */ (
    root.getElementById ? root.getElementById('setup-notif-url') : null
  );
  const structured = root.getElementById ? root.getElementById('setup-alert-structured') : null;
  if (!wrap || !input || wrap.dataset.bound === '1') return;
  wrap.dataset.bound = '1';
  wrap.addEventListener('click', (ev) => {
    const btn = /** @type {HTMLElement | null} */ (ev.target)?.closest?.('[data-alert-preset]');
    if (!btn) return;
    const tpl = btn.getAttribute('data-alert-preset') || '';
    const scheme = tpl.split('://')[0] || '';
    const schema = structured ? ALERT_FIELD_SCHEMAS[scheme] : null;
    clearAlertFields(structured, input);
    if (schema && structured) {
      input.hidden = true;
      structured.dataset.scheme = scheme;
      structured.hidden = false;
      for (const f of schema.fields) {
        const fieldId = `setup-alert-${scheme}-${f.id}`;
        const lbl = document.createElement('label');
        lbl.className = 'setup-label';
        lbl.htmlFor = fieldId;
        lbl.textContent = f.label();
        const inp = document.createElement('input');
        inp.id = fieldId;
        inp.type = f.type;
        inp.className = 'input-text setup-input';
        inp.placeholder = f.placeholder;
        inp.dataset.alertField = f.id;
        inp.autocomplete = 'off';
        structured.appendChild(lbl);
        structured.appendChild(inp);
      }
      structured.querySelector('input')?.focus();
    } else {
      input.focus();
    }
  });
}

export function initSetupWizard() {
  if (_wizardInitialized) return;
  _wizardInitialized = true;

  if (state.isLcdDirect || (typeof window !== 'undefined' && window.location.search.includes('mode=lcd'))) {
    return;
  }

  const modal = document.getElementById('setup-wizard-modal');
  if (!modal) return;
  wireAlertPresets(document);

  const btnClose = document.getElementById('setup-wizard-close');
  const btnSkip = document.getElementById('setup-wizard-skip');
  const btnSubmit = /** @type {HTMLButtonElement} */ (document.getElementById('setup-wizard-submit'));

  const isPasswordDefault = () => {
    const s = state.stats || state.latestStats;
    return s?.security?.is_default_password === true;
  };

  let session = 0;
  const closeWizard = (dismiss = true) => {
    if (dismiss && isPasswordDefault()) {
      showToast(
        t(
          'setup.cannot_dismiss',
          'Security Setup Required: Please configure a new administrator password before continuing.'
        ),
        'warning'
      );
      return;
    }
    modal.classList.remove('open');
    session++;
    confirmedShare = null;
    clearAlertFields(document.getElementById('setup-alert-structured'), document.getElementById('setup-notif-url'));
    for (const field of modal.querySelectorAll('input[type="password"]')) {
      field.value = '';
      field.removeAttribute('readonly');
      field.removeAttribute('aria-readonly');
      field.removeAttribute('title');
    }
    passwordCommitted = false;
    const person = document.getElementById('setup-person-name');
    if (person) person.value = '';
    cancelRestore();
    stepper.show(1, false);
    setWizardError('');
    if (dismiss) {
      sessionStorage.setItem('kiboto_wizard_dismissed', '1');
    }
  };

  if (btnClose) btnClose.addEventListener('click', () => closeWizard(true));
  if (btnSkip) btnSkip.addEventListener('click', () => closeWizard(true));
  onManagementDom(() => {
    const manualLaunchBtn = document.getElementById('btn-launch-setup-wizard');
    if (manualLaunchBtn) {
      manualLaunchBtn.addEventListener('click', () => {
        openSetupWizard(null, true);
      });
    }
  });

  // Prevent backdrop clicks from bypassing setup when default password is in use
  modal.addEventListener('click', (e) => {
    if (e.target === modal) {
      closeWizard(true);
    }
  });

  // Guard Escape key when password is required. A dialog on top of setup (the pool, a question) keeps it.
  document.addEventListener(
    'keydown',
    (e) => {
      if (e.key === 'Escape' && modal.classList.contains('open')) {
        if (dialogOver(modal)) return;
        if (isPasswordDefault()) {
          e.preventDefault();
          e.stopPropagation();
          showToast(
            t(
              'setup.cannot_dismiss',
              'Security Setup Required: Please configure a new administrator password before continuing.'
            ),
            'warning'
          );
        } else {
          closeWizard(true);
        }
      }
    },
    true
  );

  let afterPassword = null;
  let passwordCommitted = false;
  let committedFromDefault = false;
  // "Run the first setup again" is not one: it never changes the address of a machine in use
  const isFirstRun = () => _firstSetup || committedFromDefault || isPasswordDefault();
  wireAddressLine(isFirstRun);

  const commitWizardPassword = () => auth.whileSigningInAgain(changeWizardPassword);

  async function changeWizardPassword() {
    const started = session;
    const currentPwd = /** @type {HTMLInputElement} */ (document.getElementById('setup-current-pwd'))?.value || '';
    const newPwd = /** @type {HTMLInputElement} */ (document.getElementById('setup-new-pwd'))?.value || '';
    if (isPasswordDefault()) committedFromDefault = true;
    // 1. Update password. The server only lets this session change its
    // password until it has done so (SEC-23).
    let me = null;
    try {
      me = await api.get('/api/auth/me');
    } catch (meErr) {
      console.warn('[SetupWizard] Could not load the current user', meErr);
    }
    if (session !== started) return;
    // for a second administrator the server now changes their own password as well (SET-10)
    if (me && me.role && me.role !== 'superadmin') {
      await api.post(
        `/api/users/${encodeURIComponent(me.id)}/password`,
        { current_password: currentPwd, new_password: newPwd },
        { signsIn: true }
      );
    } else {
      await api.post('/api/security', { current_password: currentPwd, new_password: newPwd }, { signsIn: true });
    }

    // The password is changed now: its fields are locked, so going Back and typing another one
    // can't look saved when it isn't (the server only allows this one change, SEC-23).
    if (started === session) {
      passwordCommitted = true;
      lockPasswordFields();
    }
    if (state.stats?.security) state.stats.security.is_default_password = false;
    if (state.latestStats?.security) state.latestStats.security.is_default_password = false;
    const warnEl = document.getElementById('sec-default-pwd-warning');
    if (warnEl) warnEl.style.display = 'none';

    // 2. Re-authenticate with the new password: the change signed this session out. If that fails,
    // the next steps can't be saved: say so instead of going on signed out.
    try {
      // as long as the sign-in before it: "Keep me signed in" holds through the wizard (OS10-OS-3)
      const remember_me = rememberedAtSignIn();
      const loginBody = me?.username
        ? { username: me.username, password: newPwd, remember_me }
        : { password: newPwd, remember_me };
      const loginRes = await api.post('/api/auth/login', loginBody);
      if (loginRes && loginRes.token) {
        auth.setToken(loginRes.token, { pageKey: loginRes.page_key }); // gitleaks:allow (field names, not a secret)
      }
    } catch (authErr) {
      console.warn('[SetupWizard] Re-auth failed after password change', authErr);
      throw new Error(
        t(
          'setup.reauth_failed',
          'Your new password is saved, but signing in with it again failed. Sign in with the new password to finish setup.'
        ),
        { cause: authErr }
      );
    }
  }

  function lockPasswordFields() {
    for (const id of ['setup-current-pwd', 'setup-new-pwd', 'setup-confirm-pwd']) {
      const el = /** @type {HTMLInputElement | null} */ (document.getElementById(id));
      if (!el) continue;
      el.readOnly = true;
      el.setAttribute('aria-readonly', 'true');
      el.title = t('setup.pwd_saved', 'This password is saved. Change it later under Security.');
    }
  }

  function cancelRestore() {
    const restoreNote = document.getElementById('setup-restore-note');
    if (restoreNote) restoreNote.hidden = true;
    afterPassword = null;
    stepper.setRestoreShortcut(false);
  }

  const stepper = initWizardStepper(modal, {
    onStep2Back: cancelRestore,
    onStep2Advance: async () => {
      const started = session;
      const destination = afterPassword;
      if (destination) {
        if (!passwordCommitted) await commitWizardPassword();
        if (started !== session) return 'done';
        localStorage.setItem('kiboto_wizard_completed', '1');
        closeWizard(false);
        showToast(
          t('setup.success_toast', 'Setup completed! Your new administrator password is now active.'),
          'success'
        );
        destination();
        return 'done';
      }
      if (isPasswordDefault() && !passwordCommitted) {
        // Unlock SEC-23 session before Step 3 so storage platform/pool creation succeeds.
        await commitWizardPassword();
      }
      return started === session ? 'next' : 'done';
    },
  });
  // RES-7: a temporary password first (the API answers nothing else until then), then the kit
  document.getElementById('setup-restore-box')?.addEventListener('click', () => {
    afterPassword = openRestoreAfterSetup;
    stepper.setRestoreShortcut(true);
    showRestoreNote();
    stepper.show(2);
  });
  const drives = document.getElementById('setup-restore-drives');
  if (drives) {
    drives.addEventListener('click', () => {
      afterPassword = lookOnDrivesAfterSetup;
      stepper.setRestoreShortcut(true);
      showRestoreNote();
      stepper.show(2);
    });
  }

  if (btnSubmit) {
    btnSubmit.addEventListener('click', async () => {
      const started = session;
      const setErr = setWizardError;
      if (!passwordCommitted) {
        const problem = passwordStepProblem();
        if (problem) {
          setErr(problem);
          stepper.show(2);
          return;
        }
      }

      setErr('');
      const firstRun = isFirstRun();
      btnSubmit.textContent = t('setup.saving', 'Saving…');
      btnSubmit.disabled = true;

      try {
        if (!passwordCommitted) {
          await commitWizardPassword();
        }

        // 3. The server's name and time zone, a first shared folder, another person (UX-17)
        if (started !== session) return;
        await saveSetupExtras(() => started === session);
        if (started !== session) return;
        // the household's alerts start in the owner's language (OS10-UI-8)
        if (firstRun) await seedAlertLanguage();

        // 4. Save Notification Webhook if provided (needs the new session)
        if (started !== session) return;
        const notifUrl = setupAlertAddress();
        const alertWarning = notifUrl ? await saveSetupAlert(notifUrl) : '';
        if (started !== session) return;

        localStorage.setItem('kiboto_wizard_completed', '1');
        // last, with everything saved: for a moment the machine answers to no name at all
        await giveNetworkName(
          /** @type {HTMLInputElement} */ (document.getElementById('setup-server-name'))?.value?.trim() || '',
          firstRun
        );
        if (started !== session) return;
        if (state.stats?.security) {
          state.stats.security.is_default_password = false;
        }
        if (state.latestStats?.security) {
          state.latestStats.security.is_default_password = false;
        }

        const destination = afterPassword || askHomeThenGettingStarted;
        closeWizard(false);

        const warnEl = document.getElementById('sec-default-pwd-warning');
        if (warnEl) warnEl.style.display = 'none';

        showToast(
          t('setup.success_toast', 'Setup completed! Your new administrator password is now active.'),
          'success'
        );
        if (alertWarning) showToast(alertWarning, 'warning');
        committedFromDefault = _firstSetup = false; // setup is done: opened again, it is not the first one
        destination();
      } catch (err) {
        if (started !== session) return;
        setErr(err.message || 'Failed to update password. Check current password.');
        stepper.show(2);
      } finally {
        btnSubmit.textContent = t('setup.submit', 'Complete setup & save');
        btnSubmit.disabled = false;
      }
    });
  }
}

/** Save without resetting existing channels. Test only the destination just entered. */
export async function saveSetupAlert(url) {
  try {
    const current = await api.get('/api/notifications/config');
    if (!current || !Array.isArray(current.apprise_urls)) throw new Error('No settings');
    const urls = current.apprise_urls;
    await api.post('/api/notifications/config', {
      ...current,
      enabled: true,
      apprise_enabled: true,
      apprise_urls: urls.includes(url) ? urls : [...urls, url],
    });
  } catch {
    return t('setup.alert_unsaved', 'Alert settings could not be saved. Try again in Notifications.');
  }
  try {
    const result = await api.post('/api/notifications/test', {
      apprise_urls: [url],
      apprise_enabled: true,
      unraid_notify: false,
    });
    if (result?.tested_channels?.apprise === true) return '';
  } catch {
    // A missing answer is not proof the test arrived.
  }
  return t(
    'setup.alert_unconfirmed',
    'Alert settings saved. Test delivery is unconfirmed. Try again in Notifications.'
  );
}

/** "Keep me signed in" as it was ticked on the sign-in form (ticked when the form has none, as there). */
export function rememberedAtSignIn() {
  const box = /** @type {HTMLInputElement | null} */ (document.getElementById('login-remember-me'));
  return box ? box.checked : true;
}

/**
 * The end of setup: which network is home, when the first start saw a public one (OS10-OS-3). The
 * wizard is the first sign-in, so without this the shares stayed blocked on such a network until
 * the next sign-in, days later. Getting started opens after the question is answered or put off.
 */
export async function askHomeThenGettingStarted() {
  try {
    // asked as at sign-in, so this tab is marked asked: a reload after "Ask me later" does not ask again
    const m = await import('./first-password.js');
    await m.askWhichNetworkIsHome();
  } catch {
    /* the question could not load: setup is done all the same */
  }
  if (typeof window.openGettingStarted === 'function') window.openGettingStarted();
  else await import('./getting-started.js').then((m) => m.openChecklist());
}

/** A machine set up for Kiboto keeps a copy of its settings on its pools: after the system disk was
 *  replaced, setup offers to look for it there. Shown only on such a machine. */
export async function offerDrives(button) {
  try {
    const machine = await api.get('/api/system/machine');
    setNetworkName(machine?.network_name);
    if (button) button.hidden = !machine?.managed;
  } catch {
    if (button) button.hidden = true; // the button stays away: the recovery kit is still offered
  }
}

/** Once setup has saved the password: Backup opens and looks on the drives for the earlier settings. */
export function lookOnDrivesAfterSetup() {
  return import('./pool-copy-card.js').then((m) => {
    m.lookWhenShown();
    /** @type {any} */ (window).openManagementSection?.('settings/backup/settings'); // Kiboto's own settings (setcv-e)
  });
}

/** RES-7: says on the password step that the restore brings the old password back. */
export function showRestoreNote() {
  const note = document.getElementById('setup-restore-note');
  if (note) note.hidden = false;
}

/** RES-7: once setup has saved the password, the restore opens. */
export function openRestoreAfterSetup() {
  return import('./restore-box.js').then((m) => m.openRestoreBox());
}

/** Whether another dialog is open over setup: the pool dialog, or a question that it asks. */
export function dialogOver(modal) {
  const card = document.getElementById('confirm-toast-modal');
  return (
    Boolean(card && card.style.display !== 'none' && card.style.opacity !== '0') ||
    [...document.querySelectorAll('.smart-modal-backdrop.open, dialog[open]')].some((el) => el !== modal)
  );
}

/** Whether this is the first setup, from the account itself. */
async function askFirstSetup() {
  const me = await api.get('/api/auth/me').catch(() => null);
  if (me) _firstSetup = me.is_default_password === true;
}

/** Saves the optional steps; each one that fails says so and the rest still happen. */
export async function saveSetupExtras(stillOpen = () => true) {
  const name = /** @type {HTMLInputElement} */ (document.getElementById('setup-server-name'))?.value?.trim() || '';
  const tz = /** @type {HTMLSelectElement} */ (document.getElementById('setup-timezone'))?.value || '';
  if (name || tz) {
    try {
      const id = await api.put('/api/system/identity', { server_name: name, timezone: tz || null });
      applyServerName(id?.server_name ?? name);
    } catch (err) {
      showToast(
        t('setup.err_identity', 'The name and time zone were not saved: {error}', { error: err.message }),
        'warning'
      );
    }
  }
  if (!stillOpen()) return;
  const shareForm = document.getElementById('setup-share-form');
  const shareName = /** @type {HTMLInputElement} */ (document.getElementById('setup-share-name'))?.value?.trim() || '';
  let sharedFolder = '';
  if (
    shareForm &&
    shareForm === confirmedShare?.form &&
    hasScope(currentUser()?.scopes, 'shares:manage') &&
    !shareForm.hidden &&
    /** @type {HTMLInputElement} */ (document.getElementById('setup-share-create'))?.checked &&
    shareName
  ) {
    try {
      if (shareName === '.' || shareName === '..' || /[\\/]/.test(shareName)) {
        throw new Error(
          t('srv.fm_bad_name', 'That name can\'t be used: it can\'t be empty, "." or "..", or contain slashes.')
        );
      }
      await api.post('/api/storage/shares', {
        name: shareName,
        path: confirmedShare.mount + '/' + shareName,
        security: 'private',
      });
      sharedFolder = shareName;
    } catch (err) {
      showToast(t('setup.err_share', 'The shared folder was not created: {error}', { error: err.message }), 'warning');
    }
  }
  if (!stillOpen()) return;
  const person = /** @type {HTMLInputElement} */ (document.getElementById('setup-person-name'))?.value?.trim() || '';
  if (person && !personStepProblem()) {
    try {
      await api.post('/api/users', {
        username: person,
        password: /** @type {HTMLInputElement} */ (document.getElementById('setup-person-pwd'))?.value || '',
        role_id: /** @type {HTMLSelectElement} */ (document.getElementById('setup-person-role'))?.value || 'share_user',
      });
      if (sharedFolder) await grantFolder(sharedFolder, person);
    } catch (err) {
      showToast(
        t('setup.err_person', '{name} was not added: {error}', { name: person, error: err.message }),
        'warning'
      );
    }
  }
}

/** At setup the household's alerts take the administrator's language, unless one other than English
 *  was chosen already (OS10-UI-8). Settings → Notifications changes it later. */
export async function seedAlertLanguage(lang = getLanguage()) {
  if (!lang || lang === 'en') return false;
  try {
    const current = await api.get('/api/notifications/config');
    if (!current || (current.language && current.language !== 'en')) return false;
    await api.post('/api/notifications/config', { ...current, language: lang });
    return true;
  } catch (err) {
    console.warn('[SetupWizard] The alert language was not set:', err);
    return false;
  }
}

/** New installs give nobody a folder by default, so the person the wizard adds gets the folder it made. */
export async function grantFolder(share, person) {
  try {
    await grantShares(person, { [share]: 'write' });
  } catch (err) {
    showToast(
      t('setup.err_grant', '{name} was added but cannot open {share} yet: {error}', {
        name: person,
        share,
        error: err.message,
      }),
      'warning'
    );
  }
}

export function checkAndTriggerSetupWizard(stats) {
  loadIdentity();
  if (_wizardShown) return;
  if (state.isLcdDirect || (typeof window !== 'undefined' && window.location.search.includes('mode=lcd'))) {
    return;
  }

  // Trigger if default password is in use and not dismissed in this session
  if (stats && stats.security && stats.security.is_default_password) {
    if (sessionStorage.getItem('kiboto_wizard_dismissed') === '1') {
      return;
    }
    _wizardShown = true;
    setTimeout(() => {
      openSetupWizard(stats);
    }, 600);
  }
}

export function openSetupWizard(stats = null, forced = false) {
  const modal = document.getElementById('setup-wizard-modal');
  if (!modal) return;

  const currentStats = stats || state.stats || state.latestStats;
  const isDefaultPwd = forced ? false : currentStats?.security?.is_default_password === true;
  const skipBtn = document.getElementById('setup-wizard-skip');
  const closeBtn = document.getElementById('setup-wizard-close');

  if (isDefaultPwd) {
    if (skipBtn) skipBtn.style.display = 'none';
    if (closeBtn) closeBtn.style.display = 'none';
  } else {
    if (skipBtn) skipBtn.style.display = 'inline-block';
    if (closeBtn) {
      closeBtn.style.display = 'inline-block';
      closeBtn.title = t('ui.close_dialog', 'Close dialog');
      closeBtn.setAttribute('data-i18n-title', 'ui.close_dialog');
    }
  }

  if (currentStats) {
    const hwModel = document.getElementById('setup-hw-chassis');
    const hwFb = document.getElementById('setup-hw-fb');
    const hwFans = document.getElementById('setup-hw-fans');
    const hwLeds = document.getElementById('setup-hw-leds');
    if (hwModel) {
      const friendlyName =
        (currentStats.chassis_known === false && t('sysu.chassis_diy', 'Your own PC (no known model)')) ||
        currentStats.chassis_label ||
        (currentStats.chassis === 'd4'
          ? 'Zettlab D4 (4-Bay)'
          : currentStats.chassis === 'd6u'
            ? 'Zettlab D6 Ultra (6-Bay)'
            : currentStats.chassis === 'd8u'
              ? 'Zettlab D8 Ultra (8-Bay)'
              : currentStats.chassis
                ? String(currentStats.chassis).toUpperCase()
                : currentStats.model || currentStats.name || 'Kiboto Hardware');
      hwModel.textContent = friendlyName;
    }

    if (hwFb) {
      const fbActive =
        currentStats?.peripherals?.fb_active ?? (currentStats?.lcd_active && currentStats?.lcd?.page !== undefined);
      hwFb.textContent = fbActive
        ? t('setup.hw_screen_on', 'Working')
        : t('setup.hw_screen_none', 'None found (that is fine)');
      hwFb.title = fbActive
        ? '/dev/fb0'
        : t('ui.no_framebuffer_device_detected_at', 'No framebuffer device detected at /dev/fb0.');
      hwFb.style.color = fbActive ? 'var(--ok2)' : 'var(--muted)';
    }

    if (hwFans) {
      const fanList = Array.isArray(currentStats.fans) ? currentStats.fans : [];
      const spinningCount = fanList.filter((r) => r > 0).length;
      if (spinningCount > 0) {
        hwFans.textContent = t('setup.hw_fans_on', '{n} of {total} fans running', {
          n: spinningCount,
          total: fanList.length,
        });
        hwFans.style.color = 'var(--ok2)';
      } else if (fanList.length > 0) {
        hwFans.textContent = t('setup.hw_fans_idle', '{total} fans, all stopped for now', { total: fanList.length });
        hwFans.style.color = 'var(--warn)';
      } else {
        hwFans.textContent = t('setup.hw_fans_unknown', 'Fan speeds cannot be read on this machine');
        hwFans.style.color = 'var(--muted)';
      }
    }

    if (hwLeds) {
      const ledReady = currentStats?.peripherals?.led_ready;
      const ledPort = currentStats?.peripherals?.led_port;
      if (ledReady) {
        hwLeds.textContent = t('setup.hw_screen_on', 'Working');
        hwLeds.title = `WS2812B (${ledPort || 'serial'})`;
        hwLeds.style.color = 'var(--ok2)';
      } else {
        hwLeds.textContent = t('setup.hw_leds_none', 'None found');
        hwLeds.title = t('ui.ws2812b_controller_not_detected', 'WS2812B controller not detected');
        hwLeds.style.color = 'var(--muted)';
      }
    }

    // UPS Status
    const upsBadge = document.getElementById('setup-ups-badge');
    const upsText = document.getElementById('setup-ups-text');
    if (upsBadge && upsText) {
      const ups = currentStats?.ups;
      const reading = upsPresentation(ups);
      const charge = reading.charge !== null ? ` - ${reading.charge}%` : '';
      const color = reading.tone === 'ok' ? 'var(--ok2)' : `var(--${reading.tone})`;
      let said = upsDescription(reading);
      if (reading.state === 'none') {
        said = t('setup.ups_none', 'No UPS detected. You can configure a NUT host later in Settings.');
      } else if (reading.state === 'mains') {
        said = `${t('setup.ups_detected', 'UPS online & monitored')} (${ups?.model || ups?.ups_name || 'NUT'})${charge}`;
      } else if (reading.state !== reading.source) {
        said += charge;
      }
      upsBadge.style.background = color;
      upsText.removeAttribute('data-i18n'); // a later language pass must not write "No UPS detected" back
      upsText.textContent = said;
      upsText.style.color = color;
    }
  }

  fillTimezones(document.getElementById('setup-timezone'));
  void Promise.all([offerDrives(document.getElementById('setup-restore-drives')), askFirstSetup()]).then(sayAddress);
  modal.classList.add('open');
  modal.style.zIndex = 'var(--z-modal, 9100)';
  const win = modal.querySelector('.smart-modal-window');
  if (win) bringToFront(win);
}
