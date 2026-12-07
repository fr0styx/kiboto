// The hardware drawer reads the fans, light bar, front screen and copy button only for an account
// that may (kidview): tests of those controls sign in the owner first.
import { KibotoEventBus } from '../../event-bus.js';
import '../../route-access.js'; // keeps the signed-in account

export const OWNER = { username: 'sam', role: 'admin', scopes: ['*'] };

/** The page now has a signed-in account (session.js says so with this event). */
export function signIn(user = OWNER) {
  KibotoEventBus.emit('session:user', user);
}
