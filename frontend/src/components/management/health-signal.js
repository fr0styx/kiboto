// "Help improve Kiboto": the anonymous weekly report (docs/HEALTH_SIGNAL.md). On by default, one switch
// turns it off (and forgets the random id); the card shows exactly what is sent.
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { formatDateTime } from '../../format.js';
import { uiCard } from '../../ui/primitives.js';

const CARD_ID = 'health-signal-card';

function lastSentText(status) {
  if (status.last_sent)
    return t('health.last_sent', 'Last sent: {when}').replace('{when}', formatDateTime(status.last_sent * 1000));
  if (status.first_report_after) {
    return t('health.first_after', 'The first report goes out once Kiboto has run for a day: {when}.').replace(
      '{when}',
      formatDateTime(status.first_report_after * 1000)
    );
  }
  return t('health.never', 'Not sent yet.');
}

function unavailableText(status) {
  if (status.switched_off) return t('health.switched_off', 'Switched off for this install (HEALTH_SIGNAL=off).');
  return t('health.unavailable', 'Not available in this version yet.');
}

/** The card: the basic report's switch, the usage details' switch beside it, and exactly what each sends. */
export function renderHealthSignal(card, status) {
  const available = !!status.available;
  const on = !!status.enabled;
  const details = on && !!status.details;
  const body = html`<div class="hs-block">
      <label class="kb-switch-inline hs-switch-row">
        <span class="kb-switch-inline-text">
          <strong class="hs-switch-title">${t('health.switch', 'Send an anonymous weekly report')}</strong>
          <span class="kb-muted hs-switch-desc">${t('health.basic_desc', 'Once a week, send the app version and how it was built, the edition, platform, processor type, how long this install has run and a range for the number of drives. No names, addresses, files or serial numbers. It is on unless you switch it off; turning it off forgets the random id.')}</span>
        </span>
        <input type="checkbox" class="sth-switch" id="health-signal-switch" role="switch" ${on ? 'checked' : ''} ${available ? '' : 'disabled'}>
      </label>
      ${available ? '' : html`<p class="kb-muted hs-unavail">${unavailableText(status)}</p>`}
      <details class="hs-details"><summary>${t('health.preview', 'See exactly what is sent')}</summary>
      <pre class="hs-preview" id="health-signal-preview">${JSON.stringify(status.preview, null, 2)}</pre></details>
    </div>
    <div class="hs-block">
      <label class="kb-switch-inline hs-switch-row">
        <span class="kb-switch-inline-text">
          <strong class="hs-switch-title">${t('health.details_switch', 'Also send usage details')}</strong>
          <span class="kb-muted hs-switch-desc">${t('health.details_desc', 'Usage details: which features are in use, the version before the last update, the language, ranges for memory, processor cores, storage, apps and people, the graphics card maker, the file-sharing protocols on, the AI server kind and which catalog apps are installed. Off unless you turn it on.')}</span>
        </span>
        <input type="checkbox" class="sth-switch" id="health-signal-details" role="switch" ${details ? 'checked' : ''} ${available && on ? '' : 'disabled'}>
      </label>
      <details class="hs-details"><summary>${t('health.preview_details', 'See exactly what the usage details add')}</summary>
      <pre class="hs-preview" id="health-signal-preview-details">${JSON.stringify(status.preview_details || {}, null, 2)}</pre></details>
    </div>
    <p class="kb-muted hs-last" id="health-signal-last">${on ? lastSentText(status) : ''}</p>`;
  card.innerHTML = uiCard({ title: t('health.title', 'Help improve Kiboto'), body: String(body), variant: 'boxed' });
  const wire = (id, key) => {
    const sw = card.querySelector(id);
    sw?.addEventListener('change', async () => {
      sw.disabled = true;
      try {
        renderHealthSignal(card, await api.put('/api/system/health-signal', { [key]: sw.checked }));
      } catch {
        sw.checked = !sw.checked;
        sw.disabled = false;
      }
    });
  };
  wire('#health-signal-switch', 'enabled');
  wire('#health-signal-details', 'details');
}

/** Adds the card under Software Updates in Mission Control. */
export async function installHealthSignal(root = document) {
  const updates = root.getElementById('update-status-box')?.closest('.drawer-card');
  if (!updates || root.getElementById(CARD_ID)) return;
  const card = document.createElement('div');
  card.id = CARD_ID;
  // Help comes last on General, with the report for support (SET-23); next to updates where that page isn't
  const body = root.getElementById('about-side') || updates.closest('.mgmt-detail-body'); // setcv-c: its column
  if (body) body.append(card);
  else updates.insertAdjacentElement('afterend', card);
  try {
    renderHealthSignal(card, await api.get('/api/system/health-signal'));
  } catch {
    card.remove();
  }
}
