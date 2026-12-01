#!/bin/sh
# kiboto: Kiboto OS commands for the console, root only (packaging/install.sh puts it in /usr/local/sbin).
#   kiboto reset-admin [--user NAME] [--clear-2fa]   a locked-out administrator gets a one-time password
set -eu
DATA=/var/lib/kiboto
CODE=/opt/kiboto/current
usage() { echo "Usage: kiboto reset-admin [--user NAME] [--clear-2fa]" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "Run this as root: sudo kiboto $*" >&2; exit 1; }
[ $# -gt 0 ] || usage
cmd=$1
shift
case "$cmd" in
  reset-admin) ;;
  *) usage ;;
esac
if [ ! -d "$DATA" ] || [ ! -x "$CODE/venv/bin/python" ]; then
  echo "Kiboto is not installed here." >&2
  exit 1
fi
# as the account that owns Kiboto's data, so the database never gets files only root can open
owner=$(stat -c %U "$DATA")
cd "$CODE"
exec runuser -u "$owner" -- env DATA_DIR="$DATA" POOL_PATH=/mnt/storage "$CODE/venv/bin/python" -m backend.reset_admin "$@"
