"""The installed machine's start menu: its entries, "More", pictures or plain titles, and the step that
puts the look in place (packaging/brand/grub, packaging/brand/apply.sh, services/boot_pictures.py)."""

import os
import re
import shutil
import subprocess
import time

import pytest
from PIL import Image

from backend.services import boot_environments as be
from backend.services import boot_pictures as bp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAND = os.path.join(ROOT, "packaging", "brand")
FONT = os.path.join(BRAND, "fonts", "AtkinsonHyperlegibleNext.ttf")
MADE = 1766235600.0  # 20 December 2025

DEBIANS_LINUX = """quiet_boot="0"
CLASS="--class debian --class gnu-linux"
boot_device_id=abcd-12
echo "menuentry '$(echo "Kiboto OS" | cat)' ${CLASS} \\$menuentry_id_option 'gnulinux-simple-$boot_device_id' {" | sed "s/^/$submenu_indentation/"
echo "	linux	/vmlinuz"
echo "}"
    echo "submenu '$(echo "Advanced options" | cat)' \\$menuentry_id_option 'gnulinux-advanced-$boot_device_id' {"
echo "	menuentry 'Kiboto OS, with Linux 6' \\$menuentry_id_option 'gnulinux-6-advanced-$boot_device_id' {"
echo "		linux	/vmlinuz-6"
echo "	}"
echo "	menuentry 'Kiboto OS, with Linux 6 (recovery mode)' \\$menuentry_id_option 'gnulinux-6-recovery-$boot_device_id' {"
echo "		linux	/vmlinuz-6 single"
echo "	}"
echo "}"
"""  # the lines Debian 13's /etc/grub.d/10_linux writes its two parts with
BIOS = "if [ x = x ]; then\n\tmenuentry \"Open this machine's BIOS\" --class kiboto-bios --id 'uefi-firmware' {\n\t\tfwsetup\n\t}\nfi\n"


def _apply():
    with open(os.path.join(BRAND, "apply.sh"), encoding="utf-8") as f:
        return f.read()


def _sh(script, **env):
    done = subprocess.run(  # noqa: S603
        ["sh", "-e"],  # noqa: S607
        input=script,
        env={"PATH": os.environ["PATH"], **env},
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def _copies(tmp_path, *copies, **more):
    """/etc/grub.d/42_kiboto_boot_envs as the backend writes it, each copy with a kernel and a version."""
    for c in copies:
        code = tmp_path / c["name"] / "opt" / "kiboto" / "releases" / "r1" / "backend"
        code.mkdir(parents=True, exist_ok=True)
        (code / "__init__.py").write_text('__version__ = "2.1.6"\n')
        current = tmp_path / c["name"] / "opt" / "kiboto" / "current"
        if not current.is_symlink():
            current.symlink_to("/opt/kiboto/releases/r1")
    path = tmp_path / "42_kiboto_boot_envs"
    text = be.grub_script(str(tmp_path), "u-1", [{**c, "kver": "6.12"} for c in copies], "ABCD-1234", "quiet", **more)
    path.write_text(text)
    path.chmod(0o755)
    return path


def _copy(n, kind="kiboto", made=MADE):
    return {"name": f"@kiboto-pre-2.2.{n}-20251220-1300", "kind": kind, "before": f"2.2.{n}", "made_at": made}


def _menu(tmp_path, copies=None, after=BIOS, more=True):
    """grub.cfg as update-grub puts it together from Kiboto's 10_linux, the copies and 99_kiboto."""
    sed = re.search(r'^  sed (-e .*?) "\$debian" > "\$tmp"$', _apply(), re.S | re.M).group(1)
    linux = subprocess.run(["sh", "-c", f"sed {sed}"], input=DEBIANS_LINUX, capture_output=True, text=True, check=True)  # noqa: S603,S607
    script = os.path.join(BRAND, "grub", "more") if more else "/nowhere/more"
    cfg = tmp_path / "grub.cfg"
    env = {"KIBOTO_COPIES": str(copies or tmp_path / "none"), "KIBOTO_CFG": str(cfg)}
    cfg.write_text(_sh(linux.stdout.replace("/usr/lib/kiboto/grub/more", script), **env) + after)
    if copies:
        text = _sh(copies.read_text(), KIBOTO_CFG=str(cfg))
        cfg.write_text(cfg.read_text() + text)
    chosen = subprocess.run(  # noqa: S603
        ["sh", os.path.join(BRAND, "grub", "99_kiboto")],  # noqa: S607
        env={"PATH": os.environ["PATH"], **env},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return cfg.read_text(), chosen


def _first_page(cfg):
    depth, out = 0, []
    for line in cfg.splitlines():
        entry = re.match(r"\s*(?:menuentry|submenu) (?:'([^']*)'|\"([^\"]*)\")", line)
        if depth == 0 and entry:
            out.append(entry.group(1) or entry.group(2))
        if depth or entry:
            depth += line.rstrip().endswith("{") - (line.strip() == "}")
    return out


def test_the_first_page_has_four_entries_in_plain_words(tmp_path):
    cfg, chosen = _menu(tmp_path, _copies(tmp_path, _copy(3), _copy(2, made=MADE - 9e5)))
    day = time.strftime("%Y-%m-%d", time.localtime(MADE))
    assert _first_page(cfg) == [
        "Kiboto OS",
        f"Kiboto as it was before the last update (2.1.6, {day})",
        "More",
        "Open this machine's BIOS",
    ]
    for picture in ("kiboto-main", "kiboto-copy", "kiboto-more", "kiboto-bios"):
        assert f"icons/{picture}.png; then" in chosen
    # everything else is under More, by the ids that starts are chosen with
    more = cfg[cfg.index("submenu 'More'") :]
    for entry in (
        "kiboto-be-@kiboto-pre-2.2.3",
        "kiboto-be-@kiboto-pre-2.2.2",
        "6-advanced-abcd-12",
        "6-recovery-abcd-12",
    ):
        assert entry in more
    assert "$menuentry_id_option 'gnulinux-advanced-abcd-12' {" in more
    assert cfg.count("--id kiboto-boot-envs") == 1  # listed once
    # GRUB's one-time choice is looked for where the copies are
    assert "set kiboto_more='gnulinux-advanced-abcd-12>'" in cfg
    assert 'set default="${kiboto_more}kiboto-boot-envs>${kiboto_once}"' in cfg
    assert cfg.index("set kiboto_more=") < cfg.index("set default=")


def test_a_machine_without_copies_has_no_empty_entry(tmp_path):
    cfg, chosen = _menu(tmp_path)
    assert _first_page(cfg) == ["Kiboto OS", "More", "Open this machine's BIOS"]
    assert "kiboto_more=" not in cfg and "kiboto-copy" not in chosen and "pictures.txt" in chosen
    assert "submenu 'More' --class kiboto-rescue " in cfg  # its picture speaks of no copies
    cfg, _ = _menu(tmp_path, _copies(tmp_path))
    assert _first_page(cfg) == ["Kiboto OS", "More", "Open this machine's BIOS"]


def test_only_a_copy_from_before_an_update_is_called_one(tmp_path):
    back = _copy(4, kind="rollback")
    assert "Kiboto as it was before the last update" not in _menu(tmp_path, _copies(tmp_path, back))[0]
    undated = _copy(5, made=0)
    cfg, _ = _menu(tmp_path, _copies(tmp_path, undated, _copy(3, kind="apt")))
    assert "kiboto-newest-copy" in cfg and f"subvol={_copy(3)['name']}" in cfg.split("submenu 'More'")[0]


def test_a_copy_newer_than_the_system_that_was_brought_back_is_not_offered_first(tmp_path, monkeypatch):
    """After "Make permanent" of an older copy the newest copy may be of a newer system than this one."""
    first = "Kiboto as it was before the last update"
    back = _copy(4, kind="rollback", made=MADE + 60)
    cfg, _ = _menu(tmp_path, _copies(tmp_path, back, _copy(3), _copy(2, made=MADE - 9e5)))
    assert first not in cfg
    for copy in (back, _copy(3), _copy(2)):
        assert f"kiboto-be-{copy['name']}" in cfg  # all of them under More
    # the system's next update makes a copy of it, and that is the one
    newer = _copy(5, made=MADE + 120)
    page = _menu(tmp_path, _copies(tmp_path, newer, back, _copy(3)))[0].split("submenu 'More'")[0]
    assert first in page and f"subvol={newer['name']}" in page
    # the same once the copy of the system before is deleted
    since = tmp_path / "main-since"
    since.write_text(f"{MADE + 60}\n")
    monkeypatch.setattr(be, "MAIN_SINCE", str(since))
    assert first not in _menu(tmp_path, _copies(tmp_path, _copy(3)))[0]
    assert first in _menu(tmp_path, _copies(tmp_path, newer, _copy(3)))[0]


@pytest.mark.parametrize(
    "other",
    [
        "menuentry 'My own system' {\n\tlinux /x\n}\n",
        "submenu 'Old menu' --id kiboto-boot-envs {\n  menuentry 'x' {\n  }\n}\n",
        "if [ 1 = 1 ]; then\n\tmenuentry 'Another' --class windows {\n\t}\nfi\n",
    ],
)
def test_an_entry_without_a_picture_gives_the_whole_menu_plain_titles(tmp_path, other):
    """pictures.txt keeps GRUB's own titles out of sight: such an entry would be an empty line."""
    assert _menu(tmp_path, after=BIOS + other)[1] == ""


def _theme_at_start(tmp_path, chosen):
    """What 99_kiboto's lines choose at a start: GRUB's own commands as shell functions."""
    commands = 'insmod() { :; }; background_color() { :; }; clear() { :; }; background_image() { [ -s "$1" ]; }\n'
    lines = re.sub(r"^(\s*)set (\w+)=", r"\1\2=", chosen, flags=re.M)
    lines = re.sub(r"\bset (kiboto_pictures=0)", r"\1", lines)
    return _sh(f'{commands}prefix={tmp_path / "boot"}\ntheme=$prefix/themes/kiboto/theme.txt\n{lines}\necho "$theme"\n')


def test_a_picture_that_cannot_be_opened_gives_the_whole_menu_plain_titles(tmp_path):
    """The pictures' theme keeps the titles out of sight: an entry without its picture was an empty line."""
    _, chosen = _menu(tmp_path, _copies(tmp_path, _copy(3)))
    theme = tmp_path / "boot" / "themes" / "kiboto"
    shutil.copytree(os.path.join(BRAND, "grub"), theme)
    assert _theme_at_start(tmp_path, chosen).strip().endswith("/pictures.txt")
    for name in ("kiboto-main", "kiboto-copy", "kiboto-more", "kiboto-bios"):
        picture = theme / "icons" / f"{name}.png"
        whole = picture.read_bytes()
        picture.unlink()
        assert _theme_at_start(tmp_path, chosen).strip().endswith("/theme.txt"), name
        picture.write_bytes(whole)
    (theme / "pictures.txt").unlink()
    assert _theme_at_start(tmp_path, chosen).strip().endswith("/theme.txt")


def test_the_titles_in_the_menu_file_are_readable_ones_and_the_pictures_are_tried_first():
    with open(os.path.join(BRAND, "grub", "pictures.txt"), encoding="utf-8") as f:
        pictures = f.read()
    with open(os.path.join(BRAND, "grub", "theme.txt"), encoding="utf-8") as f:
        plain = f.read()
    assert "icon_width = 640\n  icon_height = 60\n" in pictures and "item_icon_space = -4000" in pictures
    assert "icon_width = 1\n  icon_height = 1\n" in plain and "item_icon_space = 0" in plain
    for theme in (pictures, plain):  # "there is more than fits", on a small screen
        assert "scrollbar = true" in theme
        # GRUB draws the bar in the list's frame, which there is none of, unless it is told otherwise; and
        # its thumb is wider than the bar itself without the overlay
        assert 'scrollbar_slice = "center"' in theme and "scrollbar_thumb_overlay = true" in theme
        # an entry's picture scaled to nothing leaves an error in GRUB that stops it from drawing the bar
        assert "icon_width = 0" not in theme and "icon_height = 0" not in theme
    # Debian's settings name the plain one, so whatever goes wrong before 99_kiboto leaves that
    with open(os.path.join(BRAND, "grub", "kiboto-look.cfg"), encoding="utf-8") as f:
        assert "themes/kiboto/theme.txt" in f.read()


def test_a_menu_step_that_fails_leaves_debians_advanced_options(tmp_path):
    cfg, chosen = _menu(tmp_path, _copies(tmp_path, _copy(3)), more=False)
    assert _first_page(cfg) == [
        "Kiboto OS",
        "Advanced options",
        "Open this machine's BIOS",
        "Kiboto: start from before an update",  # the copies list themselves, as before
    ]
    assert chosen == "" and "kiboto_more=" not in cfg


def test_each_copys_picture_is_its_own_and_earlier_ones_go(tmp_path):
    folder = tmp_path / "icons"
    folder.mkdir()
    script = _copies(tmp_path, _copy(3))
    assert bp.refresh("2.2.3", FONT, str(script), str(folder)) is False  # a machine without the menu
    for name in bp.WORDS:
        shutil.copy(os.path.join(BRAND, "grub", "icons", name + ".png"), folder)
    old = folder / "kiboto-copy-kiboto-pre-2.2.2-20251201-1300.png"
    old.write_bytes(b"x")
    assert bp.refresh("2.2.3", FONT, str(script), str(folder)) is True
    mine = bp.copy_picture(_copy(3)["name"])
    assert not old.exists() and f"--class {mine} --class kiboto-copy" in script.read_text()
    for name in (mine, bp.NOW):
        with Image.open(folder / f"{name}.png") as im:
            assert im.size == bp.SIZE and im.getbbox()
    script.write_text('# kiboto picture: {"picture": "../../etc/x", "title": "a", "second": "b"}\n')
    assert bp.refresh("2.2.3", FONT, str(script), str(folder)) is True  # a name of ours or none
    assert not (folder / f"{mine}.png").exists() and (folder / "kiboto-copy.png").exists()


def test_both_lines_use_the_same_layout_even_when_raqm_is_available(monkeypatch):
    from PIL import ImageFont

    layout = []
    real = ImageFont.truetype

    def capture(*args, **kwargs):
        layout.append(kwargs.get("layout_engine"))
        return real(*args, **kwargs)

    monkeypatch.setattr(ImageFont, "truetype", capture)
    bp.draw(*bp.WORDS["kiboto-more"], FONT)
    assert layout == [ImageFont.Layout.BASIC, ImageFont.Layout.BASIC]


def test_every_word_fits_its_picture():
    """The longest day and version, and the pictures the release ships are drawn from today's words."""
    said = bp.copy_words(1790000000.0 + 0, "12.34.56")
    for title, second in [*bp.WORDS.values(), (said["title"], said["second"]), ("Kiboto OS", "Version 12.34.56")]:
        right = bp.draw(title, second, FONT).getbbox()[2]
        assert right < bp.SIZE[0] - 24, (title, second)
    for name, (title, second) in bp.WORDS.items():
        with Image.open(os.path.join(BRAND, "grub", "icons", name + ".png")) as im:
            shipped = im.convert("RGBA").getchannel("A").getbbox()
        drawn = bp.draw(title, second, FONT).getchannel("A").getbbox()
        assert all(abs(a - b) <= 2 for a, b in zip(shipped, drawn, strict=True)), name


# --- The step that puts the look in place --------------------------------------------------------

PLACES = ("/boot/grub", "/etc/", "/usr/lib/kiboto", "/usr/share/", "/var/lib/")


def _machine(tmp_path):
    """apply.sh on a folder instead of the machine, with the system's tools written down in `log`."""
    root, tools, log = tmp_path / "root", tmp_path / "bin", tmp_path / "log"
    script = _apply()
    for place in PLACES:
        script = script.replace(f'"{place}', f'"{root}{place}').replace(f" {place}", f" {root}{place}")
        script = script.replace(f"={place}", f"={root}{place}")
    (root / "etc" / "grub.d").mkdir(parents=True)
    (root / "etc" / "grub.d" / "10_linux").write_text(DEBIANS_LINUX)
    tools.mkdir()
    for name, does in {
        "update-grub": f'echo grub >> {log}; exit "${{GRUB_FAILS:-0}}"',
        "update-initramfs": f'echo initramfs >> {log}; exit "${{INITRAMFS_FAILS:-0}}"',
        "dpkg-divert": f'case $1 in --truename) f={root}/usr/lib/kiboto/grub/$(basename "$2").debian; '
        f'[ -e "$f" ] && echo "$f" || echo "$2" ;; esac',
        "plymouth-set-default-theme": f'if [ -n "${{1:-}}" ]; then echo "$1" > {root}/theme; '
        f"else cat {root}/theme 2>/dev/null; fi",
        "sync": ":",
        "df": "echo; echo x 9 9 900000",
        "sha256sum": 'cksum "$@"',
    }.items():
        (tools / name).write_text(f"#!/bin/sh\n{does}\n")
        (tools / name).chmod(0o755)

    def run(**env):
        log.write_text("")
        done = subprocess.run(  # noqa: S603
            ["sh", "-s", BRAND],  # noqa: S607
            input=script,
            env={"PATH": f"{tools}:{os.environ['PATH']}", **env},
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode, log.read_text().split(), done.stderr

    return root, run


def test_a_start_up_file_that_could_not_be_written_is_written_at_the_next_try(tmp_path):
    """The splash's files are the new ones after a failure or a power cut, so nothing "changed" the next
    time: without a note the start-up file kept the old splash for good."""
    root, run = _machine(tmp_path)
    code, did, said = run(INITRAMFS_FAILS="1")
    assert (code, did) == (1, ["grub", "initramfs"]) and "stays the one it was" in said
    assert (root / "var/lib/kiboto-brand/todo/initramfs").exists()
    assert not (root / "var/lib/kiboto-brand/todo/grub").exists()
    code, did, said = run()
    assert (code, did) == (0, ["initramfs"]), said
    assert run()[:2] == (0, [])  # in place: nothing runs
    code, did, _ = run(GRUB_FAILS="1")
    assert (code, did) == (0, [])
    (root / "boot/grub/themes/kiboto/theme.txt").write_text("damaged")
    assert run(GRUB_FAILS="1")[:2] == (1, ["grub"])
    assert run()[:2] == (0, ["grub"])


def test_a_file_that_could_not_be_written_is_an_error_and_is_written_at_the_next_try(tmp_path):
    """On a full disk the step said it was done, and Kiboto noted the look as in place for good."""
    root, run = _machine(tmp_path)
    assert run()[0] == 0
    hook = root / "etc/initramfs-tools/hooks/kiboto-plymouth"
    hook.unlink()
    hook.parent.rmdir()
    hook.parent.write_text("in the way")  # nothing can be written there
    code, _, said = run()
    assert code == 1 and "kiboto-plymouth could not be written" in said
    hook.parent.unlink()
    assert run()[:2] == (0, ["initramfs"]) and hook.exists()


def test_a_note_is_on_the_disk_before_the_first_file_changes(tmp_path):
    """A power cut in the middle: the files changed so far and the note, and the next start goes on."""
    root, run = _machine(tmp_path)
    assert run()[0] == 0
    splash = root / "usr/share/plymouth/themes/kiboto"
    for f in ("kiboto.script", "lockup.png"):
        (splash / f).unlink()
    todo = root / "var/lib/kiboto-brand/todo/initramfs"
    todo.touch()  # as it stood when the machine lost power, with all the files written
    assert run()[:2] == (0, ["initramfs"]) and not todo.exists()
    text = _apply()
    assert text.index('[ -z "${4:-}" ] || later "$4"') < text.index('cp "$1" "$2.dpkg-kiboto"')


def test_an_earlier_looks_files_go_and_the_machines_own_pictures_stay(tmp_path):
    root, run = _machine(tmp_path)
    theme, splash = root / "boot/grub/themes/kiboto", root / "usr/share/plymouth/themes/kiboto"
    hook = root / "etc/initramfs-tools/hooks/kiboto-plymouth-font"
    for f in (theme / "kbhl_c.png", theme / "icons" / "kiboto-now.png", splash / "throbber-0001.png", hook):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    assert run()[0] == 0
    assert not (theme / "kbhl_c.png").exists() and (theme / "icons" / "kiboto-now.png").exists()
    assert not (splash / "throbber-0001.png").exists() and not hook.exists()
    linux = (root / "etc/grub.d/10_linux").read_text()
    assert (
        "--class kiboto-now --class kiboto-main ${CLASS}" in linux and '/grub/more "$boot_device_id" || echo' in linux
    )
    assert (root / "usr/lib/kiboto/grub/10_linux.debian").read_text() == DEBIANS_LINUX


def test_uninstalling_takes_all_of_it_away():
    with open(os.path.join(ROOT, "packaging", "install.sh"), encoding="utf-8") as f:
        gone = f.read().split("\nuninstall()")[1]
    for path in ("/usr/lib/kiboto/grub", "/etc/grub.d/99_kiboto", "30_uefi-firmware", "/var/lib/kiboto-brand"):
        assert path in gone
