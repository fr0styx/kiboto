"""After a release, Kiboto OS is installed from the very file people download, with the test's answers given
from outside the image (scripts/iso_start_files.sh, KB_ISO_FILE of scripts/iso_install_check.sh)."""

import gzip
import hashlib
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
START = ROOT / "scripts" / "iso_start_files.sh"
CHECK = ROOT / "scripts" / "iso_install_check.sh"
IMAGE = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64
ARGS = "vga=788 auto=true priority=high preseed/file=/cdrom/kiboto/{} --- quiet"
MENU = f"""set default=0
menuentry --hotkey=k 'Install Kiboto' {{
    set background_color=black
    linux    /install.amd/vmlinuz {ARGS.format("preseed.cfg")}
    initrd   /install.amd/gtk/initrd.gz /kiboto/brand.cpio.gz
}}
menuentry --hotkey=l 'Install Kiboto with an encrypted system disk' {{
    set background_color=black
    linux    /install.amd/vmlinuz {ARGS.format("preseed-mirror-luks.cfg")}
    initrd   /install.amd/gtk/initrd.gz /kiboto/brand.cpio.gz
}}
submenu 'More options' {{
    menuentry 'Install' {{
        linux /install.amd/vmlinuz theirs
    }}
}}
"""


def _tool(folder: Path, name: str, does: str) -> None:
    (folder / name).write_text(f"#!/bin/sh\n{does}\n")
    (folder / name).chmod(0o755)


@pytest.fixture
def published(tmp_path):
    """An install image as a folder, read by stand-ins for xorriso and cpio."""
    image, tools, answers = tmp_path / "image", tmp_path / "bin", tmp_path / "answers"
    for name, text in (
        ("boot/grub/grub.cfg", MENU),
        ("install.amd/vmlinuz", "kernel"),
        ("install.amd/gtk/initrd.gz", "<debian's>"),
        ("kiboto/brand.cpio.gz", "<kiboto's>"),
        (
            "kiboto/install.sh",
            f'KIBOTO_IMAGE="{IMAGE}"\nKIBOTO_BUNDLE="https://example.org/kiboto-v9.9.9-native-amd64.tar.zst"\n',
        ),
        ("kiboto/preseed.cfg", "d-i preseed/early_command string sh /a hooks || true; sh /b & c\n"),
        ("kiboto/preseed-mirror-luks.cfg", "d-i partman-auto/method string crypto\n"),
    ):
        (image / name).parent.mkdir(parents=True, exist_ok=True)
        (image / name).write_text(text)
    for folder in (tools, answers):
        folder.mkdir()
    _tool(
        tools,
        "xorriso",
        f"""while [ $# -gt 0 ]; do case $1 in
  -extract) cp "{image}$2" "$3"; exit $? ;;
  -find) [ ! -e "{image}$2" ] || echo "'$2'"; exit 0 ;;
esac; shift; done; exit 9""",
    )
    _tool(tools, "cpio", 'while read -r f; do if [ -f "$f" ]; then echo "[$f]"; cat "$f"; fi; done')
    (answers / "answers.cfg").write_text(
        "d-i partman/confirm boolean true\nd-i preseed/early_command string @FIRST@; look\n"
    )
    (answers / "authorized_keys").write_text("ssh-ed25519 KEY\n")
    (tmp_path / "k.iso").write_text("image")
    return tmp_path, os.environ | {"PATH": f"{tools}:{os.environ['PATH']}"}


def _start(tmp_path: Path, env: dict[str, str], disk: str = "plain"):
    args = ["sh", START, tmp_path / "k.iso", disk, tmp_path / "answers", tmp_path / "start"]
    return subprocess.run(args, env=env, capture_output=True, text=True)


def test_the_image_starts_as_from_its_menu_with_the_answers_beside_it(published):
    tmp_path, env = published
    out = _start(tmp_path, env)
    assert out.returncode == 0, out.stderr
    start = tmp_path / "start"
    # the image's own line; its answers first, and this run's after them, since the last answer counts
    assert (start / "args").read_text() == (
        'vga=788 auto=true priority=high preseed/file="file:///cdrom/kiboto/preseed.cfg'
        ' file:///kiboto-answers/answers.cfg" console=ttyS0,115200 --- quiet\n'
    )
    initrd = (start / "initrd").read_bytes()
    own = b"<debian's><kiboto's>"
    assert initrd.startswith(own)
    added = gzip.decompress(initrd[len(own) :]).decode()
    assert "[./kiboto-answers/authorized_keys]\nssh-ed25519 KEY\n" in added
    # the image's own first step still runs, whatever signs are in it
    assert "early_command string sh /a hooks || true; sh /b & c; look\n" in added
    assert (start / "kind").read_text() == "usual\n" and (start / "vmlinuz").read_text() == "kernel"
    assert IMAGE in (start / "packaging/install.sh").read_text()
    # what the check reads to know what this image's installer does; an old image may be without it
    assert not (start / "packaging/image/boot-files.sh").exists()
    (tmp_path / "image/kiboto/boot-files.sh").write_text("boot_disk() {\n")
    assert _start(tmp_path, env).returncode == 0
    assert (start / "packaging/image/boot-files.sh").read_text() == "boot_disk() {\n"


def test_the_encrypted_entry_and_the_image_based_kind_are_told_apart(published):
    tmp_path, env = published
    (tmp_path / "image/live").mkdir()
    (tmp_path / "image/live/filesystem.squashfs").write_text("x")
    assert _start(tmp_path, env, "luks").returncode == 0
    assert (
        "file:///cdrom/kiboto/preseed-mirror-luks.cfg file:///kiboto-answers" in (tmp_path / "start/args").read_text()
    )
    assert (tmp_path / "start/kind").read_text() == "image\n"
    assert "crypto" in (tmp_path / "start/packaging/image/preseed.cfg").read_text()
    assert _start(tmp_path, env, "other").returncode == 2


@pytest.mark.parametrize(
    "gone",
    ["boot/grub/grub.cfg", "install.amd/vmlinuz", "kiboto/brand.cpio.gz", "kiboto/preseed.cfg", "kiboto/install.sh"],
)
def test_an_image_without_a_part_is_said_to_be_so(published, gone):
    tmp_path, env = published
    (tmp_path / "image" / gone).unlink()
    out = _start(tmp_path, env)
    assert out.returncode == 1 and gone in out.stderr


@pytest.mark.parametrize(
    "line",
    [
        "    linux    /install.amd/vmlinuz;id theirs",
        "    linux    /install.amd/$(id) theirs",
        "    initrd   /install.amd/gtk/initrd.gz /kiboto/*.gz",
        "    initrd   /install.amd/gtk/initrd.gz|id",
        "    linux    /install.amd/vmlinuz preseed/file=/cdrom/kiboto/a|e.cfg quiet",
    ],
)
def test_a_path_in_the_start_menu_that_is_not_a_plain_one_is_refused(published, line):
    tmp_path, env = published
    kind = line.split()[0]
    menu = "\n".join(line if x.split()[:1] == [kind] else x for x in MENU.splitlines())
    (tmp_path / "image/boot/grub/grub.cfg").write_text(menu)
    out = _start(tmp_path, env)
    assert out.returncode == 1 and "is not a plain one" in out.stderr, out.stderr
    assert not (tmp_path / "start/args").exists()


def test_a_published_image_is_never_mixed_with_one_built_here(tmp_path):
    (tmp_path / "k.iso").write_text("x")
    base = {k: v for k, v in os.environ.items() if not k.startswith("KB_ISO_")} | {
        "KB_ISO_FILE": str(tmp_path / "k.iso")
    }
    for more in ("KB_ISO_ROOT", "KB_ISO_FROM", "KB_ISO_BUNDLE", "KB_ISO_TAMPER"):
        out = subprocess.run(["sh", CHECK, IMAGE], env=base | {more: "all"}, capture_output=True, text=True)
        assert out.returncode == 2 and "installed as it is" in out.stderr, more
    out = subprocess.run(["sh", CHECK, IMAGE], env=base | {"KB_ISO_FILE": "/none"}, capture_output=True, text=True)
    assert out.returncode == 2 and "no install image" in out.stderr


def test_the_check_wants_the_signature_and_the_right_kiboto():
    text = CHECK.read_text(encoding="utf-8")
    # an image-based one that was published must have been checked as a release, not asked about
    part = text[text.index('if [ "$(cat "$SRC/kind")" = image ]') :]
    assert 'STICK="kiboto: signed for v' in part[: part.index("\n  fi\n")]
    assert '[ "$(named KIBOTO_IMAGE)" != "$IMAGE" ]' in text
    # the image is only read: nothing is written to the file that was downloaded
    assert "-cdrom /vm/kiboto.iso -boot d $START" in text and "kiboto/own-build" not in START.read_text()


# --- the workflow --------------------------------------------------------------------------------------


def _jobs() -> dict:
    return yaml.safe_load((ROOT / ".github/workflows/promote.yml").read_text(encoding="utf-8"))["jobs"]


def test_both_published_files_are_installed_and_gate_promotion():
    jobs = _jobs()
    job = jobs["verify-published"]
    assert job["strategy"] == {"fail-fast": False, "matrix": {"file": ["install", "install-fast"]}}
    assert job["permissions"] == jobs["verify-iso"]["permissions"] == {"contents": "read", "packages": "read"}
    assert job["if"] == jobs["verify-iso"]["if"] and job["needs"] == ["pick"]
    assert jobs["promote"]["needs"] == ["pick", "verify-iso", "verify-published", "verify-upgrade"]
    assert "needs.verify-published.result == 'success'" in jobs["promote"]["if"]
    install = job["steps"][-1]
    assert install["env"]["KB_ISO_FILE"] == "${{ steps.image.outputs.path }}"
    assert 'iso_install_check.sh "$IMAGE@$DIGEST"' in install["run"]


INSTALL, FAST = "kiboto-v9.9.9-install.iso", "kiboto-v9.9.9-install-fast.iso"
OURS = "https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/v9.9.9"


def _download(tmp_path: Path, name: str, listed=(INSTALL, FAST), there=(INSTALL, FAST), **how):
    """The step run with stand-ins. `listed`: what SHA256SUMS names; `there`: what is on the release;
    `after`: the look at which that is so; `signer`: who signed; `sum`: the listed checksum."""
    tmp_path.mkdir(exist_ok=True)
    step = next(s for s in _jobs()["verify-published"]["steps"] if s.get("id") == "image")
    tools = tmp_path / "bin"
    tools.mkdir()
    digest = how.get("sum", hashlib.sha256(b"image\n").hexdigest())
    sums = "".join(f"{digest}  {n}\n" for n in listed) + f"{'1' * 64}  {INSTALL}.old\n"
    (tmp_path / "sums").write_text(sums)
    log = tmp_path / "log"
    _tool(
        tools,
        "gh",
        f"""echo "gh $*" >> "{log}"
if [ "$2" = view ]; then
  case "$*" in *'select(.state == "uploaded")'*) ;; *) exit 9 ;; esac
  [ "$(grep -c "^gh release view" "{log}")" -lt {how.get("after", 1)} ] || printf '%s\\n' {" ".join(there)}; exit 0
fi
while [ "$1" != -D ]; do shift; done; mkdir -p "$2"; cd "$2"; shift 2
while [ $# -gt 0 ]; do case $2 in
  SHA256SUMS) cp "{tmp_path}/sums" SHA256SUMS ;;
  SHA256SUMS.sigstore.json) echo "{how.get("signer", OURS)}" > "$2" ;;
  *) echo image > "$2" ;;
esac; shift 2; done""",
    )
    _tool(
        tools,
        "cosign",
        f'''echo "cosign $*" >> "{log}"
[ "$1 $3 $5 $7 $8" = "verify-blob --bundle --certificate-identity --certificate-oidc-issuer https://token.actions.githubusercontent.com" ] || exit 9
[ "${{2##*/}}" = SHA256SUMS ] && [ "$(cat "$4")" = "$6" ]''',
    )
    _tool(tools, "sleep", f'echo "sleep $1" >> "{log}"')
    if not Path("/usr/bin/sha256sum").exists():  # a Mac
        _tool(tools, "sha256sum", 'exec shasum -a 256 "$@"')
    env = os.environ | {
        "PATH": f"{tools}:{os.environ['PATH']}",
        "TAG": "v9.9.9",
        "FILE": name.removeprefix("kiboto-v9.9.9-").removesuffix(".iso"),
        "GITHUB_REPOSITORY": "o/r",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }
    done = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True, text=True)
    out = (tmp_path / "output").read_text() if (tmp_path / "output").exists() else ""
    return done.returncode, out, done.stdout, log.read_text()


@pytest.mark.parametrize("name", [INSTALL, FAST])
def test_the_file_is_taken_only_with_its_checksum(tmp_path, name):
    code, out, said, _ = _download(tmp_path / "a", name)
    assert code == 0 and out == f"path={tmp_path}/a/published/{name}\n", said
    code, out, _, _ = _download(tmp_path / "b", name, sum="0" * 64)
    assert code != 0 and out == ""


@pytest.mark.parametrize("signer", [OURS.replace("v9.9.9", "v9.9.8"), OURS.replace("fr0styx", "somebody"), "nobody"])
def test_the_checksums_count_only_with_this_releases_signature(tmp_path, signer):
    code, out, _, log = _download(tmp_path, INSTALL, signer=signer)
    # and nothing more is asked for before that
    assert code != 0 and out == "" and "-install.iso" not in log and "release view" not in log


def test_a_listed_image_that_is_still_on_its_way_is_waited_for(tmp_path):
    code, out, _, log = _download(tmp_path / "a", FAST, after=4)
    assert code == 0 and out.endswith(f"{FAST}\n") and log.count("sleep 20") == 3
    # as long as the release job may take for the upload, and some more
    code, out, said, log = _download(tmp_path / "b", FAST, there=(INSTALL,))
    assert code == 1 and out == "" and "::error::" in said and "not on the release" in said
    limits = {
        s.get("id"): s.get("timeout-minutes")
        for s in yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"][
            "create-release"
        ]["steps"]
    }
    waited = log.count("sleep 20") * 20 / 60
    step = next(s for s in _jobs()["verify-published"]["steps"] if s.get("id") == "image")
    assert limits["fast_upload"] + 5 <= waited < step["timeout-minutes"] - 5


def test_a_release_without_the_second_image_is_no_failure_and_without_the_first_is(tmp_path):
    code, out, said, log = _download(tmp_path / "a", FAST, listed=(INSTALL,), there=(INSTALL,))
    assert code == 0 and out == "" and "nothing to try" in said and "sleep" not in log
    code, out, said, _ = _download(tmp_path / "b", INSTALL, listed=())
    assert code == 1 and out == "" and "::error::" in said
    # the release job has looked for this one before it starts the promotion: no wait
    code, out, said, log = _download(tmp_path / "c", INSTALL, there=())
    assert code == 1 and out == "" and "::error::" in said and "sleep" not in log
    code, out, said, _ = _download(tmp_path / "d", FAST, listed=(FAST, FAST))
    assert code == 1 and out == "" and "more than once" in said


def test_the_job_has_cosign_before_it_downloads():
    steps = _jobs()["verify-published"]["steps"]
    names = [s.get("name") for s in steps]
    cosign = steps[names.index("Install cosign")]
    assert names.index("Install cosign") < names.index("Download the install image")
    assert cosign["uses"] in [s.get("uses") for s in _jobs()["promote"]["steps"]]  # the one already in use
