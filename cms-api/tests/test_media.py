"""Límites de decodificación y permanencia de las referencias administradas."""

from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase

from PIL import Image
from uuid6 import uuid7

from app.core.exceptions import BusinessRuleViolation
from app.schemas.canvas_block import ImageBlock
from app.services.document_content import _project_markdown
from app.services.media import authorized_ids, media_path, optimize


class MediaImageTests(TestCase):
    def test_optimizes_transparent_png_preserving_ratio_and_removing_exif(self):
        source = BytesIO()
        image = Image.new("RGBA", (2400, 1200), (9, 100, 80, 140))
        exif = image.getexif()
        exif[270] = "Fixture privada"
        image.save(source, "PNG", exif=exif)
        data, width, height = optimize(source.getvalue())
        with Image.open(BytesIO(data)) as encoded:
            self.assertEqual((width, height, encoded.format, encoded.mode), (1920, 960, "WEBP", "RGBA"))
            self.assertFalse(encoded.getexif())

    def test_rejects_invalid_content_and_excessive_aspect_ratio(self):
        source = BytesIO()
        Image.new("RGB", (120, 3)).save(source, "PNG")
        for data in (b"<svg xmlns='http://www.w3.org/2000/svg'/>", source.getvalue()):
            with self.subTest(data=data[:16]), self.assertRaises(BusinessRuleViolation):
                optimize(data)

    def test_deduplicates_shared_cover_and_canvas_reference(self):
        identifier = uuid7()
        block = SimpleNamespace(block_type="IMAGE", content_payload={"url": media_path(identifier)})
        document = SimpleNamespace(content_type="POST", cover={"media_id": str(identifier)}, canvas_blocks=[block])
        self.assertEqual(authorized_ids(document), {identifier})
        document.content_type = "LANDING"
        with self.assertRaises(BusinessRuleViolation):
            authorized_ids(document)

    def test_managed_image_can_publish_a_contextual_caption(self):
        path = media_path(uuid7())
        figure = ImageBlock(block_type="IMAGE", order_index=1, content_payload={
            "url": path, "alt": "Colinas", "caption": "Recorrido *de práctica*",
        })
        markdown = _project_markdown([figure], "POST")
        self.assertIn(f"![Colinas](<../../{path}>)", markdown)
        self.assertIn(r"*Recorrido \*de práctica\**", markdown)
