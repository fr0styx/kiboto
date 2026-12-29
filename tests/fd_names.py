"""For tests that watch owners: the path behind an open file or folder."""

import os
import sys


def fd_name(fd):
    """The path of an open file or folder."""
    if sys.platform == "darwin":
        import fcntl

        return fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).rstrip(b"\0").decode()
    return os.readlink(f"/proc/self/fd/{fd}")
