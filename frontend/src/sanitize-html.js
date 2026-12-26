import DOMPurify from 'dompurify';

// Toasts and confirm dialogs render a little formatting (bold, code, lists, links).
// DOMPurify does the cleaning (FE-09); the regex filter it replaces could be bypassed.
const MODAL_ALLOWED_TAGS = ['strong', 'b', 'em', 'i', 'code', 'br', 'p', 'span', 'small', 'div', 'a', 'ul', 'ol', 'li'];
let _purifyHooked = false;

export function sanitizeModalHtml(html) {
  if (html == null) return '';
  if (!_purifyHooked) {
    _purifyHooked = true;
    DOMPurify.addHook('afterSanitizeAttributes', (node) => {
      const style = node.getAttribute && node.getAttribute('style');
      if (style && /url\s*\(|expression|javascript:/i.test(style)) node.removeAttribute('style');
      if (node.tagName === 'A' && node.getAttribute('href')) {
        node.setAttribute('target', '_blank');
        node.setAttribute('rel', 'noopener noreferrer');
      }
    });
  }
  return DOMPurify.sanitize(String(html), {
    ALLOWED_TAGS: MODAL_ALLOWED_TAGS,
    ALLOWED_ATTR: ['style', 'class', 'href', 'target', 'rel', 'title'],
    ALLOW_DATA_ATTR: false,
    ALLOWED_URI_REGEXP: /^(?:https?:|mailto:|\/|#)/i,
  });
}
