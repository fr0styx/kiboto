#!/bin/sh
# Whether one of Debian's signed lists (InRelease) was the current one at a moment (seconds since 1970):
# made before it, and, for a list that says how long it is good for (the updates and security parts, a
# week), not run out by then. scripts/os_image_root.sh asks, with the pinned moment of its archive.
#   sh scripts/os_image_dates.sh <InRelease> <moment>
set -eu
list=${1:-} at=${2:-}
[ -f "$list" ] && [ -n "$at" ] || { echo "usage: os_image_dates.sh <InRelease> <moment>" >&2; exit 2; }
field() { sed -n "s/^$1: //p" "$list" | head -n 1; }
made=$(field Date) until=$(field Valid-Until) suite=$(field Codename)
[ -n "$made" ] && made_at=$(date -u -d "$made" +%s) || { echo "$list has no date" >&2; exit 1; }
[ "$made_at" -le "$at" ] || { echo "$suite: made $made, after the pinned moment" >&2; exit 1; }
if [ -n "$until" ]; then
  until_at=$(date -u -d "$until" +%s)
  [ "$until_at" -ge "$at" ] || { echo "$suite: was good until $until, before the pinned moment" >&2; exit 1; }
else
  case $suite in *-updates | *-security) echo "$suite: does not say how long it is good for" >&2; exit 1 ;; esac
fi
