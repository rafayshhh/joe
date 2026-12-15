"""Read and strip metadata from images, PDFs, audio files, and general files."""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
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
        return ActionResult.failure(
            f'Could not find file "{argument}" to inspect metadata.'
        )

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
                lines.append(
                    f"Image: {img.format} {img.width}x{img.height} mode={img.mode}"
                )
                exif = img.getexif()
                if 34853 in exif:
                    lines.append("GPS metadata present. Location values withheld.")
                if exif:
                    for tag_id, val in list(exif.items())[:12]:
                        if tag_id == 34853:
                            continue
                        tag = ExifTags.TAGS.get(tag_id, str(tag_id))
                        lines.append(f"  EXIF {tag}: {str(val)[:100]}")
                for k, v in list((img.info or {}).items())[:8]:
                    if k.lower() not in {
                        "icc_profile",
                        "exif",
                        "xmp",
                        "xml:com.adobe.xmp",
                    }:
                        lines.append(f"  Info {k}: {str(v)[:100]}")
        except (ImportError, ValueError, OSError, SyntaxError, RuntimeError) as exc:
            return ActionResult.failure(
                f"Cannot inspect image tags ({type(exc).__name__})."
            )
    elif ext == ".pdf":
        try:
            from pypdf import PdfReader
            from pypdf.errors import PyPdfError

            reader = PdfReader(str(path), strict=True)
            lines.append(f"PDF pages: {len(reader.pages)}")
            for k, v in (reader.metadata or {}).items():
                lines.append(f"  {k}: {str(v)[:120]}")
        except ImportError:
            return ActionResult.failure("PDF inspection requires pypdf.")
        except (OSError, ValueError, PyPdfError) as exc:
            return ActionResult.failure(
                f"Cannot inspect PDF tags ({type(exc).__name__})."
            )
    elif ext in _AUDIO_EXTS:
        try:
            import mutagen

            audio = mutagen.File(str(path))
            if audio is None:
                return ActionResult.failure("Cannot identify this audio format.")
            if getattr(audio, "info", None):
                lines.append(f"Audio length: {getattr(audio.info, 'length', 0):.1f}s")
            for k, v in list((audio.tags or {}).items())[:12]:
                lines.append(f"  Tag {k}: {str(v)[:100]}")
        except ImportError:
            return ActionResult.failure("Audio inspection requires mutagen.")
        except (OSError, ValueError, mutagen.MutagenError) as exc:
            return ActionResult.failure(
                f"Cannot inspect audio tags ({type(exc).__name__})."
            )

    return ActionResult.success("\n".join(lines))


class InvalidCopy(ValueError):
    """A copy would lose content or failed verification."""


def _image_copy(path: Path, output: Path) -> str:
    from PIL import Image, ImageOps

    with Image.open(path) as image:
        if image.format != Image.registered_extensions().get(path.suffix.lower()):
            raise InvalidCopy("The image format and extension do not match.")
        if getattr(image, "n_frames", 1) != 1:
            raise InvalidCopy("Multi-frame images need a format-specific editor.")
        clean = ImageOps.exif_transpose(image)
        if clean.mode in ("P", "PA") or "transparency" in clean.info:
            clean = clean.convert("RGBA")
        clean.info.clear()
        options = {"lossless": True} if image.format == "WEBP" else {}
        clean.save(output, format=image.format, **options)
        with Image.open(output) as check:
            check.load()
            if check.format != image.format or check.size != clean.size:
                raise InvalidCopy("Image dimensions or format changed unexpectedly.")
            if any(
                key.lower()
                in {"exif", "xmp", "xml:com.adobe.xmp", "comment", "icc_profile"}
                for key in check.info
            ) or getattr(check, "text", {}):
                raise InvalidCopy("Image tags remain in the output.")
            if check.getexif() and (
                image.format != "TIFF"
                or set(check.getexif()).intersection(
                    {270, 271, 272, 305, 306, 315, 33432, 34665, 34853, 700}
                )
            ):
                raise InvalidCopy("Descriptive EXIF tags remain in the output.")
            if "A" in clean.getbands() and (
                "A" not in check.getbands()
                or clean.getchannel("A").tobytes() != check.getchannel("A").tobytes()
            ):
                raise InvalidCopy("The output did not preserve transparency.")
    return (
        "Checked EXIF privacy fields, XMP, comments, profile and dimensions. "
        "Re-encoding can change colors or quality. Format headers remain."
    )


def _pdf_copy(path: Path, output: Path) -> str:
    from pypdf.errors import PyPdfError

    try:
        return _rewrite_pdf(path, output)
    except PyPdfError as exc:
        raise InvalidCopy("Cannot validate this PDF.") from exc


def _rewrite_pdf(path: Path, output: Path) -> str:
    from pypdf import PdfReader, PdfWriter

    with path.open("rb") as source:
        reader = PdfReader(source, strict=True)
        if reader.is_encrypted:
            raise InvalidCopy("Encrypted PDFs are unsupported.")
        writer = PdfWriter(clone_from=reader)
        if not hasattr(writer, "compress_identical_objects") or not hasattr(
            writer, "root_object"
        ):
            raise InvalidCopy("Update pypdf to clean this PDF.")
        writer.metadata = None
        writer.root_object.pop("/Metadata", None)
        # A cloned catalog can leave disconnected XMP streams in the file.
        writer.compress_identical_objects()
        count = len(reader.pages)
        writer.write(str(output))
    with output.open("rb") as stream:
        check = PdfReader(stream, strict=True)
        if (
            check.metadata
            or "/Metadata" in check.trailer["/Root"]
            or len(check.pages) != count
        ):
            raise InvalidCopy("PDF document tags or page count failed verification.")
    return (
        "Checked PDF document properties, catalog XMP and page count. "
        "Embedded objects, annotations and content can retain identifying data. "
        "Rewriting invalidates signatures."
    )


def _audio_copy(path: Path, output: Path) -> str:
    import mutagen

    try:
        return _remove_tags(path, output)
    except mutagen.MutagenError as exc:
        raise InvalidCopy("Cannot validate this audio file.") from exc


def _remove_tags(path: Path, output: Path) -> str:
    import mutagen

    shutil.copyfile(path, output)
    audio = mutagen.File(output)
    if audio is None or not audio.tags:
        raise InvalidCopy("No supported audio tags found.")
    duration = audio.info.length
    audio.delete()
    check = mutagen.File(output)
    if (
        check is None
        or check.tags
        or type(check) is not type(audio)
        or abs(check.info.length - duration) > 0.05
    ):
        raise InvalidCopy("Audio tag or duration verification failed.")
    return "Checked recognized audio tags and duration. Artwork or container fields may remain."


def _publish(staged: Path, source: Path) -> Path:
    for number in range(1, 1001):
        suffix = "" if number == 1 else f"_{number}"
        dest = source.with_name(f"{source.stem}_clean{suffix}{source.suffix}")
        try:
            # Both operations fail on an existing destination, even during a race.
            if os.name == "nt":
                staged.rename(dest)
            else:
                os.link(staged, dest)
        except FileExistsError:
            continue
        return dest
    raise InvalidCopy("Too many copies. Choose a different source name.")


def run_delete(argument: str, ctx: ActionContext) -> ActionResult:
    path = resolve_target_file(argument, ctx)
    if path is None or path.is_symlink():
        return ActionResult.failure("Choose a regular file to clean.")
    ext = path.suffix.lower()
    if ext in _IMAGE_EXTS:
        prepare = _image_copy
    elif ext == ".pdf":
        prepare = _pdf_copy
    elif ext in _AUDIO_EXTS:
        prepare = _audio_copy
    else:
        return ActionResult.failure("Metadata removal is unsupported for this format.")
    try:
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".joe-") as tmp:
            staged = Path(tmp) / ("copy" + ext)
            details = prepare(path, staged)
            result = _publish(staged, path)
    except InvalidCopy as exc:
        return ActionResult.failure(str(exc))
    except (
        OSError,
        ValueError,
        ImportError,
        RuntimeError,
        AttributeError,
        TypeError,
        SyntaxError,
    ) as exc:
        return ActionResult.failure(
            f"Could not verify a clean copy ({type(exc).__name__})."
        )
    return ActionResult.success(f"Saved {result.name}. {details}", files=[result])
