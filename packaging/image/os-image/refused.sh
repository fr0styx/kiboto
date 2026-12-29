#!/bin/sh
# Partitioning's first step on the image-based install image (partman's init.d): the install stick is
# checked before any disk is touched (installer.sh before). When something is wrong the installer says
# what, in its own language, and goes back to its menu; every new try starts here again. There is no way
# round it on a Kiboto release. An image somebody built themselves is asked about, and Stop is the default.
# (partman also comes by after it has set up encryption; the check has passed then and is not made again.)
# With Kiboto's own questions (own.sh) the same check is made and its page is one of theirs.
if sh /usr/lib/kiboto/own.sh on; then exec sh /usr/lib/kiboto/own.sh checked; fi
. /usr/share/debconf/confmodule
STEPS=/usr/lib/kiboto/os-image.sh
sh "$STEPS" before && exit 0
rc=$?  # which of installer.sh's endings it was: DAMAGED, NOT_SIGNED, NOT_CHECKED, OWN_BUILD
db_x_loadtemplatefile /usr/lib/kiboto/os-image.templates kiboto || true
if [ "$rc" = 14 ]; then
  # (the choices' words are joined by no-break spaces: the installer's graphical list takes a plain space
  # for a mark that aligns columns, since Kiboto's font has no sign for that mark)
  db_input critical kiboto/own-build || true
  if db_go && db_get kiboto/own-build && [ "$RET" = go ] && sh "$STEPS" accept; then exit 0; fi
  # the next try asks again
  db_fset kiboto/own-build seen false || true
  db_set kiboto/own-build stop || true
  logger -t kiboto "stopped, as chosen: no disk was changed" || true
  exit 1
fi
case $rc in
  11) page=kiboto/copy-refused ;;
  12)
    page=kiboto/not-signed
    version=$(cat /usr/lib/kiboto/release)
    db_subst $page VERSION "${version#v}" || true ;;
  *) page=kiboto/not-checked ;;
esac
db_fset $page seen false || true
db_input critical $page || true
db_go || true
exit 1
