"""Root's part of `kiboto reset-admin` at the console (packaging/kiboto-cli.sh, OS10-DOOR-16).

The reset itself runs as the data folder's owner (backend.reset_admin), so the accounts database
never gets files only root can open. Root makes the one-time password (`new-password`) and hands it
to the reset; afterwards (`sync NOTE [--id=ID] [--clear-2fa]`, the password on stdin) the root service's copy
of the administrators' passwords gets root's own hash of it, for the account the reset names in the
note only if that account's row holds the password, and with --clear-2fa that account loses its
second sign-in step in root's copy. With --id (Help and repair, help_guard.py) it is that account or none, and
only one the copy has already. Neither a hash nor a second step the data's owner wrote is ever
copied, and the note is read once, never through a link or from a FIFO."""

from __future__ import annotations

import sys

from backend.fsutil import read_small_file
from backend.services import admin_second_steps, admin_verifiers


def new_password() -> str:
    from backend.reset_admin import new_password as made

    return made()


def sync(note: str, password: str, clear_2fa: bool, only: str = "") -> bool:
    """The copy gets root's hash of `password` for the account in `note`; True when it was set. `only`: the
    one account it may be."""
    user_id = (read_small_file(note, 128) or b"").decode("utf-8", "replace").strip()
    if only and user_id != only:
        return False
    if not user_id or not admin_verifiers.console_sync_here(user_id, password, known=bool(only)):
        return False
    if clear_2fa:
        try:
            if admin_second_steps.console_clear_here(user_id):
                print("The root service's own copy of the authenticator is removed too.")
        except (OSError, RuntimeError, ValueError) as e:  # said: root work would go on asking for the old code
            sys.stderr.write(
                f"The root service's own copy still has the account's authenticator ({type(e).__name__}): "
                "run the command again.\n"
            )
    return True


def main(argv: list[str]) -> int:
    if argv == ["new-password"]:
        print(new_password())
        return 0
    if argv[:1] == ["sync"] and len(argv) >= 2:
        more = argv[2:]
        only = more.pop(0).removeprefix("--id=") if more and more[0].startswith("--id=") else None
        if only != "" and more in ([], ["--clear-2fa"]):
            return 0 if sync(argv[1], sys.stdin.readline(256).strip(), bool(more), only or "") else 1
    sys.stderr.write("Usage: console_reset new-password | sync NOTE [--id=ID] [--clear-2fa] (password on stdin)\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
