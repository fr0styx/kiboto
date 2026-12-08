"""Virtual machines, installer images and apps wait for a storage pool on a machine set up for
Kiboto (APPSVM-4): on the small system disk they filled it, and the first machine made there kept
every later one there too, even after a pool was made."""

from backend.errors import ApiError, said
from backend.hardware.pal import system_disk


def pool_first() -> None:
    """A route dependency: refused (409) while a managed host has no pool."""
    if system_disk.waits_for_pool():
        sentence, slug = system_disk.NO_POOL_YET
        raise ApiError(409, sentence, slug, text=said(slug))


def no_move_under_way() -> None:
    """A route dependency: refused (409) while what was on the system disk moves to a pool. A
    machine made, cloned, restored or changed meanwhile would be left behind on the system disk
    (OS10-STORAGE-1), and so would an installer image uploaded or downloaded (OS10-STORAGE-10)."""
    from backend.services import system_disk_move

    if system_disk_move.under_way():
        raise ApiError(409, system_disk_move.UNDER_WAY, "sysmove_under_way", text=said("sysmove_under_way"))
