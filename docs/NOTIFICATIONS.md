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

**Write alerts in** sets the one language the household's alerts are written in (English until
you choose).

## What you are told about

Alerts come for backups, disk health, storage pools, temperatures, fans, copies and imports,
apps, and everything else, each from a level you choose: everything, warnings and up, or
only critical. A weekly health report can arrive on Sunday mornings, and a drive report on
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
a power cut can be silent for a week at most. **Silenced for me**, at the end of **For me** in the
notification settings, lists what is silenced, with **Tell me again**; up to 60 alerts can be silent
at a time. Silencing changes nothing about the fans, about switching off when too hot or about the
safe shutdown.

The panel closes with ×, with Esc, with the bell, or with a click beside it.
