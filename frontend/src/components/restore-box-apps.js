/**
 * The apps step of a whole-box restore (ADR 0008): after the settings and the files, the apps of
 * the backup start again with their old data, at the image they ran. An app whose exact image is
 * gone from its registry waits until the person agrees to the tag's current one.
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { databaseMessages } from './apps-in-backup.js';
import { showConfirmToast } from '../toast.js';

/** One app in the list: ticked when its files are in the copy or already here. */
function appRow(a, failedExport) {
  const notes = [];
  if (!a.in_version && !a.here)
    notes.push(t('restorebox.app_not_in_copy', 'Its files are not in this copy: install it again from the App Store.'));
  if ((a.outside || []).length)
    notes.push(
      t('restorebox.app_outside', 'Also uses {folders}, which this copy does not hold.', {
        folders: a.outside.join(', '),
      })
    );
  if (a.volumes?.length)
    notes.push(
      t(
        'restorebox.check_volumes',
        'Check these volumes before starting the app. Their data may be missing. {volumes}',
        { volumes: a.volumes.join(', ') }
      )
    );
  const ticked =
    (a.in_version || a.here) && !a.volumes?.length && !a.outside?.length && !failedExport ? ' checked' : '';
  return `<li><label class="offsite-check"><input type="checkbox" name="rb-app" value="${escapeHtml(a.name)}"${ticked}> ${escapeHtml(a.name)}</label>${
    notes.length ? ` <span class="offsite-meta">${escapeHtml(notes.join(' '))}</span>` : ''
  }</li>`;
}

/** Step 3: the apps of the newest version, each with a tick. */
export function appsStepHtml(listing, flow) {
  if (!listing)
    return `<li><p>${escapeHtml(t('restorebox.apps_loading', 'Looking for the apps in this backup…'))}</p></li>`;
  const apps = listing.apps || [];
  if (!listing.found || !apps.length)
    return `<li><p>${escapeHtml(
      listing.found
        ? t('restorebox.apps_none', 'This backup holds no apps.')
        : t(
            'restorebox.apps_unlisted',
            'No matching app list was found for these files. Start the apps from their folders under Apps.'
          )
    )}</p></li>`;
  // Older manifests have no reliable mapping from an export to its app.
  const failedExport = listing.database_exports?.some((entry) => entry.ok === false);
  const state = (flow && flow.state) || 'none';
  const wait = state === 'files_pending' || state === 'apps_running';
  const why =
    state === 'files_pending'
      ? t('restorebox.apps_after_files', 'Bring back the files first: the apps start after them.')
      : state === 'apps_running'
        ? t('restorebox.apps_running', 'The apps are starting; it shows in Tasks.')
        : state === 'apps_pending' && flow.interrupted_at
          ? t(
              'restorebox.apps_interrupted',
              'Kiboto restarted while the apps were starting. Start the apps again to finish.'
            )
          : '';
  return `<li><p>${escapeHtml(t('restorebox.apps_from', '{n, plural, one {# app} other {# apps}} in this backup', { n: apps.length }))}</p>
    ${databaseMessages(listing.database_exports)
      .map((msg) => `<p class="offsite-meta">${escapeHtml(msg)}</p>`)
      .join('')}
    <ul class="restorebox-apps">${apps.map((app) => appRow(app, failedExport)).join('')}</ul>
    <p class="snap-help">${escapeHtml(t('restorebox.apps_help', 'Each app starts again with its old data, at the version it ran. An app that asks for access to the machine itself waits for your OK.'))}</p>
    ${why ? `<p class="offsite-meta">${escapeHtml(why)}</p>` : ''}
    <button type="button" class="btn-pill-toggle" data-rb="apps"${wait ? ' disabled' : ''}>${escapeHtml(t('restorebox.apps_btn', 'Start the apps'))}</button></li>`;
}

/** What one app's result says, and for an image that is gone, the button that agrees to the tag. */
export function resultHtml(app, r) {
  const say = {
    started: () => t('restorebox.r_started', '{app}: started.', { app }),
    needs_ok: () =>
      t('restorebox.r_needs_ok', '{app}: asks for access to the machine itself. Start it under Apps.', { app }),
    no_files: () =>
      t('restorebox.r_no_files', '{app}: its files are not here. Install it again from the App Store.', { app }),
    folders_missing: () =>
      t('restorebox.r_folders', '{app}: waits for {folders}. Bring them back, then start it again here.', {
        app,
        folders: (r.folders || []).join(', '),
      }),
    needs_tag_ok: () =>
      t(
        'restorebox.r_tag',
        '{app}: the exact version it ran ({image}) is no longer available ({error}). The current image of that tag is newer and may change its data.',
        { app, image: r.image || '', error: r.error || '' }
      ),
  };
  const failed = () => t('restorebox.r_failed', '{app}: did not start: {error}', { app, error: r.error || '' });
  const text = (say[r.status] || failed)();
  const btn =
    r.status === 'needs_tag_ok'
      ? ` <button type="button" class="btn-pill-toggle is-small" data-rb="tag" data-app="${escapeHtml(app)}" data-image="${escapeHtml(r.image || '')}">${escapeHtml(t('restorebox.use_tag', 'Use the current image'))}</button>`
      : '';
  return `<li>${escapeHtml(text)}${btn}</li>`;
}

/** Step 5: one summary, and the button that closes the restore. */
export function summaryHtml(flow) {
  if (!flow || flow.state === 'none') return '';
  const results = Object.entries(flow.results || {});
  const list = results.length
    ? `<ul class="restorebox-apps">${results.map(([app, r]) => resultHtml(app, r)).join('')}</ul>`
    : '';
  return `<div class="restorebox-done">${list}
    <button type="button" class="btn-pill-toggle is-small is-ghost" data-rb="close">${escapeHtml(t('restorebox.close', 'Finish the restore'))}</button></div>`;
}

/** The apps' folders hold older files: true replaces them, false keeps them, null decides nothing. */
export function askOverwrite(folders) {
  return new Promise((resolve) => {
    showConfirmToast(
      t('restorebox.ask_title', 'Replace the app folders?'),
      t(
        'restorebox.ask_msg',
        'These app folders already hold files from before the restore: {folders}. Replace them with the backed-up files, or keep what is there and bring back only what is missing.',
        { folders: folders.join(', ') }
      ),
      () => resolve(true),
      () => resolve(null),
      {
        okText: t('restorebox.ask_replace', 'Replace with the backup'),
        cancelText: t('confirm.cancel', 'Cancel'),
        ejectText: escapeHtml(t('restorebox.ask_keep', 'Keep what is there')),
        ejectClass: 'btn-pill-toggle is-small',
        destructive: true,
        onEject: () => resolve(false),
      }
    );
  });
}

/** Starts the files restore; when the apps' folders hold older files, asks first and sends the answer. */
export async function restoreFiles(repoId, ask = askOverwrite, snapshot = 'latest') {
  const url = `/api/offsite/repos/${encodeURIComponent(repoId)}/restore-all`;
  try {
    return await api.post(url, { snapshot });
  } catch (err) {
    if (err?.status !== 409 || err?.body?.ask !== 'apps_overwrite') throw err;
    const answer = await ask(err.body.folders || []);
    if (answer === null) return null;
    return api.post(url, { snapshot, apps_overwrite: answer });
  }
}

/** The apps of the selected version and where the restore stands. */
export async function loadApps(repoId, snapshot = 'latest') {
  const id = encodeURIComponent(repoId);
  const [apps, flow] = await Promise.all([
    api
      .get(`/api/offsite/repos/${id}/snapshots/${encodeURIComponent(snapshot)}/apps`)
      .catch(() => ({ found: false, apps: [] })),
    api.get('/api/offsite/restore-state').catch(() => ({ state: 'none' })),
  ]);
  return { apps, flow };
}

/** Starts apps of the selected version; `useTag` names images whose recorded digest may be replaced. */
export function startApps(repoId, names, useTag = [], snapshot = 'latest') {
  return api.post(`/api/offsite/repos/${encodeURIComponent(repoId)}/restore-apps`, {
    snapshot,
    apps: names,
    use_tag: useTag,
  });
}

/** Waits while the apps step runs, then gives where the restore stands. */
export async function waitForApps({ sleep = (ms) => new Promise((r) => setTimeout(r, ms)), tries = 200 } = {}) {
  let flow = { state: 'apps_running' };
  for (let i = 0; i < tries && flow.state === 'apps_running'; i += 1) {
    await sleep(3000);
    flow = await api.get('/api/offsite/restore-state').catch(() => flow);
  }
  return flow;
}
