"""VM trial (vmfixe 2): a copy named "Office PC 2" was refused with pydantic's pattern text. Copy and
import follow the shared machine-name rule (vm_names), and a VM route's 422 is one plain sentence
(with its locale key) instead of pydantic's words."""

from backend.api import vms_more
from backend.services import vm_clone, vm_qemu, vm_store
from tests.test_vmr_clone_export_import import _source, _wait, tools  # noqa: F401  (tools is a fixture)


def test_a_copy_may_have_spaces_in_its_name(client, auth_headers, tools):  # noqa: F811
    _source("vm-office")
    res = client.post("/api/vms/vm-office/clone", json={"name": "Office PC 2"}, headers=auth_headers)
    assert res.status_code == 200, res.text
    _wait(res.json()["job_id"])
    new = next(v for v in vm_qemu.load_vms() if v["id"] == res.json()["vm_id"])
    assert new["name"] == "Office PC 2" and new["id"].startswith("vm-")
    assert not vm_clone.still_copying({"cloning": "job:gone"})


def test_a_bad_copy_name_is_refused_with_the_rule_in_words(client, auth_headers):
    res = client.post("/api/vms/vm-office/clone", json={"name": "a/b"}, headers=auth_headers)
    assert res.status_code == 422
    body = res.json()
    assert body["detail"] == 'A name has 2 to 64 characters. Spaces are fine; / \\ < > " and ` are not.'
    assert body["text"] == {"msg_key": "srv.vmx_name_bad", "params": {}}
    assert "pattern" not in body["detail"] and "Value error" not in body["detail"]


def test_an_import_may_have_spaces_and_refuses_a_bad_name(client, auth_headers, tools, monkeypatch, tmp_path):  # noqa: F811
    isos = tmp_path / "isos"
    isos.mkdir()
    (isos / "box.qcow2").write_text("Q")
    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(isos)])
    ok = client.post("/api/vms/import", json={"path": str(isos / "box.qcow2"), "name": "Old Box"}, headers=auth_headers)
    assert ok.status_code == 200, ok.text
    _wait(ok.json()["job_id"])
    assert any(v["name"] == "Old Box" for v in vm_qemu.load_vms())
    bad = client.post("/api/vms/import", json={"path": str(isos / "box.qcow2"), "name": "<b>"}, headers=auth_headers)
    assert bad.status_code == 422 and bad.json()["text"]["msg_key"] == "srv.vmx_name_bad"
    assert vms_more._name_rule(None) is None


def test_other_vm_422s_name_the_value_in_one_sentence(client, auth_headers):
    res = client.post("/api/vms", json={"name": "Office PC", "vcpus": 0}, headers=auth_headers)
    assert res.status_code == 422
    body = res.json()
    assert body["detail"] == "Kiboto can't use the value given for “vcpus”."
    assert body["text"] == {"msg_key": "srv.vm_bad_value", "params": {"field": "vcpus"}}
    assert body["errors"][0]["field"] == "vcpus"  # the details stay for whoever reads them


def test_a_rule_without_a_key_is_still_said_plainly():
    detail, text = vms_more_plain({"type": "value_error", "ctx": {"error": ValueError("Too big.")}})
    assert detail == "Too big." and text["msg_key"] == "srv.vm_bad_value"


def test_other_pages_keep_their_422s(client, auth_headers):
    res = client.post("/api/auth/login", json={}, headers=auth_headers)
    assert res.status_code == 422 and res.json()["detail"].startswith("Invalid ")


def vms_more_plain(raw):
    from backend.errors import _plain_refusal

    return _plain_refusal(raw, "x")
