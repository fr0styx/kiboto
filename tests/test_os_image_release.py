"""A release makes the image-based install image beside its usual one (ADR 0027): the finished system is
built where nothing can be signed, the release job signs the list of the image's files and runs the
installing machine's own check on it, and a failure anywhere leaves the release as it was."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "os_image_selfcheck.sh"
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
    text = text.replace("github.ref", "ref").replace("github.event_name", "event")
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
  scripts/stick_signature.sh) echo "signature $2" >> "$LOG"; if [ "$2" = list ]; then echo list > "$4"; else [ -s "$4" ] && echo signed > "$5"; fi ;;
  *) exit 9 ;;
esac""",
    "cosign": """echo "cosign $*" >> "$LOG"; [ "$BREAK $5" != "fast_sign stick.sums" ] || exit 1
[ "$1 $2 $3 $5" = "sign-blob --yes --bundle stick.sums" ] || [ "$5" = SHA256SUMS ] || exit 9
echo signature > "$4\"""",
    "sudo": """echo "selfcheck $3 $4" >> "$LOG"; [ "$BREAK" != fast_check ] || exit 1; echo ok""",
    "gh": 'echo "gh $*" >> "$LOG"',
    "sha256sum": 'for f in "$@"; do echo "0  $f"; done',
}


def _run(tmp_path: Path, broken: str = "", system: str = "success", image: str = "success") -> tuple[dict, str]:
    """The steps of the image-based image, the checksums and the uploads as GitHub would run them, with
    stand-ins for the tools. `broken`: the step that fails."""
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
    }
    outcomes = {"install_image": image}
    names = [s.get("name") for s in job["steps"]]
    for step in job["steps"][names.index("Download the finished system") :]:
        condition = step.get("if", "")
        context = {"needs": lambda _: system, "steps": lambda n: outcomes.get(n, "skipped")}
        key = step.get("id") or step["name"]
        if condition and not _holds(condition, context):
            outcomes[key] = "skipped"
            continue
        if step["name"] in ("Create Release", "The release carries the install image", "Make it the latest release"):
            outcomes[key] = "success"
            continue
        if "uses" in step:
            assert step["name"] == "Download the finished system"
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
    order = [
        next(i for i, x in enumerate(lines) if x.startswith(w)) for w in ("signature list", "cosign", "signature add")
    ]
    assert order == sorted(order) and lines[order[2] + 1].startswith("selfcheck") and lines[order[2] + 1].endswith(TAG)
    assert (tmp_path / "SHA256SUMS").read_text().splitlines()[-2:] == [f"0  {ISO}", f"0  {FAST}"]
    assert (tmp_path / FAST).read_text() == "signed\n"
    assert [x for x in lines if x.startswith("gh release upload") and FAST in x]
    assert outcomes["Is there an image-based install image?"] == "skipped"


@pytest.mark.parametrize("broken", ["system", *MADE])
def test_whatever_fails_the_release_goes_out_as_before(tmp_path, broken):
    outcomes, log = _run(tmp_path, broken)
    assert outcomes[broken] == "failure" and outcomes["fast_check"] != "success"
    assert (tmp_path / "SHA256SUMS").read_text().splitlines()[-1] == f"0  {ISO}"
    assert not (tmp_path / FAST).exists() and FAST not in log and f"gh release upload {TAG} {ISO}" in log
    assert outcomes["Is there an image-based install image?"] == "success"  # it says so


@pytest.mark.parametrize("more", [{"system": "failure"}, {"system": "cancelled"}, {"image": "failure"}])
def test_without_the_system_or_the_usual_image_nothing_more_is_signed(tmp_path, more):
    outcomes, log = _run(tmp_path, **more)
    assert {outcomes[s] for s in ("system", *MADE)} == {"skipped"}
    assert "stick.sums" not in log and not (tmp_path / FAST).exists()


# --- the machine's own check, before anything is published ----------------------------------------------


def _image(tmp_path: Path, *, says: str = TAG, ends: int = 0, marks: bool = True) -> dict[str, str]:
    """Stand-ins for root, the mount and the installer's part of the image; its check ends with `ends`."""
    tools, part = tmp_path / "bin", tmp_path / "part/usr/lib/kiboto"
    tools.mkdir()
    part.mkdir(parents=True)
    (part / "release").write_text(says + "\n")
    (part / "filesystem.sha256").write_text("a" * 64 + "\n")
    mark = 'mkdir -p "$KIBOTO_INSTALLER_ROOT/var/lib"; cp "$KIBOTO_INSTALLER_ROOT/usr/lib/kiboto/filesystem.sha256" "$KIBOTO_INSTALLER_ROOT/var/lib/kiboto-checked"'
    (part / "os-image.sh").write_text(
        f'[ "$1" = before ] && [ -d "$KIBOTO_MEDIUM/kiboto" ] || exit 9\n{mark if marks else ":"}\nexit {ends}\n'
    )
    for name, does in (
        ("id", "echo 0"),
        (
            "mount",
            f'for at in "$@"; do :; done; mkdir -p "$at/kiboto"; echo x | gzip > "$at/kiboto/brand.cpio.gz"; echo "$at" > "{tmp_path}/at"',
        ),
        ("umount", 'rm -rf "$1/kiboto"'),
        # the parts one after the other: unpacked at the first call, no more at the second
        ("cpio", f'[ ! -e usr ] || exit 2; cp -R "{tmp_path}/part/usr" .'),
        (
            "rm",
            'for a in "$@"; do [ "$a" != --one-file-system ] || { shift; continue; }; done; exec /bin/rm -rf "${@: -1}"',
        ),
    ):
        (tools / name).write_text(f"#!/bin/bash\n{does}\n")
        (tools / name).chmod(0o755)
    (tmp_path / "image.iso").write_text("x")
    return os.environ | {"PATH": f"{tools}:{os.environ['PATH']}"}


def _selfcheck(tmp_path: Path, env: dict[str, str], release: str = TAG):
    return subprocess.run(["sh", CHECK, tmp_path / "image.iso", release], env=env, capture_output=True, text=True)


def test_an_image_a_machine_takes_passes_and_leaves_nothing_behind(tmp_path):
    out = _selfcheck(tmp_path, _image(tmp_path))
    assert out.returncode == 0 and out.stdout.endswith(f"a machine installs from this image: {TAG}, signed\n"), (
        out.stderr
    )
    assert not Path((tmp_path / "at").read_text().strip()).exists()


@pytest.mark.parametrize(
    ("image", "said"),
    [
        ({"ends": 11}, "refuse to install from this image (11)"),
        ({"ends": 12}, "(12)"),
        ({"ends": 13}, "(13)"),
        ({"ends": 14}, "(14)"),  # whole, but no release: a person would be asked
        ({"marks": False}, "left no answer"),
        ({"says": "own"}, f"says it is own, not {TAG}"),
        ({"says": "v9.9.8"}, "says it is v9.9.8"),
    ],
)
def test_an_image_a_machine_would_refuse_is_not_published(tmp_path, image, said):
    out = _selfcheck(tmp_path, _image(tmp_path, **image))
    assert out.returncode == 1 and said in out.stderr and "installs from this image" not in out.stdout


def test_the_self_check_needs_root_and_an_image(tmp_path):
    env = _image(tmp_path)
    (tmp_path / "bin/id").write_text("#!/bin/sh\necho 1000\n")
    assert "root is needed" in _selfcheck(tmp_path, env).stderr
    assert subprocess.run(["sh", CHECK, tmp_path / "none.iso", TAG], capture_output=True).returncode == 2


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
