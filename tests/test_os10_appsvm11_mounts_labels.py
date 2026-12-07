"""OS10-APPSVM-11: a writable share of a pool's top no longer lets an AppOperator give an app the
homes or the machines' disks in it, and a Compose file can't set the labels Compose and Kiboto
keep for themselves."""

import os

from backend import legacy_names
from backend.services import compose_apply, operator_mounts
from tests.test_dec5a_host_powers import storage  # noqa: F401 (the fixture)

FILE = """
name: shop
services:
  web:
    image: nginx:1.27
    labels:
      com.docker.compose.project.working_dir: /pool/appdata/otherapp
      com.docker.compose.project: other
      com.kiboto.managed: "1"
      kiboto.compose.hash: forged
      net.unraid.docker.webui: "http://[IP]:[PORT:80]/"
      traefik.enable: "true"
"""


def test_a_writable_share_of_the_pools_top_gives_no_homes_or_disks(storage, monkeypatch):  # noqa: F811
    from backend.services import share_access

    monkeypatch.setattr(share_access, "level_for", lambda username, path: "write")  # a share of the whole pool
    said = operator_mounts.path_reason
    assert said(os.path.join(storage, "homes/sam"), "op").startswith("another person's private folder")
    assert said(os.path.join(storage, "vms/win"), "op").startswith("the virtual machines' disks")
    assert said(storage, "op").startswith("the whole pool")
    assert said(os.path.join(storage, "family"), "op") == ""  # a plain folder stays free
    assert said(os.path.join(storage, "homes/op"), "op") == ""  # one's own


def test_a_compose_files_reserved_labels_are_dropped(tmp_path):
    built = compose_apply.build(FILE, None, "ignored", str(tmp_path))
    labels = built["services"][0]["body"]["Labels"]
    assert labels["com.docker.compose.project"] == "shop" and labels["com.docker.compose.service"] == "web"
    assert "com.docker.compose.project.working_dir" not in labels and "com.kiboto.managed" not in labels
    assert labels["kiboto.compose.hash"] != "forged"
    assert labels["net.unraid.docker.webui"] == "http://[IP]:[PORT:80]/" and labels["traefik.enable"] == "true"


def test_old_names_are_reserved_too():
    old = legacy_names.OLD_MANAGED_LABEL
    assert compose_apply._own_labels([f"{old}=1", "a=b"]) == {"a": "b"}
