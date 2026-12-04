/** The picture viewer's buttons in the viewer header (ids are what file-preview-modal.js and the tests use). */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { ICONS } from '../viewer-kit.js';
import { IV_ICONS } from './icons.js';

/**
 * @param {string} id @param {string} key @param {string} fallback @param {string} icon @param {string} [cls]
 * @param {string} [extra] more attributes
 */
function btnHtml(id, key, fallback, icon, cls = '', extra = '') {
  const l = escapeHtml(t(key, fallback));
  return `<button type="button" class="quicklook-btn${cls ? ` ${cls}` : ''}" id="${id}" title="${l}" aria-label="${l}" data-i18n-title="${key}" data-i18n-aria-label="${key}"${extra}>${icon}</button>`;
}

/** The buttons inside #quicklook-image-tools. */
export function imageToolButtons() {
  // its label follows the order shown (timeline or folder), so it is set from code, not the translation pass
  const orderTitle = escapeHtml(t('iv.timeline_hint', 'Photos by date, from all folders inside this one'));
  return [
    btnHtml('ql-zoom-out', 'preview.zoom_out', 'Zoom out', ICONS.zoomOut, 'iv-phone-hide'),
    `<button type="button" class="quicklook-zoom-pill iv-phone-hide" id="quicklook-zoom-pill" title="${escapeHtml(t('iv.fit_toggle', 'Fit to screen, or show at full size (Z)'))}" data-i18n-title="iv.fit_toggle" aria-label="${escapeHtml(t('iv.fit_toggle', 'Fit to screen, or show at full size (Z)'))}" data-i18n-aria-label="iv.fit_toggle">${escapeHtml(t('preview.fit', 'Fit'))}</button>`,
    btnHtml('ql-zoom-in', 'preview.zoom_in', 'Zoom In (+)', ICONS.zoomIn, 'iv-phone-hide'),
    btnHtml('ql-actual-size', 'iv.actual_size', 'Full size: one photo pixel per screen pixel', '1:1', 'iv-phone-hide'),
    btnHtml(
      'ql-rotate-ccw',
      'iv.rotate_ccw',
      'Turn left (saves the file, with Undo)',
      ICONS.rotateLeft,
      'iv-phone-hide'
    ),
    btnHtml(
      'ql-rotate-cw',
      'iv.rotate_cw',
      'Turn right (R, saves the file, with Undo)',
      ICONS.rotateRight,
      'iv-phone-hide'
    ),
    btnHtml('ql-flip-h', 'iv.flip', 'Mirror (saves the file, with Undo)', ICONS.flip, 'iv-phone-hide'),
    '<span class="iv-sep iv-phone-hide" aria-hidden="true"></span>',
    btnHtml('ql-fav-btn', 'iv.favourite', 'Favourite (F)', IV_ICONS.heart, 'iv-fav', ' aria-pressed="false" hidden'),
    btnHtml(
      'ql-slideshow-btn',
      'iv.slideshow_key',
      'Slideshow (P)',
      IV_ICONS.play,
      'iv-phone-hide',
      ' aria-pressed="false"'
    ),
    `<button type="button" class="quicklook-btn iv-order-btn iv-phone-hide" id="ql-timeline-btn" aria-pressed="false" title="${orderTitle}">${IV_ICONS.calendar}<span>${escapeHtml(t('iv.timeline', 'Timeline'))}</span></button>`,
    btnHtml('ql-bin-btn', 'iv.bin', 'Move to Recycle Bin (Delete)', IV_ICONS.trash, 'iv-phone-hide'),
    btnHtml('ql-more-btn', 'iv.more', 'More', IV_ICONS.more, 'iv-more', ' aria-haspopup="menu" aria-expanded="false"'),
  ].join('');
}
