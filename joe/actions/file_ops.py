"""File & clipboard utilities: create folder, remove background, convert formats, copy/paste."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from joe.actions.base import ActionContext, ActionResult
from joe.actions.open_folder import resolve_folder
from joe.actions.read_file import resolve_target_file
from joe.core.config import expand

log = logging.getLogger(__name__)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_CONVERT_RE = re.compile(r"(.+?)\s+(?:to|into|as)\s+\.?([a-z0-9]+)$", re.IGNORECASE)
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".ico", ".tiff"}
_MEDIA_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".mp4", ".mkv", ".mov", ".webm", ".avi", ".gif"}


@dataclass(frozen=True)
class CopyPlan:
    text: str


@dataclass(frozen=True)
class PastePlan:
    text: str


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    idx = 2
    while True:
        candidate = path.with_name(f"{path.stem}_{idx}{path.suffix}")
        if not candidate.exists():
            return candidate
        idx += 1


def _is_safe_folder_target(target: Path, ctx: ActionContext) -> bool:
    try:
        resolved = target.resolve()
    except OSError:
        return False
    allowed_roots = [Path.home().resolve(), ctx.config.root.resolve()]
    for d in ctx.config.search_dirs:
        try:
            allowed_roots.append(Path(expand(d)).resolve())
        except OSError:
            pass
    return any(resolved == root or root in resolved.parents for root in allowed_roots)


def run_create_folder(argument: str, ctx: ActionContext) -> ActionResult:
    raw = (argument or "").strip().strip('"').strip("'")
    if not raw or raw in {".", ".."}:
        return ActionResult.failure("What should I name the new folder?")

    in_idx = raw.lower().rfind(" in ")
    if in_idx != -1:
        name_part, parent_part = raw[:in_idx], raw[in_idx + 4 :]
        clean_name = name_part.strip()
        if not clean_name or clean_name in {".", ".."} or ".." in Path(clean_name).parts:
            return ActionResult.failure("Please provide a valid folder name.")
        parent = resolve_folder(parent_part.strip(), ctx)
        if parent is None:
            return ActionResult.failure(f'Could not find parent folder "{parent_part.strip()}".')
        folder_name = re.sub(r'[<>:"/\\|?*]', "_", clean_name)
        if folder_name in {".", ".."}:
            return ActionResult.failure("Please provide a valid folder name.")
        target = parent / folder_name
    else:
        expanded = Path(expand(raw))
        if expanded.is_absolute():
            if ".." in expanded.parts or not _is_safe_folder_target(expanded, ctx):
                return ActionResult.failure("Refusing to create a folder outside your user directories.")
            target = expanded
        else:
            clean_name = re.sub(r'[<>:"/\\|?*]', "_", raw)
            if clean_name in {".", ".."}:
                return ActionResult.failure("Please provide a valid folder name.")
            desktop = Path(expand(r"%USERPROFILE%\Desktop"))
            base = desktop if desktop.is_dir() else ctx.config.root
            target = base / clean_name

    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return ActionResult.failure(f"Could not create folder: {exc}")
    return ActionResult.success(f"Created folder {target.name} at {target.parent}")


def run_remove_background(argument: str, ctx: ActionContext) -> ActionResult:
    path = resolve_target_file(argument, ctx)
    if path is None:
        return ActionResult.failure(f'Could not find image "{argument}".')

    out_path = _unique_path(path.with_name(f"{path.stem}_nobg.png"))
    try:
        from PIL import Image
        from rembg import remove

        with Image.open(path) as img:
            result = remove(img)
            with out_path.open("xb") as handle:
                result.save(handle, "PNG")
        return ActionResult.success(f"Removed background -> {out_path.name}")
    except ImportError:
        return ActionResult.failure("Background removal requires 'rembg' and 'Pillow' in .venv.")
    except Exception as exc:
        return ActionResult.failure(f"Background removal failed: {exc}")


def _find_ffmpeg() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def run_convert_file(argument: str, ctx: ActionContext) -> ActionResult:
    m = _CONVERT_RE.match((argument or "").strip())
    if not m:
        return ActionResult.failure('Say what to convert, e.g. "convert photo.png to jpg".')

    src_query, target_fmt = m.group(1).strip(), m.group(2).strip().lower()
    src = resolve_target_file(src_query, ctx)
    if src is None:
        # Handle natural descriptions like "png on desktop" or "the png file at desktop".
        ext_match = re.search(r"\b(png|jpg|jpeg|webp|bmp|gif|mp3|wav|mp4|mkv|pdf|txt|md)\b", src_query, re.IGNORECASE)
        folder_match = re.search(r"\b(?:on|in|at)\s+(?:the\s+|my\s+)?([a-z0-9_ .-]+)$", src_query, re.IGNORECASE)
        if ext_match and folder_match:
            src_ext_q = f".{ext_match.group(1).lower()}"
            folder_dir = resolve_folder(folder_match.group(1).strip(), ctx)
            if folder_dir is not None and folder_dir.is_dir():
                matches = [p for p in folder_dir.iterdir() if p.is_file() and p.suffix.lower() == src_ext_q]
                if len(matches) == 1:
                    src = matches[0]
                elif len(matches) > 1:
                    names = ", ".join(p.name for p in matches[:5])
                    return ActionResult.failure(
                        f"Found {len(matches)} {src_ext_q} files in {folder_dir.name}: {names}. Which one?"
                    )
                else:
                    return ActionResult.failure(f"No {src_ext_q} files found in {folder_dir.name}.")
    if src is None:
        return ActionResult.failure(f'Could not find file "{src_query}" to convert.')

    dst = src.with_suffix(f".{target_fmt}")
    if dst == src:
        dst = src.with_name(f"{src.stem}_converted.{target_fmt}")
    dst = _unique_path(dst)

    src_ext = src.suffix.lower()
    dst_ext = f".{target_fmt}"

    if src_ext in _IMAGE_EXTS and dst_ext in _IMAGE_EXTS:
        try:
            from PIL import Image

            with Image.open(src) as img:
                if dst_ext in {".jpg", ".jpeg", ".bmp"}:
                    if img.mode in {"RGBA", "LA", "PA"}:
                        bg = Image.new("RGB", img.size, (255, 255, 255))
                        rgba = img.convert("RGBA")
                        bg.paste(rgba, mask=rgba.split()[3])
                        out_img = bg
                    else:
                        out_img = img.convert("RGB")
                else:
                    out_img = img
                with dst.open("xb") as handle:
                    out_img.save(handle, format=Image.registered_extensions()[dst_ext])
            return ActionResult.success(f"Converted {src.name} -> {dst.name}")
        except Exception as exc:
            return ActionResult.failure(f"Image conversion failed: {exc}")

    if src_ext in {".txt", ".md", ".html"} and dst_ext in {".txt", ".md", ".html"}:
        import html

        content = src.read_text(encoding="utf-8", errors="replace")
        if dst_ext == ".html":
            content = f"<html><body><pre>{html.escape(content)}</pre></body></html>"
        with dst.open("x", encoding="utf-8") as handle:
            handle.write(content)
        return ActionResult.success(f"Converted {src.name} -> {dst.name}")

    if src_ext in _MEDIA_EXTS or dst_ext in _MEDIA_EXTS:
        ffmpeg = _find_ffmpeg()
        if not ffmpeg:
            return ActionResult.failure("Media conversion requires ffmpeg or imageio-ffmpeg.")
        try:
            res = subprocess.run(
                [ffmpeg, "-n", "-i", str(src), str(dst)],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
                creationflags=_NO_WINDOW,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            return ActionResult.failure(f"ffmpeg conversion failed for {src.name}: {exc}")
        if res.returncode == 0 and dst.is_file():
            return ActionResult.success(f"Converted {src.name} -> {dst.name}")
        return ActionResult.failure(f"ffmpeg conversion failed for {src.name}.")

    return ActionResult.failure(f"Cannot convert {src_ext} to {dst_ext} yet.")


def run_copy_text(argument: str, _ctx: ActionContext) -> ActionResult:
    text = (argument or "").strip()
    if not text:
        return ActionResult.failure("Copy what?")
    return ActionResult.success("Copied to clipboard.", plan=CopyPlan(text=text))


def run_paste_text(argument: str, _ctx: ActionContext) -> ActionResult:
    return ActionResult.success("Pasting...", plan=PastePlan(text=(argument or "").strip()))
