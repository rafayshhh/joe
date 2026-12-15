import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from mutagen.id3 import TIT2
from mutagen.wave import WAVE
from PIL import Image, PngImagePlugin
from pypdf import PdfReader, PdfWriter

from joe.actions import metadata_ops
from joe.actions.base import ActionContext
from joe.core.config import Config


class MetadataTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx = ActionContext(Config(root=self.root, search_dirs=(tmp.name,)))

    def clean(self, path):
        data = path.read_bytes()
        result = metadata_ops.run_delete(str(path), self.ctx)
        self.assertEqual(path.read_bytes(), data)
        return result

    def test_photo_tags_orientation_and_transparency(self):
        for ext in ("jpg", "png", "webp"):
            path = self.root / f"example.{ext}"
            exif = Image.Exif()
            exif[274] = 6
            exif[315] = "Private author"
            Image.new("RGB", (16, 8), "red").save(path, exif=exif)
            result = self.clean(path)
            self.assertTrue(result.ok, result.message)
            with Image.open(self.root / f"example_clean.{ext}") as clean:
                self.assertEqual(clean.size, (8, 16))
                self.assertFalse(clean.getexif())
        pal = Image.new("P", (4, 4))
        pal.putpalette([0, 0, 0, 255, 255, 255])
        pal.putpixel((1, 1), 1)
        tags = PngImagePlugin.PngInfo()
        tags.add_text("Comment", "private")
        path = self.root / "pal.png"
        pal.save(path, transparency=0, pnginfo=tags)
        self.assertTrue(self.clean(path).ok)
        with Image.open(self.root / "pal_clean.png") as image:
            self.assertNotIn("Comment", image.info)
            self.assertEqual(image.convert("RGBA").getpixel((0, 0))[3], 0)
            self.assertEqual(image.convert("RGBA").getpixel((1, 1))[3], 255)

    def test_exclusive_publication_and_failure(self):
        path = self.root / "sample.png"
        Image.new("RGB", (4, 4)).save(path)
        dest = self.root / "sample_clean.png"
        dest.write_bytes(b"existing")
        self.assertTrue(self.clean(path).ok)
        self.assertEqual(dest.read_bytes(), b"existing")
        self.assertTrue((self.root / "sample_clean_2.png").is_file())
        with patch.object(Image.Image, "save", side_effect=OSError("disk full")):
            self.assertFalse(self.clean(path).ok)
        self.assertEqual(len(list(self.root.iterdir())), 3)

    def test_reject_multiple_frames(self):
        path = self.root / "pages.tiff"
        Image.new("RGB", (4, 4)).save(
            path, save_all=True, append_images=[Image.new("RGB", (4, 4), "red")]
        )
        self.assertFalse(self.clean(path).ok)
        self.assertFalse((self.root / "pages_clean.tiff").exists())

    def test_pdf_metadata(self):
        path = self.root / "doc.pdf"
        writer = PdfWriter()
        writer.add_blank_page(100, 150)
        writer.add_metadata({"/Author": "Private author", "/Title": "Sensitive title"})
        from pypdf.generic import DecodedStreamObject, NameObject

        stream = DecodedStreamObject()
        stream.set_data(b"<xmp>private-marker-123</xmp>")
        writer.root_object[NameObject("/Metadata")] = writer._add_object(stream)
        writer.write(str(path))
        result = self.clean(path)
        self.assertTrue(result.ok, result.message)
        doc = PdfReader(str(self.root / "doc_clean.pdf"))
        self.assertEqual(len(doc.pages), 1)
        self.assertFalse(doc.metadata)
        self.assertNotIn("/Metadata", doc.trailer["/Root"])
        self.assertNotIn(
            b"private-marker-123", (self.root / "doc_clean.pdf").read_bytes()
        )

    def test_damaged_sources_fail_without_copies(self):
        for ext in ("png", "pdf", "mp3"):
            path = self.root / f"broken.{ext}"
            path.write_bytes(b"damaged")
            self.assertFalse(metadata_ops.run_read(str(path), self.ctx).ok)
            self.assertFalse(self.clean(path).ok)
            self.assertFalse((self.root / f"broken_clean.{ext}").exists())

    def test_wave_tags_and_samples(self):
        path = self.root / "voice.wav"
        samples = bytes(range(256)) * 16
        with wave.open(str(path), "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", ""))
            file.writeframes(samples)
        audio = WAVE(path)
        audio.add_tags()
        audio.tags.add(TIT2(encoding=3, text="Private title"))
        audio.save()
        result = self.clean(path)
        self.assertTrue(result.ok, result.message)
        cleaned = self.root / "voice_clean.wav"
        self.assertFalse(WAVE(cleaned).tags)
        with wave.open(str(cleaned)) as file:
            self.assertEqual(file.readframes(file.getnframes()), samples)
