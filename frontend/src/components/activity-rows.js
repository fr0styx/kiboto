/**
 * One entry of the activity timeline as the Activity screen and My activity draw it: a sentence in
 * the reader's language, who, from which device and address, what set it off, and the stored
 * fields when it is opened (backend/services/activity_timeline.py gives the entries).
 */
import { t } from '../i18n.js';
import { formatDateTime, formatTime } from '../format.js';
import { html } from '../html.js';
import { signinSentence } from './history-signins.js';
import { deviceLabel } from '../device-name.js';
import { actionLabel } from './file-activity.js';
import { eventView } from '../event-view.js';
import '../styles/activity-lazy.css'; // the timeline's own sheet loads with the first activity screen

export const CATEGORIES = ['signins', 'settings', 'files', 'apps', 'storage', 'system'];
export const TRIGGERS = ['person', 'app', 'schedule', 'kiboto'];

export function categoryLabel(cat) {
  const words = {
    signins: t('actlog.cat.signins', 'Sign-ins'),
    settings: t('actlog.cat.settings', 'Settings'),
    files: t('actlog.cat.files', 'Files'),
    apps: t('actlog.cat.apps', 'Apps'),
    storage: t('actlog.cat.storage', 'Storage'),
    system: t('actlog.cat.system', 'System'),
  };
  return words[cat] || cat || '';
}

export function triggerLabel(trigger) {
  const words = {
    person: t('actlog.by.person', 'A person'),
    app: t('actlog.by.app', 'An app or token'),
    schedule: t('actlog.by.schedule', 'A schedule'),
    kiboto: t('actlog.by.kiboto', 'Kiboto itself'),
  };
  return words[trigger] || trigger || '';
}

export function resultLabel(result) {
  const words = {
    ok: t('actlog.res.ok', 'Done'),
    refused: t('actlog.res.refused', 'Refused'),
    failed: t('actlog.res.failed', 'Failed'),
    warning: t('actlog.res.warning', 'Needs a look'),
  };
  return words[result] || result || '';
}

const AREAS = {
  accounts: 'sign-in and accounts',
  people: 'people and groups',
  security: 'security',
  network: 'network',
  notifications: 'notifications',
  connections: 'connections',
  desktop: 'the desktop',
  ai: 'Kib',
  family: 'family access',
  files: 'files',
  media: 'photos and videos',
  sharing: 'sharing',
  apps: 'apps',
  vms: 'virtual machines',
  storage: 'storage',
  drives: 'drives',
  backup: 'backups',
  system: 'system settings',
  hardware: 'hardware',
  other: 'something',
};

/** The words of a change's area ("storage"), for "Changed {area}". */
export function areaWord(area) {
  return t(`actlog.area.${area}`, AREAS[area] || area || AREAS.other);
}

/** The entry as one sentence, and a second line where the store has one. */
export function entrySentence(row) {
  if (row.source === 'change') {
    const text = row.kind
      ? t(`actlog.l.${row.kind}`, row.text)
      : t('actlog.changed', 'Changed {area}', { area: areaWord(row.area) });
    return { text, more: row.fields?.path || '' };
  }
  if (row.source === 'security') {
    return {
      text: signinSentence({
        event_type: row.kind,
        actor_username: row.person,
        actor_ip: row.address,
        details: row.details || {},
      }),
      more: '',
    };
  }
  if (row.source === 'file') {
    const f = row.fields || {};
    return { text: `${actionLabel(row.kind)}: ${f.path || '—'}`, more: f.target ? `→ ${f.target}` : f.detail || '' };
  }
  const v = eventView(row.event || {});
  return { text: v.title || row.text, more: v.message || '' };
}

/** Whether a text is an address that can be blocked (IPv4 or IPv6). */
export function isAddress(text) {
  const s = String(text || '');
  return /^(\d{1,3}\.){3}\d{1,3}$/.test(s) || (/^[0-9a-f:]+$/i.test(s) && s.includes(':'));
}

/** What the entry stores, as the details show it (and as the export has it). */
export function storedFields(row) {
  const out = {
    store: row.source,
    kind: row.kind,
    category: row.category,
    person: row.person,
    triggered_by: row.trigger,
    via: row.via,
    address: row.address,
    device: row.device,
    result: row.result,
    ...(row.fields || {}),
  };
  if (row.details && Object.keys(row.details).length) out.details = row.details;
  for (const k of Object.keys(out)) if (out[k] === '' || out[k] === undefined || out[k] === null) delete out[k];
  return out;
}

/** The second line of a row: who, on what, from where, through what. */
export function whoLine(row, { mine = false } = {}) {
  const parts = [];
  if (!mine) parts.push(row.person || triggerLabel(row.trigger));
  if (row.via) parts.push(row.via);
  if (row.device) parts.push(deviceLabel(row.device));
  if (row.address) parts.push(row.address);
  // a schedule or an app with a name of its own says what it is; without one the first part already did
  if (row.person && (row.trigger === 'schedule' || row.trigger === 'app')) parts.push(triggerLabel(row.trigger));
  return parts.filter(Boolean).join(' · ');
}

/** May this account block an address, change syslog and see an entry's stored fields (administrators)? */
export function isAdmin(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes('system:config');
}

/** One row (an <li>): the line opens the details in place. Only an administrator gets the stored
 *  fields (route, method, status, correlation id), folded under "Technical details": the facts above
 *  them say the same in words, and a kid's My activity showed "route": "/api/…" (Activity audit). */
export function entryRow(row, { mine = false, actions = true, admin = false } = {}) {
  const { text, more } = entrySentence(row);
  const li = document.createElement('li');
  li.className = `actlog-row is-${row.result || 'ok'}`;
  li.dataset.key = row.key;
  const detailId = `actlog-d-${String(row.key).replace(/[^a-z0-9]/gi, '-')}`;
  const look =
    row.result === 'failed' || row.result === 'refused' ? 'crit' : row.result === 'warning' ? 'warn' : 'plain';
  li.innerHTML = html`
    <button type="button" class="actlog-line" aria-expanded="false" aria-controls="${detailId}">
      <span class="actlog-time">${formatTime(row.ts)}</span>
      <span class="actlog-main">
        <span class="actlog-what">${text}</span>
        ${more ? html`<span class="actlog-more">${more}</span>` : ''}
        <span class="actlog-sub">${whoLine(row, { mine })}</span>
      </span>
      <span class="actlog-tags">
        <span class="kb-tag kb-tag--plain">${categoryLabel(row.category)}</span>
        ${row.result && row.result !== 'ok' ? html`<span class="kb-tag kb-tag--${look}">${resultLabel(row.result)}</span>` : ''}
      </span>
    </button>
    <div class="actlog-details" id="${detailId}" hidden>
      <dl class="actlog-facts">
        <dt>${t('actlog.when', 'When')}</dt><dd>${formatDateTime(row.ts)}</dd>
        ${mine ? '' : html`<dt>${t('actlog.who', 'Who')}</dt><dd>${row.person || '—'}</dd>`}
        <dt>${t('actlog.trigger', 'Triggered by')}</dt><dd>${triggerLabel(row.trigger)}${row.via ? ` (${row.via})` : ''}</dd>
        <dt>${t('actlog.device', 'Device')}</dt><dd>${row.device ? deviceLabel(row.device) : '—'}</dd>
        <dt>${t('actlog.address', 'Address')}</dt><dd>${row.address || '—'}</dd>
        <dt>${t('actlog.result', 'Result')}</dt><dd>${resultLabel(row.result)}</dd>
      </dl>
      ${
        admin
          ? html`<details class="actlog-tech">
              <summary>${t('actlog.tech', 'Technical details')}</summary>
              <pre class="actlog-json" tabindex="0" data-i18n-aria-label="actlog.stored" aria-label="${t('actlog.stored', 'What is stored')}">${JSON.stringify(storedFields(row), null, 2)}</pre>
            </details>`
          : ''
      }
      ${
        actions
          ? html`<div class="actlog-actions">
              ${row.person ? html`<button type="button" class="btn-pill-toggle is-small" data-act="person">${t('actlog.only_person', 'Only this person')}</button>` : ''}
              ${row.address ? html`<button type="button" class="btn-pill-toggle is-small" data-act="address">${t('actlog.only_address', 'Only this address')}</button>` : ''}
              ${admin && isAddress(row.address) && !row.no_block ? html`<button type="button" class="btn-pill-toggle is-small is-danger" data-act="block">${t('actlog.block', 'Block this address')}</button>` : ''}
            </div>`
          : ''
      }
    </div>`;
  const line = /** @type {HTMLButtonElement} */ (li.querySelector('.actlog-line'));
  const details = /** @type {HTMLElement} */ (li.querySelector('.actlog-details'));
  line.addEventListener('click', () => {
    const open = details.hidden;
    details.hidden = !open;
    line.setAttribute('aria-expanded', open ? 'true' : 'false');
  });
  return li;
}
