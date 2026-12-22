"""The Kiboto OS install check: a real install in a virtual machine (scripts/os_install_check.sh),
run by its own workflow. These tests keep the script and the workflow from being weakened quietly;
what the script itself does can only be seen by running it (it was tried on a machine with KVM
against a good build and against a deliberately broken installer, which it reported and failed)."""

import os
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "os_install_check.sh")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "os-install.yml")


def _script() -> str:
    with open(SCRIPT, encoding="utf-8") as f:
        return f.read()


def _workflow() -> dict:
    with open(WORKFLOW, encoding="utf-8") as f:
        return yaml.safe_load(f)


@pytest.mark.skipif(not shutil.which("sh"), reason="no shell")
def test_the_script_is_valid_shell_and_names_its_use():
    done = subprocess.run(["sh", "-n", SCRIPT], capture_output=True, text=True, check=False)  # noqa: S603,S607
    assert done.returncode == 0, done.stderr
    asked = subprocess.run(["sh", SCRIPT], capture_output=True, text=True, check=False)  # noqa: S603,S607
    assert asked.returncode == 2 and "usage:" in asked.stderr
    tagged = subprocess.run(
        ["sh", SCRIPT, "ghcr.io/fr0styx/kiboto:latest"], capture_output=True, text=True, check=False
    )  # noqa: S603,S607
    assert tagged.returncode == 2  # a tag can move: only a digest names one build


def test_it_installs_this_checkouts_script_from_a_checked_debian():
    text = _script()
    assert "INSTALLER=${KB_OS_INSTALLER:-$HERE/packaging/install.sh}" in text
    assert "sh /root/install.sh --image '$FIRST' --unsigned" in text  # before a build is signed
    # an update run installs the earlier release with the installer inside that release's image
    assert 'docker run --rm --entrypoint cat "$KB_OS_FROM" /app/packaging/install.sh' in text
    assert "cloud.debian.org/images/cloud/trixie/latest" in text and "SHA512SUMS" in text
    check = text.index('= "$want" ] || { say "the Debian image does not match')
    assert check < text.index("docker run -d --name")  # nothing starts from an unchecked image
    assert "-enable-kvm" in text and "[ -e /dev/kvm ]" in text


def test_every_check_runs_before_and_after_a_restart_and_a_failed_one_fails_the_run():
    text = _script()
    look = text[text.index("look() {") : text.index("\n}\n", text.index("look() {"))]
    checks = re.findall(r'^ +(?:[a-z]+\) )?check(?:_failed_units)? "([^"]+)"', look, re.M)
    assert len(checks) >= 14
    for wanted in (
        "Kiboto's service is running",
        "Kiboto's root service is running",
        "the web process runs as its own user, not as root",
        "no service of the machine has failed",
        "Docker runs",
    ):
        assert wanted in checks, wanted
    # ADR 0027: absent after a fresh install, loaded once added (or kept from an earlier release)
    assert 'present) check "ZFS is loaded and its tools answer"' in look
    assert 'absent) check "ZFS is not installed: no ZFS package, kernel headers or DKMS, no module"' in look
    # one name for each is-active: with two names systemd is satisfied by either
    assert not re.search(r"is-active -q \S+ \S+\"", look)
    after = text[text.index('stage "The installed machine"') :]
    assert after.count("\nlook\n") == 2 and "systemctl reboot" in after
    assert after.index("\nlook\n") < after.index("systemctl reboot") < after.rindex("\nlook\n")
    end = text[text.index('stage "Result"') :]
    assert 'if [ "$failed" != 0 ]; then' in end and "exit 1" in end
    assert "failed=$((failed + 1))" in text


@pytest.mark.skipif(not shutil.which("sh"), reason="no shell")
def test_a_first_sign_in_code_is_never_shown():
    text = _script()
    hide = re.search(r"^hide\(\) \{.*\}$", text, re.M).group(0)
    shown = subprocess.run(  # noqa: S603,S607
        ["sh", "-c", hide + "\nprintf 'the code:\\n    AB12-CD34-EF56\\nKiboto 2.0.6\\n' | hide"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    assert "AB12" not in shown and "(code not shown)" in shown and "Kiboto 2.0.6" in shown
    # everything read from the machine after the install goes through it
    for line in text.splitlines():
        if "install.log" in line and "tail" in line:
            assert "| hide" in line, line


def test_the_workflow_runs_it_for_one_of_kibotos_own_builds_only():
    wf = _workflow()
    on = wf.get("on") or wf.get(True)  # YAML reads a bare `on` as true
    assert "workflow_dispatch" in on and "workflow_call" in on
    job = wf["jobs"]["install"]
    assert job["runs-on"] == "ubuntu-latest" and "continue-on-error" not in str(job)
    assert job["permissions"] == {"contents": "read", "packages": "read", "actions": "read"}
    steps = job["steps"]
    runs = "\n".join(str(s.get("run", "")) for s in steps)
    assert r"^ghcr\.io/fr0styx/kiboto@sha256:[0-9a-f]{64}$" in runs
    assert 'sh scripts/os_install_check.sh "$IMAGE_REF"' in runs
    # what a person types is never put into a command line: it arrives as a value
    assert "${{ inputs.image }}" not in runs
    for step in steps:
        if "uses" in step:
            assert re.search(r"@[0-9a-f]{40}$", step["uses"]), step["uses"]  # pinned by commit


def test_no_build_is_signed_or_tagged_unless_kiboto_os_installs_from_it():
    with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
        jobs = yaml.safe_load(f)["jobs"]
    job = jobs["os-install"]
    assert job["uses"] == "./.github/workflows/os-install.yml"
    # it starts with the run (early), after only the short plan job: on every version tag and stable,
    # and on main when the push changes a Kiboto OS file (os-nightly.yml installs the rest each night)
    assert job["needs"] == ["plan"]
    assert job["if"] == (
        "github.event_name == 'push' && (startsWith(github.ref, 'refs/tags/v') || github.ref == 'refs/tags/stable'"
        " || (github.ref == 'refs/heads/main' && needs.plan.outputs.os == 'true'))"
    )
    assert job["with"]["early"] is True and "continue-on-error" not in str(job)
    assert "image" not in job.get("with", {})  # no build named: it installs the one this run built
    assert job["permissions"] == {"contents": "read", "packages": "read", "actions": "read"}
    assert "os-install" in jobs["publish"]["needs"]
    # and the workflow takes that build from the run when it is given none
    steps = _workflow()["jobs"]["install"]["steps"]
    fetch = next(s for s in steps if s.get("name") == "Download the digest")
    assert fetch["if"] == "inputs.image == '' && !inputs.early" and fetch["with"]["name"] == "digest-full"


def test_early_waits_for_this_runs_full_build_and_boots_with_the_last_main_build():
    steps = _workflow()["jobs"]["install"]["steps"]
    for name in ("Install Kiboto OS in a fresh Debian 13 and check it", "Prepare a disk for the next runs"):
        env = next(s for s in steps if s.get("name") == name)["env"]
        # QEMU from :main only while waiting; a build given by digest boots with its own
        assert (
            env["KB_OS_VM_IMAGE"]
            == "${{ steps.build.outputs.image == '--wait' && 'ghcr.io/fr0styx/kiboto:main' || '' }}"
        )
        assert env["KB_OS_IMAGE_CMD"] == 'sh scripts/ci_wait_build.sh digest-full "Build multi-arch image (full)"'
    with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
        ci = yaml.safe_load(f)["jobs"]["build-image"]
    assert ci["name"] == "Build multi-arch image (${{ matrix.variant }})"  # the job the check waits for


def test_the_waiter_installs_only_a_digest_and_stops_when_the_build_fails():
    with open(os.path.join(ROOT, "scripts", "ci_wait_build.sh"), encoding="utf-8") as f:
        src = f.read()
    assert "^sha256:[0-9a-f]{64}$" in src
    assert "completed*) echo" in src and "exit 1" in src  # failed, cancelled or skipped: no long wait
    assert "KB_WAIT_MINUTES:-40" in src


@pytest.mark.parametrize("variant", ["core", "full"])
@pytest.mark.parametrize(
    ("rows", "failure"),
    [
        ("Build multi-arch image (${{ matrix.variant }})\tcompleted\tskipped", "completed skipped"),
        (
            "Build multi-arch image (${{ matrix.variant }})\tcompleted\tskipped\n"
            "Build multi-arch image (VARIANT)\tin_progress\t",
            "",
        ),
        ("Build multi-arch image (OTHER)\tcompleted\tfailure", ""),
        ("Build multi-arch image (VARIANT)\tcompleted\tfailure", "completed failure"),
        ("Build multi-arch image (VARIANT)\tin_progress\t", ""),
        ("Build multi-arch image (VARIANT)\tcompleted\tsuccess", ""),
        ("", ""),
    ],
)
def test_waiter_recognizes_an_unexpanded_skipped_matrix(tmp_path, variant, rows, failure):
    """GitHub does not substitute the variant when an upstream build prevents matrix expansion."""
    gh = tmp_path / "gh"
    gh.write_text(
        r"""#!/bin/sh
case "$*" in
  *artifacts*) echo 0 ;;
  *jobs*) printf "%s\n" "$JOBS" ;;
  *) exit 1 ;;
esac
"""
    )
    gh.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.defpath}",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_REPOSITORY": "sample/fixture",
        "GITHUB_RUN_ID": "1",
        "KB_WAIT_MINUTES": "0",
        "JOBS": rows.replace("VARIANT", variant).replace("OTHER", "full" if variant == "core" else "core"),
    }
    script = os.path.join(ROOT, "scripts", "ci_wait_build.sh")
    name = f"Build multi-arch image ({variant})"
    r = subprocess.run(["sh", script, f"digest-{variant}", name], env=env, text=True, capture_output=True, timeout=10)
    assert r.returncode == 1 and not r.stdout
    if failure:
        assert f'"{name}" ended ({failure})' in r.stderr
    else:
        assert "after 0 minutes" in r.stderr  # keep waiting for a real digest or a terminal failure


def test_wait_needs_a_command_and_a_vm_image(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("KB_OS_")}
    r = subprocess.run(
        ["sh", os.path.join(ROOT, "scripts", "os_install_check.sh"), "--wait"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r.returncode == 2 and "KB_OS_IMAGE_CMD" in r.stderr


def test_a_tag_also_tries_an_update_and_revert_through_the_root_service():
    with open(SCRIPT, encoding="utf-8") as f:
        sh = f.read()
    step = sh[sh.index('if [ "${KB_OS_UPDATE:-0}" = 1 ]; then') : sh.index('stage "Result"')]
    assert "  update_start \\" in step and 'door.call("update.back"' in step
    assert step.index("update_start") < step.index("update.back")
    assert step.count("look") == 2  # the whole check after each switch
    assert "KIBOTO_ACCEPT_MAIN_BUILDS=1" in step and "UPDATE_SIGNATURES=off" in step  # a test machine only
    with open(WORKFLOW, encoding="utf-8") as f:
        wf = f.read()
    assert "KB_OS_UPDATE: ${{ (inputs.fast || inputs.from_last_release) && '0' || '1' }}" in wf


def test_revert_waits_until_the_update_helper_has_let_go():
    """The helper holds the update lock past Kiboto's first answer (it checks the root service,
    records the result, tidies old versions); Revert asked before then is told one is running."""
    sh = _script()
    step = sh[sh.index('if [ "${KB_OS_UPDATE:-0}" = 1 ]; then') : sh.index('stage "Result"')]
    waits = [m.start() for m in re.finditer(r"update_done \|\|", step)]
    assert len(waits) == 2
    assert step.index("update_start") < waits[0] < step.index("update.back") < waits[1]
    body = sh[sh.index("update_done() {") : sh.index("as_kiboto() {")]
    assert "flock -n /opt/kiboto/update.lock" in body and "switching.json" in body
    assert re.search(r'\[ "\$i" -gt \d+ \] && return 1', body)  # bounded


def test_a_fresh_install_takes_its_python_packages_from_the_image():
    with open(os.path.join(ROOT, "scripts", "os_install_check.sh"), encoding="utf-8") as f:
        check = f.read()
    with open(os.path.join(ROOT, "packaging", "install.sh"), encoding="utf-8") as f:
        install = f.read()
    # from the image, or from its native bundle (ADR 0027): the same packages, nothing downloaded
    assert "CODE_FROM=image" in install and 'say "Python packages: taken from the $CODE_FROM."' in install
    assert "grep -Eq 'Python packages: taken from the (image|native bundle)' /root/install.log" in check


def test_an_update_from_the_last_release_keeps_a_pool_a_shared_folder_and_a_file():
    sh = _script()
    step = sh[
        sh.index('if [ -n "${KB_OS_FROM:-}" ]; then\n  stage "A pool') : sh.index('stage "The same after a restart"')
    ]
    assert "os_upgrade_data.py make /dev/disk/by-id/virtio-KBUPGRADE1 /dev/disk/by-id/virtio-KBUPGRADE2" in step
    # this run's build is waited for only after the earlier release was installed and filled
    assert step.index("os_upgrade_data.py make") < step.index("wait_for_build") < step.index("  update_start \\")
    assert step.index("  update_start \\") < step.index("os_upgrade_data.py look")
    assert sh.count("os_upgrade_data.py look") == 2  # after the update, and again after a restart
    # this build then makes a new pool with a shared folder at once, on a drive of its own
    assert step.index("os_upgrade_data.py look") < step.index(
        "os_upgrade_data.py after /dev/disk/by-id/virtio-KBUPGRADE3"
    )
    assert "for n in 1 2 3; do" in sh
    assert "serial=KBUPGRADE$n" in sh  # two drives of their own, named by serial
    with open(os.path.join(ROOT, "scripts", "os_upgrade_data.py"), encoding="utf-8") as f:
        data = f.read()
    assert "/root/upgrade-admin" in data and "0o600" in data  # the chosen password stays on the machine
    # only the earlier release gets its pool record handed over (its known fault)
    assert "earlier_release=True" in data and data.count("earlier_release=True") == 1
    # while Kiboto restarts, a refused connection is "not up yet", not the end of the check (CI, r347)
    assert "except (urllib.error.URLError, OSError):" in data
    assert "print(password" not in data and "print(codes" not in data
    with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
        job = yaml.safe_load(f)["jobs"]["os-upgrade"]
    assert job["uses"] == "./.github/workflows/os-install.yml"
    assert job["with"] == {"early": True, "fast": True, "from_last_release": True}
    steps = {s.get("name"): s for s in _workflow()["jobs"]["install"]["steps"]}
    assert 'grep -vxF "$THIS"' in steps["Which earlier release"]["run"]  # never the version being made
    assert (
        steps["Install Kiboto OS in a fresh Debian 13 and check it"]["env"]["KB_OS_FROM"]
        == "${{ steps.from.outputs.image }}"
    )


def test_after_the_update_people_use_their_folders_and_shared_folders():
    """The checks that failed on Kiboto OS on 27 Nov run on every update check: a person's own folder,
    SMB and the page, shared-folder rights, an NFS-only share, a storage limit, the Recycle Bin."""
    sh = _script()
    step = sh[sh.index("os_upgrade_data.py after") : sh.index('stage "The same after a restart"')]
    assert '$SSH "python3 /root/os_people_trials.py" || failed=$((failed + 1))' in step
    with open(os.path.join(ROOT, "scripts", "os_people_trials.py"), encoding="utf-8") as f:
        trials = f.read()
    for check in ("opens her own folder", "over SMB", "NFS only", "1 MB limit holds over SMB", "Recycle Bin"):
        assert check in trials, check
    assert "secrets.token_urlsafe" in trials and "print(p" not in trials and "print(pw" not in trials


@pytest.mark.skipif(not shutil.which("sh"), reason="no shell")
def test_a_failed_daily_package_job_shows_what_it_logged(tmp_path):
    """apt-daily-upgrade failed once on a fresh install (7 Dec) and the restart wiped its state: the
    check now prints that unit's journal with the list of failed services."""
    text = _script()
    fn = text[text.index("failed_units() {") : text.index("\n}\n", text.index("failed_units() {")) + 3]
    look = text[text.index("look() {") : text.index("\n}\n", text.index("look() {"))]
    assert 'check_failed_units "no other service of the machine has failed" zfs' in look
    assert 'check_failed_units "no service of the machine has failed"\n' in look
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "systemctl").write_text('#!/bin/sh\nprintf "%s" "$FAILED"\n')
    (bin_ / "journalctl").write_text('#!/bin/sh\necho "logged: $*"\n')
    for f in ("systemctl", "journalctl"):
        os.chmod(bin_ / f, 0o755)

    def run(failed: str, *skip: str) -> tuple[int, str]:
        cmd = subprocess.run(
            ["sh", "-c", fn + 'failed_units "$@"', "sh", *skip], capture_output=True, text=True, check=True
        ).stdout
        env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "FAILED": failed}
        done = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env, check=False)
        return done.returncode, done.stdout

    assert run("") == (0, "")
    assert run("zfs-mount.service loaded failed failed\n", "zfs") == (0, "")
    rc, out = run("apt-daily-upgrade.service loaded failed failed\nzfs-mount.service loaded failed failed\n", "zfs")
    assert rc == 1 and "zfs-mount" not in out
    assert "apt-daily-upgrade.service loaded failed failed" in out
    assert "logged: -u apt-daily-upgrade -n 30 --no-pager" in out and "-u apt-daily -n" not in out
    rc, out = run("smbd.service loaded failed failed\n")
    assert rc == 1 and "smbd.service" in out and "logged" not in out


@pytest.mark.skipif(not shutil.which("sh"), reason="no shell")
@pytest.mark.parametrize("mode", ["finishes", "busy", "error"])
def test_install_waits_for_daily_jobs_without_stopping_services(tmp_path, mode):
    text = _script()
    wait = text.split("<<'WAIT_FOR_APT'\n", 1)[1].split("\nWAIT_FOR_APT", 1)[0]
    assert text.index("<<'WAIT_FOR_APT'") < text.index('$SSH "cat > /root/install.sh" < "$INSTALLER"')
    stubs = {
        "systemctl": """echo "$*" >> calls
case "$1" in
  stop) exit 0 ;;
  show)
    [ "$MODE" != error ] || exit 7
    if [ "$MODE" = busy ] || [ ! -f slept ]; then
      printf 'inactive\\nactivating\\n'
    else
      printf 'inactive\\ninactive\\n'
    fi ;;
  *) exit 8 ;;
esac""",
        "sleep": "echo tick >> slept",
        "fuser": "if [ ! -f locked ]; then echo held > locked; exit 0; fi; exit 1",
    }
    for name, body in stubs.items():
        path = tmp_path / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
    env = {**os.environ, "MODE": mode, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    done = subprocess.run(["sh", "-s"], input=wait, cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls[0] == "stop apt-daily.timer apt-daily-upgrade.timer"
    assert calls[1:] and all(
        c == "show --property=ActiveState --value apt-daily.service apt-daily-upgrade.service" for c in calls[1:]
    )
    if mode == "finishes":
        assert done.returncode == 0 and len(calls) == 4  # activating, then locked, then clear
    elif mode == "error":
        assert done.returncode == 7 and len(calls) == 2
    else:
        assert done.returncode == 1 and "Timed out" in done.stderr and len(calls) == 121
