#!/usr/bin/env python3
"""Deterministic, balanced test-file sharding for pytest in CI.

Splits non-E2E Python test files (``tests/test_*.py``, excluding
``tests/test_e2e_*.py``) into ``N`` shards using greedy Longest Processing
Time (LPT) bin-packing so CI runners finish together.

Files sharing a ``pytest.mark.xdist_group("...")`` marker are kept in the
same shard so ``pytest-xdist --dist loadgroup`` parses shared fixtures (such
as ``tests/source_trees.py``) only once instead of once per shard.

Can be used either as a CLI or directly as a pytest plugin (avoiding O(N^2)
collection overhead from passing hundreds of explicit file arguments):

    KIBOTO_PYTEST_SHARD=2/4 pytest -p scripts.pytest_shard -n 4 ...
    python scripts/pytest_shard.py 2/4
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / "tests"
_XDIST_GROUP_RE = re.compile(r'xdist_group\(\s*["\']([^"\']+)["\']\s*\)')
_TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+test_", re.M)

# Cached set of absolute POSIX paths allowed for the active KIBOTO_PYTEST_SHARD.
_ALLOWED_PATHS: frozenset[str] | None = None


def parse_shard(spec: str) -> tuple[int, int]:
    """Parse ``"2/4"`` into ``(2, 4)``; raise ``ValueError`` on bad input."""
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", spec or "")
    if not m:
        raise ValueError(f"shard must look like 2/4 (part/parts), got {spec!r}")
    index, count = int(m.group(1)), int(m.group(2))
    if count < 1 or index < 1 or index > count:
        raise ValueError(f"shard index/count out of range: {index}/{count}")
    return index, count


def list_unit_test_files(tests_dir: Path = TESTS_DIR, root: Path = ROOT) -> list[str]:
    """Return sorted repo-relative paths for all non-E2E ``tests/test_*.py`` files."""
    files = []
    for entry in sorted(tests_dir.iterdir()):
        if not entry.is_file():
            continue
        name = entry.name
        if name.startswith("test_") and name.endswith(".py") and not name.startswith("test_e2e_"):
            files.append(entry.relative_to(root).as_posix())
    return files


def _file_weight_and_group(path: Path) -> tuple[int, str | None]:
    """Estimate relative runtime weight and detect any ``xdist_group`` marker."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 1000, None
    weight = len(text)
    weight += len(_TEST_DEF_RE.findall(text)) * 600
    if "restic" in text or "rclone" in text:
        weight += 65000
    if "source_trees" in text or "ast.parse" in text or "rglob(" in text or "os.walk(" in text:
        weight += 45000
    if "tracemalloc" in text or "fdatasync" in text or "themes.py" in text or "openapi(" in text:
        weight += 55000
    if "TestClient" in text or "auth_headers" in text or "(client" in text or ", client" in text:
        weight += 12000
    if "subprocess" in text or "uvicorn" in text or "websocket" in text:
        weight += 18000
    if "time.sleep(" in text or "asyncio.sleep(" in text:
        weight += 15000
    m = _XDIST_GROUP_RE.search(text)
    return max(weight, 500), (m.group(1) if m else None)


def plan_shards(files: list[str], count: int, root: Path = ROOT) -> list[list[str]]:
    """Partition ``files`` into ``count`` balanced shards, keeping xdist groups together."""
    if count < 1:
        raise ValueError(f"count must be >= 1, got {count}")

    groups: dict[str, list[tuple[str, int]]] = {}
    singles: list[tuple[list[str], int]] = []

    for rel in sorted(set(files)):
        w, grp = _file_weight_and_group(root / rel)
        if grp:
            groups.setdefault(grp, []).append((rel, w))
        else:
            singles.append(([rel], w))

    units: list[tuple[list[str], int]] = list(singles)
    for grp_items in groups.values():
        grp_files = sorted(f for f, _ in grp_items)
        grp_weight = sum(w for _, w in grp_items)
        units.append((grp_files, grp_weight))

    # Greedy LPT: heaviest unit goes onto the lightest shard; tie-break by first path.
    units.sort(key=lambda u: (-u[1], u[0][0]))

    shards: list[list[str]] = [[] for _ in range(count)]
    loads: list[int] = [0] * count
    for unit_files, unit_weight in units:
        lightest = min(range(count), key=lambda i: (loads[i], i))
        shards[lightest].extend(unit_files)
        loads[lightest] += unit_weight

    for shard in shards:
        shard.sort()
    return shards


def _allowed_for_env() -> frozenset[str] | None:
    global _ALLOWED_PATHS
    spec = os.environ.get("KIBOTO_PYTEST_SHARD", "").strip()
    if not spec:
        return None
    if _ALLOWED_PATHS is None:
        index, count = parse_shard(spec)
        files = list_unit_test_files()
        chosen = plan_shards(files, count)[index - 1]
        _ALLOWED_PATHS = frozenset((ROOT / rel).resolve().as_posix() for rel in chosen)
    return _ALLOWED_PATHS


def pytest_ignore_collect(collection_path: Path, config: object) -> bool | None:
    """Skip test files outside the active ``KIBOTO_PYTEST_SHARD`` in O(1)."""
    allowed = _allowed_for_env()
    if allowed is None:
        return None
    p = Path(str(collection_path))
    if p.is_dir():
        return None
    name = p.name
    if name.startswith("test_") and name.endswith(".py"):
        return p.resolve().as_posix() not in allowed
    return None


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 1:
        spec = args[0]
    elif len(args) == 2:
        spec = f"{args[0]}/{args[1]}"
    else:
        print("usage: pytest_shard.py <index>/<count> | <index> <count>", file=sys.stderr)
        return 2
    index, count = parse_shard(spec)
    files = list_unit_test_files()
    shards = plan_shards(files, count)
    chosen = shards[index - 1]
    if chosen:
        sys.stdout.write("\n".join(chosen) + "\n")
    print(
        f"pytest_shard: part {index}/{count}: {len(chosen)} of {len(files)} test files",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
