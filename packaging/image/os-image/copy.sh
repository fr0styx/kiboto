# Kiboto's part of live-installer's own step, on the image-based install image: read by it (not run) from
# /usr/lib/live-installer, after Debian's squashfs, whose steps are used here. Its hook folders are no
# place for this: what fails there is written to the log and the installer goes on.
sh /usr/lib/kiboto/os-image.sh checked || exit 1
type squashfs_teardown >/dev/null 2>&1 || exit 1
# live-installer calls this once it has copied the system: Debian's own line, then the check of the copy
squashfs_teardown() {
	umount -d /mnt > /dev/null 2>&1 || true
	if ! log-output -t kiboto sh /usr/lib/kiboto/os-image.sh copied; then
		db_x_loadtemplatefile /usr/lib/kiboto/os-image.templates kiboto || true
		db_input critical kiboto/copy-damaged || true
		db_go || true
		exit 1
	fi
}
