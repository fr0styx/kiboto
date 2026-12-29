"""The image-based install image checks what Kiboto put on the stick before it touches a disk (ADR 0027):
the checksum, the clock, Kiboto's signature on the list of its files, and each file against that list.
Here with stand-ins for the installer's mounts and clock; scripts/iso_install_check.sh does it in a real one
(KB_ISO_TAMPER)."""

import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.test_os_image_prototype import NOW, ROOT, STEPS, _sh, _steps_env

PART = ROOT / "packaging" / "image" / "os-image"
FIXTURES = ROOT / "tests" / "fixtures" / "sigstore"
SIGNED = (FIXTURES / "release-v2.1.4-SHA256SUMS").read_bytes()  # a real release's, as CI signed it
SIGNATURE = (FIXTURES / "release-v2.1.4-SHA256SUMS.sigstore.json").read_bytes()
DAMAGED, NOT_SIGNED, NOT_CHECKED, OWN_BUILD = 11, 12, 13, 14

_spec = importlib.util.spec_from_file_location("kiboto_stick_check", PART / "stick.py")
stick = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stick)


def _sum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


SYSTEM, LISTED = b"the system", b"the list of its files"


def _medium(tmp_path: Path) -> Path:
    """An install stick, listed by the script the build lists it with."""
    env = _steps_env(tmp_path)
    medium = tmp_path / "cdrom"
    for name, text in (
        ("kiboto/late.sh", "late\n"),
        ("kiboto/install.sh", "install\n"),
        ("kiboto/.aptignr", ""),
        ("kiboto/offline/debian/pool/a b+c~1.deb", "a package\n"),
        ("boot/grub/grub.cfg", "menu\n"),
        ("isolinux/isolinux.bin", "written anew for each image\n"),
        ("isolinux/menu.cfg", "menu\n"),
        ("pool/main/g/grub2/grub.deb", "Debian's\n"),
        ("dists/trixie/Release", "Debian's list\n"),
        (".disk/info", "Debian\n"),
    ):
        path = medium / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    if not (medium / "dists/stable").is_symlink():
        (medium / "dists/stable").symlink_to("trixie")
    out = _sh(ROOT / "scripts/stick_sums.sh", medium, _sum(SYSTEM), _sum(LISTED), env=env)
    assert out.returncode == 0, out.stderr
    (medium / "kiboto/stick.sums").write_text(out.stdout)
    (medium / "live").mkdir()
    (medium / "live/filesystem.squashfs").write_bytes(SYSTEM)
    (medium / "live/filesystem.sums").write_bytes(LISTED)
    return medium


def _look(medium: Path, release: str = "own") -> str:
    return stick.main(str(medium), release, _sum(SYSTEM), _sum(LISTED))


def _refused(medium: Path, release: str = "own") -> tuple[int, str]:
    with pytest.raises(stick.Refused) as refused:
        _look(medium, release)
    return refused.value.status, str(refused.value)


# --- the list and the stick -------------------------------------------------------------------------


def test_the_builds_list_is_the_one_the_machine_checks(tmp_path):
    medium = _medium(tmp_path)
    assert _look(medium) == "whole: every file of Kiboto on the install stick is as it was made (6 files)"
    text = (medium / "kiboto/stick.sums").read_text()
    # the start menu is listed, for a check from another computer; not what each image writes anew
    assert "  boot/grub/grub.cfg\n" in text and "isolinux.bin" not in text and "stick.sums" not in text
    # and Debian's own files, but not its links to them
    for name in ("pool/main/g/grub2/grub.deb", "dists/trixie/Release", ".disk/info"):
        assert f"  {name}\n" in text
    assert "dists/stable" not in text
    build = (ROOT / "scripts/build_os_image.sh").read_text(encoding="utf-8")
    for part in ("pool", "dists", ".disk"):
        assert f'-extract /{part} "$stick/{part}"' in build
    assert build.index("stick_sums.sh") < build.index('-map "$work/stick.sums" /kiboto/stick.sums')


def test_a_changed_added_or_missing_file_is_refused(tmp_path):
    medium = _medium(tmp_path)
    late = medium / "kiboto/late.sh"
    late.write_text("Late\n")
    assert _refused(medium) == (DAMAGED, "changed on the install stick: 'kiboto/late.sh'")
    late.unlink()
    assert _refused(medium) == (DAMAGED, "missing on the install stick: 'kiboto/late.sh'")
    late.write_text("late\n")
    for name in ("kiboto/authorized_keys", "live/more.squashfs", "kiboto/offline/debian/pool/x.deb"):
        (medium / name).write_text("")
        status, why = _refused(medium)
        assert status == DAMAGED and "not of this install image" in why and name in why
        (medium / name).unlink()
    # a link counts by itself, wherever it leads
    for name, to in (("kiboto/keys", "late.sh"), ("kiboto/more", "offline")):
        (medium / name).symlink_to(to)
        status, why = _refused(medium)
        assert status == DAMAGED and "not a plain file" in why
        (medium / name).unlink()
    for name in ("boot/grub/grub.cfg", "pool/main/g/grub2/grub.deb"):
        (medium / name).write_text("as a program that writes sticks changes it\n")
    assert _look(medium).startswith("whole: ")


@pytest.mark.parametrize("folder", ["kiboto", "live"])
def test_a_folder_that_is_a_link_or_is_gone_is_refused(tmp_path, folder):
    medium = _medium(tmp_path)
    (medium / folder).rename(medium / "good")
    if folder == "live":
        assert _refused(medium) == (DAMAGED, "missing on the install stick: 'live'")
    for to in ("good", medium / "good"):
        (medium / folder).symlink_to(to)
        assert _refused(medium) == (DAMAGED, f"{folder!r} on the install stick is not a folder")
        (medium / folder).unlink()


def test_nobody_is_told_that_the_check_stops_a_stick_changed_on_purpose():
    """Scripts of the stick run before the check, so one changed file gets round it: said where it is read."""
    first = re.search(r"early_command string (.*)", (ROOT / "packaging/image/preseed.cfg").read_text(encoding="utf-8"))
    before = re.findall(r"/cdrom/kiboto/([\w.-]+)", first[1])
    assert before == ["boot-files.sh", "stick-source.sh"]
    for file in ("packaging/image/os-image/installer.sh", "docs/adr/0027-fast-os-install.md"):
        text = " ".join((ROOT / file).read_text(encoding="utf-8").replace("\n#", "\n").replace("*", "").split())
        assert re.search(r"not protect against somebody who changes the stick on purpose", text), file
        assert all(name in text for name in before) and "one changed file is enough" in text, file
        assert "rewrites the whole stick" not in text and "stick rewritten as a whole" not in text, file


def test_the_list_must_be_this_images_and_in_order(tmp_path):
    medium = _medium(tmp_path)
    sums = medium / "kiboto/stick.sums"
    text = sums.read_text()
    for changed in (
        text.replace(_sum(SYSTEM), "0" * 64),
        text.replace(_sum(LISTED), "0" * 64),
        text.replace(f"{_sum(SYSTEM)}  live/filesystem.squashfs\n", ""),
        text + f"{'0' * 64}  kiboto/late.sh\n",  # named twice
        text + f"{'0' * 64}  kiboto/../etc/shadow\n",
        text + "not a line\n",
        text + f"{'0' * 64}  /etc/shadow\n",
        "",
    ):
        sums.write_text(changed)
        assert _refused(medium)[0] == DAMAGED, changed[-80:]
    sums.write_bytes(b"\xff\xfe")
    assert _refused(medium)[0] == DAMAGED
    sums.write_bytes(b"0" * (stick.MOST + 1))
    assert _refused(medium)[0] == DAMAGED
    sums.unlink()
    assert _refused(medium)[0] == DAMAGED


def test_a_name_the_list_cannot_hold_stops_the_build(tmp_path):
    medium = _medium(tmp_path)
    env = _steps_env(tmp_path)
    odd = [medium / "kiboto/link", medium / "kiboto/back\\slash", medium / "kiboto/two\nlines"]
    odd[0].symlink_to("late.sh")
    for path in odd:
        if path != odd[0]:
            path.write_text("")
        out = _sh(ROOT / "scripts/stick_sums.sh", medium, "a" * 64, "b" * 64, env=env)
        assert out.returncode == 1 and out.stdout == "", path
        path.unlink()
    assert _sh(ROOT / "scripts/stick_sums.sh", medium, "a" * 64, env=env).returncode == 2


# --- the signature ------------------------------------------------------------------------------------


@pytest.fixture
def signed_stick(tmp_path, monkeypatch):
    """A stick with the signed list of a real release, v2.1.4, in the place of its own."""
    medium = _medium(tmp_path)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))  # see test_fi2_native_bundle.verifier
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "path", list(sys.path))  # signer() puts the system's Kiboto first
    (medium / "kiboto/stick.sums").write_bytes(SIGNED)
    (medium / "kiboto/stick.sums.sigstore.json").write_bytes(SIGNATURE)
    return medium


@pytest.mark.real_signatures
def test_only_kibotos_signature_for_this_very_version_counts(signed_stick):
    medium = signed_stick
    # signed for v2.1.4: the signature passes, and then the list is not this stick's
    status, why = _refused(medium, "v2.1.4")
    assert status == DAMAGED and "not of this install image" in why
    status, why = _refused(medium, "v2.1.5")
    assert status == NOT_SIGNED and "not by Kiboto's build service for v2.1.5" in why and "\n" not in why
    (medium / "kiboto/stick.sums").write_bytes(SIGNED.replace(b"a", b"b", 1))
    assert _refused(medium, "v2.1.4")[0] == NOT_SIGNED
    (medium / "kiboto/stick.sums").write_bytes(SIGNED)
    signature = medium / "kiboto/stick.sums.sigstore.json"
    at = SIGNATURE.index(b'"signature"') + 40
    changed = bytes([SIGNATURE[at] ^ 1]) if chr(SIGNATURE[at] ^ 1).isalnum() else b"A"
    signature.write_bytes(SIGNATURE[:at] + changed + SIGNATURE[at + 1 :])
    assert _refused(medium, "v2.1.4")[0] == NOT_SIGNED
    signature.write_bytes(b"{not json")
    assert _refused(medium, "v2.1.4")[0] == NOT_SIGNED
    signature.unlink()
    status, why = _refused(medium, "v2.1.4")
    assert status == NOT_SIGNED and "no signature" in why


@pytest.mark.real_signatures
def test_what_is_no_version_is_no_answer(signed_stick):
    for release in ("", "main", "2.1.4", "v2.1.4 "):
        with pytest.raises(ValueError, match="not a version"):
            _look(signed_stick, release)


def test_the_signature_is_checked_where_only_the_checks_own_folder_can_be_written(signed_stick, tmp_path):
    """The installer's HOME is /, and the system the check runs in is read-only."""
    own = tmp_path / "tmp"
    own.mkdir()
    shutil.copy(PART / "stick.py", own / "stick.py")
    run = "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); sys.argv.pop(0); runpy.run_path(sys.argv[0], run_name='__main__')"
    closed = tmp_path / "closed"
    closed.write_text("")  # nothing can be made in it
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")} | {"HOME": str(closed)}
    args = [sys.executable, "-c", run, ROOT, own / "stick.py", signed_stick, "v2.1.5", _sum(SYSTEM), _sum(LISTED)]
    out = subprocess.run([str(a) for a in args], env=env, capture_output=True, text=True)
    assert out.returncode == NOT_SIGNED and "for v2.1.5" in out.stdout, out.stderr[-800:]


@pytest.mark.real_signatures
def test_another_projects_signature_from_the_same_service_is_refused(signed_stick, monkeypatch):
    """GitHub signs for every project alike: who it was made for is what counts."""
    from backend.services import image_signature

    real = image_signature.san_uris
    monkeypatch.setattr(
        image_signature, "san_uris", lambda cert: [u.replace("fr0styx/kiboto", "somebody/kiboto") for u in real(cert)]
    )
    status, why = _refused(signed_stick, "v2.1.4")
    assert status == NOT_SIGNED and "somebody/kiboto" in why


@pytest.mark.real_signatures
def test_a_signed_stick_passes_and_says_who_signed(signed_stick, monkeypatch):
    """No list of a stick is signed yet (the first is a release's): the signature is taken as good here."""
    from backend.services import native_bundle

    who = "https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/v2.1.7"
    asked = []
    monkeypatch.setattr(native_bundle, "verify_sums", lambda sums, sig, tag, v: asked.append((sums, sig, tag)) or who)
    own = _sh(
        ROOT / "scripts/stick_sums.sh", signed_stick, _sum(SYSTEM), _sum(LISTED), env=os.environ | _path(signed_stick)
    )
    (signed_stick / "kiboto/stick.sums").write_text(own.stdout)
    said = _look(signed_stick, "v2.1.7")
    assert said.startswith("signed for v2.1.7: every file of Kiboto") and said.endswith(who)
    assert asked == [(own.stdout.encode(), SIGNATURE, "v2.1.7")]
    (signed_stick / "kiboto/late.sh").write_text("Late\n")  # signed, and then changed
    assert _refused(signed_stick, "v2.1.7")[0] == DAMAGED


def _path(medium: Path) -> dict[str, str]:
    return {"PATH": f"{medium.parent}/bin:{os.environ['PATH']}"}


# --- the installer's step ---------------------------------------------------------------------------


@pytest.fixture
def machine(tmp_path):
    """The installer, with a stick in it; `chroot` runs the check's own program on the stand-in system."""
    medium = _medium(tmp_path)
    kb = tmp_path / "di/usr/lib/kiboto"
    kb.mkdir(parents=True)
    for name, text in (
        ("filesystem.sha256", _sum(SYSTEM)),
        ("filesystem.sums.sha256", _sum(LISTED)),
        ("release", "own"),
        ("made", str(NOW - 86400)),
    ):
        (kb / name).write_text(text + "\n")
    shutil.copy(PART / "stick.py", kb / "stick.py")
    # chroot <system> python3 -I /tmp/stick.py /tmp/stick ...
    (tmp_path / "bin/chroot").write_text(
        f'#!/bin/sh\necho "$2" >> "{tmp_path}/ran"\nat=$1; shift 5\nexec "{sys.executable}" -I "$at/tmp/stick.py" "$at/tmp/stick" "$@"\n'
    )
    (tmp_path / "ran").write_text("")
    return tmp_path, _steps_env_of(tmp_path), medium


def _steps_env_of(tmp_path: Path) -> dict[str, str]:
    keep = (tmp_path / "bin/chroot").read_text()
    env = _steps_env(tmp_path)
    (tmp_path / "bin/chroot").write_text(keep)
    return env


def _marks(tmp_path: Path) -> list[str]:
    left = tmp_path / "di/var/lib"
    return sorted(p.name for p in left.iterdir()) if left.exists() else []


def test_an_image_of_ones_own_is_asked_about_once_and_only_when_whole(machine):
    tmp_path, env, medium = machine
    out = _sh(STEPS, "before", env=env)
    assert out.returncode == OWN_BUILD, out.stdout + out.stderr
    assert "not made by Kiboto" in out.stdout and "refused" not in out.stdout
    assert "no disk was changed" not in out.stdout  # nothing was refused yet
    assert _marks(tmp_path) == ["kiboto-whole"]  # the system is closed again
    assert _sh(STEPS, "before", env=env).returncode == OWN_BUILD  # Stop: the next try asks again
    assert _sh(STEPS, "checked", env=env).returncode == OWN_BUILD  # and the copy does not start by another way
    assert _sh(STEPS, "accept", env=env).returncode == 0
    ran = (tmp_path / "ran").read_text()
    (medium / "kiboto/late.sh").write_text("read later, and not again here\n")
    # partman comes by again after it has set up encryption, and live-installer before the copy
    assert _sh(STEPS, "before", env=env).returncode == _sh(STEPS, "checked", env=env).returncode == 0
    assert (tmp_path / "ran").read_text() == ran


def test_there_is_no_way_round_a_refusal(machine):
    tmp_path, env, medium = machine
    assert _sh(STEPS, "accept", env=env).returncode == NOT_CHECKED  # nothing was checked
    (medium / "kiboto/late.sh").write_text("Late\n")
    out = _sh(STEPS, "before", env=env)
    assert out.returncode == DAMAGED and "refused: changed on the install stick" in out.stdout
    assert "no disk was changed" in out.stdout and _marks(tmp_path) == []
    assert _sh(STEPS, "accept", env=env).returncode == NOT_CHECKED
    # nor for a release, whatever lies where the answer is kept
    (medium / "kiboto/late.sh").write_text("late\n")
    (tmp_path / "di/usr/lib/kiboto/release").write_text("v2.1.7\n")
    (tmp_path / "di/var/lib/kiboto-whole").write_text(_sum(SYSTEM) + "\n")
    assert _sh(STEPS, "accept", env=env).returncode == NOT_CHECKED
    assert _sh(STEPS, "before", env=env).returncode != 0 and "kiboto-checked" not in _marks(tmp_path)


def test_the_checksum_comes_before_anything_of_the_system_runs(machine):
    tmp_path, env, medium = machine
    (medium / "live/filesystem.squashfs").write_bytes(b"The system")
    assert _sh(STEPS, "before", env=env).returncode == DAMAGED
    (medium / "live/filesystem.squashfs").unlink()
    assert _sh(STEPS, "before", env=env).returncode == DAMAGED
    assert (tmp_path / "ran").read_text() == ""


RELEASED = "signed for v2.1.7: every file of Kiboto on the install stick is as it was made"


@pytest.mark.parametrize(
    ("chroot", "code"),
    [
        (f"echo '{RELEASED}'", 0),
        ("echo 'signed for v2.1.6: every file'", NOT_CHECKED),  # another version than was asked about
        ("echo 'whole: every file'", NOT_CHECKED),  # what is said of an image of one's own
        ("exit 0", NOT_CHECKED),  # no answer is no yes
        (f"echo '{RELEASED}'; exit 1", NOT_CHECKED),
        (f"echo '{RELEASED}'; echo Killed >&2; exit 137", NOT_CHECKED),  # no memory left
        ("echo 'Traceback' >&2; exit 1", NOT_CHECKED),
        ("exit 127", NOT_CHECKED),  # no python3 in it
        ("echo changed; exit 11", DAMAGED),
        ("echo 'not signed'; exit 12", NOT_SIGNED),
        ("exec sleep 30", NOT_CHECKED),  # a stick that never answers
    ],
)
def test_only_a_clear_yes_passes(machine, chroot, code):
    tmp_path, env, _ = machine
    (tmp_path / "di/usr/lib/kiboto/release").write_text("v2.1.7\n")
    (tmp_path / "bin/chroot").write_text(f"#!/bin/sh\n{chroot}\n")
    began = time.monotonic()
    out = _sh(STEPS, "before", env={**env, "KIBOTO_CHECK_SECONDS": "2"})
    assert out.returncode == code and time.monotonic() - began < 20, out.stdout + out.stderr
    assert ("no disk was changed" in out.stdout) is (code != 0)
    assert _marks(tmp_path) == ([] if code else ["kiboto-checked"])


def test_a_part_of_the_check_that_is_missing_or_fails_is_a_refusal(machine):
    tmp_path, env, medium = machine
    kb = tmp_path / "di/usr/lib/kiboto"
    for name in ("release", "made", "stick.py", "filesystem.sums.sha256", "filesystem.sha256"):
        text = (kb / name).read_text()
        (kb / name).unlink()
        assert _sh(STEPS, "before", env=env).returncode in (DAMAGED, NOT_CHECKED), name
        (kb / name).write_text("")
        assert _sh(STEPS, "before", env=env).returncode in (DAMAGED, NOT_CHECKED), name
        (kb / name).write_text(text)
    for name in ("mount", "sha256sum", "date"):
        tool = tmp_path / "bin" / name
        was = tool.read_text() if tool.exists() else None
        tool.write_text("#!/bin/sh\nexit 1\n")
        tool.chmod(0o755)
        assert _sh(STEPS, "before", env=env).returncode == NOT_CHECKED, name
        if was is None:
            tool.unlink()
        else:
            tool.write_text(was)
    assert _marks(tmp_path) == []
    assert _sh(STEPS, "before", env=env).returncode == OWN_BUILD  # the next try, with all in place


@pytest.mark.parametrize("clock", [-3600, 978307200, 1559347200, NOW - 86401])
def test_a_clock_before_the_image_is_set_to_its_day(machine, clock):
    tmp_path, env, _ = machine
    (tmp_path / "now").write_text(f"{clock}\n")
    out = _sh(STEPS, "before", env=env)
    assert out.returncode == OWN_BUILD and "clock was behind" in out.stdout, out.stdout + out.stderr
    assert (tmp_path / "now").read_text() == f"{NOW - 86400}\n"


@pytest.mark.parametrize("clock", [NOW - 86400, NOW, 2366841600])
def test_a_clock_after_the_image_is_never_touched(machine, clock):
    tmp_path, env, _ = machine
    (tmp_path / "now").write_text(f"{clock}\n")
    out = _sh(STEPS, "before", env=env)
    assert out.returncode == OWN_BUILD and "clock" not in out.stdout
    assert (tmp_path / "now").read_text() == f"{clock}\n"


# --- the pages ---------------------------------------------------------------------------------------

CONFMODULE = """
db_x_loadtemplatefile() { echo "load $1" >> "$LOG"; }
db_subst() { echo "subst $*" >> "$LOG"; }
db_input() { echo "input $*" >> "$LOG"; }
db_go() { return ${GO:-0}; }
db_get() { RET=$ANSWER; }
db_set() { echo "set $*" >> "$LOG"; }
db_fset() { echo "fset $*" >> "$LOG"; }
logger() { :; }
"""


def _page(tmp_path: Path, code: int, answer: str = "stop", go: int = 0, accept: int = 0) -> tuple[int, str]:
    (tmp_path / "confmodule").write_text(CONFMODULE)
    (tmp_path / "steps").write_text(
        f"case $1 in before) exit {code} ;; accept) echo accept >> {tmp_path}/log; exit {accept} ;; esac\n"
    )
    (tmp_path / "release").write_text("v2.1.7\n")
    text = (PART / "refused.sh").read_text(encoding="utf-8")
    for was, now in (
        ("/usr/share/debconf/confmodule", tmp_path / "confmodule"),
        ("/usr/lib/kiboto/os-image.sh", tmp_path / "steps"),
        ("/usr/lib/kiboto/release", tmp_path / "release"),
    ):
        assert was in text
        text = text.replace(was, str(now))
    (tmp_path / "log").write_text("")
    out = _sh("-c", text, env={**os.environ, "LOG": str(tmp_path / "log"), "ANSWER": answer, "GO": str(go)})
    return out.returncode, (tmp_path / "log").read_text()


def test_each_ending_has_its_page_and_none_goes_on(tmp_path):
    assert _page(tmp_path, 0) == (0, "")
    for code, page in (
        (DAMAGED, "copy-refused"),
        (NOT_SIGNED, "not-signed"),
        (NOT_CHECKED, "not-checked"),
        (1, "not-checked"),
        (2, "not-checked"),
        (137, "not-checked"),
    ):
        # an answer from somewhere else opens nothing
        rc, log = _page(tmp_path, code, answer="go")
        assert rc == 1 and log.endswith(f"input critical kiboto/{page}\n") and "accept" not in log, code
        assert ("subst kiboto/not-signed VERSION 2.1.7" in log) is (code == NOT_SIGNED)


def test_an_image_of_ones_own_goes_on_only_when_chosen(tmp_path):
    rc, log = _page(tmp_path, OWN_BUILD, answer="go")
    assert rc == 0 and "input critical kiboto/own-build\naccept\n" in log
    for more in ({"answer": "stop"}, {"answer": ""}, {"answer": "go", "go": 30}, {"answer": "go", "accept": 13}):
        rc, log = _page(tmp_path, OWN_BUILD, **more)
        assert rc == 1 and "fset kiboto/own-build seen false\nset kiboto/own-build stop\n" in log, more
        assert ("accept" in log) is ("accept" in more)


def _templates() -> dict[str, dict[str, str]]:
    out = {}
    for block in (PART / "refused.templates").read_text(encoding="utf-8").strip().split("\n\n"):
        fields: dict[str, str] = {}
        name = ""
        for line in block.split("\n"):
            if line.startswith(" "):
                fields[name] += "\n" + line[1:]
            else:
                name, value = line.split(": ", 1)
                fields[name] = value
        out[fields["Template"]] = fields
    return out


def test_every_page_is_there_in_the_five_languages():
    pages = _templates()
    assert set(pages) == {
        f"kiboto/{p}" for p in ("copy-refused", "not-signed", "not-checked", "own-build", "copy-damaged")
    }
    for name, fields in pages.items():
        texts = [fields[f"Description{lang}"] for lang in ("", "-de.UTF-8", "-es.UTF-8", "-fr.UTF-8", "-zh_CN.UTF-8")]
        assert len({t.split("\n")[0] for t in texts}) == 5, name
        for text in texts:
            assert text.count("\n.\n") == texts[0].count("\n.\n"), name  # as many paragraphs
            assert text.count("${VERSION}") == texts[0].count("${VERSION}") == (name == "kiboto/not-signed")
        german = fields["Description-de.UTF-8"]
        assert not re.search(r"\b(du|dein|deine|dir|dich)\b", german, re.IGNORECASE)
    ask = pages["kiboto/own-build"]
    assert ask["Choices-C"] == "stop, go" and ask["Default"] == "stop"
    choices = {k: v for k, v in ask.items() if k.startswith("Choices")}
    assert len(choices) == 6 and all(v.count(",") == 1 for v in choices.values())
    # a plain space inside a choice makes two columns of it on the installer's screen (refused.sh)
    assert not any(" " in c for v in choices.values() for c in v.split(", "))
    # "no disk was changed" is said where it is true, and nowhere else
    assert [n for n, f in pages.items() if "No disk was changed" in f["Description"]] == [
        "kiboto/copy-refused",
        "kiboto/not-signed",
        "kiboto/not-checked",
    ]


# --- the build ---------------------------------------------------------------------------------------


def test_a_releases_image_takes_no_keys_and_no_answers(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    for f in ("squashfs", "sums", "packages", "built", "record"):
        (root / f"filesystem.{f}").write_text("x")
    (root / "live-installer.udeb").write_text("x")
    image = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64
    base = {**os.environ, "KIBOTO_OS_ROOT": str(root)}
    for more, said in (
        ({"KIBOTO_OS_RELEASE": "main"}, "not main"),
        ({"KIBOTO_OS_RELEASE": "v2.1.7\nown"}, "a version like"),
        ({"KIBOTO_OS_RELEASE": "own\nv2.1.7"}, "a version like"),
        ({"KIBOTO_OS_RELEASE": "v2.1.7", "KIBOTO_ROOT_KEYS": "k"}, "no keys"),
        ({"KIBOTO_OS_RELEASE": "v2.1.7", "KIBOTO_EXTRA_PRESEED": "k"}, "no keys"),
        ({"KIBOTO_OS_RELEASE": "v2.1.7", "KIBOTO_EXTRA_ARGS": "k"}, "no keys"),
        ({"KIBOTO_OS_RELEASE": "v2.1.7", "KIBOTO_OWN_PRESEED": "k"}, "no keys"),
    ):
        out = _sh(ROOT / "scripts/build_os_image.sh", image, tmp_path / "out.iso", env={**base, **more})
        assert out.returncode == 1 and said in out.stderr, more
    build = (ROOT / "scripts/build_os_image.sh").read_text(encoding="utf-8")
    assert "release=${KIBOTO_OS_RELEASE:-own}" in build  # what is not said to be a release is none
    for part in ("stick.py", "release", "made"):
        assert f'"$rd/usr/lib/kiboto/{part}"' in build


def test_each_way_to_spoil_an_image_has_its_refusal_and_the_right_page():
    check = (ROOT / "scripts/iso_install_check.sh").read_text(encoding="utf-8")
    spoil = (ROOT / "scripts/os_image_tamper.sh").read_text(encoding="utf-8")
    cases = re.search(r'all\) TAMPER="([a-z -]+)"', check)[1].split()
    expected = check[check.index("refused() {") : check.index('no such case: $1"')]
    pages = [f["Description"].split("\n")[0] for f in _templates().values()]
    for case in cases:
        assert re.search(rf"^    ([a-z-]+ \| )*{case}( \| [a-z-]+)*\) log=", expected, re.M), case
        assert re.search(rf"^  ([a-z-]+ \| )*{case}( \| [a-z-]+)*\)", spoil[spoil.rindex("case $case in") :], re.M), (
            case
        )
    for page in re.findall(r'(?:damaged|unsigned|page)="([A-Z][^"]+)"', expected):
        assert page in pages, page
    assert "kiboto/own-build=go" in check and "own-build" not in (ROOT / "packaging/image/preseed.cfg").read_text()
    out = subprocess.run(
        ["sh", ROOT / "scripts/os_image_tamper.sh", __file__, "nothing", os.devnull], capture_output=True
    )
    assert out.returncode == 1


def test_install_guide_says_who_checks_what():
    guide = (ROOT / "docs/KIBOTO_OS.md").read_text(encoding="utf-8")
    assert "### Who checks what" in guide
    section = guide[guide.index("### Who checks what") : guide.index("## Install on a Debian you set up yourself")]
    for phrase in (
        "SHA256SUMS",
        "kiboto/system.record",
        "kiboto/stick.sums",
        "live/filesystem.sums",
        "non-free-firmware",
        "does **not**",
        "changes the stick on purpose",
        "Debian's and Kiboto's signatures",
    ):
        assert phrase in section, phrase
    assert "rewrites the whole stick" not in guide
