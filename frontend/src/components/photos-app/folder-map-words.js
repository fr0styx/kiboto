/** The words of a map of one folder (Folders → Map): a locale part of their own (phfmap), so Photos'
 *  part keeps its size. Only map-view.js imports it. */
import { loadTexts, t } from '../../i18n.js';

await loadTexts('phfmap');

/** "Map of Trips": the title of the folder's map. */
export const folderMapTitle = (/** @type {string} */ name) => t('phfmap.title', 'Map of {folder}', { folder: name });

/** What the folder's map says when none of its photos has a location. */
export const folderMapNone = () => t('phfmap.none', 'No photo in this folder has a location yet.');
