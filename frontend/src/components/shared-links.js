/**
 * Links I shared (SET-01): every link a person made, with what it opens, how long it works, and
 * "Stop sharing". Since filescv-d (the board FilesShared) the list is Files' page "Shared by me"
 * (fm-shared-page.js); this module keeps the words a link is said in, and opens that page for the
 * places that opened the old dialog (Start's search, a pinned "links", the share sheet, Settings).
 */
import { loadTexts, t } from '../i18n.js';
import { formatDateTime } from '../format.js';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('files');

/** One sentence on whether a link still works. */
export function linkState(link) {
  if (link.is_expired) return t('links.ended', 'Ended');
  if (link.limit_reached) return t('links.used_up', 'All downloads used');
  if (!link.expires_at) return t('links.never_ends', 'Never ends');
  return t('links.until', 'Works until {when}', { when: formatDateTime(link.expires_at * 1000) });
}

/** Who made a link, when it was someone else, or a maker whose account was deleted or who is now a kid or guest (the link is stopped). */
export function makerLine(link, me) {
  if (!link.created_by) return '';
  if (link.maker_deleted) {
    return t('links.by_deleted', 'Made by {who}, whose account was deleted: the link no longer works', {
      who: link.created_by,
    });
  }
  if (link.maker_may_not_share) {
    return t('links.by_kid', 'Made by {who}, a kid or guest: kids and guests make no links, so it no longer works', {
      who: link.created_by,
    });
  }
  return link.created_by !== me ? t('links.by', 'Made by {who}', { who: link.created_by }) : '';
}

/** Valid, Expired or Broken (filesui-c): the server says; an older server's answer is read the same way. */
export function linkKind(link) {
  if (link.state) return link.state;
  if (link.is_expired || link.limit_reached) return 'expired';
  return link.is_active === false ? 'broken' : 'valid';
}

/**
 * Files at "Shared by me": the person's own links, or with `everyone` (an administrator, from
 * Settings) everyone's. The page itself asks the server, which decides what a person sees.
 * @param {{ everyone?: boolean }} [opts]
 */
export async function openSharedLinks({ everyone = false } = {}) {
  const [page, fm, places] = await Promise.all([
    import('./fm-shared-page.js'),
    import('./file-manager.js'),
    import('./fm-places.js'),
  ]);
  page.wantTab(everyone ? 'all' : 'mine');
  return fm.openFileManager(places.FM_SHARED);
}
