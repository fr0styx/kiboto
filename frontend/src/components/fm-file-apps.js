/**
 * Unified file-association router for Files and QuickLook.
 * Maps file extensions to built-in Kiboto apps (Docs, Papers, Contacts, Calendar) and folder sync,
 * gating every action with route-access.js canOpen().
 */
import { KibotoEventBus } from '../event-bus.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { canOpen, currentUser } from '../route-access.js';

export const DOCS_NATIVE_RE = /\.(kdoc\.md|kdeck\.md|ksheet\.json|csv|tsv)$/i;
export const OFFICE_EXT_RE = /\.(docx|xlsx|pptx|odt|ods|odp)$/i;
export const PDF_EXT_RE = /\.pdf$/i;
export const VCF_EXT_RE = /\.(vcf|vcard)$/i;
export const ICS_EXT_RE = /\.ics$/i;

/** @param {string} name */
export function isDocsNativeFile(name) {
  return DOCS_NATIVE_RE.test(String(name || ''));
}

/** @param {string} name */
export function isOfficeFile(name) {
  return OFFICE_EXT_RE.test(String(name || ''));
}

/** @param {string} name */
export function isPdfFile(name) {
  return PDF_EXT_RE.test(String(name || ''));
}

/** @param {string} name */
export function isVcfFile(name) {
  return VCF_EXT_RE.test(String(name || ''));
}

/** @param {string} name */
export function isIcsFile(name) {
  return ICS_EXT_RE.test(String(name || ''));
}

/**
 * Cross-app actions applicable to a single file, gated by the user's app permissions.
 * @param {string} name
 * @param {any} [user]
 * @returns {Array<{ act: string, appId: string, icon: string, label: string }>}
 */
export function fileAppActions(name, user = currentUser()) {
  const n = String(name || '');
  /** @type {Array<{ act: string, appId: string, icon: string, label: string }>} */
  const out = [];
  if ((isDocsNativeFile(n) || isOfficeFile(n)) && canOpen('docs', user)) {
    out.push({ act: 'open-docs', appId: 'docs', icon: '📄', label: t('fmmenu.open_docs', 'Open in Docs') });
  }
  if (isPdfFile(n) && canOpen('papers', user)) {
    out.push({
      act: 'file-in-papers',
      appId: 'papers',
      icon: '🗂️',
      label: t('fmmenu.file_in_papers', 'File in Papers'),
    });
  }
  if (isVcfFile(n) && canOpen('contacts', user)) {
    out.push({
      act: 'import-contacts',
      appId: 'contacts',
      icon: '👤',
      label: t('fmmenu.import_contacts', 'Import to Contacts'),
    });
  }
  if (isIcsFile(n) && canOpen('calendar', user)) {
    out.push({
      act: 'import-calendar',
      appId: 'calendar',
      icon: '📅',
      label: t('fmmenu.add_to_calendar', 'Add to Calendar'),
    });
  }
  return out;
}

/**
 * Primary built-in app that owns double-click/Enter opening for a file, or null for QuickLook.
 * @param {string} name
 * @param {any} [user]
 * @returns {{ id: string, arg: (path: string) => Record<string, any> } | null}
 */
export function primaryAppForFile(name, user = currentUser()) {
  if (isDocsNativeFile(name) && canOpen('docs', user)) {
    return { id: 'docs', arg: (path) => ({ path }) };
  }
  return null;
}

/**
 * Dispatch a cross-app file or folder action via KibotoEventBus.
 * @param {string} act
 * @param {string} path
 * @returns {boolean}
 */
export function openFileInApp(act, path) {
  if (!path) return false;
  if (act === 'open-docs') {
    KibotoEventBus.emit('app:open', { id: 'docs', arg: { path } });
    return true;
  }
  if (act === 'file-in-papers') {
    KibotoEventBus.emit('app:open', { id: 'papers', arg: { importPath: path } });
    return true;
  }
  if (act === 'import-contacts') {
    KibotoEventBus.emit('app:open', { id: 'contacts', arg: { importPath: path } });
    return true;
  }
  if (act === 'import-calendar') {
    KibotoEventBus.emit('app:open', { id: 'calendar', arg: { importPath: path } });
    return true;
  }
  if (act === 'sync-folder') {
    KibotoEventBus.emit('app:open', { id: 'sync', arg: { addLocal: path } });
    return true;
  }
  return false;
}

/**
 * Renders the Office document preview card inside QuickLook instead of a raw hex dump.
 * @param {HTMLElement} bodyEl
 * @param {{ canDocs: boolean, onOpenDocs: () => void, onDownload: () => void }} opts
 */
export function renderOfficePreviewCard(bodyEl, { canDocs, onOpenDocs, onDownload }) {
  const msg = t('ql.office_msg', 'Open this Office file in Docs to view or edit it, or download a copy.');
  const openBtn = canDocs
    ? html`<button type="button" class="btn-pill-toggle is-primary" data-ql-office="docs">
        ${t('fmmenu.open_docs', 'Open in Docs')}
      </button>`
    : '';
  bodyEl.innerHTML = html`
    <div class="qlv-col-muted">
      <svg class="ic qlv-fs36" aria-hidden="true"><use href="#i-docs"></use></svg>
      <span>${msg}</span>
      <div class="quicklook-btn-group">
        ${openBtn}
        <button type="button" class="btn-pill-toggle" data-ql-office="download">
          ${t('preview.download', 'Download')}
        </button>
      </div>
    </div>
  `;
  bodyEl.querySelector('[data-ql-office="docs"]')?.addEventListener('click', onOpenDocs);
  bodyEl.querySelector('[data-ql-office="download"]')?.addEventListener('click', onDownload);
}
