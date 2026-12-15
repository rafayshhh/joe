"""Safe, preview-first file organization with undo history."""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from joe.actions.base import ActionContext, ActionResult
from joe.core.config import expand

log = logging.getLogger(__name__)

CATEGORY_MAP: dict[str, str] = {
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".txt": "Documents",
    ".md": "Documents",
    ".rtf": "Documents",
    ".odt": "Documents",
    ".csv": "Documents",
    ".xls": "Documents",
    ".xlsx": "Documents",
    ".ppt": "Documents",
    ".pptx": "Documents",
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".gif": "Images",
    ".webp": "Images",
    ".bmp": "Images",
    ".svg": "Images",
    ".ico": "Images",
    ".heic": "Images",
    ".mp4": "Videos",
    ".mkv": "Videos",
    ".mov": "Videos",
    ".avi": "Videos",
    ".webm": "Videos",
    ".wmv": "Videos",
    ".flv": "Videos",
    ".mp3": "Audio",
    ".wav": "Audio",
    ".flac": "Audio",
    ".aac": "Audio",
    ".ogg": "Audio",
    ".m4a": "Audio",
    ".wma": "Audio",
    ".zip": "Archives",
    ".rar": "Archives",
    ".7z": "Archives",
    ".tar": "Archives",
    ".gz": "Archives",
    ".bz2": "Archives",
    ".py": "Code",
    ".js": "Code",
    ".ts": "Code",
    ".tsx": "Code",
    ".jsx": "Code",
    ".html": "Code",
    ".css": "Code",
    ".json": "Code",
    ".yaml": "Code",
    ".yml": "Code",
    ".xml": "Code",
    ".sql": "Code",
    ".sh": "Code",
    ".ps1": "Code",
    ".bat": "Code",
    ".exe": "Installers",
    ".msi": "Installers",
    ".msix": "Installers",
    ".dmg": "Installers",
    ".deb": "Installers",
    ".iso": "Installers",
    ".psd": "Design",
    ".ai": "Design",
    ".fig": "Design",
    ".sketch": "Design",
    ".blend": "Design",
}

SHORTCUT_EXTS = {".lnk", ".url"}
SKIP_FILES = {"desktop.ini", "thumbs.db", ".ds_store"}


@dataclass(frozen=True)
class FileMove:
    source: Path
    destination: Path
    category: str


@dataclass(frozen=True)
class MovePlan:
    root: Path
    moves: list[FileMove] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)


def _category_for(path: Path, mode: str = "type") -> str:
    if mode == "date":
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime)
            return mtime.strftime("%Y-%m")
        except OSError:
            return "Other"
    return CATEGORY_MAP.get(path.suffix.lower(), "Other")


def _unique_destination(dest: Path, reserved: set[Path]) -> Path:
    if not dest.exists() and dest not in reserved:
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    idx = 1
    while True:
        candidate = parent / f"{stem} ({idx}){suffix}"
        if not candidate.exists() and candidate not in reserved:
            return candidate
        idx += 1


def resolve_target_dir(argument: str, ctx: ActionContext) -> Path | None:
    """Resolve folder aliases ('downloads', 'desktop', etc.) or an explicit path."""
    cleaned = (argument or "").strip().strip('"').strip("'")
    if not cleaned:
        cleaned = "downloads"

    lowered = cleaned.lower()
    for suffix in (" by date", " by type"):
        if lowered.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
            lowered = cleaned.lower()
            break  # strip mode suffix (by date / by type)

    for candidate in ctx.config.resolved_search_dirs():
        if candidate.name.lower() == lowered:
            return candidate

    alias_map = {
        "downloads": "%USERPROFILE%\\Downloads",
        "download": "%USERPROFILE%\\Downloads",
        "desktop": "%USERPROFILE%\\Desktop",
        "documents": "%USERPROFILE%\\Documents",
        "docs": "%USERPROFILE%\\Documents",
        "pictures": "%USERPROFILE%\\Pictures",
        "photos": "%USERPROFILE%\\Pictures",
        "videos": "%USERPROFILE%\\Videos",
    }
    if lowered in alias_map:
        path = Path(expand(alias_map[lowered]))
        return path if path.is_dir() else None

    explicit = Path(expand(cleaned))
    return explicit if explicit.is_dir() else None


def build_plan(
    root: Path,
    *,
    skip_shortcuts: bool = True,
    mode: str = "type",
) -> MovePlan:
    """Build a non-destructive top-level file organization plan for `root`."""
    moves: list[FileMove] = []
    summary: dict[str, int] = {}
    reserved: set[Path] = set()

    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        if entry.name.startswith(".") or entry.name.lower() in SKIP_FILES:
            continue
        if skip_shortcuts and entry.suffix.lower() in SHORTCUT_EXTS:
            continue

        category = _category_for(entry, mode=mode)
        target_dir = root / category
        dest = _unique_destination(target_dir / entry.name, reserved)
        if dest == entry:
            continue
        reserved.add(dest)
        moves.append(FileMove(source=entry, destination=dest, category=category))
        summary[category] = summary.get(category, 0) + 1

    return MovePlan(root=root, moves=moves, summary=summary)


def apply_plan(plan: MovePlan, history_path: Path) -> ActionResult:
    """Execute `plan` and append an undo batch to `history_path`."""
    if not plan.moves:
        return ActionResult.success(f"{plan.root.name} is already organized")

    moved_pairs: list[list[str]] = []
    for item in plan.moves:
        if not item.source.exists():
            continue
        try:
            dest = item.destination
            if dest.exists():
                dest = _unique_destination(dest, set())
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(item.source), str(dest))
        except OSError as exc:
            log.warning("Could not move %s -> %s: %s", item.source, item.destination, exc)
            continue
        moved_pairs.append([str(dest), str(item.source)])

    if moved_pairs:
        _append_history(history_path, plan.root, moved_pairs)

    count = len(moved_pairs)
    plural = "file" if count == 1 else "files"
    return ActionResult.success(f"Organized {count} {plural} in {plan.root.name}")


def _load_history(history_path: Path) -> list[dict]:
    try:
        if not history_path.is_file():
            return []
        data = json.loads(history_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_history(history_path: Path, history: list[dict]) -> None:
    import os

    history_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = history_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(history, indent=2), encoding="utf-8")
    os.replace(tmp, history_path)


def _append_history(history_path: Path, root: Path, moved_pairs: list[list[str]]) -> None:
    history = _load_history(history_path)
    history.append({
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "root": str(root),
        "moves": moved_pairs,
    })
    _save_history(history_path, history[-20:])


def undo_last(history_path: Path) -> ActionResult:
    """Restore the most recent file organization batch."""
    history = _load_history(history_path)
    if not history:
        return ActionResult.failure("There is no recent file organization to undo")

    last = history.pop()
    restored = 0
    remaining_moves: list[list[str]] = []
    touched_dirs: set[Path] = set()
    for dst_str, src_str in reversed(last.get("moves", [])):
        dst = Path(dst_str)
        src = Path(src_str)
        if not dst.exists():
            continue
        try:
            src.parent.mkdir(parents=True, exist_ok=True)
            target = _unique_destination(src, set())
            shutil.move(str(dst), str(target))
        except OSError as exc:
            log.warning("Could not restore %s -> %s: %s", dst, src, exc)
            remaining_moves.append([dst_str, src_str])
            continue
        touched_dirs.add(dst.parent)
        restored += 1

    for folder in touched_dirs:
        try:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass

    if not remaining_moves:
        _save_history(history_path, history)
    else:
        remaining_moves.reverse()
        log.warning("Partial undo: restored %d files; keeping %d remaining", restored, len(remaining_moves))
        _save_history(history_path, [*history, {**last, "moves": remaining_moves}])
    plural = "file" if restored == 1 else "files"
    return ActionResult.success(f"Restored {restored} {plural} back to their original spots")


def run(argument: str, ctx: ActionContext) -> ActionResult:
    lowered = (argument or "").lower()
    mode = "date" if "by date" in lowered else "type"
    root = resolve_target_dir(argument, ctx)
    if root is None:
        return ActionResult.failure(f'Could not find folder "{argument}"')

    plan = build_plan(
        root,
        skip_shortcuts=ctx.config.organize.skip_shortcuts,
        mode=mode,
    )
    if not plan.moves:
        return ActionResult.success(f"{root.name} is already neat and organized")

    if ctx.config.organize.require_confirmation:
        return ActionResult.success(
            f"Ready to organize {len(plan.moves)} files in {root.name}",
            plan=plan,
        )

    return apply_plan(plan, ctx.config.organize_history_path)


def run_undo(_argument: str, ctx: ActionContext) -> ActionResult:
    return undo_last(ctx.config.organize_history_path)
