/**
 * The Installed board's side panel, its own parts (appcv-b): the switches "Start with the NAS" and
 * "Restart if it stops" (Docker's restart policy of the app's containers), "Show on desktop" (a
 * shortcut on this person's desktop, as the desktop adds one), the rows Who can open it, Its data
 * and Backups, and Advanced: Logs, Terminal, Compose and Remove…. Each one acts through what Kiboto
 * already has; the panel draws only what the server lets this person do.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast } from '../toast.js';
import { formatDateTime, toDate } from '../format.js';
import { condInfo } from './app-condition.js';
import { accessWords, placeWords } from './apps-settings.js';

/** Docker's restart policy as the two switches: started with the NAS, and started again after a crash. */
export function restartChoice(parts) {
  const policy = String(condInfo(parts[0] || {}).restart_policy || 'no');
  const start = policy === 'always' || policy === 'unless-stopped';
  return { start, restart: start || policy === 'on-failure' };
}

/** The policy the two switches ask for: with the NAS (it restarts too), only after a crash, or never. */
export const policyFor = (start, restart) => (start ? 'unless-stopped' : restart ? 'on-failure' : 'no');

/** Why Kiboto does not change the policy here: the app's Compose file or Unraid's page sets it. */
function setElsewhere(parts) {
  const by = parts.map((p) => p.managed_by).find((m) => m && m !== 'standalone');
  if (by === 'compose') return t('acv.sw_compose', 'Its Compose file sets this.');
  if (by === 'unraid') return t('acv.sw_unraid', 'Unraid’s Docker page sets this.');
  return '';
}

async function setPolicy(parts, policy, done) {
  try {
    for (const p of parts)
      await api.post(`/api/docker/containers/${encodeURIComponent(p.id)}/resources`, { restart_policy: policy });
    showToast(t('apset.saved', 'Saved.'), 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
  return done();
}

/** The switches above "Update automatically" (people who manage apps). */
function restartSwitches(parts, ctx) {
  const now = restartChoice(parts);
  const elsewhere = setElsewhere(parts);
  return [
    {
      name: t('acv.sw_start', 'Start with this Kiboto'),
      note: t('acv.sw_start_note', 'Starts by itself when Docker starts, after this Kiboto turns on.'),
      checked: now.start,
      disabled: Boolean(elsewhere),
      why: elsewhere,
      onChange: (on) => setPolicy(parts, policyFor(on, now.restart), ctx.refresh),
    },
    {
      name: t('acv.sw_restart', 'Restart if it stops'),
      note: now.start
        ? t('acv.sw_restart_with', 'Comes with Start with this Kiboto.')
        : t('acv.sw_restart_note', 'Kiboto starts it again after a crash. After 5 tries it stops and tells you.'),
      checked: now.restart,
      disabled: Boolean(elsewhere) || now.start,
      why: elsewhere || t('acv.sw_restart_with', 'Comes with Start with this Kiboto.'),
      onChange: (on) => setPolicy(parts, policyFor(false, on), ctx.refresh),
    },
  ];
}

/** The desktop shortcut's id for an app: letters, digits and dashes only. */
export const desktopId = (key) =>
  `app-${String(key)
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, '-')}-desktop-icon`;

/** "Show on desktop": a shortcut to the app's web page on this person's desktop. */
function desktopSwitch(row, key, url) {
  const id = desktopId(key);
  const shortcuts = () => import('./desktop-shortcuts.js');
  return {
    name: t('acv.sw_desk', 'Show on desktop'),
    note: url
      ? t('acv.sw_desk_note', 'Puts a shortcut to it on your desktop.')
      : t('acv.sw_desk_none', 'It has no web page to open.'),
    checked: false,
    disabled: true, // until the desktop's list is read (below), or for good without a web page
    why: url ? '' : t('acv.sw_desk_none', 'It has no web page to open.'),
    ready: url
      ? (input) =>
          shortcuts().then((m) => {
            input.checked = m.isShortcutActive(id);
            input.disabled = false;
            input.removeAttribute('title');
          })
      : null,
    onChange: (on, input) =>
      shortcuts().then((m) => {
        if (!on) return m.removeDesktopShortcut(id);
        if (!m.addDesktopShortcut({ id, type: 'url', name: row.name, title: row.name, url, icon: '🔗' }))
          input.checked = m.isShortcutActive(id);
      }),
  };
}

/** The newest kept copy of the app, in words: when it was made, or that there is none. */
async function lastBackup(key) {
  const res = await api.get(`/api/backup/apps?app_name=${encodeURIComponent(key)}`);
  const list = Array.isArray(res) ? res : res?.backups || [];
  const at = list.map((b) => toDate(b.created_at ?? b.created_at_iso)?.getTime() || 0).sort((a, b) => b - a)[0];
  return { value: at ? formatDateTime(at) : t('backup.app_none_title', 'No app backups yet') };
}

/** Who can open the app, from the household's overview (administrators read it). */
async function whoCanOpen(key) {
  const all = (await api.get('/api/docker/app-center/access', { ttlMs: 5000 })) || {};
  const r = all.apps?.[key] || all.default;
  return r ? { value: accessWords(r) } : null;
}

function rowsOf(row, key, parts, ctx) {
  const rows = [];
  if (ctx.openAccess)
    rows.push({
      label: t('apv.access', 'Who can open it'),
      act: t('dhs.change', 'Change'),
      onClick: ctx.openAccess,
      fill: () => whoCanOpen(key),
    });
  const data = parts.map((p) => p.appdata_path).find(Boolean);
  if (ctx.canManage && data) {
    const place = placeWords(data);
    rows.push({
      label: t('acv.its_data', 'Its data'),
      value: place.name,
      title: data,
      act: t('apps.open', 'Open'),
      onClick: () => ctx.openFiles(data),
    });
  }
  if (ctx.canManage)
    rows.push({
      label: t('acv.backups', 'Backups'),
      act: t('backup.restore', 'Restore'),
      onClick: () => ctx.openRestore(key),
      fill: () => lastBackup(key),
    });
  return rows;
}

/** Advanced: its log and terminal (the main part), its Compose file (experts), Remove… */
function advancedOf(row, parts, ctx) {
  const main = parts.find((p) => p.state === 'running') || parts[0];
  if (!ctx.canManage || !main) return [];
  const adv = [
    { label: t('acv.logs', 'Logs'), onClick: () => ctx.openInspector(main.id, main.name, 'logs') },
    { label: t('ci.tab_terminal', 'Terminal'), onClick: () => ctx.openInspector(main.id, main.name, 'terminal') },
  ];
  if (ctx.experts && row.stack)
    adv.push({ label: t('ci.tab_compose', 'Docker Compose'), onClick: () => ctx.openStack(row.stack) });
  adv.push({
    label: t('acv.remove', 'Remove…'),
    danger: true,
    onClick: () =>
      ctx.isApp
        ? showConfirmToast(
            t('acv.remove_title', 'Remove {name}?', { name: row.name }),
            t('acv.remove_msg', 'Every part of it is removed. A backup of it is kept first.'),
            () => ctx.remove()
          )
        : ctx.remove(), // one container: the removal dialog asks itself
  });
  return adv;
}

/**
 * The panel's own parts for one app.
 * @param {any} row an app row (with parts) or one container
 * @param {{ key: string, isApp: boolean, canManage: boolean, experts: boolean, host: string,
 *   openAccess: (() => unknown) | null, openFiles: (path: string) => unknown, openRestore: (key: string) => unknown,
 *   openInspector: (id: string, name: string, tab: string) => unknown, openStack: (stack: string) => unknown,
 *   remove: () => unknown, refresh: () => unknown }} ctx
 */
export function panelParts(row, ctx) {
  const parts = ctx.isApp ? row.parts || [] : [row];
  const url = row.webui_url ? String(row.webui_url).replace('[HOST]', ctx.host) : '';
  return {
    switches: ctx.canManage && parts.length ? restartSwitches(parts, ctx) : [],
    after: [desktopSwitch(row, ctx.key, /^https?:\/\//i.test(url) ? url : '')],
    rows: rowsOf(row, ctx.key, parts, ctx),
    advanced: advancedOf(row, parts, ctx),
  };
}
