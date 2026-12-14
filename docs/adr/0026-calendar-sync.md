# ADR 0026: Phones sync calendars with Kiboto itself (CalDAV)

- **Status:** Accepted. Step 1 built (14 Dec 2026): phone passwords and the household switch.
  Step 2 built (14 Dec 2026): the read-only CalDAV server at `/dav/`. Phone writes, the iPhone
  set-up file and invitations are later steps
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
  password unused for a year ends; one in use renews itself, as API tokens do.
- **Who sees what.** Exactly what the Calendar window shows (`calendar_store.readable`): their
  own calendars, Family, and the shared calendars they are in. Kids look at shared calendars only;
  guests have no calendar and no phone password; administrators never see others' own calendars.
- **Where from.** The household switch "Let phones sync calendars" is off by default; while it is
  off every `/dav/` address answers 404. HTTPS only. Only the home network (the firewall's home
  ranges) and Tailscale (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`) are answered; any other address,
  and anything through Funnel, Cloudflare or a proxy that is not a trusted one, gets 403 (owner,
  decision 6: no internet switch).
- **ETag, CTag, sync-token.** An object's ETag is a hash of its iCalendar text. Every change made
  through `calendar_store.transact` is compared with the store before it, and each event or task
  that changed, moved or went is written to a short journal (`sync` in the store: a number that
  goes up, the last 4000 changes). A calendar's `getctag` is the number of its last change; its
  `sync-token` the journal's number, so `sync-collection` (RFC 6578) answers what changed and went
  since. A token older than the journal answers 403 `valid-sync-token` and the phone reads the
  calendar again from the start.
- **Changes (later step).** The rule for two changes of the same event: the newest change Kiboto
  received wins. A phone's write carries `If-Match` with the ETag it read; when the event changed in
  between, the write is refused (412) and the phone reads it again. Until that step every write
  (`PUT`, `DELETE`, `PROPPATCH`, `MKCALENDAR`, `MOVE`, `COPY`) answers 403.
- **Alerts.** Reminders go to phones as `VALARM`s; Kiboto itself notifies only those who chose
  "Also notify me from Kiboto" (decision 8).

## Limits

- A request body is at most 1 MB; `Depth` is 0 or 1 (`infinity` answers 403); a
  `calendar-multiget` names at most 500 objects.
- XML is read with Python's own expat parser with document types and entities refused (no new
  dependency); at most 32 levels and 5000 elements.
- The text of events and tasks is never written to the log.

## Consequences

- A phone password is a second way into a person's calendars: it is listed with the person's other
  ways in ("This wasn't me") and removed with the account.
- An iPhone has to trust Kiboto's own certificate (its set-up file, a later step, carries it).
