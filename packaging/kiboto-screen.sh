#!/bin/sh
# Starts the machine's own screen where it may take the first console: run as root by the udev rule
# (70-kiboto-screen.rules) and, with the word door, by the host door (backend/services/screen_unit.py). It never starts
# over someone who uses that console, nor again after it was given up (the prompt is there then).
set -u
[ -f /opt/kiboto/current/backend/services/screen_program.py ] || exit 0
[ -f /etc/systemd/system/kiboto-screen.service ] || exit 0
[ ! -e /etc/systemd/system/display-manager.service ] || exit 0
[ -e /dev/fb0 ] || exit 0
systemctl -q is-enabled kiboto-screen.timer || exit 0 # turned off by the machine's administrator
case $(systemctl is-active kiboto-screen.service 2>/dev/null) in active | activating | failed) exit 0 ;; esac
# someone signs in, or is signed in, there: agetty has made way for login and then for their shell. The
# other names are systemd's own, for the moment before it has become agetty
if ps -t tty1 -o comm= 2>/dev/null | grep -qvxE 'agetty|\(agetty\)|systemd-executo|\(sd-executor\)'; then exit 0; fi
# While the machine still starts, the timer does it, in its turn after the start-up picture; the host door
# starts the timer for the machine's very first start, which began without one. A graphics card found
# then is not a screen plugged in, and nothing starts it in recovery mode (the door does not run there)
if ! systemctl -q is-active multi-user.target; then
  [ "${1:-}" != door ] || systemctl --no-block start kiboto-screen.timer
  exit 0
fi
# five starts in a quarter of an hour are for a program that fails, not for a screen switched to and fro
systemctl reset-failed kiboto-screen.service 2>/dev/null
systemctl --no-block start kiboto-screen.service
