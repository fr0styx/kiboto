"""The preview's entry in the start menu of the image-based install image, and the answers it starts with."""

import ast
import os
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
IMAGE = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64
OWN = ROOT / "packaging/image/os-image/preseed-own.cfg"
# stands for xorriso: gives the original image's menus, and keeps what is put on the new one
XORRISO = """#!/bin/sh
if [ "$1" = -osirrox ]; then
  while [ $# -gt 0 ]; do
    if [ "$1" = -extract ]; then
      case $2 in
        */grub.cfg) printf 'head\\nset theme=x\\ntheirs\\n' ;;
        */isolinux.cfg) printf 'timeout 0\\n' ;;
        */menu.cfg) printf 'include stdmenu.cfg\\ntheirs\\n' ;;
        *) echo theirs ;;
      esac > "$3"
      shift 2
    fi
    shift
  done
  exit 0
fi
while [ $# -gt 0 ]; do
  if [ "$1" = -map ] && [ -f "$2" ]; then mkdir -p "$KEPT$(dirname "$3")"; cp "$2" "$KEPT$3"; shift 2; fi
  shift
done
"""


@pytest.fixture
def build(tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "xorriso").write_text(XORRISO)
    (tools / "cpio").write_text("#!/bin/sh\ncat > /dev/null\n")
    for tool in tools.iterdir():
        tool.chmod(0o755)
    (tmp_path / "debian-13.8.0-amd64-netinst.iso").write_text("x")

    def go(**more):
        kept = tmp_path / f"kept{len(list(tmp_path.glob('kept*')))}"
        env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "KEPT": str(kept), **more}
        subprocess.run(
            ["sh", ROOT / "packaging/image/build-image.sh", tmp_path / "debian-13.8.0-amd64-netinst.iso", IMAGE, tmp_path / "out.iso"],
            env=env, check=True, capture_output=True, timeout=60,
        )  # fmt: skip
        return kept

    return go


def _entries(kept):
    grub = (kept / "boot/grub/grub.cfg").read_text().split("submenu ")[0]
    bios = (kept / "isolinux/kiboto.cfg").read_text()
    return (
        re.findall(r"menuentry --hotkey=(.) '([^']+)' \{\n.*\n    linux    (.*)\n", grub),
        re.findall(r"menu label (.*)\n(?:\tmenu default\n)?\tkernel .*\n\tappend (.*)\n", bios),
    )


def test_an_image_without_the_questions_has_no_entry_for_them(build):
    kept = build()
    grub, bios = _entries(kept)
    assert [e[0] for e in grub] == ["k", "l", "s"]
    assert len(bios) == 3
    assert not (kept / "kiboto/preseed-own.cfg").exists()


def test_the_preview_comes_after_debians_entries_and_never_starts_by_itself(build):
    kept = build(KIBOTO_OWN_QUESTIONS="1")
    grub, bios = _entries(kept)
    assert [e[1] for e in grub] == [e[0].replace("^", "") for e in bios]
    assert [e[0] for e in grub] == ["k", "l", "s", "p"]
    assert grub[3][1].startswith("Preview: ")
    assert "set default=0\n" in (kept / "boot/grub/grub.cfg").read_text()
    text = (kept / "isolinux/kiboto.cfg").read_text()
    assert text.count("menu default") == 1
    assert text.index("menu default") < text.index("label kibotocrypt")
    for args in (grub[3][2], bios[3][1]):
        assert "kiboto/face=own preseed/file=/cdrom/kiboto/preseed-own.cfg" in args
        assert "priority=critical DEBIAN_FRONTEND=newt fb=false" in args
    for args in [e[2] for e in grub[:3]] + [e[1] for e in bios[:3]]:
        assert "kiboto/face" not in args and "preseed-own" not in args  # Debian's own pages, as before


def _answers(text):
    """What counts for Debian's installer: the last line about each question."""
    return dict(re.findall(r"^d-i +(\S+) +\S+ *(.*)$", text, re.M))


def test_its_answers_are_todays_with_those_the_pages_need(build):
    kept = build(KIBOTO_OWN_QUESTIONS="1")
    today, own = (_answers((kept / f"kiboto/{name}.cfg").read_text()) for name in ("preseed", "preseed-own"))
    changed = {q for q in own if own[q] != today.get(q)}
    assert changed == set(_answers(OWN.read_text())) - {q for q in own if own[q] == today.get(q)}
    for question in (
        "preseed/early_command",
        "preseed/late_command",
    ):  # each of today's steps, and one of its own before
        assert own[question].startswith("sh /usr/lib/kiboto/own.sh ")
        for step in today[question].split("; "):
            assert step in own[question]
    assert own["preseed/late_command"].endswith(
        "sh /cdrom/kiboto/late.sh || { sh /usr/lib/kiboto/own.sh broken installer; false; }"
    )


def test_no_answer_names_a_disk_or_lets_anybody_sign_in(build):
    text = (build(KIBOTO_OWN_QUESTIONS="1") / "kiboto/preseed-own.cfg").read_text()
    own = _answers(text)
    assert "partman-auto/disk" not in own
    assert "/dev/" not in re.sub(r"^#.*$", "", text, flags=re.M).replace("/dev/null", "")
    assert own["passwd/root-password-crypted"] == "!"
    assert not [q for q in own if "passphrase" in q]


def test_an_image_with_the_entry_always_has_the_guard():
    build = (ROOT / "scripts/build_os_image.sh").read_text()
    assert "KIBOTO_OWN_QUESTIONS=1" in build
    assert "commit.d/00kiboto-own" in build
    assert "KIBOTO_OWN_QUESTIONS" not in (ROOT / "scripts/build_release_image.sh").read_text()


def _imports(path):
    """Every module a file imports, wherever in it, also by a name given as text."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = ".".join(path.relative_to(ROOT).with_suffix("").parts[:-1])
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            at = ".".join(package.split(".")[: len(package.split(".")) - node.level + 1]) if node.level else ""
            of = ".".join(x for x in (at, node.module) if x)
            yield from (f"{of}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def test_nothing_of_the_installed_kiboto_uses_the_installer():
    """It reads and erases disks as root. Only the install stick starts it (own.sh): not the web process, not
    the root service, not an update, not a unit of the installed system."""
    ours = ROOT / "backend/os_installer"
    files = [p for p in (ROOT / "backend").rglob("*.py") if ours not in p.parents]
    assert len(files) > 100
    for path in [*files, ROOT / "app.py"]:
        assert not [m for m in _imports(path) if "os_installer" in m], path
    named = []
    for folder in ("packaging", "scripts", "tools", "contrib"):
        for path in (ROOT / folder).rglob("*"):
            if path.is_file() and b"os_installer" in path.read_bytes():
                named.append(str(path.relative_to(ROOT)))
    # the one that starts it on the stick, and a comment where the stick is built
    assert sorted(named) == ["packaging/image/os-image/own.sh", "scripts/build_os_image.sh"]
