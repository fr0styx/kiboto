# One sign-in for the family's apps

Apps → **For the family** → **One sign-in for the family's apps** gives everyone one way to sign in to the apps on the NAS:
a passkey on their phone, through [Pocket ID](https://pocket-id.org), which Kiboto runs and keeps filled.

## Turning it on

It needs HTTPS in your tailnet first (Settings → Away from home → Use from anywhere → **Turn on
HTTPS**): passkeys only work on
https addresses. Then **Turn on family sign-in** (confirmed):

- Kiboto starts Pocket ID in a container of its own, `kiboto-id` (the distroless image, which runs as a
  normal user with every capability dropped), on port 1411, keeping its data in Kiboto's data folder
  under `pocket-id`.
- Its encryption key and the API key Kiboto uses to talk to it are made once and kept sealed.
- Pocket ID's address is `https://<this NAS>.<tailnet>.ts.net:11411`, served by remote access.
- Each active Kiboto user gets a Pocket ID account in the group `kiboto-family`; administrators stay
  administrators. Sign-ups from outside are off.

Turning it off stops and removes the container. Its data stays, so turning it on again keeps every
passkey.

## People

Kiboto updates Pocket ID when you turn it on, change a person's account or press **Update people now**.
It adds new users, updates names and e-mail addresses, and turns off the accounts of people you
disable or remove.

Kiboto keeps each Pocket ID account linked to the person who first used it. If you give a new
person a former user’s sign-in name, Kiboto will not give them the former user’s account or passkeys.
Choose a different username for the new person, then press **Update people now**.

Kiboto checks for changes to people and group membership every minute. If Pocket ID cannot apply a
change, Kiboto retries with the latest access list, even after a restart. While the app's access
dialog shows a Pocket ID warning, someone you removed may still be able to sign in through Pocket ID.

Pocket ID has no passwords. **Send a sign-in link** copies a link that signs that person in once
(it works for 24 hours); there they add a passkey on their phone or computer.

## Connecting an app

Kiboto has presets for Immich, Nextcloud, Paperless-ngx, Audiobookshelf and Jellyfin. For an app
running here with its HTTPS address, **Connect** (confirmed) makes it a client in Pocket ID with
the callback addresses the app expects. Administrators and the people who can open or look after
the app can sign in. Older connections that let the whole family in keep that setting.

Kiboto shows you the issuer URL, client ID and client secret and where to enter them in the app.
It shows the secret only once and does not keep it. **New secret** makes a new client if you lose it.
**Disconnect** asks Pocket ID to remove the client. If Pocket ID is unavailable, the old client
may still let people sign in. Kiboto keeps trying to revoke that client, even if you reconnect the
app in the meantime. The app's own sign-in settings stay until you change them there.

## Moving an app to Kiboto's own sign-in

Each connected app has **Move to Kiboto's sign-in**: Kiboto first shows what would change (who sets the
app up, its addresses, who may sign in and whose confirmed e-mail apps are told), then moves it when
you press Move. Pocket ID keeps its client for the app, so **Move back to Pocket ID** returns it. See
[SSO.md](SSO.md#moving-an-app-from-pocket-id-to-kibotos-sign-in-sso-5-as-built).
