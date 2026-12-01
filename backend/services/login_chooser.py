"""The list of people on the sign-in page (SEC-19, D10).

Off by default: anyone who can reach the sign-in page could list every account name. It could only be
turned on with LOGIN_USER_CHOOSER, which on Kiboto OS needs root; now also with a switch under
Security, whose choice wins once used."""

import os

from backend import config
from backend.fsutil import atomic_write_json, read_json


def _choice_file() -> str:
    return os.path.join(config.DATA_DIR, "login_chooser_choice.json")


def on() -> bool:
    """The switch under Security when it was used, else LOGIN_USER_CHOOSER."""
    choice = read_json(_choice_file(), None) if os.path.exists(_choice_file()) else None
    if isinstance(choice, dict) and isinstance(choice.get("on"), bool):
        return choice["on"]
    return bool(getattr(config, "LOGIN_USER_CHOOSER", False))


def set_choice(value: bool) -> bool:
    atomic_write_json(_choice_file(), {"on": bool(value)})
    return on()
