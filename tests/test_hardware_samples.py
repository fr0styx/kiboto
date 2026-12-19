"""No drives or backend processes are queried here. All counters are synthetic."""

import pytest

from scripts import hardware_budgets as budgets
from scripts import hardware_spindown as spin


@pytest.mark.parametrize("viewers", [0, 1])
def test_runner_requires_idle_samples(tmp_path, monkeypatch, viewers):
    values = {"viewers": viewers, "idle-cpu": 0.0}
    monkeypatch.setattr(budgets, "measure", lambda *a, **k: values)
    args = ["--strict", "idle-cpu", "--only", "idle-cpu", "--results", str(tmp_path)]
    assert budgets.main(args) == 0
    assert budgets.main([*args, "--require-sample"]) == (2 if viewers else 0)


@pytest.mark.parametrize(
    ("disks", "pid", "end", "counter"),
    [
        ([], "5", {"d": 1}, 1),
        (["d"], None, {"d": 1}, 1),
        (["d"], "5", {}, 1),
        (["d"], "5", {"d": 1}, None),
    ],
)
def test_missing_spin_data_is_not_a_pass(tmp_path, monkeypatch, disks, pid, end, counter, capsys):
    samples = [(0, {"d": 1}, 0), (30, end, counter)]
    monkeypatch.setattr(spin, "measure", lambda *args: (disks, pid, samples))
    args = ["--results", str(tmp_path)]
    assert spin.main(args) == 0
    assert spin.main([*args, "--require-sample"]) == 2
    assert "PASS" not in capsys.readouterr().out


def test_unreadable_backend_rss_is_not_a_zero_memory_pass(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(budgets, "measure", lambda *args, **kw: {"backend-memory": 0.0})
    args = ["--only", "backend-memory", "--strict", "--results", str(tmp_path)]
    assert budgets.main([*args, "--require-sample"]) == 2
    assert "SKIP backend-memory" in capsys.readouterr().out


def test_complete_samples_save_results(tmp_path, monkeypatch):
    sample = [(0, {"d": 1}, 10), (30, {"d": 1}, 10)]
    monkeypatch.setattr(spin, "measure", lambda *args: (["d"], "5", sample))
    assert spin.main(["--require-sample", "--results", str(tmp_path)]) == 0
    assert list((tmp_path / "spindown").glob("*.json"))
