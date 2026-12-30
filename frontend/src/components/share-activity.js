/**
 * Recording a shared folder's changes made over the network (Activity, part B): off until an
 * administrator turns it on here; reads are a tick of their own; chosen people can be left out.
 * Private folders are never recorded. Which protocols can be recorded on this machine, and why
 * not, comes from the server (/api/storage/shares/{name}/activity).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { showToast } from '../toast.js';
import { trapKeys } from './share-compression.js';

// the protocols by their own names, the same in every language
const PROTOCOLS = [
  ['smb', 'SMB'],
  ['webdav', 'WebDAV'],
  ['sftp', 'SFTP'],
  ['nfs', 'NFS'],
];

/** Why a protocol is not recorded here, in the page's own words where it knows the reason. */
export function whyNot(code, reason) {
  const words = {
    unraid: () =>
      t(
        'sact.why_unraid',
        "Unraid's own file server shares this folder over SMB, and Unraid writes its settings itself. Kiboto leaves them alone, so changes over SMB are not recorded here."
      ),
    host: () =>
      t(
        'sact.why_host',
        'The system Kiboto runs beside shares this folder over SMB with its own file server, and Kiboto leaves its settings alone, so changes over SMB are not recorded here.'
      ),
    sftp: () =>
      t(
        'sact.why_sftp',
        "Kiboto's SFTP server does not tell Kiboto who changed which file, so changes over SFTP are not recorded yet."
      ),
    samba_old: () =>
      t(
        'sact.why_samba_old',
        'The file server here is older than Samba 4.14 and does not know the names Kiboto records changes by. Recording them would stop the folder from opening over SMB, so changes over SMB are not recorded here.'
      ),
    samba_unknown: () =>
      t(
        'sact.why_samba_unknown',
        'Kiboto could not tell which version of Samba serves this folder. A Samba that does not know the names Kiboto records changes by stops the folder from opening over SMB, so changes over SMB are not recorded until Kiboto can tell.'
      ),
    unreadable: () =>
      t(
        'sact.why_unreadable',
        "Kiboto can't read the file its file server writes changes to, so changes over SMB are not being recorded. Restart the machine to set its permissions again; if it stays, the diagnostics file says why."
      ),
    no_log_folder: () =>
      t(
        'sact.why_no_log_folder',
        "The folder Kiboto's file server writes changes to is missing, so changes over SMB are not being recorded. Kiboto's root service makes it at its start: restart the machine; if it stays, the diagnostics file says why."
      ),
    nfs: () =>
      t(
        'sact.why_nfs',
        "NFS does not say which person made a change, and the machine's NFS server keeps no list of changes, so changes over NFS are not recorded."
      ),
  };
  return words[code] ? words[code]() : reason || '';
}

/** One line per protocol: recorded here, or why not. */
function coverageList(coverage) {
  const list = document.createElement('ul');
  list.className = 'share-activity-cover';
  for (const [key, label] of PROTOCOLS) {
    const item = coverage?.[key];
    if (!item) continue;
    const li = document.createElement('li');
    li.dataset.protocol = key;
    li.textContent = item.ok
      ? t('sact.covered', '{protocol}: recorded', { protocol: label })
      : t('sact.not_covered', '{protocol}: {why}', { protocol: label, why: whyNot(item.code, item.reason) });
    list.appendChild(li);
  }
  const explorer = document.createElement('li');
  explorer.textContent = t('sact.explorer', 'Files and the file API: always recorded');
  list.appendChild(explorer);
  return list;
}

function tick(name, text, checked, disabled = false) {
  const label = document.createElement('label');
  label.className = 'share-activity-tick';
  const box = document.createElement('input');
  box.type = 'checkbox';
  box.name = name;
  box.checked = !!checked;
  box.disabled = disabled;
  label.append(box, document.createTextNode(` ${text}`));
  return label;
}

function note(text) {
  const p = document.createElement('p');
  p.className = 'muted';
  p.textContent = text;
  return p;
}

/** The dialog's body for what the server said about this shared folder. */
export function activityBody(name, info) {
  const body = document.createElement('div');
  body.className = 'share-activity';
  if (info.private) {
    body.appendChild(tick('on', t('sact.on', 'Record changes made over the network'), false, true));
    body.appendChild(note(t('sact.private', 'Private folders are never recorded.')));
    return body;
  }
  const form = document.createElement('form');
  form.dataset.activityForm = name;
  form.appendChild(tick('on', t('sact.on', 'Record changes made over the network'), info.on));
  // Samba gives a share's new modules to new connections only (nobody is disconnected for it)
  const later = note(
    t(
      'sact.reconnect',
      'Computers that are already connected are recorded only after they connect again. An idle one is disconnected after 15 minutes and is recorded from its next connection; one that keeps a file open stays unrecorded until it reconnects.'
    )
  );
  later.dataset.note = 'reconnect';
  form.appendChild(later);
  form.appendChild(
    note(
      t(
        'sact.what',
        'New files, saves, renames, moves, deletes, new folders and permission changes go to the file activity log under Security, kept {days} days.',
        { days: info.retention_days || 90 }
      )
    )
  );
  const reads = tick('reads', t('sact.reads', 'Also record opened files'), info.reads, !info.on);
  form.appendChild(reads);
  form.appendChild(
    note(
      t(
        'sact.reads_note',
        'At most one entry per file, person and minute. Every opened file is one more line to read and write: on a busy folder this costs some speed and fills the log faster.'
      )
    )
  );
  const people = (info.people || []).filter(Boolean);
  if (people.length) {
    const set = document.createElement('fieldset');
    set.className = 'share-activity-people';
    const legend = document.createElement('legend');
    legend.textContent = t('sact.ignore', 'Leave these people out');
    set.appendChild(legend);
    const left = new Set((info.ignore || []).map((n) => String(n).toLowerCase()));
    for (const person of people) {
      const box = tick('ignore', person, left.has(person.toLowerCase()), !info.on);
      /** @type {HTMLInputElement} */ (box.querySelector('input')).value = person;
      set.appendChild(box);
    }
    form.appendChild(set);
  }
  const on = /** @type {HTMLInputElement} */ (form.querySelector('input[name="on"]'));
  on.addEventListener('change', () => {
    for (const box of form.querySelectorAll('input[name="reads"], input[name="ignore"]')) {
      /** @type {HTMLInputElement} */ (box).disabled = !on.checked;
    }
  });
  form.appendChild(coverageList(info.coverage));
  const save = document.createElement('button');
  save.type = 'submit';
  save.className = 'btn-pill-toggle';
  save.textContent = t('common.save', 'Save');
  form.appendChild(save);
  body.appendChild(form);
  return body;
}

/** What the form asks the server for. */
export function formValue(form) {
  const on = /** @type {HTMLInputElement} */ (form.querySelector('input[name="on"]')).checked;
  const reads = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="reads"]'));
  const ignore = [...form.querySelectorAll('input[name="ignore"]:checked')].map(
    (box) => /** @type {HTMLInputElement} */ (box).value
  );
  return { on, reads: on && !!reads?.checked, ignore: on ? ignore : [] };
}

/** @type {HTMLElement | null} where focus goes back to when the dialog closes */
let returnFocus = null;

function dialogHost() {
  let host = document.getElementById('share-activity');
  if (host) return host;
  host = document.createElement('div');
  host.id = 'share-activity';
  host.className = 'smart-modal-backdrop';
  host.style.zIndex = '10020';
  host.innerHTML = /** @type {any} */ (
    html`<div class="smart-modal-window kb-dialog" role="dialog" aria-modal="true" aria-labelledby="share-activity-title">
      <div class="smart-modal-header kb-dialog-head">
        <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic"><use href="#i-activity"/></svg></span>
        <div class="kb-dialog-titles">
          <h2 class="smart-modal-title kb-dialog-title" id="share-activity-title"></h2>
        </div>
        <button type="button" class="kb-dialog-close" data-close title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn">×</button>
      </div>
      <div class="smart-modal-body kb-dialog-body"></div>
    </div>`
  );
  document.body.appendChild(host);
  const close = () => {
    host.classList.remove('open');
    host.style.display = 'none';
    const back = returnFocus;
    returnFocus = null;
    if (back && typeof back.focus === 'function' && document.contains(back)) back.focus();
  };
  host.querySelector('[data-close]').addEventListener('click', close);
  host.addEventListener('click', (e) => {
    if (e.target === host) close();
  });
  host.addEventListener('keydown', (e) => trapKeys(host, e, close));
  return host;
}

export async function openShareActivity(name) {
  const host = dialogHost();
  host.querySelector('#share-activity-title').textContent = t('sact.title', 'Activity: {name}', { name });
  const slot = host.querySelector('.smart-modal-body');
  slot.textContent = t('ui.loading', 'Loading…');
  returnFocus = /** @type {HTMLElement | null} */ (document.activeElement);
  host.style.display = '';
  host.classList.add('open');
  /** @type {HTMLElement} */ (host.querySelector('[data-close]')).focus();
  const url = `/api/storage/shares/${encodeURIComponent(name)}/activity`;
  const render = (info) => {
    slot.replaceChildren(activityBody(name, info));
    const form = slot.querySelector('form');
    if (!form) return;
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const saved = await api.put(url, formValue(form));
        render(saved);
        showToast(
          saved.on
            ? t(
                'sact.saved_on',
                'Changes to {name} over the network are recorded from now on; those from computers already connected from their next connection.',
                { name }
              )
            : t('sact.saved_off', 'Changes to {name} over the network are not recorded any more.', { name }),
          'success'
        );
      } catch (err) {
        showToast(err.message || String(err), 'error');
      }
    });
  };
  try {
    render(await api.get(url));
  } catch (err) {
    slot.textContent = err.message || String(err);
  }
  return host;
}
