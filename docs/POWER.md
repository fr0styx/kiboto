# Power

**Settings → Hardware & power → UPS and power use** (for every administrator) answers one question first: what happens to the NAS
when the power goes out. Everything else on the page follows from that answer.

## When the power goes out

With a UPS connected, Kiboto watches it and shuts the NAS down safely before the battery
runs out: virtual machines are asked to shut down first, then the host shuts down. You set
when: when the UPS estimates this many minutes are left or the charge drops this low, and if
you like also after a fixed time on battery. **Check that it works** walks through what Kiboto can see of your UPS without
switching anything off.

On Kiboto OS the battery does not wait for updates: when it is nearly empty while Debian's updates
are being installed, the machine is switched off anyway, with every service stopped in order. An
update cut off like that is noted in Activity, with the reason. The packages it was working on may be
half installed, and then neither the Updates page nor Debian's nightly security updates install
anything more until they are finished. Run `dpkg --configure -a` as root on the machine once.

The **history** says in sentences what happened at each outage: when the power went, when
the NAS shut down, when it came back.

## Coming back by itself

A NAS only starts again on its own when two things are true:

1. Its BIOS is set to switch on when power returns ("Restore on AC power loss").
2. The UPS switches its sockets back on when the mains returns.

For the second, Kiboto asks the UPS for `shutdown.return` at the end of a safe shutdown:
sockets off after a delay, back on when the power is back. Only a UPS reached over the
network (NUT) takes commands; **Check that it works** says whether yours has that command.

After the first real power cut, the next start asks you one question: did the NAS come back
by itself? Your answer is kept, and the page then says "proven" (or what to look at).

## Restart and Shut down

The buttons are on the Power page and in the menu behind your name. Running virtual
machines are asked to shut down first; everyone using the NAS loses their connection until
it is back.

Kiboto only offers them when it has a command that really reaches the host, and says why
not otherwise:

- **Kiboto's own OS images** and installs directly on the host: they work.
- **Kiboto in a container** (for example on Unraid): the host's own command has to be
  available at `/host/reboot` and `/host/powerdown`, or Unraid's `/usr/local/sbin` commands.
  Until then, use the host's own menu; the page says so.

While updates are being installed on Kiboto OS both wait, and the page says why. Only an empty UPS
battery and drives that stay too hot go past updates.

## Wake-on-LAN

The **Wake-on-LAN** card lists each wired port, whether it wakes the NAS, and its address with
a **Copy** button for a wake app on your phone or computer. Waking from off also needs Wake on
LAN turned on in the BIOS.

## Switch off at night

Kiboto can switch the NAS off at night and wake it in the morning, on the nights you
choose. Waking needs the board's wake-up clock (`/sys/class/rtc/rtc0/wakealarm`); when
Kiboto cannot set it, it refuses to switch off, because the NAS would not come back by
itself. The activity log notes each night's switch-off and the wake time.

## Switch off when too hot

Off until you turn it on. It is a last line of defence for when the fans cannot keep up, for
example when a fan has failed or a vent is blocked. The fans already run at full speed from
55 °C (NVMe drives 75 °C); this acts one step later:

- An awake hard drive at 60 °C, or an NVMe drive at 80 °C, sends a warning at once.
- If one stays that hot for 3 minutes, Kiboto stops the virtual machines and the apps, saves
  what is in memory and switches the NAS off. On Kiboto OS it does so also while updates are being
  installed, as with an empty UPS battery ([above](#when-the-power-goes-out)).
- Where Kiboto cannot switch the host off itself (Kiboto in a container on Unraid), it stops
  what it can and asks you to switch the NAS off by hand.
- Sleeping drives are never woken or counted. A drive that cools down in time starts the count
  again; after acting, it is ready again once every drive is 5 °C under its limit.

The card shows what it will do on your NAS and what it did last time.

## Electricity

With a UPS that reports its power, Settings → Hardware & power → UPS and power use shows the electricity used: today, the last
7 days, the last 30 days, and the average in watts. It is everything plugged into the UPS, this
NAS included. Enter your price per kWh and Kiboto says what a month costs at the measured
average.

Only time that was really measured is counted. Readings more than 120 seconds apart are not
joined, so the hours when the NAS was off or the UPS did not answer add nothing, and nothing is
guessed. The daily totals are kept for 400 days. Without a UPS that reports its power the
section says that nothing has been measured.

Some UPS models report their load only as a percentage. The section then asks for the UPS's
rated power in watts, which is on its label or in its manual (not the VA figure: a 1500 VA unit
is often 900 W). Kiboto works out the watts from the percentage and that number; it never
guesses it.

For a dashboard of your own, the same numbers are on the metrics page (`/api/metrics`, Prometheus
format): `kiboto_ups_power_watts`, `kiboto_energy_today_kwh`, `kiboto_energy_7d_kwh`,
`kiboto_energy_30d_kwh`, `kiboto_energy_average_watts` and `kiboto_energy_total_kwh` (a meter that
only grows). With Home Assistant connected, the NAS also appears there as a power sensor and an
energy meter (see [HOME_ASSISTANT.md](HOME_ASSISTANT.md)).
