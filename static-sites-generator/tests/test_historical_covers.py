from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from site_generator.historical_covers import install_covers, render_covers


class HistoricalPresentationTests(TestCase):
    def test_historical_cover_preserves_body_and_ignores_unregistered_article(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            article = root / "posts/aws/index.qmd"
            article.parent.mkdir(parents=True)
            body = "\n\n# Texto original\n"
            article.write_text("---\ntitle: AWS\n---" + body, encoding="utf-8")
            self.assertEqual(install_covers(root, set()), {})
            selected = install_covers(root, {"posts/aws/index.qmd"})
            self.assertIn('title: AWS\nimage: "../../images/portadas-editoriales/cloud.webp"', article.read_text(encoding="utf-8"))
            self.assertTrue(article.read_text(encoding="utf-8").endswith(body))
            output = article.with_suffix(".html")
            untouched = root / "managed.html"
            page = '<header id="title-block-header"><h1>Título</h1></header><p>Original</p>'
            output.write_text(page, encoding="utf-8")
            untouched.write_text(page, encoding="utf-8")
            name = selected["aws"][0]
            render_covers({name: root / name, "posts/aws/index.html": output,
                           "posts/computacion-nube/index.html": untouched}, selected)
            self.assertIn("Derrick Coetzee", output.read_text(encoding="utf-8"))
            self.assertEqual(untouched.read_text(encoding="utf-8"), page)
