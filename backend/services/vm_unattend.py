"""Install Windows for me: an autounattend.xml seed disc for the Windows 11 machine (off unless chosen).

Windows Setup looks for autounattend.xml at the root of every disc it sees, so Kiboto writes a small
ISO 9660 disc holding only that file (vm_cloudinit.write_seed, the cloud-init disc writer) and puts it
in its own CD drive beside the installer and the virtio-win driver disc. The file:

- windowsPE: Setup's language, the virtio-win storage (viostor) and network (NetKVM) drivers loaded
  from the driver disc, so the disk can be virtio from the start; the disk wiped and laid out for
  UEFI (EFI, MSR, Windows); the edition picked by name when no key is given.
- specialize: the computer name, and BypassNRO, so Setup offers a local account without a network
  sign-in where Microsoft still allows it.
- oobeSystem: language, region and keyboard; the online-account, wireless and EULA screens hidden;
  the privacy questions answered "off"; the local account (an administrator) and one automatic sign-in
  so the first-logon commands install the virtio-win guest tools and the QEMU guest agent.

Kiboto never puts a product key in: the person types their own or leaves it empty (Setup installs
without one; Windows asks to be activated later). Every value from the wizard is checked against a
narrow pattern and escaped into the XML. The password goes in the way Windows' own answer-file tool
hides it (base64 of UTF-16, PlainText false): that hides it from a glance, not from a reader, so the
disc is for Kiboto's user only and is taken out once the guest agent answers (setup_done). Its CD
drive stays, empty, so a snapshot taken during Setup still loads into the same hardware. Nothing
here logs the settings.

Microsoft changes Setup's screens between releases, so a step may still need a click by hand.
"""

from __future__ import annotations

import base64
import contextlib
import os
import re
from typing import Any
from xml.sax.saxutils import escape

SEED_NAME = "unattend.iso"
LABEL = "KBSETUP"
# the CD drives Windows Setup gives letters to: the installer, the driver disc and this one, in an
# order that depends on the firmware, so each driver folder is named on every letter they can take
LETTERS = ("D", "E", "F", "G", "H", "I")
# virtio-win's own layout: <driver>\<Windows version>\<architecture>\
DRIVER_DIRS = ("viostor\\w11\\amd64", "NetKVM\\w11\\amd64")
GUEST_TOOLS = "virtio-win-guest-tools.exe"
GUEST_AGENT = "guest-agent\\qemu-ga-x86_64.msi"
EDITIONS = {"home": "Windows 11 Home", "pro": "Windows 11 Pro", "education": "Windows 11 Education"}
RESERVED_USERS = frozenset({"administrator", "guest", "defaultaccount", "wdagutilityaccount", "system", "none"})

USER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,19}")
LOCALE_RE = re.compile(r"[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|[0-9]{3}))?")
KEYBOARD_RE = re.compile(r"[0-9A-Fa-f]{4}:[0-9A-Fa-f]{8}")
PRODUCT_KEY_RE = re.compile(r"[A-Z0-9]{5}(-[A-Z0-9]{5}){4}")
PE_ARCH = 'processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"'
WCM = 'xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'


class SetupError(ValueError):
    """The settings are not usable; text_key and params say why in every language."""

    def __init__(self, text: str, text_key: str, **params: Any):
        super().__init__(text)
        self.text_key = text_key
        self.params = params


# ---- the settings ----


def _locale(raw: Any, fallback: str) -> str:
    value = str(raw or "").strip() or fallback
    if not LOCALE_RE.fullmatch(value):
        raise SetupError("Write a language like en-US or de-DE.", "srv.vmwin_locale_bad")
    return value


def checked(raw: dict[str, Any] | None) -> dict[str, Any]:
    """The wizard's settings, checked: {"user", "password", "language", "region", "keyboard",
    "edition", "product_key"?}. SetupError (in words) for anything else."""
    raw = raw or {}
    user = str(raw.get("user") or "").strip()
    if not USER_RE.fullmatch(user) or user.endswith((".", " ")) or user.lower() in RESERVED_USERS:
        raise SetupError(
            "A Windows user name has up to 20 letters, digits, spaces, dots, - or _ (not Administrator).",
            "srv.vmwin_user_bad",
        )
    password = str(raw.get("password") or "")
    if not 8 <= len(password) <= 127 or any(ord(ch) < 32 for ch in password):
        raise SetupError("A password has 8 to 127 characters.", "srv.vmwin_password")
    language = _locale(raw.get("language"), "en-US")
    region = _locale(raw.get("region"), language)
    keyboard = str(raw.get("keyboard") or "").strip() or region
    if not (LOCALE_RE.fullmatch(keyboard) or KEYBOARD_RE.fullmatch(keyboard)):
        raise SetupError("Write a keyboard like de-DE or 0407:00000407.", "srv.vmwin_keyboard_bad")
    edition = str(raw.get("edition") or "pro")
    if edition not in EDITIONS:
        raise SetupError("Choose Windows 11 Home, Pro or Education.", "srv.vmwin_edition_bad")
    out = {
        "user": user,
        "password": password,
        "language": language,
        "region": region,
        "keyboard": keyboard,
        "edition": edition,
    }
    key = str(raw.get("product_key") or "").strip().upper()
    if key:
        if not PRODUCT_KEY_RE.fullmatch(key):
            raise SetupError("A product key is five groups of five letters and digits.", "srv.vmwin_key_bad")
        out["product_key"] = key
    return out


def computer_name(name: str) -> str:
    """The machine's name as Windows can take it: letters, digits and -, up to 15, not all digits."""
    host = re.sub(r"[^A-Za-z0-9-]", "-", name).strip("-")[:15].strip("-")
    return host if host and not host.isdigit() else "KIBOTO-PC"


def hidden(password: str, suffix: str = "Password") -> str:
    """A password as Windows' answer-file tool writes it with PlainText false."""
    return base64.b64encode((password + suffix).encode("utf-16-le")).decode("ascii")


# ---- the answer file ----


def _component(name: str, body: str) -> str:
    return f'<component name="{name}" {PE_ARCH} {WCM}>{body}</component>'


def _international(s: dict[str, Any], pe: bool) -> str:
    x = {k: escape(s[k]) for k in ("language", "region", "keyboard")}
    setup_ui = f"<SetupUILanguage><UILanguage>{x['language']}</UILanguage></SetupUILanguage>" if pe else ""
    body = (
        f"{setup_ui}<InputLocale>{x['keyboard']}</InputLocale><SystemLocale>{x['region']}</SystemLocale>"
        f"<UILanguage>{x['language']}</UILanguage><UserLocale>{x['region']}</UserLocale>"
    )
    return _component("Microsoft-Windows-International-Core" + ("-WinPE" if pe else ""), body)


def _drivers() -> str:
    paths = [f"{letter}:\\{d}" for d in DRIVER_DIRS for letter in LETTERS]
    items = "".join(
        f'<PathAndCredentials wcm:action="add" wcm:keyValue="{n}"><Path>{escape(p)}</Path></PathAndCredentials>'
        for n, p in enumerate(paths, 1)
    )
    return _component("Microsoft-Windows-PnpCustomizationsWinPE", f"<DriverPaths>{items}</DriverPaths>")


_PARTITIONS = (
    (1, "EFI", "<Size>100</Size>", "<Format>FAT32</Format><Label>System</Label>"),
    (2, "MSR", "<Size>16</Size>", ""),
    (3, "Primary", "<Extend>true</Extend>", "<Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter>"),
)


def _setup_pe(s: dict[str, Any]) -> str:
    create = "".join(
        f'<CreatePartition wcm:action="add"><Order>{n}</Order><Type>{kind}</Type>{size}</CreatePartition>'
        for n, kind, size, _ in _PARTITIONS
    )
    formatted = [(n, fmt) for n, _, _, fmt in _PARTITIONS if fmt]  # the MSR is left as it is
    modify = "".join(
        f'<ModifyPartition wcm:action="add"><Order>{order}</Order><PartitionID>{n}</PartitionID>{fmt}</ModifyPartition>'
        for order, (n, fmt) in enumerate(formatted, 1)
    )
    disk = (
        '<DiskConfiguration><Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk>'
        f"<CreatePartitions>{create}</CreatePartitions><ModifyPartitions>{modify}</ModifyPartitions>"
        "</Disk></DiskConfiguration>"
    )
    install_from = ""
    if not s.get("product_key"):  # a key names its own edition; without one Setup is told which
        install_from = (
            '<InstallFrom><MetaData wcm:action="add"><Key>/IMAGE/NAME</Key>'
            f"<Value>{escape(EDITIONS[s['edition']])}</Value></MetaData></InstallFrom>"
        )
    image = (
        f"<ImageInstall><OSImage>{install_from}<InstallTo><DiskID>0</DiskID><PartitionID>3</PartitionID>"
        "</InstallTo></OSImage></ImageInstall>"
    )
    key = escape(s.get("product_key") or "")
    user_data = (
        f"<UserData><AcceptEula>true</AcceptEula><ProductKey><Key>{key}</Key>"
        "<WillShowUI>OnError</WillShowUI></ProductKey></UserData>"
    )
    return _component("Microsoft-Windows-Setup", disk + image + user_data)


def _command(order: int, line: str, tag: str = "RunSynchronousCommand", field: str = "Path") -> str:
    return f'<{tag} wcm:action="add"><Order>{order}</Order><{field}>{escape(line)}</{field}></{tag}>'


def _first_logon() -> list[str]:
    each = " ".join(LETTERS)
    return [
        f'cmd /c for %d in ({each}) do @if exist %d:\\{GUEST_TOOLS} start "" /wait %d:\\{GUEST_TOOLS} /install /quiet /norestart',
        f"cmd /c for %d in ({each}) do @if exist %d:\\{GUEST_AGENT} msiexec /i %d:\\{GUEST_AGENT} /qn /norestart",
    ]


def _oobe_shell(s: dict[str, Any]) -> str:
    user = escape(s["user"])
    secret = hidden(s["password"])
    oobe = (
        "<OOBE><HideEULAPage>true</HideEULAPage><HideOEMRegistrationScreen>true</HideOEMRegistrationScreen>"
        "<HideOnlineAccountScreens>true</HideOnlineAccountScreens><HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE>"
        "<ProtectYourPC>3</ProtectYourPC></OOBE>"
    )
    account = (
        '<UserAccounts><LocalAccounts><LocalAccount wcm:action="add">'
        f"<Name>{user}</Name><DisplayName>{user}</DisplayName><Group>Administrators</Group>"
        f"<Password><Value>{secret}</Value><PlainText>false</PlainText></Password>"
        "</LocalAccount></LocalAccounts></UserAccounts>"
    )
    logon = (
        f"<AutoLogon><Enabled>true</Enabled><LogonCount>1</LogonCount><Username>{user}</Username>"
        f"<Password><Value>{secret}</Value><PlainText>false</PlainText></Password></AutoLogon>"
    )
    commands = "".join(
        _command(n, line, "SynchronousCommand", "CommandLine") for n, line in enumerate(_first_logon(), 1)
    )
    return _component(
        "Microsoft-Windows-Shell-Setup", oobe + account + logon + f"<FirstLogonCommands>{commands}</FirstLogonCommands>"
    )


def autounattend(settings: dict[str, Any], vm_name: str) -> str:
    """The answer file for the checked settings (checked())."""
    s = settings
    bypass = "reg add HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE /v BypassNRO /t REG_DWORD /d 1 /f"
    specialize = _component(
        "Microsoft-Windows-Shell-Setup", f"<ComputerName>{escape(computer_name(vm_name))}</ComputerName>"
    ) + _component("Microsoft-Windows-Deployment", f"<RunSynchronous>{_command(1, bypass)}</RunSynchronous>")
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<unattend xmlns="urn:schemas-microsoft-com:unattend">'
        f'<settings pass="windowsPE">{_international(s, True)}{_drivers()}{_setup_pe(s)}</settings>'
        f'<settings pass="specialize">{specialize}</settings>'
        f'<settings pass="oobeSystem">{_international(s, False)}{_oobe_shell(s)}</settings>'
        "</unattend>\n"
    )


# ---- the disc ----


def seed_path(vm_id: str) -> str:
    from backend.services import vm_store

    return vm_store.vm_file(vm_id, SEED_NAME)


def write(vm: dict[str, Any], settings: dict[str, Any]) -> str:
    """Writes the machine's setup disc (for Kiboto's user only) and returns its path."""
    from backend.services import vm_cloudinit

    path = seed_path(str(vm["id"]))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = autounattend(settings, str(vm.get("name") or "")).encode("utf-8")
    return vm_cloudinit.write_seed(path, {"autounattend.xml": data}, label=LABEL)


def setup_done(vm_id: str) -> bool:
    """Takes the setup disc out once the guest agent answers (the first-logon commands put it in):
    the file goes, the machine sees an empty drive from its next start. True when one was removed."""
    try:
        os.remove(seed_path(vm_id))
    except (OSError, ValueError):
        return False
    return True


def disc_args(vm_id: str, target_vm: dict[str, Any], where: str) -> list[str]:
    """The setup disc's CD drive for a machine set up with Install Windows for me: the disc while it
    is there, an empty drive after, so the machine's hardware (and its snapshots' memory) stays the same."""
    if not target_vm.get("unattend"):
        return []
    from backend.services import vm_store

    path = ""
    with contextlib.suppress(ValueError):
        path = vm_store._confined(seed_path(vm_id), vm_store._vm_iso_roots(), "file") or ""
    disc = f"file={path}," if path and os.path.exists(path) else ""
    return [
        "-drive",
        f"{disc}media=cdrom,readonly=on,if=none,id=setupcd",
        "-device",
        f"ide-cd,drive=setupcd{where}",
    ]
