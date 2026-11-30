"""Root reads the first sign-in code only from a small file of its own, never through a link."""

import os

from backend import first_run


def test_the_code_is_read(tmp_path):
    (tmp_path / "code").write_text("ABCD-EFGH-JKMN\n")
    assert first_run.read_code(str(tmp_path / "code")) == "ABCD-EFGH-JKMN"


def test_a_link_a_folder_or_other_text_is_no_code(tmp_path):
    secret = tmp_path / "shadow"
    secret.write_text("root:$y$j9T$abc:19000:0:99999:7:::\n")
    (tmp_path / "link").symlink_to(secret)
    assert first_run.read_code(str(tmp_path / "link")) == ""
    assert first_run.read_code(str(secret)) == ""  # not a code's characters
    assert first_run.read_code(str(tmp_path)) == ""
    assert first_run.read_code(str(tmp_path / "none")) == ""
    os.mkfifo(tmp_path / "fifo")
    assert first_run.read_code(str(tmp_path / "fifo")) == ""
