#!/bin/sh
# Help and repair (autovt@tty6.service, on the sixth console). Kept outside the versions, in /usr/lib/kiboto, so
# that it still says something where the version in use is broken: it starts that version's menu
# (backend/services/help_program.py), else the menu of the version before, else it says what a person can do.
# With the word after (the unit's last step, also after a crash) it goes back to the first console.
set -u
P=/opt/kiboto
C=/usr/local/sbin/kiboto
if [ "${1:-}" = after ]; then
  # a version of Kiboto without this menu: it goes, and the console has its login prompt again
  if [ "${EXIT_STATUS:-}" = 3 ]; then
    exec systemd-run -q --collect --no-block /bin/sh -c 'rm -f /etc/systemd/system/autovt@tty6.service /usr/lib/kiboto/help.sh; systemctl daemon-reload; systemctl start getty@tty6.service'
  fi
  read -r front < /sys/class/tty/tty0/active
  [ "$front" != tty6 ] || busctl --quiet call org.freedesktop.login1 /org/freedesktop/login1/seat/seat0 org.freedesktop.login1.Seat SwitchTo u 1
  exit 0
fi
now=$(readlink -f $P/current)
[ ! -d "$now/backend/services" ] || [ -f "$now/backend/services/help_program.py" ] || exit 3
before=$(cat $P/previous 2>/dev/null)
case $before in *..*) before='' ;; $P/releases/*) ;; *) before='' ;; esac
for version in "$now" "$before"; do
  [ -x "$version/venv/bin/python" ] && [ -f "$version/backend/services/help_program.py" ] || continue
  cd "$version" && "$version/venv/bin/python" -s -m backend.services.help_program && exit 0
done
printf '\033[2J\033[H'
cat <<'TEXT'

  Help and repair cannot start on this machine now
  ------------------------------------------------

  Your files are not affected. What you can do:

  1  Restart the machine
     Press Ctrl+Alt+Del. Virtual machines and apps are closed first.
TEXT
# as help_checks.typed_line: the installed command is as old as the machine's first version
type=
if grep -qs /opt/kiboto/previous "$C" &&
   { grep -qs records_carry "$C" || ! grep -qs records_carry "$now/packaging/kiboto-cli.sh"; }; then
  type='kiboto revert'
elif grep -qs revert "$now/packaging/kiboto-cli.sh"; then
  type="sh $P/current/packaging/kiboto-cli.sh revert"
fi
[ -z "$before" ] || [ -z "$type" ] || cat <<TEXT

  2  Go back to the version of Kiboto before the last update
     Press Alt+F2, sign in as root and type:

         $type

     Settings go back to that day. With some versions people, passwords, virtual
     machines and the list of encrypted folders do too.
TEXT
printf '\n\n  Enter   Back\n'
read -r _
exit 0
