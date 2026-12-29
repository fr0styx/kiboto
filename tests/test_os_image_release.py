"""A release makes the image-based install image beside its usual one (ADR 0027): the finished system is
built where nothing can be signed, the release job signs the list of the image's files and checks it
without running anything that is on it (test_stick_signature.py), and a failure anywhere leaves the release
as it was."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SIGNATURE = ROOT / "scripts" / "stick_signature.sh"
TAG = "v9.9.9"
ISO, FAST = f"kiboto-{TAG}-install.iso", f"kiboto-{TAG}-install-fast.iso"


def _jobs() -> dict:
    return yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]


def _holds(condition: str, context: dict) -> bool:
    """A GitHub condition of the plain kind used here: names, ==, !=, &&, startsWith, cancelled()."""
    text = condition.replace("${{", "").replace("}}", "").strip()
    text = text.replace("&&", " and ").replace("||", " or ")
    text = re.sub(r"!(?!=)", " not ", text)
    text = re.sub(r"\b(needs|steps)\.([\w-]+)\.(result|outcome)", r"\1('\2')", text)
    text = re.sub(r"\bneeds\.([\w-]+)\.outputs\.(\w+)", r"output('\1', '\2')", text)
    text = text.replace("github.ref", "ref").replace("github.event_name", "event")
    text = text.replace("github.run_attempt", "attempt")
    names = {"startsWith": str.startswith, **context, "cancelled": lambda: context.get("cancelled", False)}
    return bool(eval(text, {"__builtins__": {}}, names))  # noqa: S307 - this repository's own workflow


# --- the jobs ------------------------------------------------------------------------------------------


def test_the_system_is_built_where_nothing_can_be_signed():
    job = _jobs()["finished-system"]
    assert job["permissions"] == {"contents": "read"} and job["needs"] == ["native-bundle"]
    text = yaml.safe_dump(job)
    assert "secrets." not in text and "cosign" not in text and "id-token" not in text
    tag = {"event": "push", "ref": f"refs/tags/{TAG}"}
    assert _holds(job["if"], tag)
    for other in ({"event": "push", "ref": "refs/heads/main"}, {"event": "push", "ref": "refs/tags/stable"}):
        assert not _holds(job["if"], other)
    assert not _holds(job["if"], {**tag, "event": "pull_request"})
    steps = {s["name"]: s for s in job["steps"]}
    # of the very image and bundle of this run
    assert steps["Download the digest"]["with"]["name"] == "digest-full"
    assert steps["Download the native bundle"]["with"]["name"] == "native-bundle"
    assert '"${{ env.IMAGE }}@$d"' in steps["Build the finished system"]["run"]
    upload = steps["Upload the finished system"]["with"]
    assert upload["if-no-files-found"] == "error" and upload["retention-days"] == 30
    assert upload["name"] == "finished-system"


@pytest.mark.parametrize("odd", ["", "link", "pipe", "folder"])
def test_nothing_but_plain_files_goes_on_to_the_job_that_signs(tmp_path, odd):
    steps = _jobs()["finished-system"]["steps"]
    names = [s["name"] for s in steps]
    assert names.index("Build the finished system") < names.index("Upload the finished system")
    makes = {
        "": "",
        "link": 'ln -s "$HOME" "$5/filesystem.record"',
        "pipe": 'mkfifo "$5/pipe"',
        "folder": 'mv "$5" real; ln -s real "$5"',
    }[odd]
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, does in (("sh", f'mkdir -p "$5"; echo x > "$5/filesystem.built"\n{makes}'), ("sha256sum", "echo 0")):
        (tools / name).write_text(f"#!/bin/bash\n{does}\n")
        (tools / name).chmod(0o755)
    (tmp_path / "digest.txt").write_text("sha256:0")
    env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    run = steps[names.index("Build the finished system")]["run"].replace("${{ env.IMAGE }}", "image")
    done = subprocess.run(["bash", "-e", "-c", run], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.returncode == (1 if odd else 0) and ("not a plain file" in done.stdout) == bool(odd), done.stderr


def test_a_failed_extra_leaves_the_release_run_green():
    job = _jobs()["finished-system"]
    assert job["continue-on-error"] is True
    # "result" may then say success for a job that failed: what counts is said by its last step
    last = job["steps"][-1]
    assert job["outputs"] == {"built": "${{ steps.built.outputs.built }}"} and last["id"] == "built"
    assert last["run"] == 'echo "built=yes" >> "$GITHUB_OUTPUT"' and "if" not in last
    assert job["steps"][-2]["name"] == "Upload the finished system"
    assert not [s["name"] for s in job["steps"] if s.get("continue-on-error")]
    release = next(s for s in _jobs()["create-release"]["steps"] if s.get("id") == "system")
    assert "needs.finished-system.outputs.built == 'yes'" in release["if"] and ".result" not in release["if"]


def test_every_long_step_ends_before_its_job_does():
    job = _jobs()["finished-system"]
    steps = [s for s in job["steps"] if s["name"] in ("Build the finished system", "Upload the finished system")]
    assert len(steps) == 2 and sum(s["timeout-minutes"] for s in steps) + 5 <= job["timeout-minutes"]
    job = _jobs()["create-release"]
    ours = [s for s in job["steps"] if s.get("id") in ("system", *MADE, "fast_upload")]
    assert len(ours) == 5 and all(s["continue-on-error"] is True for s in ours)
    # the job was done in 10 minutes before
    assert sum(s["timeout-minutes"] for s in ours) + 10 <= job["timeout-minutes"]


def test_the_job_that_can_sign_runs_nothing_out_of_the_system():
    text = yaml.safe_dump(_jobs()["create-release"])
    for word in ("chroot", "unsquashfs", "selfcheck", "mount", "sudo sh", "os-image.sh", "stick.py"):
        assert word not in text, word


NEEDED = ("publish-release", "os-upgrade", "os-secure-boot", "native-bundle")


def test_a_release_waits_for_the_same_jobs_and_does_without_the_system():
    job = _jobs()["create-release"]
    assert job["needs"] == [*NEEDED, "finished-system"]
    # the rights it had, and no more
    assert job["permissions"] == {"contents": "write", "id-token": "write", "actions": "write"}

    def goes(cancelled=False, ref=f"refs/tags/{TAG}", **results):
        state = dict.fromkeys([*NEEDED, "finished-system"], "success") | {
            k.replace("_", "-"): v for k, v in results.items()
        }
        return _holds(job["if"], {"needs": state.__getitem__, "ref": ref, "cancelled": cancelled})

    assert goes()
    for ended in ("failure", "cancelled", "skipped"):
        assert goes(finished_system=ended), ended
        for name in NEEDED:
            assert not goes(**{name.replace("-", "_"): ended}), (name, ended)
    assert not goes(cancelled=True) and not goes(ref="refs/heads/main")


def test_every_action_is_pinned():
    for name in ("finished-system", "create-release"):
        for step in _jobs()[name]["steps"]:
            assert "uses" not in step or re.search(r"@[0-9a-f]{40}$", step["uses"]), step["uses"]


# --- the release job's steps, run ---------------------------------------------------------------------

MADE = ("fast_image", "fast_sign", "fast_check")
TOOLS = {
    # build_os_image.sh and the scripts around it, by the name the step calls them with
    "sh": """case $1 in
  scripts/build_os_image.sh) echo "build $KIBOTO_OS_RELEASE $2 $3" >> "$LOG"; [ "$BREAK" != fast_image ] || exit 1; echo image > "$3" ;;
  scripts/stick_signature.sh) echo "signature $2 $4" >> "$LOG"
    case $2 in
      list) echo list > "$4" ;;
      add) [ -s "$4" ] && echo signed > "$5" ;;
      check) [ "$BREAK" != fast_check ] && [ ! -e unsigned.iso ] && [ ! -e finished-system ] && [ -s "$3" ] && echo ok ;;
    esac ;;
  *) exit 9 ;;
esac""",
    "cosign": """echo "cosign $*" >> "$LOG"; [ "$BREAK $5" != "fast_sign stick.sums" ] || exit 1
[ "$1 $2 $3 $5" = "sign-blob --yes --bundle stick.sums" ] || [ "$5" = SHA256SUMS ] || exit 9
echo signature > "$4\"""",
    "gh": """echo "gh $*" >> "$LOG"
case "$2 $BREAK" in
  "view no-release") echo "release not found" >&2; exit 1 ;;
  "view no-answer") echo "HTTP 502" >&2; exit 1 ;;
  "view"*) printf '%s\\n' $ON_IT ;;
  "upload fast_upload") case $4 in *-fast.iso) exit 1 ;; esac ;;
  "delete-asset no-delete") exit 1 ;;
esac""",
    "sha256sum": 'for f in "$@"; do echo "0  $f"; done',
}


def _run(
    tmp_path: Path, broken: str = "", built: str = "yes", image: str = "success", attempt: str = "1", on_it: str = ""
) -> tuple[dict, str]:
    """The steps of the image-based image, the checksums and the uploads as GitHub would run them, with
    stand-ins for the tools. `broken`: the step that fails; `on_it`: the files on the release."""
    job = _jobs()["create-release"]
    tools = tmp_path / "tools"
    tools.mkdir()
    for name, does in TOOLS.items():
        (tools / name).write_text(f"#!/bin/bash\n{does}\n")
        (tools / name).chmod(0o755)
    (tmp_path / "digest.txt").write_text("sha256:" + "a" * 64)
    if image == "success":
        (tmp_path / ISO).write_text("the usual image")
    log = tmp_path / "log"
    log.write_text("")
    env = os.environ | {
        "PATH": f"{tools}:{os.environ['PATH']}",
        "LOG": str(log),
        "BREAK": broken,
        "GITHUB_REF_NAME": TAG,
        "GITHUB_REPOSITORY": "fr0styx/kiboto",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "BUNDLE": "bundle",
        "ON_IT": on_it,
    }
    outcomes = {"install_image": image}
    names = [s.get("name") for s in job["steps"]]
    for step in job["steps"][names.index("Download the finished system") :]:
        condition = step.get("if", "")
        context = {
            "output": lambda job, name: built if (job, name) == ("finished-system", "built") else "",
            "steps": lambda n: outcomes.get(n, "skipped"),
            "attempt": attempt,
        }
        key = step.get("id") or step["name"]
        if condition and not _holds(condition, context):
            outcomes[key] = "skipped"
            continue
        if step["name"] in ("Create Release", "The release carries the install image", "Make it the latest release"):
            with log.open("a") as f:
                f.write(step["name"] + "\n")
            outcomes[key] = "success"
            continue
        if "uses" in step:
            assert step["name"] == "Download the finished system"
            (tmp_path / "finished-system").mkdir()
            outcomes[key] = "failure" if broken == "system" else "success"
        else:
            run = step["run"].replace("${{ env.IMAGE }}", "ghcr.io/fr0styx/kiboto")
            assert "${{" not in run, step["name"]
            done = subprocess.run(["bash", "-e", "-c", run], cwd=tmp_path, env=env, capture_output=True, text=True)
            outcomes[key] = "success" if done.returncode == 0 else "failure"
        assert outcomes[key] == "success" or step.get("continue-on-error"), (step["name"], "stops the release")
    return outcomes, log.read_text()


def test_the_image_is_signed_checked_and_only_then_listed_and_published(tmp_path):
    outcomes, log = _run(tmp_path)
    assert [outcomes[s] for s in MADE] == ["success"] * 3
    lines = log.splitlines()
    assert lines[0] == f"build {TAG} ghcr.io/fr0styx/kiboto@sha256:{'a' * 64} unsigned.iso"
    wanted = (
        "signature list",
        "cosign",
        "signature add",
        f"signature check {TAG}",
        "Create Release",
        "Make it the latest release",
        f"gh release upload {TAG} {FAST}",  # last: a slow upload holds nothing up
    )
    order = [next(i for i, x in enumerate(lines) if x.startswith(w)) for w in wanted]
    assert order == sorted(order) and order[-1] == len(lines) - 1
    assert (tmp_path / "SHA256SUMS").read_text().splitlines()[-2:] == [f"0  {ISO}", f"0  {FAST}"]
    assert (tmp_path / FAST).read_text() == "signed\n"
    # what is used up is gone, for room
    assert not [n for n in ("finished-system", "unsigned.iso", "signed.iso") if (tmp_path / n).exists()]
    assert outcomes["Is there an image-based install image?"] == "skipped"


@pytest.mark.parametrize("broken", ["system", *MADE])
def test_whatever_fails_the_release_goes_out_as_before(tmp_path, broken):
    outcomes, log = _run(tmp_path, broken)
    assert outcomes[broken] == "failure" and outcomes["fast_check"] != "success"
    assert (tmp_path / "SHA256SUMS").read_text().splitlines()[-1] == f"0  {ISO}"
    assert not (tmp_path / FAST).exists() and FAST not in log and f"gh release upload {TAG} {ISO}" in log
    assert outcomes["Is there an image-based install image?"] == "success"  # it says so


def test_a_failed_upload_is_said_and_fails_nothing(tmp_path):
    outcomes, _ = _run(tmp_path, "fast_upload")
    assert outcomes["fast_upload"] == "failure"
    assert outcomes["Is the image-based install image on the release?"] == "success"
    # by then the promotion has started: a second run would set the release back to beta
    steps = _jobs()["create-release"]["steps"]
    said = next(s["run"] for s in steps if s["name"] == "Is the image-based install image on the release?")
    assert "is fine without it" in said and "Run this job again" not in said and "Do not run this job again" in said


# --- run again -----------------------------------------------------------------------------------------

EARLIER = "Take an earlier image-based install image off the release"


@pytest.mark.parametrize("broken", ["", "fast_image"])
def test_an_earlier_image_never_stays_beside_new_checksums(tmp_path, broken):
    outcomes, log = _run(tmp_path, broken, attempt="2", on_it=f"install.sh {ISO} {FAST} SHA256SUMS")
    assert outcomes[EARLIER] == "success"
    lines = log.splitlines()
    gone = lines.index(f"gh release delete-asset {TAG} {FAST} --repo fr0styx/kiboto --yes")
    assert gone < lines.index("Create Release") and len([x for x in lines if "delete-asset" in x]) == 1


@pytest.mark.parametrize(("broken", "attempt", "on_it"), [("", "1", FAST), ("", "2", ISO), ("no-release", "2", "")])
def test_only_that_file_is_taken_off_and_only_on_a_second_run(tmp_path, broken, attempt, on_it):
    outcomes, log = _run(tmp_path, broken, attempt=attempt, on_it=on_it)
    assert "delete-asset" not in log and "Create Release" in log
    assert outcomes[EARLIER] == ("skipped" if attempt == "1" else "success")


@pytest.mark.parametrize("broken", ["no-answer", "no-delete"])
def test_one_that_cannot_be_taken_off_stops_before_the_release_is_touched(tmp_path, broken):
    with pytest.raises(AssertionError, match="stops the release"):
        _run(tmp_path, broken, attempt="2", on_it=FAST)
    assert "Create Release" not in (tmp_path / "log").read_text()


@pytest.mark.parametrize("more", [{"built": ""}, {"image": "failure"}])
def test_without_the_system_or_the_usual_image_nothing_more_is_signed(tmp_path, more):
    outcomes, log = _run(tmp_path, **more)
    assert {outcomes[s] for s in ("system", *MADE)} == {"skipped"}
    assert "stick.sums" not in log and not (tmp_path / FAST).exists()


def test_the_signature_step_never_writes_half_an_image(tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "xorriso").write_text('#!/bin/sh\necho half > "$4"\nexit 5\n')
    (tools / "xorriso").chmod(0o755)
    env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}"}
    for name in ("in.iso", "sig"):
        (tmp_path / name).write_text("x")
    out = subprocess.run(
        ["sh", SIGNATURE, "add", "in.iso", "sig", "out.iso"], cwd=tmp_path, env=env, capture_output=True
    )
    assert out.returncode == 1 and not (tmp_path / "out.iso").exists()
    for args in (["add", "in.iso", "sig", "in.iso"], ["add", "in.iso", "none", "out.iso"], ["list", "in.iso"], []):
        out = subprocess.run(["sh", SIGNATURE, *args], cwd=tmp_path, env=env, capture_output=True)
        assert out.returncode == 2 and (tmp_path / "in.iso").read_text() == "x", args
