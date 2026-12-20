"""File backup success and recovery coverage are separate facts. No disk or Docker access here."""

import re
import time
from typing import Any


def gaps(repo: dict[str, Any]) -> list[str]:
    reasons = list(repo.get("backup_gaps") or [])
    if repo.get("apps_outside") and "excluded" not in reasons:
        reasons.append("excluded")  # older versions recorded only the list of exclusions
    return reasons


def needs_attention(repo: dict[str, Any]) -> bool:
    return bool(repo.get("check_failed") or repo.get("last_unreadable") or gaps(repo))


def last_good(repo: dict[str, Any]) -> Any:
    if repo.get("check_failed"):
        return None
    return repo.get("last_complete_backup") if needs_attention(repo) else repo.get("last_backup")


def database_exports(dumps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Store the container and outcome, never dump stderr or connection details."""
    return [
        {"name": str(d["name"])[:128], "ok": d.get("ok") is True}
        for d in dumps
        if isinstance(d, dict) and d.get("name") and d.get("kind") != "inventory"
    ]


def run_coverage(
    repo: dict[str, Any], result: dict[str, Any], apps: dict[str, Any], outside: list[dict[str, Any]], files_id: str
) -> dict[str, Any]:
    """Record only bounded reasons, never dump output or a raw exception. Files can still be useful."""
    reasons = []
    if apps.get("recovery_key_missing"):
        reasons.append("recovery_key")
    elif not result["settings_copy"] or not re.fullmatch("[0-9a-f]{64}", files_id):
        reasons.append("settings_copy")
    failed = [d for d in result["dumps"] if not d.get("ok")]
    if any(d.get("kind") != "inventory" for d in failed):
        reasons.append("database")
    if repo.get("apps") and (
        apps.get("error")
        or any(d.get("kind") == "inventory" for d in failed)
        or any(not a.get("in_copy") for a in apps.get("apps") or [])
    ):
        reasons.append("app_inventory")
    if outside:
        reasons.append("excluded")
    now = time.time()
    partial = reasons or result["unreadable"]
    return {
        "last_backup": now,
        "backup_gaps": reasons,
        "database_exports": apps.get("database_exports", []),
        "last_complete_backup": repo.get("last_complete_backup") if partial else now,
        "apps_outside": outside,
    }
