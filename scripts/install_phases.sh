#!/bin/sh
# install_phases.sh <installer syslog> <journal of kiboto-firstboot, -o short-unix>: where the time of
# an install went, as rows of a Markdown table (ADR 0027), from the installed machine's own logs.
# scripts/iso_install_check.sh puts them in the run's summary. Only times and the names below come out.
set -eu
row='function row(name, secs) { if (secs >= 0) printf "| %s | %d s |\n", name, secs }'

# Debian's installer names each of its steps as it starts: "Menu item 'bootstrap-base' selected"
awk "$row"'
  function at(clock, t) { split(clock, t, ":"); return t[1] * 3600 + t[2] * 60 + t[3] }
  $3 ~ /^[0-9]+:[0-9]+:[0-9]+$/ {
    now = at($3); if (now < last - 43200) day += 86400  # past midnight
    last = now; now += day; if (!started) { started = 1; from = now; phase = "Installer: detection, network, answers" }
    end = now
  }
  /main-menu.*Menu item .* selected/ {
    name = ""
    if (/partman-base/) name = "Installer: the system disk"
    else if (/bootstrap-base|live-installer/) name = "Installer: base system and kernel"
    else if (/pkgsel/) name = "Installer: updates and packages"
    else if (/grub-installer/) name = "Installer: boot menu"
    else if (/finish-install/) name = "Installer: finishing, Kiboto'"'"'s own files"
    if (name != "" && name != phase) { row(phase, now - from); phase = name; from = now }
  }
  END { if (started) row(phase, end - from) }
' "$1"

# The first start: the install script names its steps, the journal has the time of each line
awk "$row"'
  $1 !~ /^[0-9]+(\.[0-9]+)?$/ { next }
  { if (!started) { started = 1; from = $1; phase = "First start: waiting for the network" } end = $1; name = "" }
  /Installing the tools Kiboto drives/ { name = "First start: Debian'"'"'s packages for Kiboto" }
  /: Fetching Kiboto/ { name = "First start: Kiboto'"'"'s files" }
  /Checking that Kiboto.s own build service signed/ { name = "First start: signature" }
  /: Putting Kiboto/ { name = "First start: files in place, Kiboto starts" }
  /: Kiboto is running\./ { name = "First start: after Kiboto answered" }
  /: Moving this machine.s network/ { name = "First start: network move" }
  /: Building the start-up files/ { name = "First start: start-up files (initramfs)" }
  name != "" && name != phase { row(phase, $1 - from); phase = name; from = $1 }
  END { if (started) row(phase, end - from) }
' "$2"
