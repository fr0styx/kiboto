"""Debian's own boot menu scripts while Kiboto's stand in their place (packaging/brand/apply.sh) and when
Kiboto goes (packaging/install.sh --uninstall). A menu written while /etc/grub.d/10_linux is missing has no
Linux in it, and the machine does not start: whatever fails or is cut off, one of the two is there."""

import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAND = os.path.join(ROOT, "packaging", "brand")
PLACES = ("/boot/grub", "/etc/", "/usr/lib/kiboto", "/usr/share/", "/var/lib/")
LINUX = """#!/bin/sh
CLASS="--class debian"
echo "menuentry 'Debian' ${CLASS} \\$menuentry_id_option 'gnulinux-simple-1' {"
    echo "submenu 'Advanced options' \\$menuentry_id_option 'gnulinux-advanced-1' {"
"""
FIRMWARE = "#!/bin/sh\nLABEL='UEFI Firmware Settings'\necho \"menuentry '$LABEL' {\"\n"
SCRIPTS = {"10_linux": LINUX, "30_uefi-firmware": FIRMWARE}

# what each tool does here; after every command that can change a file the wrapper looks for 10_linux
TOOLS = {
    "cp": 'case "$last" in *${FULL:-nothing-is-full}*) echo "No space left on device" >&2; exit 1 ;; esac; /bin/cp "$@"',
    "mv": '/bin/mv "$@"',
    "ln": 'case "$last" in *${FULL:-nothing-is-full}*) exit 1 ;; esac; /bin/ln "$@"',
    "rm": '/bin/rm "$@"',
    "rmdir": '/bin/rmdir "$@"',
    "update-grub": 'echo grub >> "$LOG"; cat "$LINUX" 2>/dev/null | grep -q gnulinux-simple || echo "a menu without Linux" >> "$LOG"',
    "update-initramfs": 'echo initramfs >> "$LOG"',
    "dpkg-divert": """db=$DIVERTS; how=--rename to='' do=''
[ "$1" != --truename ] || { t=$(sed -n "s|^$2 ||p" "$db"); echo "${t:-$2}"; exit 0; }
while [ $# -gt 0 ]; do case $1 in
  --rename | --no-rename) how=$1 ;; --divert) to=$2; shift ;; --add | --remove) do=$1; f=$2; shift ;; esac; shift; done
[ -z "${DIVERT_FAILS:-}" ] || exit 2
if [ "$do" = --add ]; then
  echo "$f $to" >> "$db"; [ $how = --no-rename ] || [ ! -e "$f" ] || /bin/mv "$f" "$to"
else
  t=$(sed -n "s|^$f ||p" "$db"); grep -v "^$f " "$db" > "$db.new"; /bin/mv "$db.new" "$db"
  if [ $how = --rename ] && [ -n "$t" ] && [ -e "$t" ]; then [ ! -e "$f" ] || exit 2; /bin/mv "$t" "$f"; fi
fi""",
    "plymouth-set-default-theme": '[ -n "${1:-}" ] && echo "$1" > "$THEME" || cat "$THEME" 2>/dev/null; true',
    "sync": 'echo "$*" >> "$SYNCED"',
    "df": 'printf "Filesystem 1024-blocks Used Available\\nx 9 9 %s\\n" "${FREE:-900000}"',
    "sha256sum": 'cksum "$@"',
    "systemctl": ":",
}


class Machine:
    def __init__(self, tmp_path):
        self.root, self.tools, self.log = tmp_path / "root", tmp_path / "bin", tmp_path / "log"
        self.grub_d, self.kept = self.root / "etc/grub.d", self.root / "usr/lib/kiboto/grub"
        self.diverts, self.theme = tmp_path / "diverts", tmp_path / "theme"
        self.synced, self.todo = tmp_path / "synced", self.root / "var/lib/kiboto-brand/todo"
        self.grub_d.mkdir(parents=True)
        for name, text in SCRIPTS.items():
            self.write(self.grub_d / name, text)
        self.diverts.write_text("")
        # the look with one picture of each kind: each file costs a few commands, and every one is watched
        self.brand = tmp_path / "brand"
        few = ("kiboto-head.png", "kiboto-main.png", "lockup.png")
        shutil.copytree(
            BRAND, self.brand, ignore=lambda _, names: [n for n in names if n.endswith(".png") and n not in few]
        )
        self.tools.mkdir()
        for name, does in TOOLS.items():
            self.write(
                self.tools / name,
                f'#!/bin/sh\nfor last; do :; done\n( {does}\n)\ncode=$?\n[ -s "$LINUX" ] || echo "missing after {name}" >> "$LOG"\n'
                f'case "${{CUT:-}}" in {name}) case " $* " in *" --add "*) kill -9 $PPID ;; esac ;; esac\n'
                f'case "$last" in *${{CUT_AT:-nowhere}}) kill -9 $PPID ;; esac\nexit $code\n',
            )

    @staticmethod
    def write(path, text):
        path.write_text(text)
        path.chmod(0o755)

    def _run(self, script, *args, **env):
        for place in PLACES:
            for before in ('"', " ", "="):
                script = script.replace(before + place, f"{before}{self.root}{place}")
        self.log.write_text("")
        done = subprocess.run(  # noqa: S603
            ["sh", "-s", *args],  # noqa: S607
            input=script,
            env={
                "PATH": f"{self.tools}:{os.environ['PATH']}",
                "LOG": str(self.log),
                "LINUX": str(self.grub_d / "10_linux"),
                "DIVERTS": str(self.diverts),
                "SYNCED": str(self.synced),
                "THEME": str(self.theme),
                **env,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode, self.log.read_text().splitlines(), done.stderr

    def apply(self, *more, **env):
        with open(os.path.join(BRAND, "apply.sh"), encoding="utf-8") as f:
            return self._run(f.read(), str(self.brand), *more, **env)

    def files(self):
        """Every file of the system with its rights and content, but what is still noted as to be written."""
        return {
            str(p.relative_to(self.root)): (p.stat().st_mode, p.read_bytes().replace(str(self.root).encode(), b""))
            for p in self.root.rglob("*")
            if p.is_file() and self.todo not in p.parents
        }

    def uninstall(self, **env):
        """The part of `install.sh --uninstall` that takes the start-up look away, and its update-grub."""
        with open(os.path.join(ROOT, "packaging", "install.sh"), encoding="utf-8") as f:
            text = f.read().split("\nuninstall()")[1]
        look = text[text.index("  # Kiboto's start-up look") : text.index("  # the firewall's rules stay loaded")]
        grub = text[
            text.index("  if ", text.index("nft delete table inet kiboto ")) : text.index(
                "  systemctl disable --now kiboto-ssh-lan"
            )
        ]
        return self._run("set -eu\nsay() { printf '%s\\n' \"$*\" >&2; }\n" + look + grub, **env)

    def has(self, name):
        path = self.grub_d / name
        return path.read_text() if path.exists() else ""


def _never_missing(log):
    return not [line for line in log if "missing" in line or "without" in line]


def test_debians_scripts_are_never_gone_while_kibotos_take_their_place(tmp_path):
    machine = Machine(tmp_path)
    code, log, said = machine.apply()
    assert code == 0, said
    assert _never_missing(log) and "grub" in log
    for name, debians in SCRIPTS.items():
        assert "kiboto" in machine.has(name)
        assert (machine.kept / f"{name}.debian").read_text() == debians
        assert os.access(machine.grub_d / name, os.X_OK) and os.access(machine.kept / f"{name}.debian", os.X_OK)
    assert machine.apply()[:2] == (0, [])


@pytest.mark.parametrize(
    "full", ["10_linux", "etc/grub.d/10_linux", "10_linux.debian", "30_uefi-firmware", "grub/more"]
)
def test_a_full_disk_leaves_a_menu_with_linux_in_it(tmp_path, full):
    machine = Machine(tmp_path)
    code, log, _ = machine.apply(FULL=full)
    assert code != 0 and log == []  # nothing is written from files that are not all there
    assert (machine.todo / "grub").exists() and (machine.todo / "initramfs").exists()
    assert "gnulinux-simple" in machine.has("10_linux") and "menuentry" in machine.has("30_uefi-firmware")
    code, log, said = machine.apply()  # there is room again
    assert (code, log) == (0, ["grub", "initramfs"]), said
    assert "kiboto-main" in machine.has("10_linux") and "kiboto-bios" in machine.has("30_uefi-firmware")
    assert (machine.kept / "10_linux.debian").read_text() == LINUX


def test_a_cut_right_after_the_diversion_leaves_debians_script_in_its_place(tmp_path):
    """A Debian package may write the menu before Kiboto's next start."""
    machine = Machine(tmp_path)
    code, log, _ = machine.apply(CUT="dpkg-divert")
    assert code == -9 and _never_missing(log)
    assert machine.has("10_linux") == LINUX
    assert machine.apply()[0] == 0
    assert "kiboto-main" in machine.has("10_linux") and (machine.kept / "10_linux.debian").read_text() == LINUX


def test_a_machine_left_without_its_script_gets_one_before_the_menu_is_written(tmp_path):
    """The step before this one moved Debian's script away first: a machine may still stand there."""
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    (machine.grub_d / "10_linux").unlink()
    (machine.grub_d / "99_kiboto").unlink()  # something else to write a menu for
    code, log, _ = machine.apply(FULL="etc/grub.d/10_linux")
    assert code != 0 and "a menu without Linux" not in log
    code, log, _ = machine.apply(FULL="10_linux.dpkg-kiboto")  # no room for Kiboto's: Debian's again
    assert code != 0 and "a menu without Linux" not in log and machine.has("10_linux") == LINUX
    code, log, _ = machine.apply()
    assert code == 0 and "a menu without Linux" not in log and "kiboto-main" in machine.has("10_linux")
    assert (machine.kept / "10_linux.debian").read_text() == LINUX
    # nothing to make one from: the menu that works stays
    (machine.grub_d / "10_linux").unlink()
    (machine.kept / "10_linux.debian").unlink()
    (machine.grub_d / "99_kiboto").unlink()
    code, log, said = machine.apply()
    assert code != 0 and "grub" not in log and "10_linux" in said


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_a_diversion_noted_but_never_done_is_finished(tmp_path, name):
    """dpkg-divert writes its list first and moves the file second: after a cut between the two every
    later run stopped at "No such file"."""
    machine = Machine(tmp_path)
    machine.diverts.write_text(f"{machine.grub_d}/{name} {machine.kept}/{name}.debian\n")
    code, log, said = machine.apply()
    assert code == 0 and _never_missing(log), said
    assert "kiboto" in machine.has(name) and (machine.kept / f"{name}.debian").read_text() == SCRIPTS[name]
    assert f"{machine.kept}/{name}.debian" in machine.synced.read_text()
    assert machine.diverts.read_text().count(name) == 2  # listed once: the place and where it went


@pytest.mark.parametrize("file", ["icons/kiboto-main.png", "kiboto.script", "splash.sums", "91-kiboto-look.cfg"])
def test_a_file_that_could_not_be_written_stops_both_and_is_noted(tmp_path, file):
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    changed = machine.brand / "plymouth/kiboto/kiboto.script"
    changed.write_text(changed.read_text() + "# newer\n")
    for path in machine.root.rglob(os.path.basename(file)):
        path.write_text("an earlier look's")
    code, log, said = machine.apply(FULL=file)
    assert code != 0 and log == [] and "could not be written" in said
    code, log, said = machine.apply()
    assert code == 0 and "initramfs" in log, said
    assert not list(machine.todo.iterdir())
    assert machine.apply()[:2] == (0, [])


def test_a_boot_disk_without_room_is_left_as_it_is(tmp_path):
    """Debian's update-grub writes over the menu in place: on a full disk it would be cut short."""
    machine = Machine(tmp_path)
    code, log, said = machine.apply(FREE="4100")  # the menu would fit, the pictures would not
    assert code != 0 and log == [] and "too little room on /boot" in said
    assert machine.has("10_linux") == LINUX and not (machine.root / "boot/grub").exists()
    assert machine.apply()[:2] == (0, ["grub", "initramfs"])
    # filled up while the files were written
    (machine.grub_d / "99_kiboto").unlink()
    machine.write(
        machine.tools / "df",
        '#!/bin/sh\nn=$(cat "$DIVERTS.n" 2>/dev/null || echo 900000); echo 100 > "$DIVERTS.n"\n'
        'printf "Filesystem 1024-blocks Used Available\\nx 9 9 %s\\n" "$n"\n',
    )
    code, log, said = machine.apply()
    assert code != 0 and log == [] and "too little room" in said and (machine.todo / "grub").exists()


def test_what_looks_after_the_splash_is_there_before_its_files(tmp_path):
    """A kernel's update may write the start-up file after a cut half way through."""
    machine = Machine(tmp_path)
    code, log, _ = machine.apply(CUT_AT="themes/kiboto/kiboto.script")
    assert code == -9 and log == []
    assert (machine.root / "etc/initramfs-tools/hooks/kiboto-plymouth").exists()
    sums = (machine.root / "usr/lib/kiboto/splash.sums").read_text()
    assert "./kiboto.script" in sums and "./lockup.png" in sums
    assert machine.apply()[:2] == (0, ["grub", "initramfs"])


def test_a_cut_right_after_a_splash_file_leaves_the_note(tmp_path):
    """One file put right while the sums stay the same: the next start finds nothing changed, only the note."""
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    (machine.root / "usr/share/plymouth/themes/kiboto/lockup.png").write_text("damaged")
    code, log, _ = machine.apply(CUT_AT="themes/kiboto/lockup.png")
    assert code == -9 and log == [] and (machine.todo / "initramfs").exists()
    assert machine.apply()[:2] == (0, ["initramfs"])


def test_only_the_systems_own_disks_are_synced(tmp_path):
    """A sync without a name writes to every disk, and wakes the pools' drives."""
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    calls = machine.synced.read_text().splitlines()
    assert "-f / /boot" in calls and "" not in calls
    for call in calls:
        assert call == "-f / /boot" or all(str(machine.root) in name for name in call.split())


def test_nothing_half_written_is_run_as_a_menu_script(tmp_path):
    """grub-mkconfig runs every executable file in /etc/grub.d, but skips names like *.dpkg-*."""
    with open(os.path.join(BRAND, "apply.sh"), encoding="utf-8") as f:
        text = f.read()
    assert ".part" not in text and ".dpkg-kiboto" in text


def test_a_grub_update_of_debian_is_taken_over(tmp_path):
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    newer = LINUX + "echo '# newer'\n"
    machine.write(machine.kept / "10_linux.debian", newer)  # where dpkg writes it
    code, log, _ = machine.apply()
    assert (code, log) == (0, ["grub"]) and "# newer" in machine.has("10_linux")


def test_uninstalling_brings_debians_scripts_back(tmp_path):
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    code, log, said = machine.uninstall()
    assert code == 0 and _never_missing(log) and "grub" in log, said
    assert {n: machine.has(n) for n in SCRIPTS} == SCRIPTS
    assert machine.diverts.read_text() == "" and not machine.kept.exists()
    assert os.access(machine.grub_d / "10_linux", os.X_OK)
    left = [str(p.relative_to(machine.root)) for p in machine.root.rglob("*") if p.is_file()]
    assert sorted(left) == ["etc/grub.d/10_linux", "etc/grub.d/30_uefi-firmware"]


@pytest.mark.parametrize("trouble", [{"DIVERT_FAILS": "1"}, {"FULL": "10_linux"}])
def test_uninstalling_never_throws_debians_script_away(tmp_path, trouble):
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    _, log, _ = machine.uninstall(**trouble)
    assert _never_missing(log)
    kept = machine.kept / "10_linux.debian"
    assert machine.has("10_linux") == LINUX or (kept.exists() and kept.read_text() == LINUX)
    assert "gnulinux-simple" in machine.has("10_linux")
    if "DIVERT_FAILS" in trouble:  # grub's updates are still written there, so the folder has to stay
        assert machine.kept.is_dir()
    assert machine.uninstall()[0] == 0  # and once more, when it can
    assert machine.has("10_linux") == LINUX and not machine.kept.exists()


def test_uninstalling_leaves_someone_elses_diversion_alone(tmp_path):
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    elsewhere = tmp_path / "elsewhere"
    machine.diverts.write_text(f"{machine.grub_d}/10_linux {elsewhere}\n")
    _, log, _ = machine.uninstall()
    assert _never_missing(log) and machine.has("10_linux") == LINUX
    assert str(elsewhere) in machine.diverts.read_text()


def test_uninstalling_leaves_the_plain_text_splash(tmp_path):
    """Kiboto's splash goes whole: Plymouth's own text prompt then asks for an encrypted disk's passphrase."""
    machine = Machine(tmp_path)
    assert machine.apply()[0] == 0
    assert machine.theme.read_text() == "kiboto\n"
    code, log, _ = machine.uninstall()
    assert code == 0 and "initramfs" in log and machine.theme.read_text() == "text\n"
    assert not (machine.root / "etc/initramfs-tools/hooks/kiboto-plymouth").exists()
    # a splash someone else chose since stays, and nothing is written again for it
    assert machine.apply()[0] == 0
    machine.theme.write_text("another\n")
    code, log, _ = machine.uninstall()
    assert code == 0 and "initramfs" not in log and machine.theme.read_text() == "another\n"


# --- the image-based install image: apply.sh in a system that is being built, then on the machine -----


def _asked(path):
    """What a script gives apply.sh after the brand folder, from its own line."""
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        calls = re.findall(r"sh /tmp/kiboto-brand/apply\.sh /tmp/kiboto-brand((?: +[a-z]\S*)*) *(?:>>|\|\|)", f.read())
    assert len(calls) == 1, path
    return calls[0].split()


def _no_disk(machine):
    """As in the build's chroot: no menu can be made in a system without a disk (grub-probe finds none for /),
    and a start-up file made there would be thrown away."""
    for name in ("update-grub", "update-initramfs"):
        shutil.copy(machine.tools / name, machine.tools / f"{name}.real")
        machine.write(machine.tools / name, f'#!/bin/sh\necho "{name} in the build" >> "$LOG"\nexit 1\n')


def _on_the_machine(machine):
    for name in ("update-grub", "update-initramfs"):
        shutil.move(machine.tools / f"{name}.real", machine.tools / name)


def test_the_look_goes_into_a_system_without_a_disk_and_is_finished_on_the_machine(tmp_path):
    """The image-based install image's build (scripts/os_image_root.sh), then late.sh, each with its own
    line: the machine is the one an install package by package makes, and nothing is written twice."""
    for name in ("built", "today"):
        (tmp_path / name).mkdir()
    built, today = Machine(tmp_path / "built"), Machine(tmp_path / "today")
    _no_disk(built)
    code, log, said = built.apply(*_asked("scripts/os_image_root.sh"))
    assert (code, log) == (0, []), said  # neither was even tried
    assert sorted(p.name for p in built.todo.iterdir()) == ["grub", "initramfs"]
    _on_the_machine(built)
    late = _asked("packaging/image/late.sh")
    assert late == []
    assert built.apply(*late)[:2] == (0, ["grub", "initramfs"])  # each once
    assert today.apply(*late)[:2] == (0, ["grub", "initramfs"])
    assert built.files() == today.files() and "etc/grub.d/10_linux" in built.files()
    assert built.theme.read_text() == today.theme.read_text() == "kiboto\n"
    assert built.diverts.read_text().replace("built", "today") == today.diverts.read_text()
    assert not list(built.todo.iterdir())
    assert built.apply()[:2] == (0, [])  # Kiboto's own first start finds nothing to do (boot_look.py)


@pytest.mark.parametrize("trouble", ["kiboto-main.png", "kiboto.script", "diversion", "splash"])
def test_a_file_that_cannot_be_written_stops_the_build(tmp_path, trouble):
    machine = Machine(tmp_path)
    if trouble == "splash":
        machine.write(machine.tools / "plymouth-set-default-theme", "#!/bin/sh\necho text\n")
    env = {"diversion": {"DIVERT_FAILS": "1"}, "splash": {}}.get(trouble, {"FULL": trouble})
    code, log, said = machine.apply(*_asked("scripts/os_image_root.sh"), **env)
    assert code != 0 and log == [] and said


def test_without_the_word_for_it_a_menu_that_cannot_be_written_is_still_an_error(tmp_path):
    machine = Machine(tmp_path)
    _no_disk(machine)
    code, log, said = machine.apply()
    assert code != 0 and log == ["update-grub in the build", "update-initramfs in the build"]
    assert "update-grub failed" in said and sorted(p.name for p in machine.todo.iterdir()) == ["grub", "initramfs"]
    code, log, _ = machine.apply("file")  # a word it does not know changes nothing
    assert code == 2 and log == []


def test_the_build_shows_why_the_look_could_not_be_put_in_place():
    with open(os.path.join(ROOT, "scripts", "os_image_root.sh"), encoding="utf-8") as f:
        sh = f.read()
    step = sh[sh.index('chroot "$root" sh /tmp/kiboto-brand/apply.sh') :]
    assert step.index('tail -20 "$work/log" >&2') < step.index("could not be put in place")
    # and stops when a later apply.sh no longer notes what the machine still has to write
    assert "var/lib/kiboto-brand/todo/$f" in step[: step.index("done")]
