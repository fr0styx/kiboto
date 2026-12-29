# Notifications

**Settings → Notifications** starts with one sentence: where alerts go, or that nobody is told
yet when something breaks. Choose where they go below it.

## Check a problem now

Open **Settings → Overview**. Drive health and the latest copy outside the NAS have their
own tiles. An outdated copy merits a look at the backup schedule and the last run. The
list above the tiles shows other problems, including missing pools and power failures.
Expand it and choose **Open** to investigate, or contact the person managing Kiboto
if your account cannot act on the problem.

When a check did not run, choose **Try again** to refresh the status. This reads the
latest information without starting a disk test or a backup.

## Where alerts go

**Set up** a channel: e-mail (SMTP), Telegram (a bot token and a chat ID), Discord (a channel
webhook), ntfy (a server and topic), or under **More services** a webhook (JSON) or Apprise,
which reaches more than a hundred other services. A channel whose last delivery failed says
so.

**Send alerts** is for these channels. Phones with Kiboto and people's own addresses (**My alerts**)
are told even while it has never been on; the sentence beside it says who is told now. Whoever turns
it from on to off stops them too, also for a failing drive: alerts then stay only in **Needs you**
and **History**. Turned on, it brings all of them back.

**Write alerts in** sets the one language the household's alerts are written in (English until
you choose).

## What you are told about

Alerts come for backups, disk health, storage pools, temperatures, fans, copies and imports,
apps, and everything else; administrators choose under **Alerts** which of them tell the household. A weekly health report can arrive on Sunday mornings, and a drive report on
the 1st of each month.

**How often**: each alert as it happens, or one message a day at a time you pick. Critical
alerts still go out at once.

**Fine-tune** holds the temperature limits and how long Kiboto waits before repeating an
alert about the same thing; a more serious alert about it still comes at once.

The processor is told about once it was at its limit for a minute, and once for each time that
happens; a peak of a few seconds is no news. Dips of up to 10 seconds do not start the minute
again, they make it longer: a processor that is hot more than half of the time is told about,
one that is hot now and then is not. A second time within 30 minutes of the first waits until
those are over, and is told then if it is still hot. The fans, switching off when too hot and
the light bar do not wait for any of this.

## Choosing the alerts

**Alerts**, between **For me** and **Household** in the notification settings, is for
administrators and holds for the whole household.

**Kiboto's alerts** lists what Kiboto tells about, with a switch for each. The pencil opens the
rest: from which level, a second level from which it is critical, for at least how long, whether it
shows in **Needs you** or is only written in **History**, and whether it also goes to phones and by
e-mail. How long is asked only for readings; a failed backup happens once and is told each time.
**Use Kiboto's own** puts one back.

- **Off**: nobody hears of it, and it is not written down. A failed backup, a failed card copy and a
  stopped fan stay in History even then, so what went wrong can still be found.
- **Only write in History**: it is written down, not counted, and nobody gets a push or an e-mail.

What still stands when an alert is turned on again, or goes from History back to Needs you, is told again.

Five always tell you: a drive is failing, a pool lost a copy or was not found, a strange sign-in, a
power cut, and so much heat that Kiboto switches itself off. They have no switch here; a person can
silence one for themselves, for a week at most. If their pushes and e-mails were switched off
before, that stays, and the page says so with **Send it to phones and by e-mail**.

The page asks what sending asks: if one of the five would get to nobody now (no service set up, no
administrator's phone, nobody who ticked that kind for their own address), it stands under **Nobody
hears of these now**.

**My own alerts** are for the readings Kiboto has: the processor's temperature and load, a drive's
temperature, memory, how full a pool is and a fan's speed. **New alert** asks for the reading, over
or under which level and for at least how long, where it shows, and a name; a sentence says what will
happen. For readings Kiboto keeps, it also says how often this would have told you in the last
days. There can be 20. They are told to administrators.

The levels are the same ones as in **Monitor → Alert levels**: what is changed in one place shows in
the other. A reading that is off there is not silent where Kiboto has an alert of its own about it:
the processor's and the drives' temperature and a pool that fills up are told by Kiboto's own levels
until they are turned off on this page. **Back to defaults** there puts back the levels, not your own alerts.

Nothing on this page changes the fans, switching off when too hot, the light bar or the safe
shutdown.

## My alerts

**My alerts** are just for you: your own e-mail or ntfy topic, about the things you care
about, at your own level. Every person can set their own. **Notifications on this device**
shows critical alerts on your phone or computer even when Kiboto is closed.

## The bell

Inside Kiboto, the bell in the top bar shows what needs a look; **See all activity** opens
the full history. What repeats is one card: the same alert about the same app, drive, pool or
job, with how often and when it was last reported. Two apps are two cards. **Mark read** reads
the whole card on all your devices; if it is reported again after that, the card is back. The
bell's number counts these cards, and your own sign-ins that need a look.

On Kiboto OS a restart planned for the night is a card too, with **Don't restart tonight**. How it ended
stands there afterwards.

**•••** on a card silences that alert: for a day, for a week or until you turn it back on (on a
phone for an hour too). The menu says which alert it is, for example only for that one app or
drive. A silenced alert is not counted and comes neither to your phone nor by e-mail; it stays in
History. It is silent only for you: everybody else and the household's channels get it as before.
If it gets worse, it comes through. A failing drive, a pool that lost a copy, a strange sign-in and
a power cut can be silent for a week at most. **Silenced for me**, in the notification settings at
the end of **Alerts** for administrators and of **For me** for everybody else, lists what is silenced, with **Tell me again**; up to 60 alerts can be silent
at a time. Silencing changes nothing about the fans, about switching off when too hot or about the
safe shutdown.

The panel closes with ×, with Esc, with the bell, or with a click beside it.
