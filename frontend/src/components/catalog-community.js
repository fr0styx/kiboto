// App Center's Settings tab: the community catalog (C11/D5). About 800 apps other people keep, in Portainer's template
// format, not reviewed by Kiboto. Off by default; its switch was lost in a page rework, so it could
// never be turned on. Each app still goes through the security check and the Docker proxy.
// Beside it, "Kiboto picks" (mkt-p): community apps Kiboto reviewed by hand, shipped inside Kiboto; off by default.
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';

export const COMMUNITY_ID = 'community_portainer';
export const PICKS_ID = 'picks';

/** The words of each switch, read when the switch is drawn. */
const WORDS = {
  [COMMUNITY_ID]: {
    row: 'cw-community-switch',
    label: () => t('ccm.label', 'Community apps'),
    note: () =>
      t(
        'ccm.note',
        'About 800 apps that other people keep, not reviewed by Kiboto. Each still gets the security check before it installs.'
      ),
    on: () => t('ccm.on', 'Community apps are in the catalog now, marked with where they come from.'),
    off: () => t('ccm.off', 'Community apps are out of the catalog.'),
  },
  [PICKS_ID]: {
    row: 'cw-picks-switch',
    label: () => t('kpk.label', 'Kiboto picks'),
    note: () =>
      t(
        'kpk.note',
        'Community apps Kiboto reviewed by hand: their ports, folders and rights. None may reach the whole system.'
      ),
    on: () => t('kpk.on', 'Kiboto picks are in the catalog now.'),
    off: () => t('kpk.off', 'Kiboto picks are out of the catalog.'),
  },
};

const el = (tag, props = {}, ...kids) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids);
  return node;
};

/** Draws the switch in `mount` (App Center's Settings tab, appui-a); onChanged() reloads the catalog. */
export function renderCommunitySwitch(onChanged = () => {}, mount = document.getElementById('aps-community-mount')) {
  return renderSourceSwitch(COMMUNITY_ID, onChanged, mount);
}

/** The Kiboto picks switch, under the community one (mkt-p). */
export function renderPicksSwitch(onChanged = () => {}, mount = document.getElementById('aps-community-mount')) {
  return renderSourceSwitch(PICKS_ID, onChanged, mount);
}

/** A source's switch (its words in WORDS): turning it on fetches its apps when it has none yet. */
async function renderSourceSwitch(id, onChanged, mount) {
  const words = WORDS[id];
  if (!mount) return false;
  let row = document.getElementById(words.row);
  if (!row) {
    row = el('div', { id: words.row, className: 'cw-community-switch' });
    mount.append(row);
  }
  let src;
  try {
    const sources = await api.get('/api/docker/catalog/sources');
    src = (Array.isArray(sources) ? sources : []).find((s) => s.id === id);
  } catch {
    src = null; // someone who may not see the sources, or an older server
  }
  if (!src) {
    row.hidden = true;
    return false;
  }
  row.hidden = false;
  const input = el('input', { type: 'checkbox', checked: !!src.enabled });
  input.setAttribute('role', 'switch');
  const label = el(
    'label',
    { className: 'cw-community-label' },
    input,
    el(
      'span',
      { className: 'cw-community-words' },
      el('strong', { textContent: words.label() }),
      el('span', { className: 'cw-community-note', textContent: words.note() })
    )
  );
  row.replaceChildren(label);
  input.addEventListener('change', async () => {
    const on = input.checked;
    input.disabled = true;
    try {
      await api.post(`/api/docker/catalog/sources/${id}/toggle`, { enabled: on });
      if (on && (src.status !== 'ok' || !src.item_count)) {
        showToast(t('ccm.fetching', 'Fetching the community apps…'), 'info');
        const res = await api.post(`/api/docker/catalog/sources/${id}/sync`, {});
        const got = res?.source || {};
        if (got.status === 'error') throw new Error(got.error || '');
        src = { ...src, ...got };
      }
      showToast(on ? words.on() : words.off(), 'success');
      onChanged();
    } catch (err) {
      input.checked = !on;
      showToast(t('ccm.failed', "Couldn't change it: {error}", { error: err?.message || '' }), 'error');
    } finally {
      input.disabled = false;
    }
  });
  return true;
}
