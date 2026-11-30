"""The root service runs restic only for backup locations Kiboto sets up, and an sftp one reads no
ssh settings file of the web user's (offsite_reader.location_args)."""

import pytest

from backend.services import offsite_reader as o


@pytest.mark.parametrize("loc", ["rest:https://x/r", "s3:s3.amazonaws.com/b", "b2:bucket:path", "/mnt/usb/repo"])
def test_kinds_kiboto_sets_up(loc):
    assert o.location_args(loc) == []


def test_sftp_reads_no_settings_file():
    assert o.location_args("sftp:kiboto@backup.local:/srv/r") == ["-o", "sftp.args=-F /dev/null"]


@pytest.mark.parametrize(
    "loc",
    [
        "rclone:x:y",
        "file:/x",
        "-o",
        "sftp:-oProxyCommand=sh:/r",
        "sftp:a@-oProxyCommand=x:/r",
        "sftp:host:/r with space",
        "s3:x\nRESTIC_PASSWORD=1",
        "opendal:x",
    ],
)
def test_anything_else_is_refused(loc):
    with pytest.raises(ValueError):
        o.location_args(loc)
