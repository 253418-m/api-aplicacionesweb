from unittest import TestCase

from preview_service.protocol import Block, Cover
from preview_service.render import render


class ManagedMediaPreviewTests(TestCase):
    def test_managed_images_are_inert_and_data_images_are_allowed(self):
        identifier = "01a235bb-bc46-72ff-b43e-80475c46e171"
        cover = Cover(media_id=identifier, alt='Portada "<peligro>"')
        image = Block(block_type="IMAGE", order_index=1, content_payload={
            "url": f"images/media/{identifier}.webp", "alt": "Interior",
        })
        body = render("Artículo", [image], {}, None, "http://127.0.0.1:8080/", cover)
        self.assertEqual(body.count(f'data-cms-media="{identifier}"'), 2)
        self.assertNotIn("/images/media/", body)
        self.assertIn("img-src data: http://127.0.0.1:8080", body)
        self.assertIn("&quot;&lt;peligro&gt;&quot;", body)

    def test_historical_media_uses_its_public_origin(self):
        image = Block(block_type="IMAGE", order_index=1,
                      content_payload={"url": "images/proyectos/ejemplo.png", "alt": "Recurso"})
        body = render("Página", [image], {}, "product-v1", "http://127.0.0.1:8080/")
        self.assertIn('src="http://127.0.0.1:8080/images/proyectos/ejemplo.png"', body)
