"""One step of Help and repair as a program of its own: root, outside the menu's unit (help_guard starts it).

What it runs loads Kiboto's settings, and those want Kiboto's key, make one where there is none and replace an empty
one. On a full disk they stop there. No step from here has a use for the key, so for this one run it gets a made-up
one: Kiboto's own is neither read nor written, and the made-up one is in this process' memory alone.

    python -m backend.services.help_aside room | let-in NETWORK | close"""

from __future__ import annotations

import importlib
import os
import secrets
import sys

STEPS = {
    "room": "backend.services.system_disk_clean",
    "let-in": "backend.services.firewall",
    "close": "backend.services.firewall",
}


def main(argv: list[str]) -> int:
    module = STEPS.get(argv[1]) if len(argv) > 1 else None
    if module is None:
        return 2
    os.environ["SECRET_KEY"] = secrets.token_hex(32)
    try:
        step = importlib.import_module(module)
    finally:  # what that starts gets it neither
        os.environ.pop("SECRET_KEY", None)
    return step.main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
