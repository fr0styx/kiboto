#!/bin/sh
# kiboto: Kiboto OS commands for the console, root only (packaging/install.sh puts it in /usr/local/sbin).
#   kiboto reset-admin [--user NAME] [--clear-2fa]   a locked-out administrator gets a one-time password
#   kiboto revert                                    back to the version before the last update, with its data
#   kiboto revert --shown=NAME                       the same for Help and repair, only if that is release NAME
#   kiboto update-status                             how the last update or revert ended
set -eu
DATA=/var/lib/kiboto
CODE=/opt/kiboto/current
ETC_ENV=/etc/kiboto/kiboto.env
usage() { echo "Usage: kiboto reset-admin [--user NAME] [--clear-2fa] | kiboto revert | kiboto update-status" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "Run this as root: sudo kiboto $*" >&2; exit 1; }
[ $# -gt 0 ] || usage
cmd=$1
shift
case "$cmd" in
  reset-admin | revert | update-status) ;;
  *) usage ;;
esac
if [ ! -d "$DATA" ] || [ ! -x "$CODE/venv/bin/python" ]; then
  echo "Kiboto is not installed here." >&2
  exit 1
fi
cd "$CODE"
# the page's Revert goes through Kiboto's root service: after an update that broke it, this is the way back
if [ "$cmd" = revert ]; then
  # the service's own settings (its port above all, which the restart is checked on)
  if [ -f "$ETC_ENV" ]; then set -a; . "$ETC_ENV"; set +a; fi
  # run by the version before the last update, which ran here before: the version being left may be
  # the broken one (an error in its way back, a damaged venv); itself only where the other cannot
  back=$CODE
  # Help and repair names the version it showed: the running version's code compares it with the one it
  # goes back to itself (an earlier version's may not know the name, and would go without a look at it)
  case "${1:-}" in
    --shown=?*) exec env DATA_DIR="$DATA" POOL_PATH=/mnt/storage "$back/venv/bin/python" -m backend.services.native_update back-shown "$DATA" "${1#--shown=}" ;;
    ?*) usage ;;
  esac
  prev=$(cat /opt/kiboto/previous 2>/dev/null || true)
  case "$prev" in
    *..*) ;;
    /opt/kiboto/releases/*)
      if [ -x "$prev/venv/bin/python" ] && grep -q '"back-latest"' "$prev/backend/services/native_update.py" 2>/dev/null; then
        back=$prev
      fi
      ;;
  esac
  cd "$back"
  exec env DATA_DIR="$DATA" POOL_PATH=/mnt/storage "$back/venv/bin/python" -m backend.services.native_update back-latest "$DATA"
fi
if [ "$cmd" = update-status ]; then
  cat "$DATA/update_result.json" 2>/dev/null || echo "No update or revert has run yet."
  exit 0
fi
# Help and repair names the account by its id too (help_guard.py): root's side then takes that one or none
only=""
for a in "$@"; do case "$a" in --id=?*) only=$a ;; --id*) usage ;; esac; done
# as the account that owns Kiboto's data, so the database never gets files only root can open
owner=$(stat -c %U "$DATA")
cd "$CODE"
note=$(mktemp)
chown "$owner" "$note"
trap 'rm -f "$note"' EXIT
py() { env DATA_DIR="$DATA" POOL_PATH=/mnt/storage "$CODE/venv/bin/python" "$@"; }
# root makes the one-time password and keeps its own hash of it: never a hash or note the data's
# owner wrote decides what the root service's copy accepts
pw=$(py -m backend.services.console_reset new-password) || { echo "Kiboto could not make a one-time password." >&2; exit 1; }
printf '%s\n' "$pw" | runuser -u "$owner" -- env DATA_DIR="$DATA" POOL_PATH=/mnt/storage "$CODE/venv/bin/python" -m backend.reset_admin --note-for-root "$note" --password-stdin "$@"
clear=""
for a in "$@"; do case "$a" in --clear-2fa) clear=--clear-2fa ;; esac; done
# the root service's own copy of the administrators' passwords gets the new one (as root), and with
# --clear-2fa loses that administrator's second sign-in step
if [ -s "$note" ]; then
  printf '%s\n' "$pw" | py -m backend.services.console_reset sync "$note" ${only:+"$only"} ${clear:+"$clear"} \
    || echo "The root service's copy of the password was not updated: allowing apps full control may refuse it." >&2
fi
