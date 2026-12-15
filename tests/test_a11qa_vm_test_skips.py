"""A11-QA-16: a monthly test start skipped for want of memory is tried again the next night (its
time is not stamped as a test), and the third skip in a row is told like a failed test."""

import time

from backend.services import notifications, vm_backup_test
from backend.services import vm_backup_plans as plans
from tests.test_vm3_backup_plans import Calls, _plan, machines  # noqa: F401  (the plans fixture)

SKIP = {"result": "skipped", "said": "Not enough free memory to start it now."}


def _skip_nights(monkeypatch, n):
    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda title, msg, **kw: sent.append(kw))
    monkeypatch.setattr(vm_backup_test, "start_copy", lambda *a, **_kw: dict(SKIP))
    p = _plan(vms=["vm-aaa"])
    plans.run_plan(p["id"], call=Calls())
    recs = [plans.test_plan(p["id"]) for _ in range(n)]
    return p, recs, [kw for kw in sent if str(kw.get("dedup_key", "")).startswith("vm-plan-test-")]


def test_a_skipped_test_is_due_again_the_next_night(machines, monkeypatch):
    p, recs, sent = _skip_nights(monkeypatch, 1)
    plan = plans.get_plan(p["id"])
    assert recs[0]["result"] == "skipped" and plan["last_test"]["result"] == "skipped"  # the card still says so
    assert plans.test_due(plan, time.time() + 86400)
    assert not (plan["machines"]["vm-aaa"].get("last_test_at") or 0)  # the machine was not tested
    assert sent == []


def test_the_third_skip_in_a_row_is_told(machines, monkeypatch):
    p, recs, sent = _skip_nights(monkeypatch, 3)
    assert [r.get("skips") for r in recs] == [1, 2, 3]
    assert len(sent) == 1 and sent[0]["text"]["title_key"] == "alert.vm_plan_test_failed.title"
    assert SKIP["said"] in str(sent[0]["text"])


def test_a_passed_test_after_skips_starts_the_month_again(machines, monkeypatch):
    p, _recs, _sent = _skip_nights(monkeypatch, 2)
    monkeypatch.setattr(vm_backup_test, "start_copy", lambda *a, **_kw: {"result": "passed", "said": "ok"})
    rec = plans.test_plan(p["id"])
    assert not rec.get("skips")
    assert not plans.test_due(plans.get_plan(p["id"]), time.time() + 86400)
