/**
 * The share sheet's phase 2 parts (FM phase 2): a QR code for a link (drawn by the qrcode library
 * the app already has, through remote-access.js), the links already made for the item with Copy,
 * QR and Stop, and the "ask for files" choice for a folder (a link people send files to without
 * seeing what is in it).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { copyTextToClipboard } from '../utils.js';
import { showToast } from '../toast.js';

/** A link's full address: from anywhere when public links are on, else this server's own. */
export function linkUrl(link, origin = typeof window !== 'undefined' ? window.location.origin : '') {
  return link?.public_url || `${origin}${link?.url || ''}`;
}

/** The token of a link (a newer server says it; an older one only in the address). */
export function linkToken(link) {
  return String(
    link?.token ||
      String(link?.url || '')
        .split('/')
        .pop() ||
      ''
  );
}

/** One link in words: what it does, until when, how often it was used. */
export function linkWords(link) {
  const parts = [
    link?.kind === 'upload' ? t('fmshr.asks', 'Asks for files') : t('fmshr.download', 'Download link'),
    link?.expires_at
      ? t('fmshr.until', 'until {when}', { when: formatDateTime(link.expires_at) })
      : t('fmshr.no_end', 'no end date'),
  ];
  if (link?.kind === 'upload') {
    parts.push(
      t('fmshr.received', '{n, plural, one {# file received} other {# files received}}', {
        n: Number(link.received_count) || 0,
      })
    );
  } else {
    parts.push(
      t('fmshr.used', '{n, plural, one {used once} other {used # times}}', { n: Number(link.download_count) || 0 })
    );
  }
  if (link?.has_password) parts.push(t('fm.share_pw_protected', 'Password protected'));
  return parts.join(' · ');
}

/** Draws a QR code of `text` into `box`, as an SVG parsed (not pasted) from the qrcode library. */
export async function drawQr(box, text, qr = null) {
  const make = qr || (await import('./remote-access.js')).qrSvg;
  const svg = await make(text);
  if (!svg) {
    box.textContent = t('fmshr.no_qr', "The QR code couldn't be drawn here; copy the link instead.");
    return false;
  }
  const doc = new DOMParser().parseFromString(svg, 'image/svg+xml');
  box.replaceChildren(document.importNode(doc.documentElement, true));
  box.setAttribute('role', 'img');
  box.setAttribute('aria-label', t('fmshr.qr_label', 'QR code of the link: point a phone camera at it'));
  return true;
}

/** A button that shows or hides the QR code of `url` in `box`. */
export function qrToggle(box, url) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'btn-pill-toggle is-small';
  b.textContent = t('fmshr.show_qr', 'QR code');
  b.setAttribute('aria-expanded', 'false');
  b.addEventListener('click', async () => {
    const show = box.hidden;
    box.hidden = !show;
    b.setAttribute('aria-expanded', show ? 'true' : 'false');
    if (show && !box.firstChild) await drawQr(box, url);
  });
  return b;
}

function button(label, cls = 'btn-pill-toggle is-small') {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  b.textContent = label;
  return b;
}

/** One row of the link list: its words, Copy, QR and Stop. */
function linkRow(link, reload) {
  const li = document.createElement('li');
  li.className = 'fm-share-link';
  const text = document.createElement('span');
  text.className = 'fm-share-link-text';
  text.textContent = linkWords(link);
  const url = linkUrl(link);
  const copy = button(t('fm.ctx_copy', 'Copy'));
  copy.addEventListener('click', () => {
    copyTextToClipboard(url);
    showToast(t('toast.link_copied_to_clipboard', 'Link copied to clipboard!'), 'success');
  });
  const qrBox = document.createElement('div');
  qrBox.className = 'fm-share-qr';
  qrBox.hidden = true;
  const stop = button(t('fmshr.stop', 'Stop'), 'btn-pill-toggle is-small is-danger');
  stop.addEventListener('click', async () => {
    stop.disabled = true;
    try {
      await api.delete(`/api/fs/share-links/${encodeURIComponent(linkToken(link))}`);
      showToast(t('fmshr.stopped', 'The link no longer works.'), 'success');
      reload();
    } catch (err) {
      stop.disabled = false;
      showToast(err?.message || String(err), 'error');
    }
  });
  const tools = document.createElement('span');
  tools.className = 'fm-share-link-tools';
  tools.append(copy, qrToggle(qrBox, url), stop);
  li.append(text, tools, qrBox);
  return li;
}

/**
 * The links already made for `path` that still work, listed in `box` (left empty when there are
 * none); resolves all of them. `keep(links)` may pick one that is shown elsewhere (the share sheet's
 * own link): it is left out of the list.
 * @param {HTMLElement | null} box
 * @param {string} path
 * @param {((links: any[]) => any) | null} [keep]
 */
export async function showLinkList(box, path, keep = null) {
  if (!box) return [];
  let links;
  try {
    const all = await api.get('/api/fs/share-links');
    links = (Array.isArray(all) ? all : []).filter((l) => l && l.path === path && l.is_active !== false);
  } catch (err) {
    console.warn('Share links unavailable:', err);
    return [];
  }
  const kept = keep ? keep(links) : null;
  const rest = links.filter((l) => l !== kept);
  if (!rest.length) {
    box.replaceChildren();
    return links;
  }
  const title = document.createElement('div');
  title.className = 'fm-share-links-title';
  title.textContent = t('fmshr.made', 'Links already made for it');
  const list = document.createElement('ul');
  list.className = 'fm-share-links';
  list.append(...rest.map((l) => linkRow(l, () => showLinkList(box, path, keep))));
  box.replaceChildren(title, list);
  return links;
}
