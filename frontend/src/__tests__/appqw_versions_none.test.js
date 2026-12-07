/**
 * "No earlier versions" pointed everyone to Backup → Get something back, which adults and kids
 * cannot open (#/backup needs backup:read or backup:manage). They are told to ask an administrator
 * instead; people who can open Backup keep the pointer.
 */
import { describe, it, expect, afterEach } from 'vitest';
import { versionsHtml } from '../components/file-versions.js';
import { KibotoEventBus } from '../event-bus.js';

const signIn = (user) => KibotoEventBus.emit('session:user', user);

describe('no earlier versions of a file', () => {
  afterEach(() => signIn(null));

  it('points people who can open Backup to Get something back', () => {
    signIn({ role_id: 'backup_operator', scopes: ['backup:*', 'shares:read'] });
    expect(versionsHtml('letter.txt', [])).toContain('Backup → Get something back');
    signIn({ role_id: 'superadmin', scopes: ['*'] });
    expect(versionsHtml('letter.txt', [])).toContain('Backup → Get something back');
  });

  it('tells adults and kids, who cannot open Backup, to ask an administrator', () => {
    for (const user of [
      { role_id: 'share_user', scopes: ['shares:read', 'shares:user_write', 'system:view'] },
      { role_id: 'kid', scopes: ['shares:read', 'shares:user_write'] },
    ]) {
      signIn(user);
      const html = versionsHtml('letter.txt', []);
      expect(html, user.role_id).not.toContain('Backup');
      expect(html, user.role_id).toContain('ask an administrator');
      expect(html, user.role_id).toContain('letter.txt');
    }
  });
});
