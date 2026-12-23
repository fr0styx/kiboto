// The words of Photos' "My edits" settings card (later-xmp): with the viewer's marks (edits-beside.js) a
// part of their own, loaded when the settings sheet opens, so the Photos window's first words stay as they are.
import { loadTexts, t } from '../../i18n.js';

await loadTexts('phedits');

/** The card's title, the switch and the line under it. */
export const editsWords = () => ({
  title: t('phset.edits_h', 'My edits'),
  label: t('phset.sidecar', 'Keep my edits in a file beside each photo'),
  note: t(
    'phset.sidecar_note',
    'Stars, colour, title, keywords, crop and turn go in a .xmp file that other photo apps read, and edits made there show here.'
  ),
});
