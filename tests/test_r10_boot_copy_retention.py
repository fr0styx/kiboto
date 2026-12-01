"""A4: the newest copy made before a Kiboto update is kept, however many apt copies come after."""

from backend.services.boot_environments import to_prune


def _c(name, kind, t):
    return {"name": name, "kind": kind, "made_at": t}


def test_apt_copies_never_push_out_the_newest_kiboto_copy():
    copies = [_c(f"apt{i}", "apt", 100 - i) for i in range(6)] + [_c("k1", "kiboto", 50), _c("k0", "kiboto", 40)]
    gone = [c["name"] for c in to_prune(copies)]
    assert "k1" not in gone and "k0" in gone
    assert gone == ["apt4", "apt5", "k0"]  # five stay: the newest kiboto copy and the four newest others


def test_fewer_than_five_and_no_kiboto_copy():
    assert to_prune([_c("a", "apt", 3), _c("b", "kiboto", 2)]) == []
    copies = [_c(f"apt{i}", "apt", 10 - i) for i in range(7)]
    assert [c["name"] for c in to_prune(copies)] == ["apt5", "apt6"]
    assert to_prune([]) == []
