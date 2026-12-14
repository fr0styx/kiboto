/**
 * Scheduled machine backups (ADR 0015), in a machine's Backups tab: the plans that copy it to
 * another pool or another NAS, their last copy and test start, Back up now, Test now, the copies
 * to restore from; a plan editor (7 daily / 4 weekly / 3 monthly kept, monthly test starts by
 * default); and moving the machine into a dataset of its own, which plans need, on a person's yes.
 */
import { api } from '../../api.js';
import { postWithOwnPassword } from '../admin-password.js';
import { signedUrl } from '../../signed-url.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDateTime } from '../../format.js';
import { showToast, showConfirmToast, showDangerConfirm } from '../../toast.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { followVmJob, progressHtml, showProgress } from './jobs.js';
import { isOff } from './power.js';

const NAME_RE = /^[a-zA-Z0-9_-]{2,64}$/;

const when = (s) => (s ? formatDateTime(Number(s) * 1000) : '');

/** Where a plan copies to, in words. */
export function targetWords(target) {
  const tg = target || {};
  if (tg.type === 'remote_ssh')
    return t('vbp.to_nas', 'To {host}, pool {pool}', { host: tg.host || '', pool: tg.pool || '' });
  return t('vbp.to_pool', 'To pool {pool} on this NAS', { pool: tg.pool || '' });
}

/** The schedule and what is kept, in words. */
export function scheduleWords(plan) {
  const hour = String(plan?.hour ?? 1).padStart(2, '0');
  const at =
    plan?.schedule === 'weekly'
      ? t('vbp.weekly', 'Every Sunday at {hour}:00', { hour })
      : t('vbp.daily', 'Every day at {hour}:00', { hour });
  const k = plan?.keep || {};
  const keep = t('vbp.keep', 'keeps {d} daily, {w} weekly and {m} monthly copies', {
    d: k.daily ?? 7,
    w: k.weekly ?? 4,
    m: k.monthly ?? 3,
  });
  return `${at}, ${keep}`;
}

/** How a machine's last copy was held still. */
export function howWords(how) {
  return (
    {
      frozen: t('vbp.how_frozen', 'its files held still by its guest agent'),
      crash: t('vbp.how_crash', 'no guest agent: like a power cut'),
      stopped: t('vbp.how_stopped', 'made while it was off'),
      frozen_no_thaw: t('vbp.how_no_thaw', 'the guest agent did not answer after the freeze; the next copies skip it'),
    }[how] || ''
  );
}

/** The last test start (or check) of a plan, in words. */
export function testWords(plan) {
  const lt = plan?.last_test;
  if (!lt)
    return plan?.test === 'off' ? t('vbp.test_off', 'Test starts are off.') : t('vbp.test_none', 'Not tested yet.');
  const at = when(lt.at);
  if (lt.result === 'passed') {
    return lt.how === 'integrity'
      ? t('vbp.test_checked', 'Last check: the copy on the other NAS is fine, {when}.', { when: at })
      : t('vbp.test_passed', 'Last test: {name} started fine, {when}.', { name: lt.vm_name || '', when: at });
  }
  if (lt.result === 'skipped')
    return t('vbp.test_skipped', 'Last test skipped, {when}: {said}', { when: at, said: lt.said || '' });
  return t('vbp.test_failed', 'Last test failed, {when}: {said}', { when: at, said: lt.said || '' });
}

function machineLine(m) {
  const last = m.last_ok
    ? t('vbp.last_ok', 'Last copy: {when}', { when: when(m.last_ok) })
    : t('vbp.never', 'No copy yet');
  const how = m.last_ok && m.how ? ` (${howWords(m.how)})` : '';
  return html`<li>
    <strong>${m.name}</strong> · ${last}${how}
    ${m.last_error ? html`<br /><span class="vmx-warn">${t('vbp.last_error', 'Last try failed: {error}', { error: m.last_error })}</span>` : ''}
    ${(m.problems || []).map((p) => html`<br /><span class="vmx-warn">${p}</span>`)}
  </li>`;
}

/** One plan's card. */
export function planHtml(plan) {
  const shot = plan.last_test?.shot
    ? html` <a href="${signedUrl(`/api/vms/backup-plans/${encodeURIComponent(plan.id)}/test-shot`)}" target="_blank" rel="noopener">${t('vbp.shot', 'See its screen')}</a>`
    : '';
  return html`<li class="vmx-bk" data-plan="${plan.id}">
    <div class="vmx-bk-main">
      <strong>${plan.name}</strong>
      ${plan.running ? html`<span class="kb-tag kb-tag--plain">${t('vbp.running', 'Running…')}</span>` : ''}
      ${plan.enabled === false ? html`<span class="kb-tag kb-tag--plain">${t('vbp.paused', 'Paused')}</span>` : ''}
      <span class="vmx-muted">${targetWords(plan.target)}</span>
      ${(plan.notes || []).map((n) => html`<span class="vmx-warn" data-plan-note>${n}</span>`)}
      <span class="vmx-muted">${scheduleWords(plan)}</span>
      <ul class="vmx-plan-machines">${(plan.machines || []).map(machineLine)}</ul>
      <span class="vmx-muted">${testWords(plan)}${shot}</span>
    </div>
    <div class="vmx-bk-acts">
      <button type="button" class="btn-pill-toggle is-small is-primary" data-plan-act="run">${t('vbp.run', 'Back up now')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-plan-act="test">${t('vbp.test', 'Test now')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-plan-act="copies">${t('vbp.copies', 'Copies…')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-plan-act="edit">${t('vbp.edit', 'Edit')}</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-plan-act="delete">${t('vm.delete', 'Delete')}</button>
    </div>
  </li>`;
}

/**
 * What a saved plan should say at once (the server's words): its target's notes (an encrypted pool's
 * key must be loaded when it runs) and each machine's problems (one in a plain folder can't be copied).
 * @param {any} plan
 * @returns {string[]}
 */
export function planWarnings(plan) {
  const machines = (plan?.machines || []).flatMap((m) => (m.problems || []).map((p) => `${m.name}: ${p}`));
  return [...(plan?.notes || []), ...machines];
}

/** On ZFS, the machines' folder when it is a plain folder: what is in it, and the move into a dataset. */
export function topHtml(top) {
  if (!top || !top.path) return '';
  const names = [...(top.machines || []), ...(top.others || [])];
  const more = Math.max(0, (top.count || 0) - names.length);
  const list = names.join(', ') + (more ? ` ${t('vbp.top_more', 'and {n} more', { n: more })}` : '');
  return html`<p class="vmx-hint" data-place-top>${t('vbp.top_plain', "The machines' folder {path} is a plain folder, so on ZFS no machine here can have a dataset of its own.", { path: top.path })}
    ${list ? html`<br /><span class="vmx-muted">${t('vbp.top_holds', 'It holds: {list}.', { list })}</span>` : ''}
    ${top.why_not ? html`<br /><span class="vmx-muted">${top.why_not}</span>` : ''}</p>
    ${top.can_move ? html`<button type="button" class="btn-pill-toggle is-small" data-place-top-move>${t('vbp.top_move', "Move the machines' folder into a dataset")}</button>` : ''}`;
}

/** Where the machine's files are, and the move into a dataset of its own. */
export function placeHtml(place, vm) {
  if (!place) return '';
  if (place.own) {
    return html`<p class="vmx-hint">${t('vbp.place_own', 'Its files are in a dataset of their own, so plans copy them as snapshots.')}
      ${place.kept ? t('vbp.place_kept', 'Its old folder is kept until its first good scheduled backup.') : ''}</p>`;
  }
  if (place.moving) return html`<p class="vmx-hint">${t('vbp.place_moving', 'Moving into its own dataset…')}</p>`;
  if (place.top?.path) return topHtml(place.top);
  return html`<p class="vmx-hint">${t('vbp.place_folder', 'Its files are in a plain folder. Scheduled backups need a dataset of its own.')}
    ${place.why_not ? html`<br /><span class="vmx-muted">${place.why_not}</span>` : ''}</p>
    ${place.can_move ? html`<button type="button" class="btn-pill-toggle is-small" data-place-move>${t('vbp.place_move', 'Move into its own dataset')}</button>` : ''}
    ${place.can_move && !isOff(vm) ? html`<span class="vmx-muted">${t('vbp.place_off_first', 'Shut {name} down first.', { name: vm.name })}</span>` : ''}`;
}

async function startJob(url, body, root, words, options = undefined) {
  // a restore from another NAS the root service holds no record of asks for your password first
  const res = await postWithOwnPassword(url, body || {}, options);
  if (res === null) return { status: 'cancelled', error: '' };
  const jobId = res?.job_id;
  if (!jobId) return { status: 'done', error: '' };
  return followVmJob(jobId, (job) => showProgress(root, job, words));
}

function moveIntoOwn(vm, reload) {
  showConfirmToast(
    t('vbp.place_move', 'Move into its own dataset'),
    t(
      'vbp.place_move_q',
      'Move {name} into a dataset of its own? It must stay off while its disks are copied. Its old folder is kept until its first scheduled backup.',
      { name: vm.name }
    ),
    async () => {
      try {
        const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/place/move`, {});
        const end = await followVmJob(res.job_id);
        if (end.status === 'error') throw new Error(end.error);
        showToast(t('vbp.place_moved', '{name} has a dataset of its own now.', { name: vm.name }), 'success');
      } catch (err) {
        showToast(t('vbp.failed', 'It did not work: {error}', { error: err.message || err.detail }), 'error');
      }
      reload();
    }
  );
}

async function moveTop(root, reload) {
  // the server's confirmation dialog asks first (every machine off, room for a second copy)
  try {
    const end = await startJob(
      '/api/vms/machines-folder/dataset',
      {},
      root,
      t('vbp.top_move', "Move the machines' folder into a dataset")
    );
    if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
    if (end.status !== 'cancelled') {
      showToast(
        t(
          'vbp.top_moved',
          "The machines' folder is a dataset now. Next, move each machine into its own dataset; the old folder is listed in Storage › Pools under Kept copies."
        ),
        'success'
      );
    }
  } catch (err) {
    if (err?.error !== 'cancelled') {
      showToast(t('vbp.failed', 'It did not work: {error}', { error: err.message || err.detail }), 'error');
    }
  }
  reload();
}

function bindPlans(root, vm, data, reload) {
  root.querySelector('[data-place-top-move]')?.addEventListener('click', () => moveTop(root, reload));
  root.querySelector('[data-place-move]')?.addEventListener('click', () => {
    if (!isOff(vm)) {
      showToast(t('vbp.place_off_first', 'Shut {name} down first.', { name: vm.name }), 'warning');
      return;
    }
    moveIntoOwn(vm, reload);
  });
  root.querySelector('[data-plan-new]')?.addEventListener('click', () => openPlanEditor(null, data, vm, reload));
  root.querySelectorAll('[data-plan-act]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = /** @type {HTMLElement} */ (btn.closest('[data-plan]'))?.dataset.plan || '';
      const plan = (data.plans || []).find((p) => p.id === id);
      if (!plan) return;
      const act = /** @type {HTMLElement} */ (btn).dataset.planAct;
      if (act === 'edit') return openPlanEditor(plan, data, vm, reload);
      if (act === 'copies') return openCopies(plan, vm, reload);
      if (act === 'delete') return deletePlan(plan, reload);
      return runOrTest(plan, act === 'test' ? 'test' : 'run', root, reload);
    });
  });
}

async function runOrTest(plan, what, root, reload) {
  try {
    showToast(t('vbp.started', 'Started. The Jobs centre shows how far it is.'), 'info');
    const end = await startJob(`/api/vms/backup-plans/${encodeURIComponent(plan.id)}/${what}`, {}, root, '');
    if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
  } catch (err) {
    showToast(t('vbp.failed', 'It did not work: {error}', { error: err.message || err.detail }), 'error');
  }
  reload();
}

function deletePlan(plan, reload) {
  showDangerConfirm(
    t('vbp.delete', 'Delete the plan'),
    t('vbp.delete_q', 'Delete the plan {name}? The copies it made stay where they are.', { name: plan.name }),
    async () => {
      try {
        await api.delete(`/api/vms/backup-plans/${encodeURIComponent(plan.id)}`);
        showToast(
          t('vbp.deleted', 'Plan {name} deleted. Its copies stay on the target.', { name: plan.name }),
          'success'
        );
      } catch (err) {
        showToast(t('vbp.failed', 'It did not work: {error}', { error: err.message || err.detail }), 'error');
      }
      reload();
    }
  );
}

/**
 * The scheduled backups of one machine, inside `root`.
 * @param {HTMLElement} root
 * @param {any} vm
 */
export async function mountPlanCard(root, vm) {
  const reload = () => mountPlanCard(root, vm);
  /** @type {any} */
  let data;
  /** @type {any} */
  let place;
  try {
    [data, place] = await Promise.all([
      api.get('/api/vms/backup-plans'),
      api.get(`/api/vms/${encodeURIComponent(vm.id)}/place`).catch(() => null),
    ]);
  } catch (err) {
    root.textContent = t('vbp.load_failed', 'Could not load the backup plans: {error}', {
      error: err.message || err.detail,
    });
    return;
  }
  data = data || { plans: [], available: false };
  const mine = (data.plans || []).filter((p) => (p.vms || []).includes(vm.id));
  root.innerHTML = html`<h4 class="vmx-sub">${t('vbp.title', 'Scheduled backups')}</h4>
    ${
      data.available
        ? html`<p class="vmx-hint">${t('vbp.intro', 'Copies of this machine on another pool or another NAS, on a schedule, while it keeps running.')}</p>
          ${placeHtml(place, vm)}
          ${mine.length ? html`<ul class="vmx-bk-list">${mine.map(planHtml)}</ul>` : html`<p class="vmx-empty">${t('vbp.none', 'No plan backs up this machine yet.')}</p>`}
          ${progressHtml()}
          <button type="button" class="btn-pill-toggle is-small" data-plan-new>${t('vbp.new', 'New plan…')}</button>`
        : html`<p class="vmx-hint">${t('vbp.need_os', 'Scheduled machine backups need Kiboto OS with a ZFS or btrfs pool.')}</p>`
    }`;
  bindPlans(root, vm, data, reload);
}

// ---- the plan editor ----

function machinesHtml(chosen) {
  return (vmState.list || []).map(
    (v) =>
      html`<label class="vmx-check"><input type="checkbox" name="vbp-vm" value="${v.id}" ${chosen.includes(v.id) ? 'checked' : ''} /> ${v.name}</label>`
  );
}

function poolOptions(pools, current) {
  return pools.map(
    (p) => html`<option value="${p.id}" ${p.id === current ? 'selected' : ''}>${p.name || p.id} (${p.fs})</option>`
  );
}

function hours(current) {
  return Array.from(
    { length: 24 },
    (_, h) => html`<option value="${h}" ${h === current ? 'selected' : ''}>${String(h).padStart(2, '0')}:00</option>`
  );
}

/** The editor's form. */
export function editorHtml(plan, targets, vm) {
  const p = plan || {
    vms: vm ? [vm.id] : [],
    target: { type: 'local' },
    schedule: 'daily',
    hour: 1,
    keep: { daily: 7, weekly: 4, monthly: 3 },
    test: 'monthly',
  };
  const tg = p.target || {};
  const remote = tg.type === 'remote_ssh';
  const pools = targets?.pools || [];
  const k = p.keep || {};
  return html`<label class="vmx-label" for="vbp-name">${t('vbp.ed_name', 'Name')}</label>
    <input id="vbp-name" class="vmx-input" type="text" maxlength="64" value="${p.name || (vm ? `${vm.name} nightly` : '')}" />
    <fieldset class="vmx-fieldset"><legend>${t('vbp.ed_machines', 'Machines')}</legend>${machinesHtml(p.vms || [])}</fieldset>
    <fieldset class="vmx-fieldset"><legend>${t('vbp.ed_where', 'Where the copies go')}</legend>
      <label class="vmx-check"><input type="radio" name="vbp-kind" value="local" ${remote ? '' : 'checked'} /> ${t('vbp.ed_pool', 'Another pool on this NAS')}</label>
      <label class="vmx-check"><input type="radio" name="vbp-kind" value="remote_ssh" ${remote ? 'checked' : ''} /> ${t('vbp.ed_nas', 'Another NAS over SSH')}</label>
      <div data-kind="local" ${remote ? 'hidden' : ''}>
        ${
          pools.length
            ? html`<label class="vmx-label" for="vbp-pool">${t('vbp.ed_pick_pool', 'Pool')}</label>
              <select id="vbp-pool" class="vmx-input">${poolOptions(pools, remote ? '' : tg.pool)}</select>`
            : html`<p class="vmx-hint">${t('vbp.ed_no_pool', 'This NAS has no other ZFS or btrfs pool.')}</p>`
        }
      </div>
      <div data-kind="remote_ssh" ${remote ? '' : 'hidden'}>
        <label class="vmx-label" for="vbp-host">${t('vbp.ed_host', 'NAS name or address')}</label>
        <input id="vbp-host" class="vmx-input" type="text" maxlength="256" value="${remote ? tg.host || '' : ''}" list="vbp-known" />
        <datalist id="vbp-known">${(targets?.remotes || []).map((r) => html`<option value="${r.host}"></option>`)}</datalist>
        <label class="vmx-label" for="vbp-user">${t('vbp.ed_user', 'User there')}</label>
        <input id="vbp-user" class="vmx-input" type="text" maxlength="32" value="${remote ? tg.user || 'root' : 'root'}" />
        <label class="vmx-label" for="vbp-port">${t('vbp.ed_port', 'SSH port')}</label>
        <input id="vbp-port" class="vmx-input" type="number" min="1" max="65535" value="${remote ? tg.port || 22 : 22}" />
        <label class="vmx-label" for="vbp-rpool">${t('vbp.ed_remote_pool', 'Pool there')}</label>
        <input id="vbp-rpool" class="vmx-input" type="text" maxlength="256" value="${remote ? tg.pool || '' : ''}" />
        <p class="vmx-hint">${t('vbp.ed_key_hint', 'The other NAS must accept this NAS’s replication key (Storage › Replication shows it), and its pool must be ZFS or btrfs like this one.')}</p>
      </div>
    </fieldset>
    <fieldset class="vmx-fieldset"><legend>${t('vbp.ed_when', 'When')}</legend>
      <select id="vbp-schedule" class="vmx-input" data-i18n-aria-label="vbp.ed_when" aria-label="${t('vbp.ed_when', 'When')}">
        <option value="daily" ${p.schedule === 'weekly' ? '' : 'selected'}>${t('vbp.ed_daily', 'Every day')}</option>
        <option value="weekly" ${p.schedule === 'weekly' ? 'selected' : ''}>${t('vbp.ed_weekly', 'Every Sunday')}</option>
      </select>
      <select id="vbp-hour" class="vmx-input" data-i18n-aria-label="vbp.ed_hour" aria-label="${t('vbp.ed_hour', 'Hour')}">${hours(p.hour ?? 1)}</select>
    </fieldset>
    <fieldset class="vmx-fieldset"><legend>${t('vbp.ed_keep', 'Copies kept')}</legend>
      <label class="vmx-label" for="vbp-kd">${t('vbp.ed_keep_d', 'Daily')}</label>
      <input id="vbp-kd" class="vmx-input" type="number" min="0" max="400" value="${k.daily ?? 7}" />
      <label class="vmx-label" for="vbp-kw">${t('vbp.ed_keep_w', 'Weekly')}</label>
      <input id="vbp-kw" class="vmx-input" type="number" min="0" max="400" value="${k.weekly ?? 4}" />
      <label class="vmx-label" for="vbp-km">${t('vbp.ed_keep_m', 'Monthly')}</label>
      <input id="vbp-km" class="vmx-input" type="number" min="0" max="400" value="${k.monthly ?? 3}" />
    </fieldset>
    <label class="vmx-check"><input id="vbp-test" type="checkbox" ${p.test === 'off' ? '' : 'checked'} /> ${t('vbp.ed_test', 'Test-start the newest copy once a month')}</label>
    <p class="vmx-hint">${t('vbp.ed_test_hint', 'A copy on this NAS starts hidden and without any network, then is removed; a copy on another NAS is only checked.')}</p>`;
}

/** The plan the form describes, as the server takes it (null when the name or machines are missing). */
export function readEditor(modal) {
  const val = (sel) => /** @type {HTMLInputElement | null} */ (modal.querySelector(sel))?.value?.trim() || '';
  const num = (sel, d) => {
    const n = Number.parseInt(val(sel), 10);
    return Number.isFinite(n) ? n : d;
  };
  const kind =
    /** @type {HTMLInputElement | null} */ (modal.querySelector('input[name="vbp-kind"]:checked'))?.value || 'local';
  const vms = [...modal.querySelectorAll('input[name="vbp-vm"]:checked')].map(
    (i) => /** @type {HTMLInputElement} */ (i).value
  );
  const name = val('#vbp-name');
  if (!name || !vms.length) return null;
  const target =
    kind === 'remote_ssh'
      ? {
          type: kind,
          host: val('#vbp-host'),
          user: val('#vbp-user') || 'root',
          port: num('#vbp-port', 22),
          pool: val('#vbp-rpool'),
        }
      : { type: 'local', pool: val('#vbp-pool') };
  return {
    name,
    vms,
    target,
    schedule: val('#vbp-schedule') === 'weekly' ? 'weekly' : 'daily',
    hour: num('#vbp-hour', 1),
    keep: { daily: num('#vbp-kd', 7), weekly: num('#vbp-kw', 4), monthly: num('#vbp-km', 3) },
    test: /** @type {HTMLInputElement | null} */ (modal.querySelector('#vbp-test'))?.checked ? 'monthly' : 'off',
  };
}

/**
 * Makes or changes a plan. `draft` fills in a new plan (the Settings page's recommended plan);
 * `after` gets the plan as it was sent.
 * @param {any} plan
 * @param {any} data
 * @param {any} vm
 * @param {(body?: any) => void} [after]
 * @param {any} [draft]
 */
export function openPlanEditor(plan, data, vm, after = () => {}, draft = null) {
  const { modal, close } = openVmDialog({
    id: 'modal-vm-plan',
    title: plan ? t('vbp.ed_edit', 'Edit backup plan') : t('vbp.ed_new', 'New backup plan'),
    body: editorHtml(plan || draft, data?.targets, vm),
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="save">${t('vbp.ed_save', 'Save')}</button>`,
    wide: true,
  });
  modal.querySelectorAll('input[name="vbp-kind"]').forEach((r) =>
    r.addEventListener('change', () => {
      const kind = /** @type {HTMLInputElement} */ (r).value;
      modal.querySelectorAll('[data-kind]').forEach((box) => {
        /** @type {HTMLElement} */ (box).hidden = /** @type {HTMLElement} */ (box).dataset.kind !== kind;
      });
    })
  );
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  modal.querySelector('[data-x="save"]')?.addEventListener('click', async () => {
    const body = readEditor(modal);
    if (!body) {
      showToast(t('vbp.ed_need_name', 'Give the plan a name and pick at least one machine.'), 'warning');
      return;
    }
    try {
      const res = plan
        ? await api.put(`/api/vms/backup-plans/${encodeURIComponent(plan.id)}`, body)
        : await api.post('/api/vms/backup-plans', body);
      const warn = planWarnings(/** @type {any} */ (res)?.plan);
      const saved = t('vbp.ed_saved', 'Plan {name} saved.', { name: body.name });
      showToast([saved, ...warn].join(' '), warn.length ? 'warning' : 'success');
      close();
      after(body);
    } catch (err) {
      showToast(t('vbp.failed', 'It did not work: {error}', { error: err.message || err.detail }), 'error');
    }
  });
}

// ---- copies and restores ----

function copyRowHtml(c, vm) {
  return html`<li class="vmx-bk" data-copy="${c.snapshot}">
    <div class="vmx-bk-main"><span class="vmx-bk-when">${c.at ? when(c.at) : c.snapshot}</span></div>
    <div class="vmx-bk-acts">
      <button type="button" class="btn-pill-toggle is-small" data-copy-act="new">${t('vbp.cp_new', 'Restore as a new machine')}</button>
      ${vm ? html`<button type="button" class="btn-pill-toggle is-small is-danger" data-copy-act="over">${t('vbp.cp_over', 'Restore over {name}', { name: vm.name })}</button>` : ''}
    </div>
  </li>`;
}

async function restore(plan, vmId, snapshot, asNew, name, modal) {
  const end = await startJob(
    `/api/vms/backup-plans/${encodeURIComponent(plan.id)}/restore`,
    { vm_id: vmId, snapshot, as_new: asNew, name: asNew ? name : null },
    modal,
    t('vmx.bk_restoring', 'Restoring…'),
    // Over a machine its disks are replaced, so the server's confirmation dialog asks first; as a new machine
    // nothing is replaced and the click is the answer.
    asNew ? { confirmed: true } : undefined
  );
  if (end.status === 'cancelled') throw Object.assign(new Error(t('common.cancel', 'Cancel')), { error: 'cancelled' });
  if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
}

/** A machine's copies on a plan's target, each to restore as a new machine or over the machine. */
export async function openCopies(plan, vm, after = () => {}) {
  const { modal, close } = openVmDialog({
    id: 'modal-vm-plan-copies',
    title: t('vbp.cp_title', 'Copies of {name}', { name: vm.name }),
    body: html`<div class="vmx-bk-body"><p class="vmx-muted">${t('vbp.cp_loading', 'Loading copies…')}</p></div>
      <label class="vmx-label" for="vbp-new-name">${t('vmx.new_name', 'Name of the new machine')}</label>
      <input id="vbp-new-name" class="vmx-input" type="text" maxlength="64" value="${`${vm.name}-restored`.slice(0, 64)}" />
      ${progressHtml()}`,
    wide: true,
  });
  const body = /** @type {HTMLElement} */ (modal.querySelector('.vmx-bk-body'));
  /** @type {any[]} */
  let copies;
  try {
    copies =
      (await api.get(`/api/vms/backup-plans/${encodeURIComponent(plan.id)}/copies?vm_id=${encodeURIComponent(vm.id)}`))
        .copies || [];
  } catch (err) {
    body.textContent = t('vbp.cp_failed', 'Could not load the copies: {error}', { error: err.message || err.detail });
    return;
  }
  body.innerHTML = copies.length
    ? String(html`<ul class="vmx-bk-list">${copies.map((c) => copyRowHtml(c, vm))}</ul>`)
    : String(html`<p class="vmx-empty">${t('vbp.cp_none', 'No copies on the target yet.')}</p>`);
  body.querySelectorAll('[data-copy-act]').forEach((btn) =>
    btn.addEventListener('click', async () => {
      const snapshot = /** @type {HTMLElement} */ (btn.closest('[data-copy]'))?.dataset.copy || '';
      const asNew = /** @type {HTMLElement} */ (btn).dataset.copyAct === 'new';
      const input = /** @type {HTMLInputElement} */ (modal.querySelector('#vbp-new-name'));
      const name = input.value.trim();
      if (asNew && !NAME_RE.test(name)) {
        input.setAttribute('aria-invalid', 'true');
        input.focus();
        return;
      }
      if (!asNew && !isOff(vmState.list.find((v) => v.id === vm.id) || vm)) {
        showToast(t('vbp.cp_over_off', 'Shut {name} down first to restore over it.', { name: vm.name }), 'warning');
        return;
      }
      const buttons = /** @type {HTMLButtonElement[]} */ ([...body.querySelectorAll('[data-copy-act]')]);
      if (buttons.some((b) => b.disabled)) return;
      buttons.forEach((b) => (b.disabled = true));
      try {
        await restore(plan, vm.id, snapshot, asNew, name, modal);
        showToast(t('vbp.cp_done', 'The copy was restored as {name}.', { name: asNew ? name : vm.name }), 'success');
        close();
        vmState.reload?.();
        after();
      } catch (err) {
        if (err?.error !== 'cancelled')
          showToast(
            t('toast.restore_failed', 'Restore failed: {error}', { error: err.message || err.detail }),
            'error'
          );
      } finally {
        buttons.forEach((b) => (b.disabled = false));
      }
    })
  );
}
