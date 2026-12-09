/**
 * Drive Health: "Check this new drive". For a drive that is not in
 * use yet: Kiboto reads its whole surface (hours), compares the drive's own counters before and
 * after, and says whether to trust it. Started by hand only; it only reads.
 */
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';
import { formatBytes, formatDateTime, formatUptime } from '../format.js';

const POLL_MS = 5000;
let _timer = null;

const el = (tag, props = {}, ...kids) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids.filter((k) => k !== null && k !== undefined && k !== ''));
  return node;
};

/** What a finished or broken-off check says about the drive. */
export function verdictSaid(run) {
  if (run.state === 'stopped')
    return t('dc.v_stopped', 'Stopped before the end. Nothing can be said about the drive yet.');
  if (run.state === 'too_hot')
    return t(
      'dc.v_too_hot',
      'It stopped itself: the drive reached {temp} °C. Let it cool, see to its airflow, and check it again.',
      {
        temp: run.why,
      }
    );
  if (run.state === 'failed')
    return t(
      'dc.v_failed',
      'The drive stopped answering ({why}). Do not trust it with data until a check runs to the end.',
      {
        why: run.why,
      }
    );
  if (run.verdict === 'bad')
    return t(
      'dc.v_bad',
      'Do not trust this drive with data: parts of it could not be read, or it reported damage while it was read. Send it back if you can.'
    );
  if (run.verdict === 'cable')
    return t(
      'dc.v_cable',
      'The drive read to the end, but data was damaged on the way to it. That is usually the cable or the bay: reseat the drive and check it again.'
    );
  return t('dc.v_good', 'This drive is good to use: every part of it was read without a problem.');
}

/** The numbers of a check: how much was read, how long it took, the slowest stretch, what could not be read. */
export function factsSaid(run) {
  const facts = [
    t('dc.f_read', 'Read {done} of {size}', {
      done: formatBytes(run.read_bytes || 0, { si: true }),
      size: formatBytes(run.size_bytes || 0, { si: true }),
    }),
  ];
  if (run.ended && run.started)
    facts.push(t('dc.f_took', 'took {time}', { time: formatUptime(Math.max(0, run.ended - run.started)) }));
  if (run.slowest_bps)
    facts.push(t('dc.f_slowest', 'slowest stretch {speed}/s', { speed: formatBytes(run.slowest_bps, { si: true }) }));
  facts.push(
    t(
      'dc.f_bad',
      '{count, plural, =0 {nothing unreadable} one {# place could not be read} other {# places could not be read}}',
      {
        count: run.unreadable || 0,
      }
    )
  );
  return facts.join(' · ');
}

/** "42 % · 180 MB/s · about 3h 10m left" while it reads. */
export function progressSaid(run) {
  const pct = run.size_bytes ? Math.floor(((run.read_bytes || 0) * 100) / run.size_bytes) : 0;
  const parts = [t('dc.p_pct', '{value} % read', { value: pct })];
  if (run.speed_bps) parts.push(`${formatBytes(run.speed_bps, { si: true })}/s`);
  if (run.eta_secs) parts.push(t('dc.p_left', 'about {time} left', { time: formatUptime(run.eta_secs) }));
  return parts.join(' · ');
}

function stopLooking() {
  if (_timer) clearInterval(_timer);
  _timer = null;
}

function fullButton(label) {
  const b = el('button', { type: 'button', className: 'btn-pill-toggle', textContent: label });
  b.dataset.dcAct = 'full';
  return b;
}

/** The full new-drive check (drive-burn-in.js) in this section: one going or paused, and the last
 * certificate, each with a button that opens it. */
export function fullCheckLines(drive) {
  const out = [];
  const run = drive.burn_in;
  if (run) {
    const said =
      run.state === 'paused'
        ? t('dc.full_paused', 'The full new-drive check is paused at step {n} of {all}.', {
            n: (run.step || 0) + 1,
            all: (run.steps || []).length,
          })
        : t('dc.full_going', 'The full new-drive check runs: step {n} of {all}.', {
            n: (run.step || 0) + 1,
            all: (run.steps || []).length,
          });
    out.push(
      el('p', { className: 'dh-hint', textContent: said }),
      el('div', { className: 'dh-test-buttons' }, fullButton(t('dc.full_open', 'Open')))
    );
  }
  const cert = (drive.certificates || [])[0];
  if (cert) {
    const word = cert.result === 'ready' ? t('dc.full_ready', 'Ready to use') : t('dc.full_return', 'Return it');
    out.push(
      el('p', {
        className: `dc-verdict is-${cert.result === 'ready' ? 'good' : 'bad'}`,
        textContent: t('dc.full_last', 'Full new-drive check {when}: {result}', {
          when: formatDateTime(cert.ended),
          result: word,
        }),
      })
    );
    if (!run)
      out.push(el('div', { className: 'dh-test-buttons' }, fullButton(t('dc.full_cert', 'Show the certificate'))));
  }
  return out;
}

/** `canRun`: whoever may start and stop a check (storage:admin, as the server asks); others see the
 *  check going and the results, without buttons the server would refuse. */
function draw(box, drive, canRun = true) {
  const kids = [
    el('h4', { textContent: t('dc.title', 'Check this new drive') }),
    el('p', {
      className: 'dh-hint',
      textContent: t(
        'dc.hint',
        'For a drive that holds no data yet. Kiboto reads its whole surface, which takes hours, and compares what the drive says about itself before and after. Nothing is written to it. The drive stays awake until the check ends.'
      ),
    }),
  ];
  const run = drive.check;
  if (run) {
    const pct = run.size_bytes ? Math.floor(((run.read_bytes || 0) * 100) / run.size_bytes) : 0;
    const bar = el('progress', { max: 100, value: pct, className: 'dc-bar' });
    bar.setAttribute('aria-label', t('dc.title', 'Check this new drive'));
    const stop = el('button', {
      type: 'button',
      className: 'btn-pill-toggle',
      textContent: t('dc.stop', 'Stop the check'),
    });
    stop.dataset.dcAct = 'stop';
    kids.push(
      bar,
      el('p', { className: 'dh-hint', id: 'dc-progress', textContent: progressSaid(run) }),
      ...(canRun ? [el('div', { className: 'dh-test-buttons' }, stop)] : [])
    );
  } else if (canRun && drive.free && !drive.burn_in) {
    const start = el('button', {
      type: 'button',
      className: 'btn-pill-toggle is-primary',
      textContent: t('dc.start', 'Check this drive'),
    });
    start.dataset.dcAct = 'start';
    kids.push(el('div', { className: 'dh-test-buttons' }, start, fullButton(t('dc.full', 'Full new-drive check'))));
  }
  kids.push(...fullCheckLines(drive));
  if (drive.last) {
    const last = drive.last;
    kids.push(
      el('p', {
        className: `dc-verdict is-${last.state === 'finished' ? last.verdict : 'unfinished'}`,
        textContent: verdictSaid(last),
      }),
      el('p', {
        className: 'dh-hint',
        textContent: `${t('dc.last', 'Last check {when}', { when: formatDateTime(last.ended || last.started) })}: ${factsSaid(last)}`,
      })
    );
  }
  box.replaceChildren(...kids);
  box.hidden = false;
}

/**
 * Draws the section for this drive: shown when the drive may be checked (and `canRun`: the person
 * may start a check, storage:admin), is being checked, or has a result. Returns true when it is shown.
 */
export async function mountDriveCheck(box, dev, { canRun = true } = {}) {
  stopLooking();
  if (!box || !dev) return false;
  /** @type {any} */
  let drive = null;
  const load = async () => {
    const view = await api.get('/api/drives/check');
    drive = ((view && view.drives) || []).find((d) => d.dev === dev) || null;
    return drive;
  };
  try {
    await load();
  } catch {
    box.hidden = true;
    return false;
  }
  const offered = canRun && drive?.free; // a free drive only matters to whoever may check it
  if (!drive || !(offered || drive.check || drive.last || drive.burn_in || (drive.certificates || []).length)) {
    box.hidden = true; // a drive in use, never checked: the section is not for it
    return false;
  }
  const again = async () => {
    if (!box.isConnected) return stopLooking();
    try {
      if (await load()) draw(box, drive, canRun);
    } catch {
      return; // the next look tries again
    }
    if (!going()) stopLooking(); // it ended: the result is on the page
  };
  const going = () => Boolean(drive && (drive.check || drive.burn_in?.state === 'running'));
  const watch = () => {
    stopLooking();
    if (going()) _timer = setInterval(again, POLL_MS);
  };
  draw(box, drive, canRun);
  watch();
  if (!box.dataset.bound) {
    box.dataset.bound = '1';
    box.addEventListener('click', async (e) => {
      const act = /** @type {HTMLElement} */ (e.target).dataset?.dcAct;
      if (!act) return;
      if (act === 'full') {
        const { openDriveCheck } = await import('./drive-burn-in.js');
        await openDriveCheck(box.dataset.dev || dev);
        return;
      }
      const path = `/api/drives/${encodeURIComponent(box.dataset.dev || dev)}/check`;
      try {
        if (act === 'start') {
          await api.post(path, {});
          showToast(t('dc.started', 'The check has started. You can close this window; it goes on.'), 'success');
        } else {
          await api.post(`${path}/stop`, {});
          showToast(t('dc.stopping', 'Stopping the check.'), 'success');
        }
      } catch (err) {
        if (err?.error !== 'cancelled')
          showToast(t('dc.failed', "That didn't work: {error}", { error: err?.message || '' }), 'error');
      }
      await again();
      watch();
    });
  }
  box.dataset.dev = dev;
  return true;
}

/** For tests: stop looking. */
export function resetDriveCheckForTesting() {
  stopLooking();
}
