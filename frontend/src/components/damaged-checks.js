import { t } from '../i18n.js';

/** A missing path or an unfinished scrub never confirms a clean pool. */
export function checkWarning(data) {
  const checks = data?.checks || [];
  const unknown = checks.filter((c) => c.unlocated).map((c) => c.pool);
  if (unknown.length)
    return t(
      'dmf.unlocated',
      'The check found errors in {pools}. The list of affected files may be incomplete. Check your backups before making changes.',
      { pools: unknown.join(', ') }
    );
  const unfinished = checks
    .filter((c) => ['running', 'paused', 'canceled', 'cancelled', 'interrupted', 'aborted', 'failed'].includes(c.state))
    .map((c) => c.pool);
  if (unfinished.length)
    return t('dmf.incomplete', 'The check hasn’t finished for {pools}.', { pools: unfinished.join(', ') });
  if ((data?.items || []).some((i) => !i.handled)) return '';
  if (data?.asleep) return t('dmf.asleep', 'Some drives are asleep. Their files show here once the drives are awake.');
  if (data?.handled) return t('dmf.all_handled', 'All listed files are marked as handled.');
  return '';
}
