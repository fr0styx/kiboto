#!/bin/sh
# Partitioning's first step on the image-based install image (partman's init.d): the finished system on
# the stick is checked before any disk is touched. When it is not the one the image was built with, the
# installer says so and goes back to its menu; every new try starts here again. (partman also comes by
# after it has set up encryption; the check has passed then and is not made again.)
. /usr/share/debconf/confmodule
sh /usr/lib/kiboto/os-image.sh before && exit 0
db_x_loadtemplatefile /usr/lib/kiboto/os-image.templates kiboto || true
db_input critical kiboto/copy-refused || true
db_go || true
exit 1
