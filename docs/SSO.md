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
  setup) shows **Set up again**. Removing the app removes its client too (and gives its own web name
  back); a client left from an app removed earlier can be removed with Disconnect.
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
- **E-mail.** Apps that refuse a sign-in without an address (Grafana, Open WebUI, Mealie,
  Paperless-ngx, Gitea and Forgejo) are told a `<id>@users.<nas>.home.arpa` placeholder when the person
  has no address an administrator entered or they confirmed (never marked verified).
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

## Moving an app from Pocket ID to Kiboto's sign-in (sso-5 as built)

Pocket ID (Apps → For the family → One sign-in for the family's apps) stays. An administrator can
move each app connected to it to Kiboto's own sign-in, one app at a time; nothing moves by itself,
and nothing changes on an upgrade (`backend/services/sso_move.py`).

- **Look first.** **Move to Kiboto's sign-in** beside a connected app shows what would change and
  changes nothing: whether Kiboto writes the app's sign-in settings itself (an App Center app it can
  set up, as on its Who can open it sheet; Immich and Audiobookshelf only when Kiboto made their
  administrator) or the administrator pastes them; the issuer; the return addresses (for an app set
  up by hand, the same ones it had at Pocket ID); who may sign in afterwards (administrators and the
  people the app is shared with, where Pocket ID may have let in the whole family); and for each
  person whether apps are told a confirmed e-mail address.
- **Accounts.** They carry over only by a confirmed address (entered by an administrator or confirmed
  with a code): Kiboto never turns on linking by e-mail or name in an app. An app that does not match
  accounts by e-mail gives people without one a new account.
- **Move.** The move goes ahead only as the look showed it (the look's fingerprint is sent back;
  anything changed since answers 409 "look again"). An app set up by hand gets a client of its own
  (its secret is in that answer only, kept as a fingerprint); Immich's client also gets its placeholder
  address and role claim. Pocket ID's client is left in place.
- **Move back** removes Kiboto's client and ends every sign-in it gave; an app Kiboto set up gets its
  own sign-in settings back as they were (Pocket ID's). It needs Pocket ID's client, which stays until
  an administrator removes it there with Disconnect.
- Administrators only (`system:config`); each move and move back is in the security log, without a
  secret. Routes: `GET`/`POST /api/family-signin/apps/{app}/move`, `POST .../move-back`.

## Header sign-in for apps with no sign-in of their own (sso-7 as built)

Some apps have no sign-in at all, or only trust a proxy in front of them to say who came in. For
those, Kiboto's gate (`backend/services/app_gate.py`, the same one behind "Only through Kiboto's
sign-in", ADR 0010) can tell the app who signed in. Off for every app; nothing changes on an upgrade.

- **Turning it on.** On the app's **Who can open it** sheet an administrator turns on **Tell <app>
  who signed in**, under **Only through Kiboto's sign-in**. It can't be on without that switch (the
  API answers `headers_need_gate`), and turning that switch off turns it off. Who may enter is the
  app's **Who can open it** list. Each change is in Activity (`app_access.share`, "header sign-in
  on/off").
- **What the app is told.** Every request and WebSocket the gate passes on carries `Remote-User`
  (the Kiboto user name), `Remote-Name` (the display name), `Remote-Email` (only an address an
  administrator typed or the person confirmed with a code) and `Remote-Groups` (`kiboto-admins` for
  Kiboto administrators only, else `kiboto-adults`, `kiboto-kids` or `kiboto-guests`). Values are
  UTF-8, at most 256 bytes, without control characters. Point the app's "trusted header" or
  "remote user" setting at `Remote-User` and its trusted proxy at `127.0.0.1` (the gate connects from
  there).
- **Spoofing.** The gate drops every header a visitor sends that claims an identity, whatever the
  app: `Remote-*`, `X-Remote-*`, `X-Forwarded-*`, `X-Auth-Request-*`, `X-Authenticated-*`,
  `X-Webauth-*`, `X-User*`, `X-Email`, `X-Groups`, `X-Preferred-Username`, `X-Proxy-User`, the
  identity headers of other well-known proxies, and the same names spelt with underscores (many
  servers read `Remote_User` as `REMOTE_USER`). It does this with header sign-in off too.
- **Where Kiboto can't close the way around it.** The firewall closes the app's published ports and
  its own addresses to the network (home, tailnet, outside). It can't close them to the machine
  itself: other containers on the app's Docker networks, apps on the host's network and anything on
  loopback still reach the app directly and could send their own `Remote-User`. The sheet says so
  under the switch. Header
  sign-in is not offered without Kiboto's firewall (Kiboto OS), or when Kiboto does not run on the
  host's network; with the firewall turned off later the sheet shows an error that anyone at home can
  claim to be someone.
- **"Continue as".** At an address of the app that Kiboto knows (its home address and `.local`
  names at the app's port, its tailnet address, its own name) a visitor without a session is sent to
  Kiboto's sign-in for apps, the same "Continue as" page apps with OpenID Connect use, while Sign in to
  apps with Kiboto is on and has an HTTPS address. The gate is a client of that provider (kept out of
  the Sign in to apps list; New secret and Disconnect answer `gate_client`): confidential (nobody keeps its secret),
  PKCE always, its return addresses `<app address>/.kiboto/back` exactly. The way back
  is taken only by the browser that started (a `kiboto_gate_flow_<port>` cookie at `/.kiboto` holds
  the state), only once, within ten minutes, at the same address, and goes on only to a path of that
  address. Through a public link (Funnel), at an address Kiboto does not know, or with the provider
  off, the gate shows its own password page as before.
- **Sessions.** The gate's cookie is the app address's own (no `Domain`, `HttpOnly`, `SameSite=Lax`,
  `Secure` over HTTPS) and never reaches the app. Kiboto's own cookies and API stay out of reach: the
  gate holds no Kiboto session to lend, and `/.kiboto/…` paths are the gate's own. A sign-in through
  "Continue as" lives as long as its refresh chain at the provider: it is checked every 30 seconds and
  ends with Sign out everywhere, a new password, an account turned off, the app no longer shared with
  the person, Sign out on the gate, or header sign-in turned off (its client goes with it). Signing
  out of Kiboto (Sign out, "Not you?", or that device signed out from the devices list) ends the
  header sign-ins made with that Kiboto session too; the person's sign-ins from other devices stay. On an
  address shared by several apps (an IP address and a port each) the browser sends each gate's cookie
  to the other ports of that address too; it opens nothing there, and the app's own name avoids it.

## Conformance

Kiboto's provider is built to pass the OpenID Foundation's Basic OP and Config OP plans for the
authorization code flow. Changes made for them: the authorization request is also taken as a form
POST, a nonce is optional in the code flow, a missing `response_type` is `invalid_request`, and
`prompt=consent` or `select_account` shows the Continue page even with Skip it for adults on (sso-5).
Running the suite found one more (sso-6): with `prompt=login`, or a small `max_age`, the page asked
for a fresh sign-in again after every sign-in. A sign-in made after the app asked, on the way back
through Kiboto's sign-in screen, now counts as the fresh one; a session older than the request still
has to sign in again. `tests/test_sso5_conformance.py` checks each of these, and what the suite checks
in discovery and the keys, on every change.

### Results (22 December 2026, suite release 5.3.6)

Run on a test machine with a `.local` issuer and Kiboto's certificate authority, two apps added by
hand and Skip it for adults on, each test in a new browser with no Kiboto session (so it signs in
first). Basic OP plan (`oidcc-basic-certification-test-plan`, discovery, static client): no failures.

| Result | Tests |
| ------ | ----- |
| Passed (21) | `oidcc-server`, `oidcc-server-client-secret-post`, `oidcc-userinfo-get`, `oidcc-userinfo-post-header`, `oidcc-userinfo-post-body`, `oidcc-ensure-request-without-nonce-succeeds-for-code-flow`, `oidcc-display-page`, `oidcc-display-popup`, `oidcc-prompt-none-not-logged-in`, `oidcc-prompt-none-logged-in`, `oidcc-max-age-10000`, `oidcc-ensure-request-with-unknown-parameter-succeeds`, `oidcc-id-token-hint`, `oidcc-login-hint`, `oidcc-ui-locales`, `oidcc-claims-locales`, `oidcc-codereuse`, `oidcc-codereuse-30seconds`, `oidcc-ensure-post-request-succeeds`, `oidcc-refresh-token`, `oidcc-ensure-request-with-valid-pkce-succeeds` |
| Review (5): the suite asks a person to look at a picture | `oidcc-prompt-login` and `oidcc-max-age-1` (Kiboto asked for a second sign-in, and the new ID token's `auth_time` is later); `oidcc-ensure-registered-redirect-uri` and `oidcc-ensure-request-object-with-redirect-uri` (an error page, no redirect to the unknown address); `oidcc-response-type-missing` (`invalid_request` sent back to the app, so no picture was needed) |
| Warning (5): what Kiboto leaves out on purpose | `oidcc-scope-profile`: userinfo has `name` and `preferred_username` but none of the other profile claims (given and family name, picture, birthdate and so on), which Kiboto does not keep. `oidcc-scope-email` and `oidcc-alternate-happy-flow`: no `email` for a person whose address no administrator entered and who did not confirm it with a code; with a confirmed address both say only that `email` is also in the ID token, which Kiboto keeps for apps that read only the ID token. `oidcc-ensure-request-with-acr-values-succeeds`: `acr_values` is not honoured (`acr` says one or two steps, `kiboto:1fa` or `kiboto:2fa`). `oidcc-claims-essential`: the `claims` parameter is not supported |
| Skipped (4): not offered, and not in discovery | `oidcc-scope-address`, `oidcc-scope-phone`, `oidcc-scope-all` (no address or phone scopes); `oidcc-unsigned-request-object-supported-correctly-or-rejected-as-unsupported` (request objects answer `request_not_supported`) |

Config OP plan (`oidcc-config-certification-test-plan`): `oidcc-discovery-endpoint-verification`
passed with no warnings. The implicit, hybrid, form-post and dynamic registration plans do not apply:
discovery offers only `response_type` `code`, `response_mode` `query`, no `registration_endpoint`,
`request_parameter_supported`, `request_uri_parameter_supported` and `claims_parameter_supported`
false, and no `acr_values_supported`.

### Running the suite

On a test machine with Docker (never a household's own box):

1. Start the suite from the OpenID Foundation's own published images of a release
   (`registry.gitlab.com/openid/conformance-suite:<release>` and `.../conformance-suite/nginx:<release>`,
   with `mongo:6.0.13`), or build it from source (https://gitlab.com/openid/conformance-suite:
   `MAVEN_CACHE=./m2 docker compose -f builder-compose.yml run builder`, then `docker compose up -d`).
   With the published server image, set `BASE_URL=https://localhost.emobix.co.uk:8443`,
   `JAVA_EXTRA_ARGS=-Dfintechlabs.devmode=true` and placeholder values for its four `OIDC_*` sign-in
   settings, put it on one network with the database (name `mongodb`) and the nginx image (name `server`
   for the suite), and publish nginx's port 8443. It answers at `https://localhost.emobix.co.uk:8443`
   (a name for 127.0.0.1). The suite's server must reach Kiboto by the issuer's name (for a `.local`
   issuer, a host entry pointing at the machine).
2. On the Kiboto under test, turn on Sign in to apps with an issuer the suite's server reaches: the
   Tailscale or home HTTPS address, or `<nas>.local`. Turn on **Skip it for adults**: the suite's
   `prompt=none` tests expect an answer without a page.
3. Add two apps by hand (Settings → Security → Keys for apps and scripts → Sign in to apps), each with
   the return address `https://localhost.emobix.co.uk:8443/test/a/kiboto/callback`, and keep their
   client IDs and secrets for the next step only.
4. In the suite, make an *OpenID Connect Core: Basic Certification Profile* plan (server metadata
   *discovery*, client registration *static_client*) with this configuration, then a *Config
   Certification Profile* plan with the same one (`client_secret_post` may name the first app again:
   Kiboto takes either way of sending the secret):

   ```json
   {
     "alias": "kiboto",
     "server": { "discoveryUrl": "https://<issuer>/.well-known/openid-configuration" },
     "client": { "client_id": "<first app>", "client_secret": "<its secret>" },
     "client_secret_post": { "client_id": "<first app>", "client_secret": "<its secret>" },
     "client2": { "client_id": "<second app>", "client_secret": "<its secret>" }
   }
   ```

5. Run each test. When it waits for a browser, open the address it shows in a browser at home or in
   the tailnet that is not signed in to Kiboto (`oidcc-prompt-none-not-logged-in` expects no session),
   sign in as an administrator when Kiboto asks, and press Continue (and Sign in again for
   `prompt=login` and `max_age`). Where a test asks for a picture of Kiboto's page, upload one.
6. Expected: the results above.
7. Disconnect the two apps afterwards, and turn Sign in to apps off again if it was off.
