"""The hook that looks after the splash in the start-up file (packaging/brand/plymouth/kiboto-splash.hook),
run on a folder: an encrypted disk's passphrase is asked on this screen, so a splash that is not complete
gives way to Plymouth's plain text prompt, and the keyboard named under the passphrase is the right one."""

import hashlib
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPLASH = os.path.join(ROOT, "packaging", "brand", "plymouth")
NAMES = """! model
  pc105           Generic 105-key PC

! layout
  us              English (US)
  de              German
  ch              German (Switzerland)
  latam           Spanish (Latin American)

! variant
  dvorak          us: English (Dvorak)
  fr              ch: French (Switzerland)
  nodeadkeys      ch: German (Switzerland, no dead keys)
  nodeadkeys      de: German (no dead keys)

! option
  grp             Switching to another layout
"""


class Hook:
    def __init__(self, tmp_path):
        self.tmp, self.dest = tmp_path, tmp_path / "dest"
        self.theme = self.dest / "usr/share/plymouth/themes/kiboto"
        shutil.copytree(os.path.join(SPLASH, "kiboto"), self.theme)
        self.modules = self.dest / "usr/lib/x86_64-linux-gnu/plymouth"
        self.modules.mkdir(parents=True)
        for module in ("script.so", "label-pango.so"):
            (self.modules / module).write_text("x")
        (self.dest / "usr/bin").mkdir()
        (self.dest / "usr/bin/plymouth").write_text("x")
        self.chosen = self.dest / "etc/plymouth/plymouthd.conf"
        self.chosen.parent.mkdir(parents=True)
        self.sums = tmp_path / "sums"
        self.sums.write_text(
            "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  ./{f.name}\n" for f in sorted(self.theme.iterdir()))
        )
        (tmp_path / "functions").write_text("copy_file() { return 1; }\n")
        (tmp_path / "base.lst").write_text(NAMES)
        self.keyboard('XKBLAYOUT="de"\n')
        (tmp_path / "bin").mkdir()
        if sys.platform == "darwin":  # the same two tools with another name or another -i
            self._tool("sha256sum", 'exec shasum -a 256 --check --status --strict "$4"')
            self._tool("sed", 'if [ "$1" = -i ]; then shift; exec /usr/bin/sed -i "" "$@"; fi; exec /usr/bin/sed "$@"')

    def _tool(self, name, does):
        (self.tmp / "bin" / name).write_text(f"#!/bin/sh\n{does}\n")
        (self.tmp / "bin" / name).chmod(0o755)

    def keyboard(self, text):
        (self.tmp / "keyboard").write_text(text)

    def run(self):
        """The hook; the theme the start-up file has afterwards, and the keyboard's name on the screen."""
        self.chosen.write_text("[Daemon]\nTheme=kiboto\n")
        (self.tmp / "conf").write_text("[Daemon]\nTheme=kiboto\n")
        with open(os.path.join(SPLASH, "kiboto-splash.hook"), encoding="utf-8") as f:
            script = f.read()
        for path, here in {
            "/usr/share/initramfs-tools/hook-functions": "functions",
            "/etc/default/keyboard": "keyboard",
            "/usr/share/X11/xkb/rules/base.lst": "base.lst",
            "/usr/lib/kiboto/splash.sums": "sums",
            " /etc/plymouth/plymouthd.conf": "conf",
        }.items():
            assert path in script
            script = script.replace(path, (" " if path[0] == " " else "") + str(self.tmp / here))
        subprocess.run(  # noqa: S603
            ["sh", "-s"],  # noqa: S607
            input=script,
            env={"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "DESTDIR": str(self.dest)},
            capture_output=True,
            text=True,
            check=True,  # a hook that fails stops update-initramfs
        )
        theme = self.chosen.read_text().split("Theme=")[1].strip()
        lines = (self.theme / "kiboto.script").read_text() if (self.theme / "kiboto.script").exists() else ""
        named = [line for line in lines.splitlines() if line.startswith("keyboard = ")]
        return theme, named[0].split('"')[1] if named else ""


def test_a_whole_splash_is_used_and_names_the_keyboard(tmp_path):
    assert Hook(tmp_path).run() == ("kiboto", "German")


@pytest.mark.parametrize("broken", ["picture gone", "script cut", "script.so", "label-pango.so", "sums"])
def test_a_splash_that_is_not_complete_gives_way_to_the_text_prompt(tmp_path, broken):
    hook = Hook(tmp_path)
    if broken == "picture gone":
        (hook.theme / "dot.png").unlink()
    elif broken == "script cut":
        whole = (hook.theme / "kiboto.script").read_text()
        (hook.theme / "kiboto.script").write_text(whole[: len(whole) // 2])
    elif broken == "sums":
        hook.sums.unlink()
    else:
        (hook.modules / broken).unlink()
    # "text" is the theme Debian's plymouth package brings and puts in every start-up file
    assert hook.run()[0] == "text"


def test_an_earlier_releases_theme_is_not_judged(tmp_path):
    """After going back to a release from before the script theme this hook stays: its sums are not that
    theme's, and the splash that worked was taken away."""
    hook = Hook(tmp_path)
    (hook.theme / "kiboto.plymouth").write_text("[Plymouth Theme]\nName=Kiboto\nModuleName=two-step\n")
    (hook.theme / "kiboto.script").unlink()
    assert hook.run()[0] == "kiboto"


@pytest.mark.parametrize(
    ("keyboard", "name"),
    [
        ('XKBLAYOUT="ch"\nXKBVARIANT=""\n', "German (Switzerland)"),
        ('XKBLAYOUT="ch"\nXKBVARIANT="fr"\n', "French (Switzerland)"),
        ('XKBLAYOUT="us"\nXKBVARIANT="dvorak"\n', "English (Dvorak)"),
        ("XKBLAYOUT=de\nXKBVARIANT=nodeadkeys\n", "German (no dead keys)"),
        ('XKBLAYOUT="us,de"\nXKBVARIANT=",nodeadkeys"\n', "English (US)"),  # the first one is the one in use
        ('XKBLAYOUT="latam"\n', "Spanish (Latin American)"),
        ('XKBLAYOUT="us"\nXKBVARIANT="unheard-of"\n', ""),  # no name is better than another keyboard's
        ('XKBLAYOUT="xx"\n', ""),
        ("", ""),
    ],
)
def test_the_keyboard_named_is_the_one_in_use(tmp_path, keyboard, name):
    hook = Hook(tmp_path)
    hook.keyboard(keyboard)
    assert hook.run() == ("kiboto", name)
