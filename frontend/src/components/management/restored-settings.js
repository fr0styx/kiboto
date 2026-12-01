/**
 * System: the machine's own settings a restore brought from another machine (A2): the network, the
 * time servers, the ZFS memory limit and the power profile. Nothing is applied by itself; one click
 * puts them back, the network as a trial with the usual way back.
 */
import { api } from '../../api.js';
import { formatFixed } from '../../format.js';
import { showToast } from '../../toast.js';
import { t } from '../../i18n.js';

/** One line per item of the offer, for the card. */
export function offerLines(offer) {
  const out = [];
  for (const item of offer?.items || []) {
    if (item.kind === 'network') {
      if (item.ports?.length)
        out.push(t('mset.network', 'Network settings for {ports}', { ports: item.ports.join(', ') }));
      if (item.missing?.length)
        out.push(
          t('mset.missing', 'Not here: {ports} (this machine has no such port)', { ports: item.missing.join(', ') })
        );
    } else if (item.kind === 'ntp') {
      out.push(t('mset.ntp', 'Time servers: {servers}', { servers: (item.value || []).join(', ') }));
    } else if (item.kind === 'arc_max') {
      const gb = Number(item.value) / 1024 ** 3;
      out.push(t('mset.arc', 'ZFS memory limit: {gb} GB', { gb: formatFixed(gb, 1) }));
    } else if (item.kind === 'power_profile') {
      out.push(t('mset.power', 'Power profile: {profile}', { profile: item.value }));
    }
  }
  return out;
}

function kindsOf(offer) {
  return (offer?.items || []).filter((i) => i.kind !== 'network' || i.files?.length).map((i) => i.kind);
}

export async function renderRestoredSettings(anchor = document.getElementById('host-set-card')) {
  if (!anchor) return null;
  let view;
  try {
    view = await api.get('/api/system/machine/restored-settings');
  } catch {
    return null; // not an administrator, or an older server
  }
  let box = document.getElementById('restored-settings-card');
  const offer = view?.offer;
  if (!offer || !kindsOf(offer).length) {
    box?.remove();
    return null;
  }
  if (!box) {
    box = document.createElement('div');
    box.id = 'restored-settings-card';
    box.className = 'kb-card kb-card--divided';
    anchor.before(box);
  }
  const title = Object.assign(document.createElement('h4'), {
    className: 'account-h',
    textContent: t('mset.title', 'Settings of the machine from the backup'),
  });
  const why = Object.assign(document.createElement('p'), {
    className: 'fw-why',
    textContent: t(
      'mset.why',
      'The restored settings copy came from another machine. These of its settings differ here; nothing changes until you put them back.'
    ),
  });
  const list = document.createElement('ul');
  for (const line of offerLines(offer)) list.append(Object.assign(document.createElement('li'), { textContent: line }));
  const apply = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'btn-pill-toggle active is-primary',
    id: 'mset-apply',
    textContent: t('mset.apply', 'Put them back'),
  });
  const no = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'btn-pill-toggle',
    id: 'mset-dismiss',
    textContent: t('mset.dismiss', 'Not on this machine'),
  });
  const row = Object.assign(document.createElement('div'), { className: 'ddns-actions' });
  row.append(no, apply);
  box.replaceChildren(title, why, list, row);
  apply.onclick = async () => {
    apply.disabled = true;
    try {
      const done = await api.post('/api/system/machine/restored-settings', { kinds: kindsOf(offer) });
      if (done?.trial) {
        const { showNetTrial } = await import('./net-trial.js');
        showNetTrial(done.trial, () => renderRestoredSettings(anchor));
      } else {
        showToast(t('mset.done', 'The settings from the backup are back.'), 'success');
        renderRestoredSettings(anchor);
      }
    } catch (err) {
      apply.disabled = false;
      showToast(t('sec.oc_failed', "Couldn't change it: {error}", { error: err?.message || '' }), 'error');
    }
  };
  no.onclick = async () => {
    try {
      await api.delete('/api/system/machine/restored-settings');
    } catch {
      return;
    }
    box.remove();
  };
  return box;
}
