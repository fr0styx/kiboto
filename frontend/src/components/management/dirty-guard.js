/**
 * Settings Sticky Dirty-State Guard (Wave 2).
 * Tracks unsaved edits inside Settings panes that have manual Save actions while ignoring
 * instant-save switches/toggles and search inputs. Renders a calm sticky bottom bar
 * ("Unsaved changes — Discard / Apply") and guards pane switches & window closing.
 */
import { t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { KibotoEventBus } from '../../event-bus.js';

const SAVE_BTN_SELECTOR = [
  '[data-mgmt-save]',
  'button[type="submit"]',
  '#sec-save-btn',
  '#btn-ts-save-routes',
  '#btn-ai-save-schedule',
  '#modal-clock-tz-save-btn',
  '[id$="-save-btn"]',
  '[id^="btn-save-"]',
].join(', ');

const IGNORE_INPUT_TYPES = new Set(['hidden', 'search', 'button', 'submit', 'reset', 'file']);

/** @type {WeakMap<HTMLElement, Map<HTMLElement, string | boolean>>} */
let _baselines = new WeakMap();
/** @type {HTMLElement | null} */
let _dirtyPane = null;
/** @type {number} */
let _dirtyCount = 0;
let _bound = false;
let _suppress = false;
/** @type {Array<() => void>} */
let _unsubs = [];

/** Returns whether an element is visible (not hidden or display:none). */
function isVisible(el) {
  if (!el || !el.isConnected) return false;
  if (el.hidden) return false;
  if (el.style && el.style.display === 'none') return false;
  return true;
}

/** Returns true if element lives inside a nested modal/dialog rather than the Settings pane itself. */
function insideNestedModal(el, pane) {
  const modal = el.closest('.smart-modal-backdrop, dialog');
  return Boolean(modal && (!pane || pane.contains(modal)));
}

/** Finds the enclosing Settings pane (.mgmt-tab-pane or .mgmt-detail-card) for a node. */
export function findSettingsPane(el) {
  if (!(el instanceof Element)) return null;
  const tabPane = /** @type {HTMLElement | null} */ (el.closest('[data-mgmt-manual-form], .mgmt-tab-pane'));
  if (tabPane) return tabPane;
  return /** @type {HTMLElement | null} */ (el.closest('.mgmt-detail-card'));
}

/** Locates a manual Save button inside a Settings pane (ignoring nested dialogs). */
export function findManualSaveButton(pane) {
  if (!pane) return null;
  const candidates = pane.querySelectorAll(SAVE_BTN_SELECTOR);
  for (const btn of candidates) {
    const htmlBtn = /** @type {HTMLButtonElement} */ (btn);
    if (insideNestedModal(htmlBtn, pane)) continue;
    if (!isVisible(htmlBtn)) continue;
    return htmlBtn;
  }
  return null;
}

/** Checks whether a form control participates in dirty tracking. */
export function isTrackableControl(el, pane = findSettingsPane(el)) {
  if (!el || !pane) return false;
  if (!(el instanceof HTMLInputElement || el instanceof HTMLSelectElement || el instanceof HTMLTextAreaElement)) {
    return false;
  }
  if (el.disabled || ('readOnly' in el && el.readOnly)) return false;
  if (insideNestedModal(el, pane)) return false;
  if (el.hasAttribute('data-dirty-ignore') || el.hasAttribute('data-instant-save')) return false;
  if (el.closest('[data-dirty-ignore], [data-instant-save]')) return false;

  // Explicitly submitted forms save their switches with the other fields.
  if (el.matches('input[type="checkbox"]') && pane.matches('[data-mgmt-manual-form]')) {
    return Boolean(findManualSaveButton(pane));
  }
  // Ignore instant-save toggle switches
  if (el.getAttribute('role') === 'switch') return false;
  if (el.classList.contains('sth-switch') || el.closest('.switch, .toggle-switch')) return false;

  // Ignore search/filter inputs
  if (el instanceof HTMLInputElement && IGNORE_INPUT_TYPES.has((el.type || 'text').toLowerCase())) return false;
  const ident = `${el.id || ''} ${el.name || ''} ${el.className || ''}`;
  if (/\b(search|filter)\b|peer-search|mgmt-search/i.test(ident)) return false;

  return Boolean(findManualSaveButton(pane));
}

/** Reads the current comparable value of a form control. */
function readValue(el) {
  if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) {
    return Boolean(el.checked);
  }
  return String(el.value ?? '');
}

/** Reads the initial default value of a form control (used when no explicit baseline snapshot existed yet). */
function readDefaultValue(el) {
  if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) {
    return Boolean(el.defaultChecked);
  }
  if (el instanceof HTMLSelectElement) {
    const def = Array.from(el.options).find((o) => o.defaultSelected) || el.options[0];
    return def ? String(def.value) : '';
  }
  return String(el.defaultValue ?? '');
}

/** Writes a saved baseline value back to a form control without firing dirty tracking. */
function writeValue(el, val) {
  if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) {
    el.checked = Boolean(val);
  } else {
    el.value = String(val ?? '');
  }
}

/** Snapshots current values of all trackable controls in `pane`. */
export function snapshotPane(pane, { overwrite = true } = {}) {
  if (!pane) return;
  let map = _baselines.get(pane);
  if (!map || overwrite) {
    map = new Map();
    _baselines.set(pane, map);
  }
  const controls = pane.querySelectorAll('input, select, textarea');
  for (const node of controls) {
    const ctrl = /** @type {HTMLElement} */ (node);
    if (!isTrackableControl(ctrl, pane)) continue;
    if (overwrite || !map.has(ctrl)) {
      map.set(ctrl, readValue(ctrl));
    }
  }
}

/** Computes how many tracked fields in `pane` differ from their baseline. */
function countChangedFields(pane) {
  if (!pane) return 0;
  const map = _baselines.get(pane);
  if (!map) return 0;
  let changed = 0;
  for (const [ctrl, baseVal] of map.entries()) {
    if (!ctrl.isConnected || !pane.contains(ctrl)) continue;
    if (readValue(ctrl) !== baseVal) changed += 1;
  }
  return changed;
}

/** Ensures the sticky dirty bar DOM exists inside #mgmt-content-pane (or falls back gracefully). */
function getStickyBar() {
  let bar = /** @type {HTMLElement | null} */ (document.getElementById('mgmt-dirty-bar'));
  if (bar) return bar;
  const host = document.getElementById('mgmt-content-pane') || document.getElementById('management-detail-container');
  if (!host) return null;
  bar = document.createElement('div');
  bar.id = 'mgmt-dirty-bar';
  bar.className = 'mgmt-dirty-bar';
  bar.setAttribute('role', 'region');
  bar.setAttribute('aria-live', 'polite');
  bar.hidden = true;
  const copy = document.createElement('div');
  copy.className = 'mgmt-dirty-bar-copy';
  const titleEl = document.createElement('strong');
  titleEl.className = 'mgmt-dirty-bar-title';
  titleEl.dataset.mgmtDirtyTitle = '';
  const subEl = document.createElement('span');
  subEl.className = 'mgmt-dirty-bar-sub';
  subEl.dataset.mgmtDirtySub = '';
  copy.append(titleEl, subEl);
  const actions = document.createElement('div');
  actions.className = 'mgmt-dirty-bar-actions';
  const discardBtn = document.createElement('button');
  discardBtn.type = 'button';
  discardBtn.className = 'btn-pill-toggle is-small is-ghost';
  discardBtn.id = 'mgmt-dirty-discard';
  const applyBtn = document.createElement('button');
  applyBtn.type = 'button';
  applyBtn.className = 'btn-pill-toggle is-small is-primary';
  applyBtn.id = 'mgmt-dirty-apply';
  actions.append(discardBtn, applyBtn);
  bar.append(copy, actions);
  host.appendChild(bar);
  return bar;
}

/** Updates the sticky bottom bar visibility and labels. */
function renderDirtyBar() {
  const bar = getStickyBar();
  if (!bar) return;
  const dirty = Boolean(_dirtyPane && _dirtyCount > 0);
  bar.hidden = !dirty;
  bar.classList.toggle('is-visible', dirty);
  if (!dirty) return;
  const titleEl = bar.querySelector('[data-mgmt-dirty-title]');
  const subEl = bar.querySelector('[data-mgmt-dirty-sub]');
  const discardBtn = bar.querySelector('#mgmt-dirty-discard');
  const applyBtn = bar.querySelector('#mgmt-dirty-apply');
  if (titleEl) {
    titleEl.textContent = t('mgmt.unsaved_changes', 'Unsaved changes');
  }
  if (subEl) {
    subEl.textContent = t('mgmt.unsaved_count', '{count, plural, one {# field modified} other {# fields modified}}', {
      count: _dirtyCount,
    });
  }
  if (discardBtn) discardBtn.textContent = t('mgmt.discard_changes', 'Discard');
  if (applyBtn) applyBtn.textContent = t('mgmt.apply_changes', 'Apply');
}

/** Clears all tracked dirty state and baselines (used on logout/session expiry). */
export function clearDirtyState() {
  _baselines = new WeakMap();
  _dirtyPane = null;
  _dirtyCount = 0;
  renderDirtyBar();
}

/** Returns true if the active Settings pane currently has unsaved manual form changes. */
export function isSettingsDirty(within = null) {
  if (within && !within.contains(_dirtyPane)) return false;
  if (!_dirtyPane || !_dirtyPane.isConnected) return false;
  _dirtyCount = countChangedFields(_dirtyPane);
  if (_dirtyCount === 0) {
    _dirtyPane = null;
    renderDirtyBar();
    return false;
  }
  return true;
}

/** Marks the active (or specified) pane as clean and re-snapshots its current values. */
export function markSettingsClean(pane = _dirtyPane) {
  if (pane) snapshotPane(pane, { overwrite: true });
  _dirtyPane = null;
  _dirtyCount = 0;
  renderDirtyBar();
}

/** Reverts all modified tracked controls in the dirty pane back to their baseline values. */
export function discardSettingsChanges({ silent = false } = {}) {
  const pane = _dirtyPane;
  if (!pane) return false;
  const map = _baselines.get(pane);
  _suppress = true;
  try {
    if (map) {
      for (const [ctrl, baseVal] of map.entries()) {
        if (!ctrl.isConnected || !pane.contains(ctrl)) continue;
        if (readValue(ctrl) !== baseVal) {
          writeValue(ctrl, baseVal);
          ctrl.dispatchEvent(new Event('input', { bubbles: true }));
          ctrl.dispatchEvent(new Event('change', { bubbles: true }));
        }
      }
    }
  } finally {
    _suppress = false;
  }
  _dirtyPane = null;
  _dirtyCount = 0;
  renderDirtyBar();
  if (!silent) showToast(t('mgmt.changes_discarded', 'Changes discarded'), 'info');
  return true;
}

/**
 * Applies the active dirty pane by invoking its manual Save button (or form submit).
 * Validates forms before submitting and never clears dirty if validation fails or an async save
 * is in flight (disabled button / data-mgmt-async-save="1"), waiting for settings:saved instead.
 */
export function applySettingsChanges() {
  const pane = _dirtyPane;
  if (!pane) return false;
  const saveBtn = findManualSaveButton(pane);
  if (!saveBtn) {
    markSettingsClean(pane);
    return false;
  }
  if (saveBtn.form && typeof saveBtn.form.checkValidity === 'function' && !saveBtn.form.checkValidity()) {
    saveBtn.form.reportValidity?.();
    return false;
  }
  const isAsync = saveBtn.dataset.mgmtAsyncSave === '1';
  if (saveBtn.type === 'submit' && saveBtn.form && typeof saveBtn.form.requestSubmit === 'function') {
    saveBtn.form.requestSubmit(saveBtn);
  } else {
    saveBtn.click();
  }
  if (!isAsync && !saveBtn.disabled && !saveBtn.hasAttribute('aria-busy')) {
    markSettingsClean(pane);
  }
  return true;
}

/**
 * Guards navigation (switching section/tab or closing Settings) when unsaved changes exist.
 * Runs `proceed()` immediately when clean, or asks confirmation to discard & continue when dirty.
 * @param {() => void} proceed
 * @returns {boolean} true if proceeded immediately, false if confirmation was prompted
 */
export function guardDirtyNavigation(proceed) {
  if (!isSettingsDirty()) {
    proceed();
    return true;
  }
  showConfirmToast(
    t('mgmt.unsaved_leave_confirm', 'You have unsaved changes. Discard them and leave this page?'),
    () => {
      discardSettingsChanges({ silent: true });
      proceed();
    }
  );
  return false;
}

/** Captures a control's current live value into the pane's baseline before user interaction mutates it. */
function captureControlBeforeEdit(target) {
  if (!(target instanceof HTMLElement)) return;
  const ctrl =
    target instanceof HTMLLabelElement && target.control instanceof HTMLElement
      ? target.control
      : /** @type {HTMLElement | null} */ (target.closest('input, select, textarea') || target);
  if (!ctrl) return;
  const pane = findSettingsPane(ctrl);
  if (!pane || !isTrackableControl(ctrl, pane)) return;
  let map = _baselines.get(pane);
  if (!map) {
    map = new Map();
    _baselines.set(pane, map);
  }
  if (!map.has(ctrl)) map.set(ctrl, readValue(ctrl));
}

/** Wires delegated listeners on the Settings detail container and sticky bar once. */
export function initSettingsDirtyGuard() {
  const container = document.getElementById('management-detail-container');
  if (!container || _bound) return;
  _bound = true;

  container.addEventListener(
    'focusin',
    (e) => {
      if (!_suppress) captureControlBeforeEdit(e.target);
    },
    true
  );
  container.addEventListener(
    'pointerdown',
    (e) => {
      if (!_suppress) captureControlBeforeEdit(e.target);
    },
    true
  );

  const onEdit = (e) => {
    if (_suppress) return;
    const target = /** @type {HTMLElement | null} */ (e.target instanceof HTMLElement ? e.target : null);
    if (!target) return;
    const pane = findSettingsPane(target);
    if (!pane || !isTrackableControl(target, pane)) return;
    let map = _baselines.get(pane);
    if (!map) {
      map = new Map();
      _baselines.set(pane, map);
    }
    if (!map.has(target)) {
      map.set(target, readDefaultValue(target));
    }
    const count = countChangedFields(pane);
    if (count > 0) {
      _dirtyPane = pane;
      _dirtyCount = count;
    } else if (_dirtyPane === pane) {
      _dirtyPane = null;
      _dirtyCount = 0;
    }
    renderDirtyBar();
  };

  container.addEventListener('input', onEdit);
  container.addEventListener('change', onEdit);

  container.addEventListener('submit', (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target instanceof HTMLFormElement ? e.target : null);
    const pane = form ? findSettingsPane(form) : null;
    if (!pane || pane !== _dirtyPane) return;
    if (typeof form.checkValidity === 'function' && !form.checkValidity()) return;
    const btn = findManualSaveButton(pane);
    if (btn && (btn.disabled || btn.dataset.mgmtAsyncSave === '1' || btn.hasAttribute('aria-busy'))) return;
    if (!e.defaultPrevented) markSettingsClean(pane);
  });

  const contentPane = document.getElementById('mgmt-content-pane') || container;
  contentPane.addEventListener('click', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    if (!target) return;
    if (target.closest('#mgmt-dirty-discard')) {
      e.preventDefault();
      discardSettingsChanges();
    } else if (target.closest('#mgmt-dirty-apply')) {
      e.preventDefault();
      applySettingsChanges();
    }
  });

  _unsubs.push(
    KibotoEventBus.on('settings:saved', (payload) => {
      const targetPane = payload?.pane instanceof HTMLElement ? payload.pane : _dirtyPane;
      if (targetPane) markSettingsClean(targetPane);
    }),
    KibotoEventBus.on('auth:logout', () => clearDirtyState()),
    KibotoEventBus.on('auth:required', () => clearDirtyState())
  );
}

/** Resets internal state between unit tests. */
export function _resetDirtyGuardForTesting() {
  for (const off of _unsubs) off?.();
  _unsubs = [];
  _baselines = new WeakMap();
  _dirtyPane = null;
  _dirtyCount = 0;
  _bound = false;
  _suppress = false;
}
