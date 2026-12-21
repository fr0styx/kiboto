"""Cloud images: the six more systems in the download catalog and the ready-made roles a new machine
can start as (vm_cloud_recipes): Docker host, k3s server and agent, dev box, or none. Recipes for
every family and role, values that try to break out of the YAML, the join token kept out of every
log and record, and the catalog entries' shape."""

import json
import logging
import os
import re

import pytest
import yaml

from backend.services import vm_catalog, vm_cloud_images, vm_cloud_recipes, vm_cloudinit, vm_presets, vm_store
from backend.state import Z_STATE

PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGq7c8sV0wC4bQx anna@laptop"
JOIN = "K10f3c0ffee0123456789abcdef::server:5e3a9b1c7d2f4e6a8b0c"  # a made-up k3s join token
CLOUD = [e for e in vm_catalog.CATALOG if e["kind"] == "cloud"]
NEW_IDS = {e["id"] for e in vm_cloud_images.MORE_CLOUD_IMAGES}


def _settings(role=None, **extra):
    raw = {"user": "anna", "ssh_keys": [PUB], **extra}
    if role is not None:
        raw["role"] = role
    return vm_cloudinit.checked(raw)


def _doc(settings, catalog_id):
    text = vm_cloudinit.user_data(settings, "web", vm_catalog.entry(catalog_id))
    assert text.startswith("#cloud-config\n")
    return yaml.safe_load(text)


ROLES = [
    {"kind": "none"},
    {"kind": "docker"},
    {"kind": "k3s_server"},
    {"kind": "k3s_agent", "server_url": "https://192.0.2.10", "token": JOIN},
    {"kind": "devbox", "runtime": "python"},
]


# ---- recipes for every family and role ----


@pytest.mark.parametrize("role", ROLES, ids=lambda r: r["kind"])
@pytest.mark.parametrize("entry", CLOUD, ids=lambda e: e["id"])
def test_each_image_and_role_makes_plain_cloud_init(entry, role):
    system = vm_cloud_recipes.system_of(entry)
    doc = _doc(_settings(role), entry["id"])
    user = doc["users"][0]
    assert user["name"] == "anna" and user["groups"] == [system["admin"]] and user["shell"] == system["shell"]
    assert user["ssh_authorized_keys"] == [PUB] and user["sudo"] == "ALL=(ALL) NOPASSWD:ALL"
    assert "qemu-guest-agent" in doc["packages"] and set(system["base"]) <= set(doc["packages"])
    agent_on = vm_cloud_recipes._service_on(system, "qemu-guest-agent")
    assert doc["runcmd"][: len(agent_on)] == agent_on  # the guest agent first, as before roles
    assert set(doc) <= {
        "hostname", "users", "ssh_pwauth", "packages", "runcmd", "write_files", "yum_repos", "apk_repos",
    }  # fmt: skip
    if system["flavour"] == "apk":
        assert doc["apk_repos"]["alpine_repo"] == {
            "base_url": "https://dl-cdn.alpinelinux.org/alpine",
            "version": "v3.25",
            "community_enabled": True,
        }
    kind = role["kind"]
    if kind == "docker":
        assert set(system["docker"]) <= set(doc["packages"])
        assert vm_cloud_recipes._service_on(system, "docker")[0] in doc["runcmd"]
        cgroups = ["rc-service", "cgroups", "start"]
        if system["init"] == "openrc":  # Alpine: dockerd stops at once without the cgroups service
            assert ["rc-update", "add", "cgroups", "boot"] in doc["runcmd"]
            assert doc["runcmd"].index(cgroups) < doc["runcmd"].index(["rc-service", "docker", "start"])
        else:
            assert cgroups not in doc["runcmd"]
        joins = ["addgroup", "anna", "docker"] if system["init"] == "openrc" else ["usermod", "-aG", "docker", "anna"]
        assert doc["runcmd"][-1] == joins
        assert ("yum_repos" in doc) is (system["flavour"] == "el")
    if kind in ("k3s_server", "k3s_agent"):
        assert "curl" in doc["packages"]
        line = doc["runcmd"][-1]
        assert line[:2] == ["sh", "-c"]
        assert f"INSTALL_K3S_VERSION='{vm_cloud_recipes.K3S_VERSION}'" in line[2]
        assert f"echo '{vm_cloud_recipes.K3S_SCRIPT_SHA256}  /run/k3s-install.sh' | sha256sum -c -" in line[2]
        assert f"INSTALL_K3S_EXEC='{'server' if kind == 'k3s_server' else 'agent'}'" in line[2]
        assert ("write_files" in doc) is (kind == "k3s_agent")
    if kind == "devbox":
        assert set(system["build"] + system["runtimes"]["python"]) <= set(doc["packages"])
        assert doc["ssh_pwauth"] is False
    if kind == "none":
        assert doc["packages"] == ["qemu-guest-agent", *system["base"]] and doc["runcmd"] == agent_on


@pytest.mark.parametrize("catalog_id", ["debian-13-cloud", "ubuntu-2404-cloud", None, "not-in-the-catalog"])
def test_no_role_on_debian_and_ubuntu_is_what_it_was_before_roles(catalog_id):
    settings = _settings(None, password="Dummy-Other-77")
    doc = yaml.safe_load(vm_cloudinit.user_data(settings, "web", vm_catalog.entry(catalog_id or "")))
    passwd = doc["users"][0].pop("passwd")
    assert passwd.startswith("$6$") and "Dummy-Other-77" not in json.dumps(doc)
    assert doc == {
        "hostname": "web",
        "users": [
            {
                "name": "anna",
                "groups": ["sudo"],
                "shell": "/bin/bash",
                "sudo": "ALL=(ALL) NOPASSWD:ALL",
                "lock_passwd": False,
                "ssh_authorized_keys": [PUB],
            }
        ],
        "ssh_pwauth": True,
        "packages": ["qemu-guest-agent"],
        "runcmd": [["systemctl", "enable", "--now", "qemu-guest-agent"]],
    }
    assert list(doc) == ["hostname", "users", "ssh_pwauth", "packages", "runcmd"]


def test_each_system_gets_its_own_names():
    by = {e["id"]: vm_cloud_recipes.system_of(e)["flavour"] for e in CLOUD}
    assert by == {
        "ubuntu-2404-cloud": "ubuntu",
        "debian-13-cloud": "apt",
        "fedora-45-cloud": "dnf",
        "rocky-10-cloud": "el",
        "almalinux-10-cloud": "el",
        "alpine-325-cloud": "apk",
        "arch-cloud": "pacman",
        "opensuse-leap-161-cloud": "zypper",
    }
    assert vm_cloud_recipes.system_of(None)["flavour"] == "apt"
    assert vm_cloud_recipes.system_of({"family": "nix"})["flavour"] == "apt"  # a family with no row: Debian's
    assert vm_cloud_recipes.system_of(vm_catalog.entry("rocky-10-cloud"))["release"] == "10"
    assert vm_cloud_recipes.system_of({"family": "apk", "version": "edge"})["release"] == ""
    # Ubuntu's Compose is its own package; Docker on Rocky and Alma comes from Docker's repository
    assert "docker-compose-v2" in vm_cloud_recipes.FLAVOURS["ubuntu"]["docker"]
    assert "docker-compose-plugin" in vm_cloud_recipes.FLAVOURS["el"]["docker"]
    for flavour, row in vm_cloud_recipes.FLAVOURS.items():
        assert set(row["runtimes"]) == set(vm_cloud_recipes.RUNTIMES) - {"none"}, flavour
        assert row["init"] in ("systemd", "openrc") and row["admin"] in ("sudo", "wheel"), flavour
        assert all(re.fullmatch(r"[a-z0-9][a-z0-9.+-]*", p) for p in [*row["docker"], *row["build"]]), flavour


def test_docker_on_rocky_and_alma_comes_from_dockers_repository():
    doc = _doc(_settings({"kind": "docker"}), "almalinux-10-cloud")
    repo = doc["yum_repos"]["docker-ce-stable"]
    assert repo["baseurl"] == "https://download.docker.com/linux/rhel/10/$basearch/stable"
    assert repo["gpgkey"] == "https://download.docker.com/linux/rhel/gpg" and repo["gpgcheck"] is True
    # an image whose version names no release: the RHEL 10 repository the catalog's images use
    entry = {**vm_catalog.entry("rocky-10-cloud"), "version": ""}
    text = vm_cloudinit.user_data(_settings({"kind": "docker"}), "web", entry)
    assert "/rhel/10/$basearch" in yaml.safe_load(text)["yum_repos"]["docker-ce-stable"]["baseurl"]


@pytest.mark.parametrize("runtime", vm_cloud_recipes.RUNTIMES)
def test_the_dev_box_language(runtime):
    doc = _doc(_settings({"kind": "devbox", "runtime": runtime}), "arch-cloud")
    row = vm_cloud_recipes.FLAVOURS["pacman"]
    assert doc["packages"] == ["qemu-guest-agent", *row["build"], *row["runtimes"].get(runtime, [])]


def test_the_k3s_agent_reads_its_server_and_token_from_a_root_only_file():
    doc = _doc(
        _settings({"kind": "k3s_agent", "server_url": "https://k3s.example.net", "token": JOIN}), "fedora-45-cloud"
    )
    (f,) = doc["write_files"]
    assert f["path"] == "/etc/rancher/k3s/config.yaml" and f["permissions"] == "0600" and f["owner"] == "root:root"
    assert yaml.safe_load(f["content"]) == {"server": "https://k3s.example.net:6443", "token": JOIN}
    assert JOIN not in json.dumps(doc["runcmd"])  # never on a command line


# ---- the answers ----


@pytest.mark.parametrize(
    "raw, want",
    [
        ("https://192.0.2.10", "https://192.0.2.10:6443"),
        ("https://192.0.2.10:7443/", "https://192.0.2.10:7443"),
        ("  https://K3S.Example.NET:6443  ", "https://k3s.example.net:6443"),
        ("https://[2001:db8::1]", "https://[2001:db8::1]:6443"),
    ],
)
def test_the_server_address_is_written_back_plainly(raw, want):
    assert vm_cloud_recipes.checked({"kind": "k3s_agent", "server_url": raw, "token": JOIN}, True)["server_url"] == want


@pytest.mark.parametrize(
    "role, key",
    [
        ("docker", "srv.vmci_role_bad"),
        ({"kind": "minecraft"}, "srv.vmci_role_bad"),
        ({"kind": "devbox", "runtime": "cobol"}, "srv.vmci_role_bad"),
        ({"kind": "devbox"}, "srv.vmci_devbox_key"),  # no SSH key below
        ({"kind": "k3s_agent", "server_url": "http://192.0.2.10", "token": JOIN}, "srv.vmci_url_bad"),
        ({"kind": "k3s_agent", "server_url": "https://user:pw@192.0.2.10", "token": JOIN}, "srv.vmci_url_bad"),
        ({"kind": "k3s_agent", "server_url": "https://192.0.2.10/api", "token": JOIN}, "srv.vmci_url_bad"),
        ({"kind": "k3s_agent", "server_url": "https://192.0.2.10?x=1", "token": JOIN}, "srv.vmci_url_bad"),
        ({"kind": "k3s_agent", "server_url": "https://192.0.2.10:99999", "token": JOIN}, "srv.vmci_url_bad"),
        ({"kind": "k3s_agent", "server_url": "https://bad_host$(id)", "token": JOIN}, "srv.vmci_url_bad"),
        ({"kind": "k3s_agent", "server_url": "https://a.example\n#x", "token": JOIN}, "srv.vmci_url_bad"),
        ({"kind": "k3s_agent", "server_url": "https://" + "a" * 300, "token": JOIN}, "srv.vmci_url_bad"),
        ({"kind": "k3s_agent", "server_url": "https://192.0.2.10"}, "srv.vmci_join_bad"),
        ({"kind": "k3s_agent", "server_url": "https://192.0.2.10", "token": "short"}, "srv.vmci_join_bad"),
        (
            {"kind": "k3s_agent", "server_url": "https://192.0.2.10", "token": JOIN + "\nruncmd: [x]"},
            "srv.vmci_join_bad",
        ),
        ({"kind": "k3s_agent", "server_url": "https://192.0.2.10", "token": "has spaces in it"}, "srv.vmci_join_bad"),
    ],
)
def test_role_answers_are_checked(role, key):
    raw = {"user": "anna", "password": "Dummy-Other-77", "role": role}
    with pytest.raises(vm_cloudinit.SeedError) as e:
        vm_cloudinit.checked(raw)
    assert e.value.text_key == key
    assert JOIN not in str(e.value) and JOIN not in json.dumps(e.value.params)  # a refusal never repeats the token


def test_no_role_and_none_are_the_same():
    for role in (None, "", {}, {"kind": "none"}, {"kind": ""}):
        settings = vm_cloudinit.checked({"user": "anna", "ssh_keys": [PUB], "role": role})
        assert "role" not in settings
    assert _settings({"kind": "devbox"})["role"] == {"kind": "devbox", "runtime": "none"}


# ---- values that try to break out of the YAML ----

TRICKS = [
    'x": evil\nruncmd: [["rm", "-rf", "/"]]',
    "a\u2028runcmd: [reboot]\u0085packages: [nmap]",
    "!!python/object/apply:os.system ['id']",
    "#cloud-config\n- write_files: []",
    "'; reboot; echo '",
    "😀 \\ ' \" : - & * ! | > % @ `",
]


@pytest.mark.parametrize("trick", TRICKS)
def test_values_stay_values(trick):
    """An SSH key's comment and a k3s token can hold almost anything: each comes back as the one
    string it was, and the document keeps its own keys and commands."""
    key = f"ssh-ed25519 AAAAC3Nza {trick}"[:300].replace("\r", "").replace("\n", " ")
    token = "K10" + re.sub(r"[^\x21-\x7e]", "", trick) + "::server:abcdef"
    settings = _settings({"kind": "k3s_agent", "server_url": "https://192.0.2.10", "token": token})
    settings["ssh_keys"] = [key, f"ssh-rsa AAAAB3Nza {trick}"]  # as checked() would keep a key with a raw comment
    for entry in CLOUD:
        text = vm_cloudinit.user_data(settings, "web", entry)
        doc = yaml.safe_load(text)
        assert doc["users"][0]["ssh_authorized_keys"] == settings["ssh_keys"]
        assert yaml.safe_load(doc["write_files"][0]["content"])["token"] == token
        clean = vm_cloudinit.user_data({**settings, "ssh_keys": [PUB]}, "web", entry)
        assert doc["runcmd"] == yaml.safe_load(clean)["runcmd"] and set(doc) == set(yaml.safe_load(clean))


def test_a_key_with_a_comment_full_of_yaml_goes_through_the_checks():
    tricky = "ssh-ed25519 AAAAC3Nza anna: [x] # y\u2028z ' \""
    settings = vm_cloudinit.checked({"user": "anna", "ssh_keys": [tricky]})
    doc = yaml.safe_load(vm_cloudinit.user_data(settings, "web", vm_catalog.entry("opensuse-leap-161-cloud")))
    assert doc["users"][0]["ssh_authorized_keys"] == [tricky]


# ---- the join token stays out of logs and records ----


def _roomy(monkeypatch):
    from backend.services import vm_host

    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * 1024**3)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "scan_isos", lambda *a, **k: [])
    img = {"name": "alpine-3.25.1-x86_64-cloudinit-r0.qcow2", "path": "/isos/alpine-3.25.1-x86_64-cloudinit-r0.qcow2"}
    monkeypatch.setattr(vm_host, "scan_disk_images", lambda *a, **k: [img])


def test_the_join_token_is_only_on_the_seed_disc(client, auth_headers, monkeypatch, caplog, capsys):
    _roomy(monkeypatch)
    caplog.set_level(logging.DEBUG)
    made = []
    real = vm_cloudinit.seed_files
    monkeypatch.setattr(vm_cloudinit, "seed_files", lambda vm, s: made.append(real(vm, s)) or made[-1])
    role = {"kind": "k3s_agent", "server_url": "https://192.0.2.10:6443", "token": JOIN}
    res = client.post(
        "/api/vms",
        json={
            "name": "node2",
            "preset": "cloud",
            "cloud_image_id": "alpine-325-cloud",
            "cloud_init": {"user": "anna", "ssh_keys": [PUB], "role": role},
        },
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    vm = res.json()
    assert JOIN not in res.text and vm["cloud_image_id"] == "alpine-325-cloud"
    (files,) = made
    assert JOIN in files["user-data"].decode() and JOIN not in files["meta-data"].decode()
    with open(vm["iso_path"], "rb") as f:
        assert JOIN.encode() in f.read()  # the one place it goes: the seed disc, for Kiboto's user only
    assert oct(os.stat(vm["iso_path"]).st_mode & 0o777) == "0o600"
    with open(vm_store.VMS_CONFIG_FILE, encoding="utf-8") as f:
        assert JOIN not in f.read()
    assert JOIN not in json.dumps(list(Z_STATE.event_log), default=str)
    assert JOIN not in caplog.text
    out, err = capsys.readouterr()
    assert JOIN not in out and JOIN not in err
    # a refused token is not repeated either
    bad = {**role, "token": JOIN + " x"}
    res = client.post(
        "/api/vms",
        json={
            "name": "node3",
            "preset": "cloud",
            "cloud_image_id": "alpine-325-cloud",
            "cloud_init": {"user": "anna", "ssh_keys": [PUB], "role": bad},
        },
        headers=auth_headers,
    )
    assert res.status_code == 400 and res.json()["text"]["msg_key"] == "srv.vmci_join_bad"
    assert JOIN not in res.text and JOIN not in caplog.text


# ---- the catalog entries ----

REQUIRED = (
    "id", "name", "distribution", "version", "kind", "category", "section", "family", "aliases", "badge",
    "architecture", "kernel", "description", "download_url", "mirror_urls", "filename", "size_bytes",
    "size_formatted", "checksum_url", "recommended_specs",
)  # fmt: skip


@pytest.mark.parametrize("entry", vm_cloud_images.MORE_CLOUD_IMAGES, ids=lambda e: e["id"])
def test_new_cloud_entries_are_whole_and_pinned(entry):
    assert all(k in entry for k in REQUIRED), [k for k in REQUIRED if k not in entry]
    assert entry["kind"] == "cloud" and entry["category"] == "linux" and entry["section"] == "server"
    assert entry["family"] in ("dnf", "apk", "pacman", "zypper") and entry["architecture"] == "x86_64"
    assert re.fullmatch(r"[a-z0-9-]{1,64}", entry["id"]) and entry["id"].endswith("-cloud")
    assert entry["aliases"] and all(a == a.lower().strip() for a in entry["aliases"]) and "cloud" in entry["aliases"]
    assert entry["description"].endswith("ready at its first start.")
    url = entry["download_url"]
    assert url.startswith("https://") and url.rsplit("/", 1)[1] == entry["filename"]
    assert entry["filename"].endswith(".qcow2") and not entry.get("unpack")
    assert "latest" not in url.lower() and "current" not in url.lower()  # a build, never an alias
    assert entry["checksum_url"].startswith("https://") and entry["checksum_url"].split("/")[2] == url.split("/")[2]
    assert all(m.startswith("https://") and m.endswith(entry["filename"]) for m in entry["mirror_urls"])
    digest = entry.get("sha512") or entry.get("sha256")
    assert re.fullmatch(r"[0-9a-f]{128}" if entry.get("sha512") else r"[0-9a-f]{64}", digest)
    assert entry["size_bytes"] > 100 * 1024**2 and entry["size_formatted"].startswith("about ")
    spec = entry["recommended_specs"]
    assert spec["min_vcpus"] >= 1 and spec["min_ram_gb"] > 0 and spec["min_disk_gb"] >= 1
    assert spec["recommended_bus"] == "virtio"
    assert vm_catalog.entry(entry["id"]) is entry and entry["id"] in vm_presets.CLOUD_IMAGES


def test_cloud_ids_are_unique_and_ubuntu_stays_the_default():
    ids = [e["id"] for e in vm_catalog.CATALOG]
    assert len(ids) == len(set(ids)) and set(ids) >= NEW_IDS
    assert len({e["filename"] for e in CLOUD}) == len(CLOUD)
    assert vm_presets.CLOUD_IMAGES[0] == "ubuntu-2404-cloud"
    found = vm_catalog.with_local_state(
        [], [{"name": "Arch-Linux-x86_64-cloudimg-20261215.640028.qcow2", "path": "/i/a"}]
    )
    assert {e["id"]: e for e in found}["arch-cloud"]["downloaded"] is True


def test_the_cloud_preset_takes_every_catalog_cloud_image():
    disks = [{"name": e["filename"], "path": f"/isos/{e['filename']}"} for e in CLOUD]
    for entry in CLOUD:
        out = vm_presets.apply("cloud", {"cloud_image_id": entry["id"]}, {"cloud_image_id"}, [], disks)
        assert out["disk_image_path"] == f"/isos/{entry['filename']}" and out["cloud_image_id"] == entry["id"]
    with pytest.raises(vm_presets.PresetError) as e:
        vm_presets.apply("cloud", {"cloud_image_id": "haos"}, {"cloud_image_id"}, [], disks)
    assert e.value.text_key == "srv.vmx_preset_bad_cloud"
