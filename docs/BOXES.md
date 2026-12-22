# Several Kiboto boxes from one place (Boxes)

A household with more than one Kiboto box (a main box, a second one that keeps a copy, a small one at
a relative's) can see and look after all of them from any one of them. Each box decides for itself
what the others may do there. This guide uses two boxes: **Den**, where sam sits, and **Loft**, the
box sam wants to look after from Den.

Manage several boxes is **off** on every box, also after an update. Nothing is shown or done
between two boxes until both have it on, they are paired, and the box being looked after allows it.
The design record is [ADR 0030](adr/0030-multi-box-management.md).

## Turning it on

On each box, an administrator opens **Settings › Away from home › Manage several boxes** and turns
it on with their own password. Turning it off needs no password and stops everything at once: the
other boxes are refused from that moment, and what was allowed stays written down for when it is
turned on again.

## Pairing two boxes

Pairing is done in the **Boxes** window (Start › System › Boxes) with **Pair a box**. It needs a
SuperAdmin with their own password on **both** boxes.

1. On Den choose how Loft reaches it: **Home network** or **Tailscale**, then **Invite another
   box**. The invite is shown as text and as a QR code. It works once, for 24 hours.
2. On Loft paste the invite (or scan the QR code) under **Take another box's invite** and press
   **Pair with that box**.
3. Both screens now show the same four groups of numbers. Look at both, and press **They match**
   on each box only when they are the same. If they differ, press **They don't match**: the
   pairing is dropped.

Boxes are paired only at a home network or tailnet address, such as `192.0.2.20`; Kiboto never
looks a name up for this and refuses an address on the internet. Boxes paired earlier with a
pairing code (on Backup) need no new pairing: they show up once both have the switch on.

A friend's box is paired in **Friends' Kiboto** instead, on Away from home. A friend's box can
never see or manage your box, whatever is ticked.

## What the other box may do

Pairing allows nothing. On the box that is looked after (Loft), **Settings › Away from home ›
Manage several boxes** lists the paired boxes, each with two choices:

- **Show its health there**: Den sees Loft's drives, storage, apps, machines, updates and alerts.
  Never passwords, people or files.
- **Manage it from there**: people on Den who linked their account (below) may start, stop,
  restart and update apps and machines, check for app updates, mark a drive's finding as seen,
  update Kiboto, restart or shut down Loft, wake it, start a backup, run a drive's short self-test
  and check a pool for errors.

Giving either one needs a SuperAdmin of Loft, their own password and a confirmation. Taking either
back is done at once by any administrator. At most 8 boxes may see or manage one box.

Some things are only ever done on the box itself, so no other box can ask for them: passwords,
sign-in steps and passkeys, people, roles and groups, encryption keys, firewall and remote access,
anything that erases or deletes storage, snapshots and shares, settings restores, file listings and
contents, terminals and machine screens.

## Whose rights are used

sam acts on Loft as sam's own account **on Loft**, linked once: in the Boxes window on Den,
**Link my account** opens Loft's own page, sam signs in there as usual and confirms with sam's
password on Loft. sam then gets the lower of their rights on both boxes: an action needs the right
on Den and on Loft, and both boxes check it every time. Kids, guests and helpers cannot be linked.
Linked accounts are listed on Loft under **People linked from there** and can be unlinked there or
from Den.

**Open Loft** (in the Boxes window or the box switcher in the top bar) opens Loft's own page signed
in as sam's account there, for at most 8 hours, without remembering it. Pages that change people,
security or storage still ask sam's password on Loft once.

## What is recorded, and where

Both boxes keep a record of each action:

- **Den** writes who asked, which box, what and how it went into its security log.
- **Loft** writes the same into its own security log, as the account sam acts as there, with Den's
  name and fingerprint, and shows the last 20 actions under **Done here from there** on Den's row
  in Manage several boxes.
- Loft's administrators get a message when Kiboto is updated, restarted or shut down from Den, when
  a machine is turned off from there, when managing is allowed, and when Den is refused three times
  in 10 minutes.

Pairing, unpairing, giving, taking back and pausing are in each box's security log too. Invites,
link requests and passwords are never written down anywhere.

## Pause

**Pause managing** on Loft refuses every action from Den at once, without a password. Den still sees
Loft's health. Managing again after a pause needs a SuperAdmin's password, as giving it did.

## Unpairing

**Unpair this box** (Manage several boxes on Away from home) ends the pairing at once: from then on
neither box answers the other, and the people linked between the two are unlinked on both. The
other box is told when it can be reached; a box that could not be told shows the pairing until it
is unpaired there too, and is refused meanwhile.

## When a box is away

The Boxes window shows each box as it was last seen, greyed, with the time. Nothing is kept to be
done later: actions on a box that does not answer are not offered. After 30 minutes without an
answer from a box that shows its health here, the administrators of Den are told once, and once
more when it answers again. This waits while a restart, update or shut down asked from Den is under
way. **Wake it** sends a wake-up on the home network when Loft told Den how to wake it and both are
on the same network.

**Update all boxes** (All updates) updates one box at a time: the next starts only after the one
before is back on its new version, answers as before and shows no new urgent alert. It stops at the
first box that does not, and says why.

## Kiboto Companion

A box running Kiboto Companion beside another NAS system can see and manage other boxes and be
managed itself, except for what belongs to its host: Kiboto's update, restart and shut down are
done on that system itself, not from another box.
