"""The install image (the USB image) is installed for real in a virtual machine before Stable."""

import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "iso_install_check.sh")


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def test_the_script_is_valid_shell_and_needs_a_digest():
    assert subprocess.run(["sh", "-n", SCRIPT]).returncode == 0
    done = subprocess.run(["sh", SCRIPT, "ghcr.io/fr0styx/kiboto:latest"], capture_output=True, text=True)
    assert done.returncode == 2 and "usage" in done.stderr


def test_the_image_is_built_as_a_release_builds_it_with_this_runs_answers_only():
    sh = _read("scripts", "iso_install_check.sh")
    assert "scripts/build_release_image.sh" in sh  # Debian's netinst, checked against Debian's key
    answers = sh[sh.index("<<ANSWERS") : sh.index("\nANSWERS\n")]
    assert "partman-auto/disk string /dev/vda" in answers and "partman/confirm boolean true" in answers
    assert "passwd/root-password-crypted password $crypted" in answers  # random and hashed, never shown
    assert "root-password password" not in answers and "root-password-again" not in answers
    assert "openssl passwd -6 -stdin" in sh
    assert "KIBOTO_ACCEPT_MAIN_BUILDS=1" in sh[sh.index('if [ "${KB_ISO_MAIN:-0}" = 1 ]') :]
    # the release itself gets none of it
    release = _read("scripts", "build_release_image.sh")
    assert '"${KIBOTO_EXTRA_PRESEED:-}"' in release
    build = _read("packaging", "image", "build-image.sh")
    assert "${KIBOTO_EXTRA_ARGS:+ $KIBOTO_EXTRA_ARGS}" in build
    # BIOS: Debian's graphical entry no longer starts by itself instead of Kiboto's
    assert "sed -e '/^default /d' -e '/menu default/d' \"$work/gtk.cfg\"" in build
    assert '-map "$work/gtk.new" /isolinux/gtk.cfg' in build
    # and Debian's speech installer no longer starts by itself after its own 30 seconds
    assert "-e '/^ontimeout /d'" in build and '-map "$work/spkgtk.new" /isolinux/spkgtk.cfg' in build


def test_it_checks_what_an_install_from_the_image_promises():
    sh = _read("scripts", "iso_install_check.sh")
    for promise in (
        "from-install-image",
        "nft list table inet kiboto",
        "sshd_config.d/kiboto.conf",
        "52kiboto-security",
        "first-run",
    ):
        assert promise in sh, promise


def test_stable_waits_for_an_install_from_the_releases_image():
    import yaml

    wf = yaml.safe_load(_read(".github", "workflows", "promote.yml"))
    jobs = wf["jobs"]
    assert "verify-iso" in jobs["promote"]["needs"]
    assert "needs.verify-iso.result == 'success'" in jobs["promote"]["if"]
    names = [s.get("name", "") for s in jobs["promote"]["steps"]]
    assert names.index("Verify and retag the soaked images") < names.index("Mark the release as the latest")
    iso_steps = jobs["verify-iso"]["steps"]
    step = next(s for s in iso_steps if s.get("name") == "Install Kiboto OS from the release's install image")
    assert 'KB_ISO_FROM="$GITHUB_WORKSPACE/release"' in step["run"] and "iso_install_check.sh" in step["run"]
    release = next(s for s in iso_steps if s.get("name") == "Checkout the release")
    assert release["with"]["ref"] == "${{ needs.pick.outputs.tag }}" and release["with"]["path"] == "release"


def test_stable_waits_for_the_update_from_the_previous_release_with_default_settings():
    """CI's own update trial runs before the release is signed, so it tells the machine to take
    unsigned images. Promotion also tries the update a real machine on the previous release
    takes: its own settings, the release's tag signature."""
    import yaml

    wf = yaml.safe_load(_read(".github", "workflows", "promote.yml"))
    jobs = wf["jobs"]
    assert "verify-upgrade" in jobs["promote"]["needs"]
    assert "needs.verify-upgrade.result == 'success'" in jobs["promote"]["if"]
    upd_step = next(
        s
        for s in jobs["verify-upgrade"]["steps"]
        if s.get("name") == "Update from the previous release with default settings"
    )
    assert (
        'KB_OS_FROM="$IMAGE@$FROM_DIGEST" KB_OS_SIGNED=1 sh scripts/os_install_check.sh "$IMAGE@$DIGEST"'
        in upd_step["run"]
    )
    pick_run = "\n".join(str(s.get("run", "")) for s in jobs["pick"]["steps"])
    assert "$0 == v {exit}" in pick_run  # only a release before this one


def test_a_signed_update_keeps_the_machines_own_settings():
    with open(os.path.join(ROOT, "scripts", "os_install_check.sh"), encoding="utf-8") as f:
        text = f.read()
    start = text.index('stage "The update to this build through the root service"')
    block = text[start : text.index("before=$(", start)]
    signed = block.index('if [ "${KB_OS_SIGNED:-0}" = 1 ]; then')
    loosen = block.index("KIBOTO_ACCEPT_MAIN_BUILDS=1")
    assert block.index("else", signed) < loosen < block.index("fi", loosen)


def test_a_releases_tree_gets_everything_the_image_build_reads(tmp_path):
    """v2.1.1's promotion stopped at "can't cd to .../brand": the copy of the release's installer
    files left out the branding (and the encrypted entry's answers) that build-image.sh reads."""
    import subprocess

    with open(SCRIPT, encoding="utf-8") as f:
        text = f.read()
    start = text.index('if [ -n "${KB_ISO_FROM:-}" ]; then')
    block = text[start : text.index("\nfi\n", start) + 4]
    here, rel, work = tmp_path / "here", tmp_path / "release", tmp_path / "work"
    for base in (here, rel):
        (base / "packaging" / "image").mkdir(parents=True)
    (here / "scripts").mkdir()
    (here / "packaging" / "image" / "build-image.sh").write_text("tools")
    for f in ("preseed.cfg", "preseed-mirror-luks.cfg", "late.sh", "boot-files.sh", "NOTICE.txt"):
        (here / "packaging" / "image" / f).write_text("main")
    (here / "packaging" / "brand").mkdir()
    (here / "packaging" / "brand" / "banner.png").write_text("main")
    (rel / "packaging" / "install.sh").write_text("release")
    for f in ("preseed.cfg", "late.sh", "NOTICE.txt"):  # an older release: no encrypted entry, no branding
        (rel / "packaging" / "image" / f).write_text("release")
    env = {"HERE": str(here), "WORK": str(work), "KB_ISO_FROM": str(rel), "PATH": "/usr/bin:/bin"}
    subprocess.run(["sh", "-c", "say() { :; }\n" + block], env=env, check=True)
    src = work / "src" / "packaging"
    assert (src / "image" / "preseed.cfg").read_text() == "release"
    assert (src / "image" / "preseed-mirror-luks.cfg").read_text() == "main"
    assert (src / "image" / "boot-files.sh").read_text() == "main"  # build-image.sh puts it on every image
    assert (src / "brand" / "banner.png").read_text() == "main"
    (rel / "packaging" / "brand").mkdir()
    (rel / "packaging" / "brand" / "banner.png").write_text("release")
    subprocess.run(["sh", "-c", "say() { :; }\n" + block], env=env, check=True)
    assert (src / "brand" / "banner.png").read_text() == "release"  # the release's own when it has them


def test_it_waits_for_the_first_start_and_checks_the_network_after_a_restart():
    """/api/health answers before the first start has finished, and the network moves to networkd
    after it: the checks ran before the move, never saw networkd manage the port, and never
    restarted the machine, so a broken .network or .link file would have shipped green."""
    sh = _read("scripts", "iso_install_check.sh")
    wait = sh.index("systemctl show -p ActiveState --value kiboto-firstboot")
    assert wait < sh.index('check "Kiboto\'s service and its root service are running"')
    assert "systemctl show -p Result --value kiboto-firstboot" in sh and "/etc/kiboto/install-started" in sh
    assert sh.count("networkctl list --no-legend") == 2  # before and after the restart
    restart = sh.index('$SSH "systemctl reboot"')
    assert restart < sh.index('check "after a restart: systemd-networkd manages the network port"')
    assert sh.index('stage "Result"') > restart
