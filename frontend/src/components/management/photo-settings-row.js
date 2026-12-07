// Settings → My account → Photo settings: a row that opens the settings of the Photos app (its
// For me tab, and Household for administrators). The settings live in Photos; this is a way there.
import { html } from '../../html.js';
import { t } from '../../i18n.js';

const ROW_ID = 'photo-settings-row';

/** Opens Photos with its settings on top: `tab` "me" or "household", `section` one part of it. */
export function openPhotoSettings(/** @type {{tab?: string, section?: string}} */ opts = {}) {
  return import('../photos-app/photos-app.js').then((m) =>
    m.openPhotos({ settings: opts.tab || 'me', section: opts.section })
  );
}

/** Draws the row into My account (once). */
export function installPhotoSettingsRow(root = document) {
  const mount = root.getElementById('account-photos-mount');
  if (!mount || root.getElementById(ROW_ID)) return null;
  const row = Object.assign(document.createElement('div'), { id: ROW_ID, className: 'kb-row' });
  row.innerHTML = html`<p class="kb-muted">${t(
    'phs.row_text',
    'How Photos opens and sorts, People, memories, the map and album links. Administrators also choose the folders Photos reads.'
  )}</p>
    <button type="button" class="btn-pill-toggle" data-open-photo-settings>${t('phs.row_open', 'Open Photo settings')}</button>`;
  mount.append(row);
  row.querySelector('[data-open-photo-settings]')?.addEventListener('click', () => openPhotoSettings());
  return row;
}
