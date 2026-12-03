"""Root runs one of Kiboto's own modules as the accounts database's owner, never as root: reading
the database as root could leave its journal files owned by root, which the web process then can't
write (services/ssh_reauth, services/admin_verifiers). The request goes on stdin, never in argv."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any


def data_owner() -> tuple[int, int]:
    """Who owns the accounts database: the module runs as them, so nothing it opens becomes root's."""
    from backend.users_db import USERS_DB_PATH

    st = os.stat(USERS_DB_PATH)
    return st.st_uid, st.st_gid


def run(module: str, request: dict[str, Any]) -> tuple[int, str]:
    """Its exit code and what it printed. RuntimeError when it could not run (or would run as root)."""
    uid, gid = data_owner()
    if uid == 0:
        raise RuntimeError("The accounts database belongs to root here: the check is not run as root.")
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        done = subprocess.run(  # noqa: S603 - our own module, the request on stdin, never in argv
            [sys.executable, "-m", module],
            input=json.dumps(request),
            capture_output=True,
            text=True,
            timeout=30,
            cwd=here,
            user=uid,
            group=gid,
            extra_groups=[],
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"The password check did not run: {type(e).__name__}") from None
    return done.returncode, done.stdout or ""
