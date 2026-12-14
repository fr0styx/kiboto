# ADR 0026: Phones sync calendars with Kiboto itself (CalDAV)

- **Status:** Accepted. Step 1 built (14 Dec 2026): phone passwords and the household switch.
  Step 2 built (14 Dec 2026): the read-only CalDAV server at `/dav/`. Step 4 built (14 Dec 2026):
  phones make, change and delete events and tasks (`PUT`, `DELETE`). Step 5 built (14 Dec 2026):
  the iPhone set-up file and the one copy of the office suite's family calendar. Invitations are a
  later step. A phone's own colour and order of a calendar (`PROPPATCH`) built 14 Dec 2026.
- **Date:** 2026-12-14
- **Decides:** how a phone's own calendar app reads (and later changes) the calendars, events and
  tasks of Kiboto's Calendar, who sees what, and how a phone signs in

## Problem

Calendar keeps each person's calendars, the household's shared ones and the Family calendar
(`backend/services/calendar_store.py`). People want them in their phone's own calendar app, with
the phone's own alerts. Every phone and computer calendar speaks CalDAV (RFC 4791); none speaks
Kiboto's API.

## Options

| | What it is | For | Against |
| --- | --- | --- | --- |
| **A. Kiboto serves CalDAV itself** | `/dav/` on the web port reads and writes `calendar_store` | One store, the same rules as the Calendar window; no new dependency | Kiboto writes its own CalDAV code |
| B. A CalDAV server app (Radicale) | Kiboto syncs its store with the app | Mature server | Two copies of every event; the app has its own accounts and rules |
| C. Office suite calendar | Its family calendar, as before | Exists | Not Kiboto's calendars; the old iPhone profile sent the password without encryption |

**Chosen: A** (owner, 8 Dec 2026). iCalendar is Kiboto's own code (`backend/services/ical*.py`,
step 0), repeats too (`ical_rrule.py`, no python-dateutil).

## Design

- **Store.** `calendar_store` is the only store. Each calendar a person may read is one CalDAV
  calendar; each event (with its repeat, the dates taken out and the dates changed on their own as
  `RECURRENCE-ID` copies) and each task (`VTODO`) is one object `<id>.ics`. Day notes and outside
  links (feeds) are not synced; events of calendars the person is not in, where they are only
  invited, come with invitations (a later step).
- **Paths.** `/.well-known/caldav` → `/dav/`. `/dav/principals/<account id>/` (the person),
  `/dav/calendars/<account id>/` (their calendar home), `/dav/calendars/<account id>/<calendar
  id>/` (a calendar), `…/<item id>.ics` (an event or a task). Another person's paths answer 404.
- **Signing in: phone passwords only.** A phone signs in with HTTP Basic: the account's user
  name and a phone password. A phone password is a row of the API-token table with the one scope
  `calendar:dav`, made by the person in Calendar › Settings › Your phones and computers, shown
  once, listed with when and from which address it was last used, and removable. Its form
  (`abcd-efgh-ijkm-npqr`, 16 letters, about 73 bits) is not an API token's (`zat_…`), so it opens
  nothing but `/dav/`, and the account password never opens `/dav/`. Wrong phone passwords count
  per address (10 in 10 minutes, then 429) and never lock the account. Sign-in hours do not stop
  sync (owner, decision 7); a disabled account, a guest or a removed password does. A phone
  password unused for a year ends; one in use renews itself, as API tokens do. A new account
  password (the person's own change, an administrator's reset, the console's recovery) removes all
  of the person's phone passwords, so their phones ask again; making and removing one are both in the
  security log.
- **Who sees what.** Exactly what the Calendar window shows (`calendar_store.readable`): their
  own calendars, Family, and the shared calendars they are in. Kids look at shared calendars only;
  guests have no calendar and no phone password; administrators never see others' own calendars.
- **Where from.** The household switch "Let phones sync calendars" is off by default; while it is
  off every `/dav/` address answers 404. HTTPS only. Only the home network (the firewall's home
  ranges) and Tailscale (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`) are answered. An address in those
  ranges counts only when it came in through a mesh VPN: the way back is Tailscale's or NetBird's
  own port (`tailscale*`, `wt*`, as the firewall treats them), or, on Kiboto Companion, where
  requests arrive through Docker's bridge, the host itself has an up `tailscale*` port on that range
  (read from the host's /proc and /sys). The same ranges reached any other way are providers'
  shared addresses and count as outside. Any other address,
  and anything through Funnel, Cloudflare or a proxy that is not a trusted one, gets 403 (owner,
  decision 6: no internet switch).
- **ETag, CTag, sync-token.** An object's ETag is a hash of its iCalendar text. Every change made
  through `calendar_store.transact` is compared with the store before it, and each event or task
  that changed, moved or went is written to a short journal (`sync` in the store: a number that
  goes up, the last 4000 changes). A calendar's `getctag` is the number of its last change; its
  `sync-token` the journal's number, so `sync-collection` (RFC 6578) answers what changed and went
  since. A token older than the journal answers 403 `valid-sync-token` and the phone reads the
  calendar again from the start.
- **Changes (step 4).** The rule for two changes of the same event: the newest change Kiboto
  received wins. A phone's write carries `If-Match` with the ETag it read; when the event changed in
  between, the write is refused (412) and the phone reads it again; `If-None-Match: *` only makes a
  new one. `PUT` of one event or task (`services/caldav_write.py`, read by
  `services/ical_store_in.py`) goes into a calendar the person may change in the window: their own,
  Family and the shared calendars they are in, but a kid only looks at Family and shared ones (403
  `need-privileges`); `current-user-privilege-set` says `write` where writing is allowed. The object's
  name is the item's id; the phone's UID is kept and written back. An event keeps its times (in the
  household's zone), repeat, dates taken out, dates changed on their own (`RECURRENCE-ID` copies,
  a `CANCELLED` one is a date taken out) and alerts as reminders, so what Kiboto wrote comes back
  unchanged; attendees, attachments and other properties are not kept, and the `PUT` then gives no
  ETag, so the phone reads what Kiboto kept. Refused (403 with the CalDAV precondition): not
  iCalendar, other components, several UIDs or kinds in one object, extra dates (`RDATE`,
  `EXRULE`), a repeat Kiboto does not work out, a repeating task, a UID already in the calendar, an
  attachment over 1 MB; a body over 1 MB answers 413. `DELETE` moves the item to Recently deleted
  (30 days, put back from Calendar's Settings). A `PUT` of an item's name into another calendar of
  the person's, with the same UID, moves it there. `MKCALENDAR`, `MOVE` and `COPY` still answer
  403; `PROPPATCH` sets only a calendar's colour and order (below). The Calendar window reads the week again every 20 seconds while it is open and
  phones sync, so a phone's change shows without a reload.
- **A calendar's colour and order, each person's own.** A phone recolours or moves a calendar with
  `PROPPATCH` of Apple's `calendar-color` and `calendar-order` (`set` or `remove`), on a calendar
  the person may change: their own, and Family and the shared calendars they are in unless they are
  a kid. Both are kept for that person alone (`looks` in the store, `services/calendar_looks.py`),
  never on the calendar, so nobody else's phone or window changes; a calendar with none answers its
  Kiboto colour and its place in Kiboto's list. Colours are kept as `#RRGGBBAA`. The request is kept
  whole or not at all (RFC 4918 §9.2): any other property is refused (403
  `cannot-modify-protected-property`, but the calendar's name sent back unchanged passes), a value
  that is not a colour or a whole number answers 409, and the rest then 424. A kid on Family or a
  shared calendar, and anyone on Invitations, gets 403 `need-privileges` for each property inside
  the multistatus; `PROPPATCH` of anything but a calendar answers 403. The Calendar window has a
  colour per calendar, not per person: on the person's own calendars a phone's colour also picks
  the nearest of the window's seven, and choosing another there gives the phones the window's
  again; on shared calendars the window keeps the administrator's colour. The window has no order
  of its own.
- **The iPhone set-up file (step 5).** Calendar › Settings › Your phones and computers gives a
  configuration profile (`GET /api/calendar/phones/profile`, `services/calendar_profile.py`): one
  CalDAV account at this server's address as the browser reached it, HTTPS on, the person's user
  name and `/dav/`. It holds no password (owner, decision 15): installing it, the iPhone asks for a
  phone password once. It is made only over HTTPS, from home or Tailscale and while phones may sync
  (409 otherwise), so it never points a phone at plain HTTP. It is not signed (iOS says so) and it
  carries no certificate: a phone that does not trust this server's certificate yet trusts it as
  Settings › HTTPS explains ("Trust this NAS on your devices").
- **The office suite's family calendar, copied once (step 5).** Where the office suite app is
  installed, an administrator copies its family calendar into Family from Calendar's Household
  settings (owner, decision 13; `POST /api/calendar/office-copy`, `services/calendar_office_copy.py`).
  Kiboto reads it only through the read-only path the household already set up: the office suite's
  own subscription link (`family_dav.family_calendar_url`), which the administrator added as a link
  in Calendar; no password is asked for or kept, and there is no live link afterwards. Each event
  (with its changed dates) and task is read as a phone's `PUT` is, so what Kiboto cannot keep is
  counted and left out. Safe to run twice: an event or task whose UID is in Family, or in its
  Recently deleted, stays as it is. At most 5000 new items per copy.
- **The old family-calendar profile.** The office suite's own iPhone profile (NFEAT-7) asks for
  HTTPS too (`CalDAVUseSSL`/`CardDAVUseSSL` true, its encrypted address only, since caldav0); it stays
  for the office suite's calendar and contacts beside Kiboto's own set-up file.
- **Alerts.** Reminders go to phones as `VALARM`s; Kiboto itself notifies only those who chose
  "Also notify me from Kiboto" (decision 8).
- **Invitations (step 8; `services/calendar_invites.py`, `services/calendar_imip.py`).** People at
  home are invited by account: the event shows in their Calendar at once, faded and marked
  "Invited" until they say yes, and they answer Yes / Maybe / No; No takes it out of their own views
  (search still finds it, so they can change their mind); the organizer, the person who made the
  event, sees each answer. Kids are invited and answer but invite nobody; guests have no calendar
  and are never invited. An invitation is a Calendar notification kind (`calendar_invite`): the bell,
  phone push and the person's own routes, by their Notification settings, kids included. People
  outside the household are invited by e-mail address: Kiboto sends each an iMIP message (RFC 6047)
  through its own outgoing mail (Settings › Notifications), written with Python's own `email` and
  `smtplib`: a short text, and the event as `METHOD:REQUEST` both inline and as `invite.ics`, with
  Reply-To the organizer's account e-mail. Only an adult organizer invites by e-mail, only while
  outgoing mail is set up and they have an account e-mail, at most 50 addresses an event; Kiboto
  tracks no answer from them (the editor shows "Invited by e-mail" and whether the message went).
  Each message names only the organizer and that one person, and carries no reminders. A change of
  what the event says sends them an update (`REQUEST`, `SEQUENCE` one higher); taking someone off
  the list, deleting the event or a date of it sends `CANCEL` (or an update with the date taken
  out). Each batch of sends writes one security-log line (`calendar.invite_mail`, shown in Activity)
  with counts only. The sends run after the save, in the background. Deleting a whole calendar,
  restoring an event from Recently deleted and the end of a 30-day wait send no e-mail.
- **Invitations on phones (RFC 6638, as far as iPhone and DAVx5 need it).** Kiboto schedules
  itself: `OPTIONS` says `calendar-auto-schedule`, and the principal answers
  `calendar-user-address-set` (the person's address at home `mailto:p-<account id>@kiboto.home.arpa`
  first, RFC 8375's home-network name, then their account e-mail if any, then the principal),
  `calendar-user-type` `INDIVIDUAL`, `schedule-inbox-URL` and `schedule-outbox-URL`. The inbox is
  always empty (invitations arrive straight in a calendar); a free-busy question `POST`ed to the
  outbox gets "5.3 not supported" for everyone asked. Each event carries its `ORGANIZER` and
  `ATTENDEE`s (people at home by their address at home with their `PARTSTAT`, people outside by
  e-mail with `NEEDS-ACTION`). A phone that writes an event with `ATTENDEE`s is its person inviting
  them, by the same rules as the window (a kid's is refused with `403 need-privileges`); an event
  without any `ATTENDEE` leaves the people invited as they were. An event someone is invited to in a
  calendar they do not read shows on their phone in a calendar of its own, **Invitations**
  (`/dav/calendars/<id>/invited/`, listed while it holds something). There, and in a calendar they
  may only look at (a kid's Family), writing the event back is their answer: only their own
  `PARTSTAT` is taken, and deleting it says no. What phones show: iOS shows the people with their
  answers, an organizer's phone can add and remove people (each change goes through Kiboto), and
  an invitee's iPhone shows Accept / Maybe / Decline on events where it finds its own address;
  DAVx5 hands the event to the phone's calendar app, which shows the attendees and, in most apps,
  the person's own answer. Neither shows the "Invited by e-mail" status.

## Limits

- A request body is at most 1 MB; `Depth` is 0 or 1 (`infinity` answers 403); a
  `calendar-multiget` names at most 500 objects.
- XML is read with Python's own expat parser with document types and entities refused (no new
  dependency); at most 32 levels and 5000 elements.
- The text of events and tasks is never written to the log.
- At most 20 000 events and tasks each (counted by who made them): past it a phone's new item gets
  507 with `DAV:quota-not-exceeded` and a sentence, and the Calendar window refuses with the same
  reason. Changing and deleting are never refused.

## Consequences

- A phone password is a second way into a person's calendars: it is listed with the person's other
  ways in ("This wasn't me") and removed with the account.
- An iPhone has to trust Kiboto's own certificate when Kiboto serves its own (not a Let's Encrypt
  or Tailscale one). The set-up file does not carry it: putting the certificate authority in the
  file, so one install does both, was left out by the owner's choice (14 Dec).
