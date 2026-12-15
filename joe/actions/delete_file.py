"""Safe file deletion: always builds a DeletePlan requiring UI confirmation."""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from joe.actions.base import ActionContext, ActionResult
from joe.actions.read_file import resolve_target_file

log = logging.getLogger(__name__)

FO_DELETE = 3
FOF_ALLOWUNDO = 0x0040
FOF_WANTNUKEWARNING = 0x4000


@dataclass(frozen=True)
class DeletePlan:
    """Pending delete awaiting explicit user confirmation."""

    target: Path


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_uint16),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def send_to_recycle_bin(path: Path) -> bool:
    """Move `path` to the Windows Recycle Bin (recoverable)."""
    if not path.is_absolute() or not path.is_file() or path.is_symlink():
        return False
    if sys.platform != "win32":
        log.warning(
            "Non-Windows platform: refusing permanent unlink for %s (no Recycle Bin available)", path
        )
        return False

    op = _SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = f"{path}\0\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_WANTNUKEWARNING
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        log.warning("Recycle Bin delete returned code=%s for %s", rc, path)
        return False
    log.info("Moved %s to Recycle Bin", path)
    return True


def run(argument: str, ctx: ActionContext) -> ActionResult:
    target = resolve_target_file(argument, ctx)
    if target is None:
        return ActionResult.failure(f'Could not find "{argument}" to delete.')
    return ActionResult.success(
        f"Confirm deleting {target.name}?",
        plan=DeletePlan(target=target),
    )
