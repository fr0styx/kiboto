"""Kiboto's look from the install image's boot menu to the installed machine's own boot menu and splash
(packaging/brand, packaging/image), and the step that keeps it current (services/boot_look.py)."""

import os
import re
import struct
import subprocess

import pytest

from backend.services import boot_look

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
    for folder, h in (("iso", 30), ("grub", 38)):
        for piece in ("w", "c", "e"):
            assert _png_size(os.path.join(BRAND, folder, f"kbhl_{piece}.png"))[1] == h
    frames = sorted(f for f in os.listdir(os.path.join(BRAND, "plymouth", "kiboto")) if f.startswith("throbber-"))
    assert len(frames) == 150 and frames[0] == "throbber-0000.png"  # five seconds at 30 frames, one blink
    # without an animation- frame two-step uses the throbber frames as its end animation and shows no throbber
    for name in ("animation-0001.png", "watermark.png", "entry.png", "bullet.png", "lock.png", "kiboto.plymouth"):
        assert os.path.isfile(os.path.join(BRAND, "plymouth", "kiboto", name))


def test_the_fonts_come_with_their_licence_and_no_grub_font_file_is_used():
    fonts = os.listdir(os.path.join(BRAND, "fonts"))
    assert {"AtkinsonHyperlegibleNext.ttf", "AtkinsonHyperlegibleNext-OFL.txt"} <= set(fonts)
    assert {"AtkinsonHyperlegibleMono.ttf", "AtkinsonHyperlegibleMono-OFL.txt"} <= set(fonts)
    # Secure Boot: GRUB refuses font files from disk, so the menus name only its built-in Unifont
    for theme in (("iso", "kiboto"), ("iso", "kiboto-more"), ("grub", "theme.txt")):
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
    assert 'font_name = "Atkinson Hyperlegible Next 10"' in gtkrc and 'focus_color\t= "#0a7a70"' in gtkrc
    assert "expand-direction = right" in _read("packaging", "brand", "installer", "logo_debian.ini")


def test_the_installer_asks_nothing_more_and_brings_the_splash():
    for name in ("preseed.cfg", "preseed-mirror-luks.cfg"):
        preseed = _read("packaging", "image", name)
        assert "d-i grub-installer/force-efi-extra-removable boolean true" in preseed
        assert "d-i grub-installer/update-nvram boolean true" in preseed
        assert "d-i pkgsel/include string plymouth plymouth-label plymouth-themes" in preseed  # two-step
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
    assert "dpkg-divert --local --rename --divert" in apply and "GRUB_DISTRIBUTOR=" not in apply  # EFI folder kept
    seds = re.search(r"sed (-e '.*?' -e '.*?') \"\$debian\"", apply).group(1)
    debian = (
        "  OS=GNU/Linux\nelse\n  case ${GRUB_DISTRIBUTOR} in\n    Ubuntu|Kubuntu|*GNU/Linux)\n"
        '      OS="${GRUB_DISTRIBUTOR}"\n      ;;\n    *)\n      OS="${GRUB_DISTRIBUTOR} GNU/Linux"\n'
    )  # Debian 13: GRUB_DISTRIBUTOR is "Debian GNU/Linux", taken whole by the second branch
    done = subprocess.run(["sh", "-c", f"sed {seds}"], input=debian, capture_output=True, text=True, check=True)  # noqa: S603,S607
    assert done.stdout.count('OS="Kiboto OS"') == 3 and 'OS="$' not in done.stdout


def test_the_console_colours_start_from_kibotos_lagoon():
    cfg = _read("packaging", "brand", "grub", "kiboto-look.cfg")
    line = re.search(r'GRUB_CMDLINE_LINUX_DEFAULT="([^"]+)"', cfg).group(1)
    assert line.startswith("quiet splash ")
    colours = {k: [int(v) for v in vals.split(",")] for k, vals in re.findall(r"vt\.default_(\w+)=([\d,]+)", line)}
    assert set(colours) == {"red", "grn", "blu"} and all(len(v) == 16 for v in colours.values())
    assert (colours["red"][0], colours["grn"][0], colours["blu"][0]) == (13, 46, 43)  # black: #0d2e2b
    assert (colours["red"][6], colours["grn"][6], colours["blu"][6]) == (51, 205, 184)  # cyan: Kiboto's teal
    assert "GRUB_THEME=/boot/grub/themes/kiboto/theme.txt" in cfg and "GRUB_TIMEOUT=5" in cfg


@pytest.mark.parametrize("name", ["apply.sh", "plymouth/kiboto-font.hook"])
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
