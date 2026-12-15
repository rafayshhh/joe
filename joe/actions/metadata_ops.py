"""Read and strip metadata from images, PDFs, audio files, and general files."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from joe.actions.base import ActionContext, ActionResult
from joe.actions.read_file import resolve_target_file

log = logging.getLogger(__name__)

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tiff", ".bmp"}
_AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".m4a", ".wav"}


def run_read(argument: str, ctx: ActionContext) -> ActionResult:
    path = resolve_target_file(argument, ctx)
    if path is None:
        return ActionResult.failure(f'Could not find file "{argument}" to inspect metadata.')

    stat = path.stat()
    lines = [
        f"File: {path.name} ({stat.st_size:,} bytes)",
        f"Modified: {datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')}",
        f"Created: {datetime.fromtimestamp(stat.st_ctime).strftime('%Y-%m-%d %H:%M:%S')}",
    ]
    ext = path.suffix.lower()

    if ext in _IMAGE_EXTS:
        try:
            from PIL import ExifTags, Image

            with Image.open(path) as img:
                lines.append(f"Image: {img.format} {img.width}x{img.height} mode={img.mode}")
                exif = img.getexif()
                if exif:
                    for tag_id, val in list(exif.items())[:12]:
                        tag = ExifTags.TAGS.get(tag_id, str(tag_id))
                        lines.append(f"  EXIF {tag}: {str(val)[:100]}")
                for k, v in list((img.info or {}).items())[:8]:
                    if k not in {"icc_profile", "exif"}:
                        lines.append(f"  Info {k}: {str(v)[:100]}")
        except Exception as exc:
            lines.append(f"Image metadata read error: {exc}")
    elif ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            lines.append(f"PDF pages: {len(reader.pages)}")
            for k, v in (reader.metadata or {}).items():
                lines.append(f"  {k}: {str(v)[:120]}")
        except Exception as exc:
            lines.append(f"PDF metadata read error: {exc}")
    elif ext in _AUDIO_EXTS:
        try:
            import mutagen

            audio = mutagen.File(str(path))
            if audio is not None:
                if getattr(audio, "info", None):
                    lines.append(f"Audio length: {getattr(audio.info, 'length', 0):.1f}s")
                for k, v in list((audio.tags or {}).items())[:12]:
                    lines.append(f"  Tag {k}: {str(v)[:100]}")
        except Exception as exc:
            lines.append(f"Audio metadata read error: {exc}")

    return ActionResult.success("\n".join(lines))


def _unique_clean_path(path: Path) -> Path:
    candidate = path.with_name(f"{path.stem}_clean{path.suffix}")
    if not candidate.exists():
        return candidate
    idx = 2
    while True:
        alt = path.with_name(f"{path.stem}_clean_{idx}{path.suffix}")
        if not alt.exists():
            return alt
        idx += 1


def run_delete(argument: str, ctx: ActionContext) -> ActionResult:
    path = resolve_target_file(argument, ctx)
    if path is None:
        return ActionResult.failure(f'Could not find file "{argument}" to strip metadata.')

    ext = path.suffix.lower()
    out_path = _unique_clean_path(path)

    if ext in _IMAGE_EXTS:
        try:
            from PIL import Image

            with Image.open(path) as img:
                clean = Image.new(img.mode, img.size)
                if img.mode == "P":
                    pal = img.getpalette()
                    if pal is not None:
                        clean.putpalette(pal)
                pixels = img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata()
                clean.putdata(pixels)
                clean.save(out_path)
            return ActionResult.success(f"Stripped image metadata -> {out_path.name}")
        except Exception as exc:
            return ActionResult.failure(f"Could not strip image metadata: {exc}")

    if ext == ".pdf":
        try:
            from pypdf import PdfReader, PdfWriter

            reader = PdfReader(str(path))
            writer = PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
            writer.add_metadata({})
            with out_path.open("wb") as f:
                writer.write(f)
            return ActionResult.success(f"Stripped PDF metadata -> {out_path.name}")
        except Exception as exc:
            return ActionResult.failure(f"Could not strip PDF metadata: {exc}")

    if ext in _AUDIO_EXTS:
        try:
            import shutil

            import mutagen

            shutil.copy2(path, out_path)
            audio = mutagen.File(str(out_path))
            if audio is None or audio.tags is None:
                out_path.unlink(missing_ok=True)
                return ActionResult.failure(f"No removable metadata tags found in {path.name}.")
            audio.delete()
            audio.save()
            return ActionResult.success(f"Stripped audio metadata -> {out_path.name}")
        except Exception as exc:
            out_path.unlink(missing_ok=True)
            return ActionResult.failure(f"Could not strip audio metadata: {exc}")

    return ActionResult.failure(f"Metadata stripping is not supported for {ext or 'this'} files yet.")
