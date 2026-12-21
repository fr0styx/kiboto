# Single sign-on with OpenID Connect

Kiboto can let people sign in through an OpenID Connect provider such as Authentik,
Keycloak, Authelia, Zitadel, Microsoft Entra ID or Google. Local accounts keep
working alongside it.

## Set up the provider

Create an application (Authentik: *Applications → Providers → OAuth2/OpenID*; Keycloak:
*Clients → Create client*, client authentication on) with:

- **Redirect URI:** shown in Kiboto under **Settings → Security → Company sign-in**, for example
  `https://nas.example.com/api/auth/oidc/callback`. If you reach Kiboto through a
  reverse proxy, also fill in **Public URL** so the two match.
- **Scopes:** `openid profile email`, plus `groups` (Authentik) or a *groups* mapper
  (Keycloak: *Client scopes → Add mapper → Group Membership*, token claim name
  `groups`, full group path off).
- A confidential client: note the **client ID** and **client secret**.

The issuer URL is the provider's base address for this application:

| Provider | Issuer |
| -------- | ------ |
| Authentik | `https://auth.example.com/application/o/<app-slug>` |
| Keycloak | `https://sso.example.com/realms/<realm>` |
| Authelia | `https://auth.example.com` |

## Set up Kiboto

Under **Settings → Security → Company sign-in**, fill in the issuer, client ID and secret, the
button label and the admin groups, and turn on **Show the single sign-on button**.
The login screen then shows **Sign in with <label>**.

## Accounts and roles

- The first sign-in creates a Kiboto account named after `preferred_username`. If that
  name is taken by a local account, the new one gets `-sso` appended: a provider login
  never takes over a local account.
- To link existing local accounts instead, turn on `link_by_verified_email` in
  `data/oidc.json`. Then a provider login with a verified email that matches exactly one
  local account signs in as that account.
- Members of an **admin group** become administrators. `role_map` in `data/oidc.json` maps
  other groups to roles (for example `{"family": "share_user"}`); everyone else gets
  `default_role`. Roles are re-applied at every sign-in unless `sync_roles` is off.
- The provider is responsible for multi-factor authentication for these logins.

## Security notes

- The provider must be an `https://` address (since 1.12; one on this machine, such as
  `http://127.0.0.1`, is the exception). The ID token is checked for issuer, audience,
  expiry and nonce, and the code exchange uses PKCE.
- A sign-in finishes only in the browser that started it (a cookie carries its state), so
  a sign-in link sent to someone else can't sign them in to your account.
- The client secret is stored in `data/oidc.json` (readable by root only) and never sent
  back to the browser.

## LDAP and Active Directory

Under **Settings → Security → Company sign-in → LDAP / Active Directory**, enter the server (`ldaps://dc.home.lan`, or
`ldap://` with **StartTLS**; since 1.12 plain `ldap://` without StartTLS is refused, so no
password crosses the network in the clear), the base DN, and a read-only service account that can look
users up. People then sign in on the normal login screen with their directory name and
password.

- The default user filter matches `sAMAccountName`, `uid`, `userPrincipalName` or `mail`;
  for OpenLDAP or FreeIPA you can narrow it, for example
  `(&(objectClass=inetOrgPerson)(uid={username}))`.
- Groups come from `memberOf`, or, where the directory doesn't provide it (OpenLDAP,
  Synology), from groups that list the user as `member`, `uniqueMember` or `memberUid`.
  Admin groups and `role_map` work as for OpenID Connect, by group name or full DN.
- A local Kiboto account with the same name keeps signing in with its local password.
- Kiboto never stores the directory password, and refuses empty passwords (which many
  servers would treat as an anonymous login).
- **Test connection** checks the service account.

## Immich

The one-click Immich app installs the whole stack: the server, machine learning, Valkey
and Postgres on a private network, with a generated database password (kept in
`appdata/immich/.kiboto-secrets.json`).

To sign in to Immich with the same provider, open **Settings → Security → Company sign-in** and click
**Use this sign-in for Immich** right after installing it. Kiboto then, through Immich's
API:

1. creates Immich's first admin with your Kiboto email and a generated password (kept in
   the same secrets file; you can sign in with your provider instead);
2. turns on OAuth in Immich with Kiboto's issuer and client, with auto-register on, so
   family members get an Immich account on first sign-in. Other Immich settings stay as
   they are and remain editable in Immich.

At the provider, add Immich's redirect URIs to the Kiboto client (or use a separate
client and pass its ID and secret): `app.immich:///oauth-callback`,
`http://<nas-address>:2283/auth/login` and `http://<nas-address>:2283/user-settings`.

If Immich already has an admin that Kiboto didn't create, turn OAuth on by hand under
**Administration → Settings → Authentication → OAuth** with the same issuer, client and
scope `openid email profile`.

## Sign in with Kiboto for App Center apps (sso-3 as built)

Kiboto's own provider (Settings → Security → Keys for apps and scripts → Sign in to apps with
Kiboto) can set up some App Center apps by itself. Nothing changes for apps installed before:
they are only changed when an administrator turns it on for them.

- **Which apps.** A built-in catalog entry carries an `sso` block (`backend/services/catalog_sso.py`,
  checked by `app_sso.problems`): Grafana, Open WebUI, Mealie, Paperless-ngx, Nextcloud
  (linuxserver), Gitea and Forgejo. Each block says how the app is set up (`env`, or commands run
  inside the app's own container after it starts, `after_start`), its redirect addresses as
  `{base}/...` templates, the settings that keep linking by e-mail or name off, and the day its
  settings were checked against the app's own source (`verified`).
- **The install.** While the provider is on and has an issuer, an administrator's install sheet shows
  **Sign in with Kiboto**, ticked. Kept ticked, Kiboto makes a confidential client for the app (its
  secret goes into `appdata/<app>/.kiboto-secrets.json` and reaches the app through its
  environment or a command's own environment, never a command line), fills the `{{sso:*}}`
  placeholders and installs. The app's own administrator sign-in stays. An install that fails gives
  its client back. Older pages and API callers that leave `sso` out install as before.
- **An installed app.** Its **Who can open it** sheet has a Sign in with Kiboto section for
  administrators: **Turn on** restarts it with the settings added (the values it had are kept), **Turn
  off** restarts it with its settings exactly as they were and removes the client, so the app's
  sessions and tokens from Kiboto end. A step that could not finish yet (Nextcloud before its own web
  setup) shows **Set up again**.
- **Addresses.** Redirect addresses are worked out from the addresses Kiboto knows for the app: the
  one in the browser at install, the NAS's address, its `.local` names, the app's own name and its
  Tailscale address. When a sign-in comes back to one not on the list, Kiboto works them out again
  once (at most every 30 seconds per app) and never adds an address it did not work out itself.
- **The way back to Kiboto.** For a home or `.local` issuer the container gets an `extra_hosts`
  entry pointing the issuer's name at the host. For the `.local` issuer it also gets Kiboto's
  certificate authority, read only at `/kiboto-sso` (`ca.pem`, and `ca-bundle.pem` with the usual
  public ones for apps that replace their trust list), named by the app's own setting.
- **Who is who.** Only Kiboto administrators get the app's administrator role (group
  `kiboto-admins`). Gitea and Forgejo put kids in a restricted group. Grafana makes everyone else a
  Viewer.
- **Per app.** Gitea and Forgejo installed this way skip their setup page (SQLite) and get a
  `kiboto-admin` account with a generated password, shown with the app's credentials; after Turn off,
  Gitea keeps the sign-in settings it copied into `app.ini`, unused. Nextcloud's Kiboto
  administrators join a `kiboto-admins` group, not Nextcloud's own admin group. Paperless-ngx keeps
  its own administrators.
- **Secrets.** Client secrets are kept only as fingerprints by the provider. New secret is refused for
  an app Kiboto set up (turn it off and on instead). Secrets inside JSON settings are hidden in
  container views.

## Immich and Audiobookshelf with Kiboto's sign-in (sso-4 as built)

Immich and Audiobookshelf are set up through their own API (`backend/services/sso_app_api.py`),
not through their environment.

- **Installed with the box ticked.** Once the app answers, Kiboto makes its administrator
  (Immich: `kiboto-admin@app.kiboto.home.arpa`; Audiobookshelf: `kiboto-admin`) with a generated
  password, shown with the app's credentials after the install and kept in its secrets file. It
  then signs in as that administrator, keeps the app's sign-in settings as they were in the same
  file, and writes Kiboto's issuer, client, the "Sign in with Kiboto" button and the role claim.
  Password sign-in stays on.
- **Installed before.** Turn on works only for an app whose administrator Kiboto made. An Immich or
  Audiobookshelf with an administrator of its own is refused ("already has an administrator Kiboto
  did not make") and restarted with its settings as they were; set it up by hand there.
- **Turn off** writes back the sign-in settings the app had. If the app does not answer, its client
  is removed anyway, so nobody can sign in to it with Kiboto any more.
- **Roles.** Each app gets its own claim, whatever the scope:
  - Immich, `immich_role`: administrators `admin`; adults and kids `user`. Guests are refused at
    Kiboto's sign-in page ("not open to accounts like yours"). Immich reads the claim when it makes
    the account.
  - Audiobookshelf, `abs_role` (a list, read from userinfo): administrators `admin`, adults `user`,
    kids and guests `guest`.
- **Linking.** Audiobookshelf's "match existing users by" is set to none. Immich always links a new
  sign-in to an existing account with the same e-mail and has no setting to stop it. Kiboto tells
  it only confirmed addresses or a `<id>@users.<nas>.home.arpa` placeholder, and Immich's own
  administrator has an address no person's can be.
- **Phones.** `app.immich:///oauth-callback` and `audiobookshelf://oauth` are added to the client
  from the catalog only. A client added by hand still accepts only web addresses.
