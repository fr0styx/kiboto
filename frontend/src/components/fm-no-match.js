/**
 * What a search with no result says (SET-28, filesfix-a): Recent with nothing yet, a search of this
 * folder, or a search of everywhere. Everywhere asks the index only, so no drive wakes: its answer
 * says plainly that only indexed files are searched, offers "Search this folder" (which reads the
 * folder itself), and takes an administrator to the index setting in Files' Settings. "Nothing here
 * matches" said "here" for a search of everywhere too.
 */
import { t } from '../i18n.js';
import { filtersOn, noFilters, renderFilterBar, showFilterBar } from './fm-search-panel.js';
import { folderLabel } from './fm-breadcrumbs.js';
import { isAdmin } from './fm-details.js';
import { openFilesSettings } from './fm-settings.js';

/** @param {string} label @param {string} cls @param {() => void} onClick */
function button(label, cls, onClick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  b.textContent = label;
  b.addEventListener('click', onClick);
  return b;
}

/** The first line: what was not found. */
function headline(fm, recent, everywhere) {
  const words = fm.lastSearch || fm.searchQuery || '';
  if (recent) return t('fmrec.empty', 'Nothing yet: files you open, upload or change show up here.');
  if (everywhere && words) return t('fmsrch.none_indexed', 'No indexed file matches "{q}".', { q: words });
  if (everywhere) return t('fmsrch.none_indexed_filters', 'No indexed file matches these filters.');
  if (words) return t('fm.no_match', 'Nothing here matches "{q}".', { q: words });
  return t('fmsrch.no_match', 'Nothing matches these filters.');
}

/** "Clear the search", or "Back to …" when Recent is shown. */
function clearButton(fm, recent) {
  const label = recent
    ? t('fm.back_to', 'Back to {name}', { name: folderLabel(fm.currentPath) })
    : t('fm.clear_search', 'Clear the search');
  return button(label, 'btn-pill-toggle fm-no-match-clear', () => {
    if (recent) {
      fm.endRecent();
      return;
    }
    const input = /** @type {HTMLInputElement | null} */ (fm.searchInput);
    if (input) input.value = '';
    if (fm.pane && filtersOn(fm.pane.filters)) {
      fm.pane.filters = noFilters(); // the filters go with the words
      fm.filterBar?.replaceChildren();
    }
    fm.handleSearchInput('');
    if (fm.pane) showFilterBar(fm);
  });
}

/**
 * The box shown in place of the rows when a search found nothing.
 * @param {any} fm the window
 */
export function noMatchBox(fm) {
  const box = document.createElement('div');
  box.className = 'fmx-fs13-muted-center fm-no-match';
  box.setAttribute('role', 'status');
  const recent = Boolean(fm._serverSearch?.recent);
  const everywhere = !recent && fm.pane?.filters?.scope === 'everywhere';
  const p = document.createElement('p');
  p.textContent = headline(fm, recent, everywhere);
  box.append(p);
  const acts = document.createElement('div');
  acts.className = 'fm-no-match-acts';
  if (everywhere) {
    const why = document.createElement('p');
    why.className = 'fm-no-match-why';
    why.textContent = t(
      'fmsrch.index_only',
      'Everywhere searches only the files in the index, so no drive wakes. A file that is not indexed is not found.'
    );
    box.append(why);
    acts.append(
      button(t('fmsrch.search_here', 'Search this folder'), 'btn-pill-toggle is-primary fm-no-match-here', () => {
        fm.pane.filters = { ...fm.pane.filters, scope: 'here' };
        renderFilterBar(fm, fm._onFilters);
        fm._onFilters?.(fm.pane.filters);
      })
    );
  }
  acts.append(clearButton(fm, recent));
  // the index is chosen in Files' Settings (Household), which only an administrator can change
  if (everywhere && isAdmin())
    acts.append(
      button(t('fmsrch.index_settings', 'Index settings'), 'btn-pill-toggle is-ghost fm-no-match-index', () =>
        openFilesSettings(fm.host || fm, 'household')
      )
    );
  box.append(acts);
  return box;
}
