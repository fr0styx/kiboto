#!/bin/sh
# kiboto: Kiboto OS commands for the console, root only (packaging/install.sh puts it in /usr/local/sbin).
#   kiboto reset-admin [--user NAME] [--clear-2fa]   a locked-out administrator gets a one-time password
#   kiboto revert                                    back to the version before the last update, with its data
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
# as the account that owns Kiboto's data, so the database never gets files only root can open
owner=$(stat -c %U "$DATA")
cd "$CODE"
note=$(mktemp)
chown "$owner" "$note"
trap 'rm -f "$note"' EXIT
runuser -u "$owner" -- env DATA_DIR="$DATA" POOL_PATH=/mnt/storage "$CODE/venv/bin/python" -m backend.reset_admin --note-for-root "$note" "$@"
# the root service's own copy of the administrators' passwords gets the new one (as root)
if [ -s "$note" ]; then
  env DATA_DIR="$DATA" POOL_PATH=/mnt/storage "$CODE/venv/bin/python" -m backend.services.admin_verifiers console-sync "$note" \
    || echo "The root service's copy of the password was not updated: allowing apps full control may refuse it." >&2
  # and of the second sign-in step (gone after --clear-2fa); nothing to change is not an error
  env DATA_DIR="$DATA" POOL_PATH=/mnt/storage "$CODE/venv/bin/python" -m backend.services.admin_second_steps console-sync "$note" \
    >/dev/null 2>&1 || true
fi
