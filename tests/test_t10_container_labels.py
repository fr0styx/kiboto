"""Container and network labels: Kiboto writes only its own names; the old ones are read on what was
made before (legacy_names) and become the new ones when Kiboto makes a container again."""

import pathlib

from backend import legacy_names, product
from backend.services import container_mutator as cm

ROOT = pathlib.Path(__file__).resolve().parent.parent
OLD_LABELS = (legacy_names.OLD_MANAGED_LABEL, legacy_names.OLD_APP_LABEL, legacy_names.OLD_FOLLOW_TAG_LABEL)


def test_what_kiboto_writes_carries_only_the_new_names():
    assert product.managed_labels() == {"com.kiboto.managed": "1"}
    assert product.follow_tag_labels() == {"kiboto.image.follow-tag": "1"}


def test_only_legacy_names_knows_the_old_label_names():
    users = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "backend").rglob("*.py")
        if p.name != "legacy_names.py"
        and any(n in p.read_text(encoding="utf-8") for n in ("OLD_MANAGED_LABEL", "OLD_APP_LABEL", "OLD_FOLLOW_TAG"))
    ]
    assert users == []


def test_a_container_made_before_is_still_read_as_kibotos():
    assert legacy_names.is_managed({legacy_names.OLD_MANAGED_LABEL: "1"})
    assert legacy_names.is_managed(product.managed_labels())
    assert not legacy_names.is_managed({"com.example.managed": "1"}) and not legacy_names.is_managed(None)
    assert legacy_names.follows_tag({legacy_names.OLD_FOLLOW_TAG_LABEL: "1"})
    assert legacy_names.follows_tag(product.follow_tag_labels()) and not legacy_names.follows_tag({})


def test_a_filter_looks_for_the_label_and_its_old_name():
    assert legacy_names.with_old_label(product.MANAGED_LABEL) == (product.MANAGED_LABEL, legacy_names.OLD_MANAGED_LABEL)
    assert legacy_names.with_old_label(product.APP_LABEL) == (product.APP_LABEL, legacy_names.OLD_APP_LABEL)
    assert legacy_names.with_old_label("com.docker.compose.project") == ("com.docker.compose.project",)


def test_old_labels_become_the_new_ones_and_a_new_one_wins():
    old = {
        legacy_names.OLD_MANAGED_LABEL: "1",
        legacy_names.OLD_FOLLOW_TAG_LABEL: "1",
        legacy_names.OLD_APP_LABEL: "office",
        product.APP_LABEL: "photos",  # both there: the new one is kept
        "com.docker.compose.service": "web",
    }
    assert legacy_names.relabeled(old) == {
        product.MANAGED_LABEL: "1",
        product.FOLLOW_TAG_LABEL: "1",
        product.APP_LABEL: "photos",
        "com.docker.compose.service": "web",
    }
    assert legacy_names.relabeled(None) == {}


def test_an_update_makes_a_container_from_before_again_with_the_new_labels(monkeypatch):
    monkeypatch.setattr(cm, "_docker_request", lambda m, p, timeout=0, **_kw: (404, {}))  # image config unknown
    config = {
        "Image": "nginx:1@sha256:" + "a" * 64,
        "Labels": {legacy_names.OLD_MANAGED_LABEL: "1", legacy_names.OLD_FOLLOW_TAG_LABEL: "1", "app": "web"},
    }
    inspect = {"Id": "c1", "Config": config, "HostConfig": {}, "Mounts": []}
    body = cm._build_recreate_create_body(
        inspect_data=inspect,
        config=config,
        host_config={},
        env=None,
        binds=None,
        port_bindings=None,
        network_mode=None,
        restart_policy=None,
        target_image="nginx:1@sha256:" + "b" * 64,
    )
    assert body["Labels"] == {product.MANAGED_LABEL: "1", product.FOLLOW_TAG_LABEL: "1", "app": "web"}
    assert not set(body["Labels"]) & set(OLD_LABELS)
