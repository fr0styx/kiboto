"""Kiboto's look from the install image's boot menu to the installed machine's own boot menu and splash
(packaging/brand, packaging/image), and the step that keeps it current (services/boot_look.py)."""

import os
import re
import struct
import subprocess
import sys

import pytest

from backend.services import boot_look, boot_pictures

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import grub_box  # noqa: E402

BRAND = os.path.join(ROOT, "packaging", "brand")
IMAGE = os.path.join(ROOT, "packaging", "image")


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n", path
    return struct.unpack(">II", head[16:24])


def test_every_picture_is_there_at_the_size_its_place_needs():
    assert _png_size(os.path.join(BRAND, "iso", "splash.png")) == (640, 480)  # BIOS menu and Debian's menus
    for name in ("logo_debian.png", "logo_debian_dark.png"):
        assert _png_size(os.path.join(BRAND, "installer", name)) == (800, 75)  # Debian's banner size
    size = {p: _png_size(os.path.join(BRAND, "iso", f"kbhl_{p}.png")) for p in grub_box.PIECES}
    for top, middle, bottom in (("nw", "w", "sw"), ("n", "c", "s"), ("ne", "e", "se")):
        assert size[top][0] == size[middle][0] == size[bottom][0]  # one column, one width
        assert size[top][1] + size[middle][1] + size[bottom][1] == 30  # the bar is boot_menu's item_height
    assert size["nw"][1] == size["n"][1] == size["ne"][1] == 1  # GRUB's top and bottom rows: one pixel
    assert size["sw"][1] == size["s"][1] == size["se"][1] == 1
    for name in boot_pictures.WORDS:
        assert _png_size(os.path.join(BRAND, "grub", "icons", name + ".png")) == boot_pictures.SIZE


def test_the_splash_has_every_picture_it_names_and_its_words_stand_in_one_place():
    folder = os.path.join(BRAND, "plymouth", "kiboto")
    script = _read("packaging", "brand", "plymouth", "kiboto", "kiboto.script")
    named = {"machine-" + m for m in re.findall(r'face\("(\w+)"', script)} | set(
        re.findall(r'picture\("(\w+)"', script)
    )
    assert {"machine-happy", "machine-asleep", "machine-down", "machine-off", "lockup", "field"} <= named
    assert named | {"kiboto"} == {os.path.splitext(f)[0] for f in os.listdir(folder)}  # none missing, none left over
    # a later language changes the lines at the top, nothing below them
    top, rest = script.split("// --- The screen")
    assert 'STARTING = "Starting";' in top and len(re.findall(r'^[A-Z_]+ = "', top, re.M)) == 14
    assert not re.findall(r'"[A-Z][^"]*[a-z] [^"]*"', re.sub(r"//.*|.*(Atkinson|ExtraBold).*", "", rest))
    # a script that does not parse leaves an empty screen in front of a locked disk: every bracket closes
    bare = re.sub(r'//.*|"[^"\n]*"', "", script)
    assert '"' not in bare
    pairs, still_open = {")": "(", "]": "[", "}": "{"}, []
    for sign in re.findall(r"[()\[\]{}]", bare):
        if sign in pairs:
            assert still_open and still_open.pop() == pairs[sign]
        else:
            still_open.append(sign)
    assert not still_open
    for line in filter(None, (x.strip() for x in bare.splitlines())):
        assert line[-1] in ";{}" or line.startswith("if ") or line.endswith(")"), line
    # Plymouth's language keeps a function's name as its only value: "face.now = 1" takes the function away
    functions = re.findall(r"^fun (\w+)", script, re.M)
    assert not re.findall(rf"\b({'|'.join(functions)})\.\w+ *=", script)


THEMES = {  # theme file: (folder its pictures come from, where they go)
    ("iso", "kiboto"): ("iso", "build-image.sh"),
    ("iso", "kiboto-more"): ("iso", "build-image.sh"),
    ("grub", "theme.txt"): ("grub", "apply.sh"),
    ("grub", "pictures.txt"): ("grub", "apply.sh"),
}


@pytest.mark.parametrize("theme", list(THEMES), ids=lambda t: "/".join(t))
def test_every_styled_box_has_all_nine_pieces_where_grub_reads_them(theme):
    # GRUB loads nine pictures for a `*_pixmap_style = "name_*.png"` box and scales the sides and the centre;
    # with some missing it stopped the install menu on "null src bitmap in grub_video_bitmap_create_scaled"
    text = _read("packaging", "brand", *theme)
    folder, step = THEMES[theme]
    build = _read("packaging", "image", "build-image.sh")
    styles = re.findall(r'_pixmap_style = "([^"*]+)\*([^"]+)"', text)
    assert ({"kbhl_"} if folder == "iso" else {"kbox_", "kbno_"}) <= {prefix for prefix, _ in styles}
    for prefix, suffix in styles:
        for piece in grub_box.PIECES:
            name = f"{prefix}{piece}{suffix}"
            assert os.path.isfile(os.path.join(BRAND, folder, name)), name
            if step == "build-image.sh":  # the install image: each picture beside the theme file
                assert f'-map "$brand/{folder}/{name}" /boot/grub/theme/{name}' in build, name
    assert '-map "$brand/grub" /kiboto/brand/grub' in build  # where apply.sh reads them on the new system
    assert 'for f in "$B"/grub/*.png "$B"/grub/icons/*.png' in _read("packaging", "brand", "apply.sh")  # all of them


def test_the_bar_is_cut_into_nine_pieces_that_put_together_give_the_same_bar(tmp_path):
    from PIL import Image

    west = Image.new("RGBA", (6, 5), (1, 2, 3, 0))
    west.putpixel((0, 0), (9, 9, 9, 99))
    west.putpixel((5, 4), (8, 8, 8, 255))
    centre = Image.new("RGB", (2, 5), (51, 205, 184))
    east = Image.new("RGBA", (3, 5), (4, 5, 6, 128))
    east.putpixel((2, 2), (7, 7, 7, 7))
    written = grub_box.split(str(tmp_path), "bar", west, centre, east)
    assert sorted(os.path.basename(p) for p in written) == sorted(f"bar_{p}.png" for p in grub_box.PIECES)
    whole = Image.new("RGBA", (11, 5))
    y = 0
    for row in (("nw", "n", "ne"), ("w", "c", "e"), ("sw", "s", "se")):
        x = 0
        for piece in row:
            img = Image.open(tmp_path / f"bar_{piece}.png")
            whole.paste(img, (x, y))
            x += img.width
        y += img.height
    want = Image.new("RGBA", (11, 5))
    for x, img in ((0, west), (6, centre), (8, east)):
        want.paste(img.convert("RGBA"), (x, 0))
    assert whole.tobytes() == want.tobytes()
    with pytest.raises(ValueError):
        grub_box.split(str(tmp_path), "bar", west, Image.new("RGB", (2, 4)), east)


def test_the_install_menu_names_its_keys_and_every_line_fits():
    for theme in (("iso", "kiboto"), ("iso", "kiboto-more")):
        text = _read("packaging", "brand", *theme)
        lines = re.findall(r"width = (\d+)\n  height = 20\n(?:  align = \S+\n)?  text = \"([^\"]*)\"", text)
        assert len(lines) == len(re.findall(r"\+ label", text))
        for width, line in lines:
            assert len(line.replace("%d", "10")) * 8 <= int(width), line  # Unifont: 8 px a character
    keys = re.findall(r'text = "([^"]*)"', _read("packaging", "brand", "iso", "kiboto"))
    assert "Up/Down choose   Enter start   e edit" in keys
    assert "k install   l encrypted   s speech   m more" in keys


def test_the_fonts_come_with_their_licence_and_no_grub_font_file_is_used():
    fonts = os.listdir(os.path.join(BRAND, "fonts"))
    assert {"AtkinsonHyperlegibleNext.ttf", "AtkinsonHyperlegibleNext-OFL.txt"} <= set(fonts)
    assert {"AtkinsonHyperlegibleMono.ttf", "AtkinsonHyperlegibleMono-OFL.txt"} <= set(fonts)
    # Secure Boot: GRUB refuses font files from disk, so the menus name only its built-in Unifont
    for theme in THEMES:
        text = _read("packaging", "brand", *theme)
        assert set(re.findall(r'font = "([^"]+)"', text)) == {"Unifont Regular 16"}
    assert not [f for top, _, files in os.walk(BRAND) for f in files if f.endswith(".pf2")]


def test_the_install_image_carries_the_look_and_loads_it_after_debians_initrd():
    build = _read("packaging", "image", "build-image.sh")
    assert 'initrds="/install.amd/gtk/initrd.gz /kiboto/brand.cpio.gz"' in build
    assert "initrd=/install.amd/gtk/initrd.gz,/kiboto/brand.cpio.gz" in build  # BIOS: a comma list
    for part in (
        "logo_debian.png",
        "logo_debian.ini",
        "themes/Kiboto/gtk-2.0",
        'gtk-theme-name = "Kiboto"',
        "AtkinsonHyperlegibleNext.ttf",
    ):
        assert part in build
    for place in ("/boot/grub/theme/kiboto", "/isolinux/splash.png", "/isolinux/stdmenu.cfg", "/kiboto/brand/apply.sh"):
        assert place in build
    assert 'entry h "Install Kiboto with high contrast" "$args theme=dark"' in build
    assert "Debian's own installer entries" in build
    gtkrc = _read("packaging", "brand", "installer", "gtkrc")
    assert 'font_name = "Atkinson Hyperlegible Next 10"' in gtkrc and 'focus_color\t= "#0e7f71"' in gtkrc
    assert "expand-direction = right" in _read("packaging", "brand", "installer", "logo_debian.ini")


def test_the_installer_asks_nothing_more_and_brings_the_splash():
    for name in ("preseed.cfg", "preseed-mirror-luks.cfg"):
        preseed = _read("packaging", "image", name)
        assert "d-i grub-installer/force-efi-extra-removable boolean true" in preseed
        assert "d-i grub-installer/update-nvram boolean true" in preseed
        assert "d-i pkgsel/include string plymouth plymouth-label plymouth-themes" in preseed  # the splash's words
    apply = _read("packaging", "brand", "apply.sh")
    assert "--issue-file=/etc/issue.d" in apply and "getty@.service.d/kiboto-issue.conf" in apply


def test_the_new_system_gets_the_look_and_the_first_start_shows_its_progress_on_the_splash():
    late = _read("packaging", "image", "late.sh")
    assert "in-target sh /tmp/kiboto-brand/apply.sh /tmp/kiboto-brand" in late
    assert "Before=plymouth-quit.service plymouth-quit-wait.service" in late
    run = late[late.index("<<'RUN'") : late.index("\nRUN\n")]
    assert "plymouth --ping" in run and "change-mode --system-upgrade" in run
    assert '"Fetching Kiboto"*) n=2' in run and "(step $n of 6)" in run
    assert run.index("ply quit") < run.index('if [ "$rc" != 0 ]')  # the splash goes before the banner says why


def test_the_menu_entry_is_named_kiboto_os_without_renaming_the_efi_folder():
    apply = _read("packaging", "brand", "apply.sh")
    assert "dpkg-divert --local --no-rename --divert" in apply and "GRUB_DISTRIBUTOR=" not in apply  # EFI folder kept
    seds = re.search(r'^  sed (-e .*?) "\$debian" > "\$tmp"$', apply, re.S | re.M).group(1)
    debian = (
        "  OS=GNU/Linux\nelse\n  case ${GRUB_DISTRIBUTOR} in\n    Ubuntu|Kubuntu|*GNU/Linux)\n"
        '      OS="${GRUB_DISTRIBUTOR}"\n      ;;\n    *)\n      OS="${GRUB_DISTRIBUTOR} GNU/Linux"\n'
    )  # Debian 13: GRUB_DISTRIBUTOR is "Debian GNU/Linux", taken whole by the second branch
    done = subprocess.run(["sh", "-c", f"sed {seds}"], input=debian, capture_output=True, text=True, check=True)  # noqa: S603,S607
    assert done.stdout.count('OS="Kiboto OS"') == 3 and 'OS="$' not in done.stdout


DEBIANS_ENTRY = """quiet_boot="0"
linux_entry ()
{
  if [ x$type != xsimple ] ; then
      echo "menuentry '$title' ${CLASS} \\$menuentry_id_option 'gnulinux-$version-$type-$boot_device_id' {" | sed "s/^/$submenu_indentation/"
  else
      echo "menuentry '$(echo "$os" | cat)' ${CLASS} \\$menuentry_id_option 'gnulinux-simple-$boot_device_id' {" | sed "s/^/$submenu_indentation/"
  fi
  if [ x"$quiet_boot" = x0 ] || [ x"$type" != xsimple ]; then
    echo "	echo	'Loading Linux ...'"
  fi
  echo "	linux	/vmlinuz"
}
type=simple; os="Kiboto OS"; linux_entry
type=advanced; title="Kiboto OS, with Linux 6"; linux_entry
"""  # what Debian 13's /etc/grub.d/10_linux does around an entry's first lines


def test_the_first_entry_starts_on_a_cleared_screen_without_a_word():
    """GRUB opened its text window over the menu for "Loading Linux ...": a black box for seconds."""
    apply = _read("packaging", "brand", "apply.sh")
    sed = re.search(r'^  sed (-e .*?) "\$debian" > "\$tmp"$', apply, re.S | re.M).group(1)
    mine = subprocess.run(["sh", "-c", f"sed {sed}"], input=DEBIANS_ENTRY, capture_output=True, text=True, check=True)  # noqa: S603,S607
    said = subprocess.run(["sh"], input=mine.stdout, capture_output=True, text=True, check=True).stdout  # noqa: S603,S607
    first, others = said.split("menuentry 'Kiboto OS, with Linux 6'")
    assert first.splitlines()[1:] == ["\tclear", "\tlinux\t/vmlinuz"]
    assert "Loading Linux" in others and "clear" not in others  # the entries for repairs still say what they do


def test_an_entry_of_a_second_menu_starts_without_a_ten_second_stop():
    """Without a ground picture GRUB stopped at each copy under "start from before an update" on "null src
    bitmap in grub_video_bitmap_create_scaled", for ten seconds or until a key was pressed."""
    for name in ("theme.txt", "pictures.txt"):
        theme = _read("packaging", "brand", "grub", name)
        assert os.path.isfile(os.path.join(BRAND, "grub", re.search(r'^desktop-image: "(.+)"', theme, re.M).group(1)))


@pytest.mark.parametrize("theme", list(THEMES))
def test_grubs_text_window_is_the_whole_screen_on_the_menus_ground(theme):
    theme = _read("packaging", "brand", *theme)
    ground = re.search(r'^desktop-color: "(#\w+)"', theme, re.M).group(1)
    for line in ('left: "0"', 'top: "0"', 'width: "100%"', 'height: "100%"', 'border: "0"'):
        assert f"terminal-{line}" in theme
    # an empty text window over that ground, on the installed machine and on the stick: cleared, or
    # what GRUB had there before (black, Debian's picture) stays until something is written
    stick = _read("packaging", "image", "build-image.sh").replace("\\n", "\n")
    for menu in (_menu_part(), stick[: stick.index("set theme=/boot/grub/theme/kiboto\n")]):
        assert re.search(rf'if background_color "{ground}"; then\n(  .*\n)*\s+clear\n(  .*\n)*fi', menu)
    # without a menu (the first start) GRUB draws that text window itself, black behind the text
    # until its colours are named again
    lines = [x.strip() for x in _menu_part().splitlines() if not x.startswith("  #")]
    at = lines.index("clear")
    assert lines[at - 1 : at + 2] == ["set color_normal=light-gray/black", "clear", 'echo -n ""']


@pytest.mark.parametrize("platform, cleared", [("pc", "cleared"), ("efi", "")])
def test_a_bios_machine_goes_on_from_an_empty_text_screen(platform, cleared):
    """Linux starts there, and the firmware's and GRUB's own lines still stood on it."""
    part = subprocess.run(["sh", os.path.join(BRAND, "grub", "00_a_kiboto")], capture_output=True, text=True)  # noqa: S603,S607
    script = f"grub_platform={platform}; clear() {{ echo cleared; }}\n{part.stdout}"
    assert subprocess.run(["sh"], input=script, capture_output=True, text=True).stdout.strip() == cleared  # noqa: S603,S607
    # before Debian's 00_header, which opens the graphics
    names = [
        x.rsplit("/", 1)[1].split()[0] for x in re.findall(r"/etc/grub.d/\w+", _read("packaging", "brand", "apply.sh"))
    ]
    names = ["00_a_kiboto", *names]
    assert sorted([*names, "00_header"])[:2] == ["00_a_kiboto", "00_header"]
    assert "for f in 00_a_kiboto 06_kiboto 99_kiboto; do" in _read("packaging", "brand", "apply.sh")


def _menu_part():
    """What /etc/grub.d/06_kiboto puts in grub.cfg."""
    script = os.path.join(BRAND, "grub", "06_kiboto")
    return subprocess.run(["sh", script], capture_output=True, text=True, check=True).stdout  # noqa: S603,S607


def _menu_wait(first_start):
    """(style, seconds) after GRUB read Kiboto's part, run as the shell its language looks like."""
    part = re.sub(r"^(\s*)set ", r"\1", _menu_part(), flags=re.M)
    lines = "background_color() { :; }; clear() { :; }; echo() { :; }; insmod() { :; }; timeout_style=menu; timeout=5\n"
    if first_start:
        lines += "kiboto_first_start=1\n"
    done = subprocess.run(  # noqa: S603
        ["sh"],  # noqa: S607
        input=lines + part + "printf '%s %s' $timeout_style $timeout\n",
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.split()


def test_only_the_very_first_start_has_no_menu(tmp_path):
    assert _menu_wait(True) == ["hidden", "3"]  # long enough for F4 or Esc on a USB keyboard
    assert _menu_wait(False) == ["menu", "5"]  # "start from before an update" stays in reach
    late = _read("packaging", "image", "late.sh")
    mark = "in-target grub-editenv - set kiboto_first_start=1"
    assert late.index('boot-files.sh" now') < late.index(mark)  # after the boot menu is written
    # the setup of that first start takes the mark away before anything else
    script = late[late.index("<<'RUN'\n") + 8 : late.index("\nRUN\n")]
    log = tmp_path / "log"
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "grub-editenv").write_text(f'#!/bin/sh\necho "$@" >> {log}\nexit 1\n')
    (tools / "grub-editenv").chmod(0o755)
    head = script[: script.index("show()")]
    subprocess.run(  # noqa: S603
        ["sh", "-e"],  # noqa: S607
        input=head,
        env={"PATH": f"{tools}:{os.environ['PATH']}"},
        text=True,
        check=True,  # a grub-editenv that fails never stops the setup
    )
    assert log.read_text().split() == ["-", "unset", "kiboto_first_start"]


@pytest.mark.parametrize(
    "cards, mode",
    [
        ([("0x1234", "0x1111")], "1280x800x32,auto"),  # QEMU's standard card, which GRUB drives itself
        ([("0x8086", "0x4c61")], "auto"),
        ([("0x1af4", "0x1050"), ("0x1234", "0x5678")], "auto"),
        ([], "auto"),
    ],
)
def test_only_qemus_standard_card_gets_a_screen_mode_of_its_own(tmp_path, cards, mode):
    """GRUB's own driver for that card picked 24-bit colour under Linux's 32-bit console: stripes."""
    for n, (vendor, device) in enumerate(cards):
        (tmp_path / f"d{n}").mkdir()
        (tmp_path / f"d{n}" / "vendor").write_text(vendor + "\n")
        (tmp_path / f"d{n}" / "device").write_text(device + "\n")
    cfg = _read("packaging", "brand", "grub", "kiboto-look.cfg").replace("/sys/bus/pci/devices", str(tmp_path))
    # grub-mkconfig stops at the first error of what it reads (set -e)
    done = subprocess.run(  # noqa: S603
        ["sh", "-e"],  # noqa: S607
        input=cfg + '\necho "$GRUB_GFXMODE"\n',
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == mode


def test_the_banner_starts_on_an_empty_screen_and_goes_with_kiboto():
    """A banner drawn again stood under the one before. The file is read before the others."""
    apply = _read("packaging", "brand", "apply.sh")
    line = re.search(r"printf '(\\033\[H\\033\[2J)' > \"\$tmp\"\n\s*put \"\$tmp\" (/etc/issue.d/\S+)", apply)
    assert os.path.basename(line.group(2)) < "kiboto-secure-boot.issue"  # its code stays on the screen
    gone = _read("packaging", "install.sh")
    gone = gone[gone.index("\nuninstall()") :]
    assert line.group(2) in gone and "/etc/grub.d/06_kiboto" in gone and "/etc/grub.d/00_a_kiboto" in gone


def test_the_first_start_promises_what_it_takes():
    for text in (
        _read("packaging", "image", "late.sh"),
        _read("packaging", "brand", "plymouth", "kiboto", "kiboto.script"),
    ):
        assert "a few minutes" in text.lower() and "ten minutes" not in text


def test_the_console_colours_start_from_kibotos_lagoon():
    cfg = _read("packaging", "brand", "grub", "kiboto-look.cfg")
    line = re.search(r'GRUB_CMDLINE_LINUX_DEFAULT="([^"]+)"', cfg).group(1)
    assert line.startswith("quiet splash ")
    colours = {k: [int(v) for v in vals.split(",")] for k, vals in re.findall(r"vt\.default_(\w+)=([\d,]+)", line)}
    assert set(colours) == {"red", "grn", "blu"} and all(len(v) == 16 for v in colours.values())
    assert (colours["red"][0], colours["grn"][0], colours["blu"][0]) == (13, 46, 43)  # black: #0d2e2b
    assert (colours["red"][6], colours["grn"][6], colours["blu"][6]) == (51, 205, 184)  # cyan: Kiboto's teal
    assert "GRUB_THEME=/boot/grub/themes/kiboto/theme.txt" in cfg and "GRUB_TIMEOUT=5" in cfg


@pytest.mark.parametrize(
    "name",
    ["apply.sh", "plymouth/kiboto-splash.hook", "grub/kiboto-look.cfg"]
    + [f"grub/{n}" for n in ("00_a_kiboto", "06_kiboto", "99_kiboto", "more")],
)
def test_the_scripts_are_valid_shell(name):
    done = subprocess.run(["sh", "-n", os.path.join(BRAND, name)], capture_output=True, text=True, check=False)  # noqa: S603,S607
    assert done.returncode == 0, done.stderr


def _brand(tmp_path):
    rel = tmp_path / "rel"
    (rel / "packaging" / "brand").mkdir(parents=True)
    (rel / "packaging" / "brand" / "apply.sh").write_text("echo ok\n")
    (rel / "packaging" / "brand" / "theme.txt").write_text("a")
    marker = tmp_path / "from-install-image"
    marker.write_text("")
    return rel, marker


def test_the_look_is_applied_once_per_change_and_only_on_machines_from_the_image(tmp_path):
    rel, marker = _brand(tmp_path)
    mark = tmp_path / "applied"
    calls = []

    def run(cmd, timeout=60):
        calls.append(cmd)
        return 0, "grub=1 initramfs=0 console=0", ""

    assert boot_look.keep_current(str(rel), run=run, from_image=str(tmp_path / "nope"), mark=str(mark)) is False
    assert boot_look.keep_current(str(rel), run=run, from_image=str(marker), mark=str(mark)) is True
    assert calls[0][:2] == ["sh", str(rel / "packaging" / "brand" / "apply.sh")]
    assert boot_look.keep_current(str(rel), run=run, from_image=str(marker), mark=str(mark)) is False
    (rel / "packaging" / "brand" / "theme.txt").write_text("b")  # a release with a new look
    assert boot_look.keep_current(str(rel), run=run, from_image=str(marker), mark=str(mark)) is True
    assert len(calls) == 2


def test_a_failed_apply_is_tried_again_at_the_next_start(tmp_path):
    rel, marker = _brand(tmp_path)
    mark = tmp_path / "applied"
    fail = lambda cmd, timeout=60: (1, "", "update-grub failed")  # noqa: E731
    assert boot_look.keep_current(str(rel), run=fail, from_image=str(marker), mark=str(mark)) is False
    assert not mark.exists()
    assert boot_look.keep_current(str(tmp_path / "missing"), run=fail, from_image=str(marker), mark=str(mark)) is False


def test_an_unreadable_mark_counts_as_not_applied(tmp_path):
    assert boot_look._applied(str(tmp_path / "none")) == ""
    assert boot_look._applied(str(tmp_path)) == ""
