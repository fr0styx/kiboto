"""install.sh run again where Kiboto already runs hands the version to Kiboto's own updater, through
the root service as the page's update does (a copy of the data first, the new version started and
checked, the version before put back when it does not start), and says how it ended. --force keeps
the plain reinstall for repairs."""

import json
import os
import subprocess
from pathlib import Path

INSTALL = (Path(__file__).resolve().parents[1] / "packaging" / "install.sh").read_text(encoding="utf-8")


def _fn(name: str) -> str:
    start = INSTALL.index(f"\n{name}() {{") + 1
    end = INSTALL.index("\n}\n", start) + 3
    return INSTALL[start:end]


FUNCS = (
    "".join(
        _fn(n) for n in ("already_managed", "hand_off_if_managed", "update_outcome", "update_in_place", "pull_image")
    )
    + INSTALL[INSTALL.index("not_updated() {") : INSTALL.index("\n", INSTALL.index("not_updated() {")) + 1]
)


def _machine(tmp_path, *, managed=True, started=False, door_up=True, result="updated", reason="", door_says=""):
    etc, data, prefix, bin_ = (tmp_path / d for d in ("etc", "data", "opt", "bin"))
    for d in (etc, data, prefix / "current" / "venv" / "bin", bin_):
        d.mkdir(parents=True)
    if managed:
        (etc / "managed").write_text("2026-12-01T00:00:00Z\n")
    if started:
        (etc / "install-started").write_text("")
    log = tmp_path / "log"
    # the installed version's Python: the door's update.start, then (as the helper does) the result
    record = json.dumps({"result": result, "reason": reason, "reported": False})
    door = (
        f'echo "door $*" >> {log}\n'
        + (f'echo "{door_says}" >&2\nexit 1\n' if door_says else "")
        + f'python3 -I -c \'import json, sys, time; d = json.loads(sys.argv[1]); d["at"] = time.time(); '
        f"open(sys.argv[2], \"w\").write(json.dumps(d))' '{record}' {data / 'update_result.json'}\n"
    )
    py = prefix / "current" / "venv" / "bin" / "python"
    py.write_text("#!/bin/sh\n" + door)
    py.chmod(0o755)
    for name, text in {
        "systemctl": f'echo "systemctl $*" >> {log}\nexit {0 if door_up else 3}\n',
        "docker": f'echo "docker $*" >> {log}\n',
    }.items():
        (bin_ / name).write_text("#!/bin/sh\n" + text)
        (bin_ / name).chmod(0o755)
    return {"etc": etc, "data": data, "prefix": prefix, "bin": bin_, "log": log}


def _run(m, args, force=0):
    script = (
        f"set -eu\nETC={m['etc']}\nDATA={m['data']}\nPREFIX={m['prefix']}\nFORCE={force}\n"
        'say() { echo "$*"; }\nsleep() { :; }\n'
        + FUNCS
        + f"hand_off_if_managed {args}\necho 'went on with the install'\n"
    )
    env = {**os.environ, "PATH": f"{m['bin']}:{os.environ['PATH']}"}
    done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=env)
    log = m["log"].read_text() if m["log"].exists() else ""
    return done.returncode, done.stdout + done.stderr, log


IMAGE = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64


def test_a_managed_machine_is_updated_through_kibotos_updater(tmp_path):
    m = _machine(tmp_path)
    rc, out, log = _run(m, f"--image {IMAGE}")
    assert rc == 0 and "Updated: Kiboto runs the new version." in out
    assert "went on with the install" not in out  # nothing of the plain install ran
    assert f"docker pull -q {IMAGE}" in log
    assert "door -c" in log and IMAGE in log.split("door -c", 1)[1]  # the root service's update.start
    assert "systemctl is-active -q kiboto-door.service" in log
    assert "A copy of Kiboto's data" in out and "--force" in out  # it says what it does, and the way out


def test_a_new_version_that_did_not_start_is_said_and_fails(tmp_path):
    m = _machine(tmp_path, result="rolled_back", reason="it did not answer within 4 minutes")
    rc, out, _log = _run(m, f"--image {IMAGE}")
    assert rc == 1
    assert "Kiboto was not updated: the new version did not start, so the version before runs again" in out
    assert "it did not answer within 4 minutes" in out


def test_a_refusal_of_the_root_service_changes_nothing_and_says_why(tmp_path):
    m = _machine(tmp_path, door_says="Not updating: the image's signature could not be verified (no signature).")
    rc, out, _log = _run(m, f"--image {IMAGE}")
    assert rc == 1
    assert "Kiboto was not updated: Not updating: the image's signature could not be verified" in out
    assert "Nothing was changed." in out


def test_without_the_root_service_it_does_not_go_on(tmp_path):
    m = _machine(tmp_path, door_up=False)
    rc, out, log = _run(m, f"--image {IMAGE}")
    assert rc == 1 and "kiboto-door" in out and "--force" in out
    assert "docker pull" not in log and "door" not in log.replace("kiboto-door", "")


def test_a_build_of_ones_own_or_a_folder_needs_force(tmp_path):
    m = _machine(tmp_path)
    rc, out, log = _run(m, f"--image {IMAGE} --unsigned")
    assert rc == 1 and "only versions signed for a release" in out and "--force" in out and log == ""
    rc, out, log = _run(m, "--from /src")
    assert rc == 1 and "not a folder" in out and "--force" in out and log == ""


def test_force_a_fresh_machine_or_an_unfinished_install_go_on_with_the_install(tmp_path):
    rc, out, log = _run(_machine(tmp_path / "a"), f"--image {IMAGE}", force=1)
    assert rc == 0 and "went on with the install" in out and log == ""
    rc, out, log = _run(_machine(tmp_path / "b", managed=False), f"--image {IMAGE}")
    assert rc == 0 and "went on with the install" in out and log == ""
    # the install image's first start tries again after a stop: that is the install, not an update
    rc, out, log = _run(_machine(tmp_path / "c", started=True), f"--image {IMAGE}")
    assert rc == 0 and "went on with the install" in out and log == ""


def test_an_earlier_result_is_not_taken_for_this_update(tmp_path):
    f = tmp_path / "update_result.json"
    f.write_text(json.dumps({"result": "updated", "reason": "", "at": 100.0}))
    script = _fn("update_outcome") + f'update_outcome {f} "$1"\n'

    def outcome(t0):
        return subprocess.run(["sh", "-c", script, "sh", str(t0)], capture_output=True, text=True).stdout

    assert outcome(200) == ""
    assert outcome(100) == "updated\n\n"
    f.write_text("not json")
    assert outcome(0) == ""


def test_force_is_taken_wherever_it_is_given_and_the_other_words_keep_their_places():
    start = INSTALL.index("FORCE=0\nfor arg in")
    loop = INSTALL[start : INSTALL.index("\ndone\n", start) + 6]

    def parse(*args):
        script = loop + 'echo "$FORCE|$*"\n'
        return subprocess.run(["sh", "-c", script, "sh", *args], capture_output=True, text=True).stdout.strip()

    assert parse("--image", IMAGE, "--force") == f"1|--image {IMAGE}"
    assert parse("--force", "--image", IMAGE, "--unsigned") == f"1|--image {IMAGE} --unsigned"
    assert parse("--force") == "1|"
    assert parse("--image", IMAGE) == f"0|--image {IMAGE}"


def test_both_kinds_of_install_hand_off_before_anything_is_installed():
    for branch, call in (("--from)", "hand_off_if_managed --from"), ('--image | "")', "hand_off_if_managed --image")):
        part = INSTALL[INSTALL.index(branch) :]
        part = part[: part.index(";;")]
        assert part.index("must_be_this_machine") < part.index(call) < part.index("must_be_fresh")
    assert INSTALL.index("\nFORCE=0\n") < INSTALL.index('case "${1:-}" in')
