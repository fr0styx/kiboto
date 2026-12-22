// "Get Jellyfin on your TV" (mkt-i): Jellyfin's own app for each kind of TV, by its official name, and the
// address the app adds as its server. Text only: Kiboto downloads and installs nothing on a TV. Video
// settings › TV (videos-tv.js) and My account › TV (my-tv.js) both show it.
import { html } from '../html.js';
import { t } from '../i18n.js';
import '../styles/tv-lazy.css'; // tokens only

/** [the TV, the app's official name]; brand and app names stay as they are in every language. */
export function tvApps() {
  return [
    ['Samsung', 'Jellyfin for Tizen'],
    ['LG', 'Jellyfin for webOS'],
    [t('jtv.b_android', 'Google TV and Android TV (Sony, Philips, TCL and others)'), 'Jellyfin for Android TV'],
    ['Amazon Fire TV', 'Jellyfin for Fire TV'],
    ['Roku', 'Jellyfin for Roku'],
    ['Apple TV', 'Swiftfin'],
    ['Xbox', 'Jellyfin for Xbox'],
    [t('jtv.b_kodi', 'Other boxes with Kodi'), 'Jellyfin for Kodi'],
  ];
}

/** The help itself: the apps, then the address to add and how to sign in. */
export function tvHelpHtml(address) {
  return html`<div class="jtv-help">
    <p class="jtv-p">${t('jtv.help_intro', 'Install Jellyfin’s own app from the TV’s app store:')}</p>
    <ul class="jtv-apps" role="list">
      ${tvApps().map(([tv, app]) => html`<li><span class="jtv-tv">${tv}</span><span class="jtv-app" translate="no">${app}</span></li>`)}
    </ul>
    ${
      address
        ? html`<p class="jtv-p">${t('jtv.help_server', 'In the app, add this server:')} <code class="jtv-code">${address}</code></p>`
        : html`<p class="jtv-p">${t('jtv.no_address', 'Jellyfin has no port on this Kiboto yet, so a TV can’t reach it.')}</p>`
    }
    <p class="jtv-p">${t('jtv.help_signin', 'Then sign in with your Kiboto name and the TV password you chose in My account.')}</p>
  </div>`;
}

/** A button that shows or hides the help below it (aria-expanded follows it). */
export function tvHelpToggle(id, cls) {
  return html`<button type="button" class="${cls}" data-jtv-help="${id}" aria-controls="${id}" aria-expanded="false">${t('jtv.help', 'Get Jellyfin on your TV')}<span aria-hidden="true">›</span></button>`;
}

/** Shows or hides the help a toggle names, inside root. */
export function toggleHelp(root, btn) {
  const box = /** @type {HTMLElement | null} */ (root.querySelector(`#${CSS.escape(btn.dataset.jtvHelp || '')}`));
  if (!box) return;
  box.hidden = !box.hidden;
  btn.setAttribute('aria-expanded', box.hidden ? 'false' : 'true');
}
