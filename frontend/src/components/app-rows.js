/**
 * One row per app (Apps decision 2). Without the Docker details, the containers of one Compose
 * project are one app: one row, one state, one Open, and a menu that starts, stops, updates,
 * backs up and removes the whole app. The server does those as one (backend/services/whole_app.py).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast, showActionToast } from '../toast.js';
import { openAppMenu } from './app-menu.js';
import { conditionOf, actionError } from './app-condition.js';
import { followJob } from './stack-apply.js';
import { skippedSaid } from './app-backup-said.js';

// worst first: an app is as well as its worst part
const WORST = [
  'crashed',
  'dead',
  'restarting',
  'unhealthy',
  'starting',
  'removing',
  'paused',
  'created',
  'stopped',
  'unknown',
];
const UP = ['running', 'starting', 'unhealthy'];

export const isAppRow = (c) => Boolean(c && c.__app);

/** The app a stack's parts make: one item the table draws like an app of its own. */
export function appOf(stack, parts) {
  const conds = parts.map(conditionOf);
  const up = conds.filter((c) => UP.includes(c)).length;
  let condition = 'running';
  const bad = WORST.slice(0, 4).find((w) => conds.includes(w));
  if (bad) condition = bad;
  else if (up === 0) condition = WORST.find((w) => conds.includes(w)) || 'stopped';
  else if (conds.includes('starting')) condition = 'starting';
  else if (conds.includes('unhealthy')) condition = 'unhealthy';
  const worstPart = parts.find((p) => conditionOf(p) === condition) || parts[0];
  const withPage = parts.find((p) => p.webui_url && p.state === 'running') || parts.find((p) => p.webui_url);
  const status =
    up && up < parts.length
      ? t('approw.some_run', '{running} of {total, plural, one {# part} other {# parts}} running.', {
          running: up,
          total: parts.length,
        })
      : t('approw.parts', '{count, plural, one {# part} other {# parts}}', { count: parts.length });
  return {
    __app: true,
    id: `app:${stack}`,
    name: stack,
    stack,
    parts,
    condition,
    state: UP.includes(condition) ? 'running' : condition === 'paused' ? 'paused' : 'exited',
    reason: worstPart.reason,
    // why the worst part is in its state (the server's condition object), for the reason and the inspector
    condition_detail: worstPart.condition && typeof worstPart.condition === 'object' ? worstPart.condition : null,
    exit_code: worstPart.exit_code,
    restart_count: worstPart.restart_count,
    status,
    image: parts
      .map((p) => p.image)
      .filter(Boolean)
      .join(', '),
    webui_url: withPage?.webui_url || '',
    logo: (withPage && withPage.logo) || parts.find((p) => p.logo)?.logo || '',
    primary_port: withPage?.primary_port || 0,
    ports: [],
    hardware_badges: [...new Map(parts.flatMap((p) => p.hardware_badges || []).map((b) => [b.id, b])).values()],
    // the whole app's load: the cards' line and numbers
    cpu_pct: parts.reduce((sum, p) => sum + (p.state === 'running' ? Number(p.cpu_pct) || 0 : 0), 0),
    mem_used: parts.reduce((sum, p) => sum + (p.state === 'running' ? Number(p.mem_used) || 0 : 0), 0),
    managed_by: 'compose',
    kiboto_own: parts.some((p) => p.kiboto_own),
    weakness: weaknessOf(parts),
  };
}

/** The known-weakness badge of a whole app: its parts' fixable serious ones added up, red when any
 *  part's is red (ADR 0009); null when no part has one. */
export function weaknessOf(parts) {
  const weak = parts.map((p) => p.weakness).filter((w) => w && w.serious);
  if (!weak.length) return null;
  return {
    serious: weak.reduce((sum, w) => sum + w.serious, 0),
    look: weak.some((w) => w.look === 'red') ? 'red' : 'amber',
    kev: weak.some((w) => w.kev),
  };
}

/** A name in words: separators as spaces, each word with a capital ("home-assistant" is "Home
 *  Assistant"); Compose's "-1" after a service's name is left out (the server's _label in app_use.py). */
export function titleWords(raw) {
  const words = String(raw || '')
    .replace(/[-_]\d+$/, '')
    .split(/[-_. ]+/)
    .filter(Boolean);
  return words.map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(' ') || String(raw || '');
}

/**
 * The name the household list shows for an app (ui-apps-plain-app-names, the rule Start follows):
 * the catalog app's name for its image ("AdGuard Home"), else its own name in words. An app made of
 * a stack's parts takes the catalog name of the part with the web page (or of any part), else the
 * stack's name in words. Its key, its routes and its menus' actions stay on the container's name.
 * @param {any} c a container, or an app row from appOf()
 * @param {(image: string) => string} catalogName the catalog app's name for an image, '' when none
 */
export function friendlyName(c, catalogName = () => '') {
  if (!c) return '';
  if (c.__app) {
    const parts = Array.isArray(c.parts) ? c.parts : [];
    const withPage = parts.find((p) => p.webui_url) || null;
    const known = [withPage, ...parts].map((p) => (p ? catalogName(String(p.image || '')) : '')).find(Boolean);
    return known || titleWords(c.stack || c.name);
  }
  return catalogName(String(c.image || '')) || titleWords(c.name);
}

/** The list with each stack's containers folded into one app, in the order given; apps on their own stay. */
export function mergeApps(list) {
  const byStack = new Map();
  for (const c of list) {
    if (c && c.stack) {
      if (!byStack.has(c.stack)) byStack.set(c.stack, []);
      byStack.get(c.stack).push(c);
    }
  }
  const out = [];
  const placed = new Set();
  for (const c of list) {
    if (!c || !c.stack) {
      out.push(c);
    } else if (!placed.has(c.stack)) {
      placed.add(c.stack);
      out.push(appOf(c.stack, byStack.get(c.stack)));
    }
  }
  return out;
}

/** A copy an update kept as the way back ("<name>.backup.<unix seconds>", way_back_names.py): it is
 *  never an app with an update of its own (an update of one took its app's ports). */
export const isKeptCopy = (/** @type {unknown} */ name) =>
  /^.+\.backup\.\d{9,11}$/.test(String(name || '').replace(/^\//, ''));

/** What the update check says for one container: none for a kept copy, which the check leaves
 *  out, even when its old id still has the app's entry. */
export function partUpdateInfo(part, cache) {
  if (!part || isKeptCopy(part.name)) return undefined;
  const known = cache?.containers || {};
  return known[part.name] || known[part.id];
}

/** Whether any part of an app has a newer image, from the update check's cache, and whether one
 * of them moves a database to another major version (it then waits for the person). */
export function appUpdateInfo(app, cache) {
  const entries = app.parts.map((p) => partUpdateInfo(p, cache)).filter(Boolean);
  const has = entries.some((e) => e.has_update);
  const db = entries.some((e) => e.has_update && e.database_upgrade);
  return db ? { has_update: has, database_upgrade: true } : { has_update: has };
}

/** Kiboto OS: a part of this app needs an admin's password to change, so it never updates by
 * itself (the server's update check says so per container). */
export function appNeedsPassword(app, cache) {
  const known = cache?.containers || {};
  return app.parts.some((p) => (known[p.name] || known[p.id])?.needs_password);
}

/**
 * Asks before an update that moves a database to another major version, which can convert its
 * data files. Resolves "backup" (back it up first), "update" or null (cancelled).
 * @param {any} body the server's 409 database_upgrade_waiting
 * @param {string} name
 * @param {{ wholeApp?: boolean }} [opts] a whole app is copied before every update anyway
 */
export function confirmDatabaseUpgrade(body, name, opts = {}) {
  const moves = (body?.databases || [])
    .map((/** @type {any} */ d) => t('dbup.move', '{from} to {to}', { from: d.from, to: d.to }))
    .join(', ');
  const items = opts.wholeApp
    ? [{ key: 'update', label: t('dbup.update_app', 'Update (a copy of the app is made first)') }]
    : [
        { key: 'backup', label: t('dbup.backup_first', 'Back up first, then update') },
        { key: 'update', label: t('dbup.no_backup', 'Update without a backup') },
      ];
  return new Promise((resolve) => {
    openAppMenu(
      null,
      /** @type {any} */ ({
        title: t('dbup.title', 'Database upgrade waiting'),
        subtitle: t(
          'dbup.msg',
          '{name}: its database moves from {moves}. This can convert its data files, and going back to the version before does not undo that.',
          { name, moves }
        ),
        items: items.map((i) => ({ label: i.label, onClick: () => resolve(i.key) })),
        onCancel: () => resolve(null),
      })
    );
  });
}

/** What an app does with a new version (E2), from its parts' choices in the update check: any part
 * "off" leaves it alone, all parts "auto" installs it, else it tells. */
export function appUpdateChoice(app, cache) {
  const known = cache?.containers || {};
  const chosen = app.parts.map((p) => (known[p.name] || known[p.id])?.update_policy || 'notify');
  if (chosen.includes('off')) return 'off';
  return chosen.length && chosen.every((c) => c === 'auto') ? 'auto' : 'notify';
}

/** The words of each choice. */
export function updateChoiceWord(choice) {
  if (choice === 'auto') return t('aupd.auto', 'Install them by themselves');
  if (choice === 'off') return t('aupd.off', "Don't look for them");
  return t('aupd.notify', 'Tell me about them');
}

/** The ids of the containers behind a list of rows (app rows stand for their parts). */
export function partIds(rows) {
  return rows.flatMap((c) => (isAppRow(c) ? c.parts.map((p) => p.id) : [c.id])).filter(Boolean);
}

/**
 * The "..." menu of an app row.
 * @param {any} app
 * @param {boolean} hasUpdate
 * @param {(action: string) => unknown} run
 * @param {(part: any) => unknown} openPart
 */
export function appMenu(app, hasUpdate, run, openPart, extra = {}) {
  /** @type {Array<Record<string, any>>} */
  const items = [];
  const add = (group, item) => items.push({ ...item, group });
  if (app.condition === 'paused')
    add('run', { icon: '▶', label: t('appmenu.resume', 'Resume'), onClick: () => run('unpause') });
  else if (UP.includes(app.condition) || app.condition === 'restarting') {
    add('run', { icon: '🔄', label: t('appmenu.restart', 'Restart'), onClick: () => run('restart') });
    add('run', { icon: '⏹', label: t('appmenu.stop', 'Stop'), onClick: () => run('stop') });
  } else add('run', { icon: '▶', label: t('appmenu.start', 'Start'), onClick: () => run('start') });
  if (hasUpdate) add('versions', { icon: '⬆️', label: t('appmenu.update', 'Update'), onClick: () => run('update') });
  if (extra.wayBack) {
    add('versions', {
      icon: '↩️',
      label: t('appmenu.go_back', 'Go back to the version before'),
      onClick: () => run('go-back'),
    });
    add('versions', {
      icon: '↩️',
      label: t('apv.go_back_data', 'Go back, with its folders as they were'),
      onClick: () => run('go-back-data'),
    });
  }
  if (!extra.settings) {
    const choiceWord = updateChoiceWord(extra.choice || 'notify');
    add('versions', {
      icon: '🔔',
      // Kiboto OS: an app with full control of the machine waits for an admin's password
      label:
        extra.needsPassword && extra.choice === 'auto'
          ? t('appmenu.updates_password', 'New versions: {choice}, after your password', { choice: choiceWord })
          : t('appmenu.updates', 'New versions: {choice}', { choice: choiceWord }),
      onClick: () => run('updates'),
    });
  }
  add('versions', { icon: '💾', label: t('appmenu.backup', 'Back up now'), onClick: () => run('backup') });
  // the rest every row offers: why it stopped, restore; its own settings (access, Git, pin, folder,
  // notes, its parts) are on its Settings page when there is one (appui-b)
  for (const item of extra.tail || []) add('more', item);
  if (extra.settings)
    add('more', {
      icon: '⚙',
      label: t('aps.app_settings', 'Settings and details'),
      key: 'settings',
      onClick: extra.settings,
    });
  else
    for (const part of app.parts)
      add('more', {
        icon: '🔍',
        label: t('approw.part', 'Part: {name}', { name: part.service || part.name }),
        onClick: () => openPart(part),
      });
  add('danger', { icon: '🗑️', label: t('appmenu.remove', 'Remove'), destructive: true, onClick: () => run('remove') });
  return items;
}

/** What a finished start, stop, restart or resume says. */
export function doneSaid(action, name) {
  if (action === 'start') return t('approw.done_start', '{name} started.', { name });
  if (action === 'stop') return t('approw.done_stop', '{name} stopped.', { name });
  if (action === 'restart') return t('approw.done_restart', '{name} restarted.', { name });
  return t('approw.done_unpause', '{name} resumed.', { name });
}

/**
 * Does one action on a whole app and says how it went.
 * @param {any} app
 * @param {string} action start | stop | restart | unpause | update | backup | remove | updates | go-back
 * @param {{ reload?: () => unknown, follow?: typeof followJob, needsPassword?: boolean }} [opts] needsPassword:
 *   a part needs an admin's password to change (Kiboto OS), said when choosing what new versions do
 */
export async function runAppAction(app, action, opts = {}) {
  const reload = opts.reload || (() => {});
  const follow = opts.follow || followJob;
  const name = app.name;
  const enc = encodeURIComponent(app.stack);
  try {
    if (action === 'updates') return chooseUpdates(app, reload, opts.needsPassword);
    if (action === 'go-back' || action === 'go-back-data') {
      // with its folders too: they are put back as they were before the update (what it saved since goes)
      const res = await api.post(
        `/api/docker/apps/${enc}/go-back${action === 'go-back-data' ? '?with_data=true' : ''}`
      );
      if (res?.stuck?.length)
        showToast(
          t('approw.went_back_stuck', 'Some parts of {name} could not go back: {parts}', {
            name,
            parts: res.stuck.join(', '),
          }),
          'error'
        );
      else
        showToast(
          t(
            'approw.went_back',
            '{name} runs the version from before its update again. It now tells you about new versions instead of installing them.',
            { name }
          ),
          'success'
        );
      await reload();
      return !res?.stuck?.length;
    }
    if (action === 'backup') {
      showToast(t('approw.backing_up', 'Backing up {name}…', { name }), 'info');
      const res = await api.post(`/api/docker/stacks/${enc}/backup`);
      const b = res?.backup || {};
      const said = t('approw.backed_up', '{name} is backed up ({file}).', {
        name,
        file: b.size_human ? `${b.filename}, ${b.size_human}` : b.filename || '',
      });
      const left = skippedSaid(res); // folders the backup left out are named, not hidden behind "backed up"
      showToast(left ? `${said} ${left}` : said, left ? 'warn' : 'success');
      return true;
    }
    if (action === 'update') {
      const res = await updateWholeApp(app, enc);
      if (!res) return false; // the person did not confirm a database's upgrade
      if (res?.status === 'up_to_date') {
        showToast(t('approw.up_to_date', '{name} is up to date.', { name }), 'info');
        return true;
      }
      showToast(
        t('approw.updating', 'Updating {name}: {parts}…', { name, parts: (res?.parts || []).join(', ') }),
        'info'
      );
      const end = await follow(res.job);
      if (end.status === 'done') showToast(t('approw.updated', '{name} is updated.', { name }), 'success');
      else showToast(end.error || t('approw.update_failed', '{name} was not updated.', { name }), 'error');
      await reload();
      return end.status === 'done';
    }
    if (action === 'remove') {
      const res = await api.delete(`/api/docker/stacks/${enc}`);
      if (res?.success) {
        showToast(t('approw.removed', '{name} is removed. A backup of it was kept.', { name }), 'success');
      } else {
        const left = (res?.failed || []).map((f) => f.name).join(', ');
        showToast(
          t('approw.remove_partly', 'Some parts of {name} were not removed: {parts}', { name, parts: left }),
          'error'
        );
      }
      await reload();
      return Boolean(res?.success);
    }
    if (action === 'unpause') {
      for (const p of app.parts.filter((x) => conditionOf(x) === 'paused')) {
        await api.post(`/api/docker/containers/${encodeURIComponent(p.id)}/action`, { action: 'unpause' });
      }
    } else {
      await api.post(`/api/docker/stacks/${enc}/action`, { action });
    }
    showToast(doneSaid(action, name), 'success');
    await reload();
    return true;
  } catch (err) {
    if (/** @type {any} */ (err)?.error === 'cancelled') return false;
    // a refused start says the cause in words, as the details window does, with its fix one tap away
    const said = t('approw.failed', '{name}: {error}', { name, error: actionError(err) });
    if (!offerStartFix(said, /** @type {any} */ (err)?.body, reload)) showToast(said, 'error');
    return false;
  }
}

/**
 * The details window's fix for a part Docker would not start (P1-2): "Change the port" opens the part's
 * ports, "Make the folder" makes it. False when the answer carries no fix (then a plain error is said).
 * @param {string} said the sentence for the toast
 * @param {any} body the refused request's answer: {why, part}
 * @param {() => unknown} reload
 */
export function offerStartFix(said, body, reload = () => {}) {
  const why = body?.why;
  const part = body?.part;
  if (!why || !part?.id) return false;
  if (why.kind === 'port_in_use') {
    showActionToast(
      said,
      t('apv.fix_port', 'Change the port'),
      () =>
        import('./container-modal.js').then((m) => m.openContainerInspector(part.id, part.name || part.id, 'ports')),
      undefined,
      'error'
    );
    return true;
  }
  if (why.kind === 'folder_missing' && why.path) {
    showActionToast(
      said,
      t('apv.fix_mkdir', 'Make the folder'),
      () =>
        import('./app-why-stopped.js').then(async (m) => {
          if (await m.makeMissingFolder(String(why.path))) await reload();
        }),
      undefined,
      'error'
    );
    return true;
  }
  return false;
}

/** Starts a whole-app update; a part whose database moves to another major version asks first. */
export async function updateWholeApp(app, enc) {
  try {
    return await api.post(`/api/docker/stacks/${enc}/update`);
  } catch (err) {
    if (/** @type {any} */ (err)?.error !== 'database_upgrade_waiting') throw err;
    const ok = await confirmDatabaseUpgrade(/** @type {any} */ (err).body, app.name, { wholeApp: true });
    if (!ok) return null;
    return api.post(`/api/docker/stacks/${enc}/update`, { confirm_database_upgrade: true });
  }
}

/** The three choices for an app's new versions (E2); the choice is kept for each of its parts.
 * An app that needs an admin's password to change says it updates only after that password. */
export function chooseUpdates(app, reload = () => {}, needsPassword = false) {
  const pick = async (choice) => {
    const policies = Object.fromEntries(app.parts.map((p) => [p.name, choice]));
    try {
      await api.post('/api/docker/updates/policies', { policies });
      showToast(t('aupd.saved', '{name}: {choice}.', { name: app.name, choice: updateChoiceWord(choice) }), 'success');
      await reload();
    } catch (err) {
      showToast(
        t('approw.failed', '{name}: {error}', { name: app.name, error: /** @type {Error} */ (err).message }),
        'error'
      );
    }
  };
  return openAppMenu(
    null,
    /** @type {any} */ ({
      title: t('aupd.title', 'New versions of {name}', { name: app.name }),
      subtitle: needsPassword
        ? t(
            'aupd.password_note',
            'This app has full control of the machine, so it updates only when you approve it with your password.'
          )
        : undefined,
      items: ['notify', 'auto', 'off'].map((choice) => ({
        label: updateChoiceWord(choice),
        onClick: () => pick(choice),
      })),
    })
  );
}

/** Asks before going back to the version before the last update (E3), then does it. With
 *  `withData` its folders go back too, to how they were before the update. */
export function askGoBack(app, reload, withData = false) {
  showConfirmToast(
    t('approw.go_back_title', 'Put “{name}” back on the version before its update?', { name: app.name }),
    withData
      ? t(
          'apv.go_back_data_msg',
          'Its parts run the version they ran before the last update again, and its folders go back to how they were then. What it saved since the update is lost.'
        )
      : t(
          'approw.go_back_msg',
          'Its parts run the version they ran before the last update again; what it saved since stays. A copy of its folders from before the update is under Backup, App backups.'
        ),
    () => runAppAction(app, withData ? 'go-back-data' : 'go-back', { reload })
  );
}

/** Asks before an update, then runs it. */
export function askAppUpdate(app, reload) {
  showConfirmToast(
    t('approw.update_title', 'Update “{name}”?', { name: app.name }),
    t(
      'approw.update_msg',
      'Each part with a newer version is updated, one after the other; folders and settings stay as they are.'
    ),
    () => runAppAction(app, 'update', { reload })
  );
}
