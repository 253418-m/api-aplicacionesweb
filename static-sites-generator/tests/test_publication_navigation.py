import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from site_generator.publication_navigation import add_publication_navigation


class PublicationNavigationTests(unittest.TestCase):
    def test_catalog_order_relative_links_and_unpublished_items(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {}

            def write(name, data):
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(data, encoding="utf-8")
                files[name] = file

            pages = ["posts/b/index.html", "posts/a/index.html", "posts/z/index.html", "proyectos/puravida/index.html"]
            write("listings.json", json.dumps([
                {"listing": "/posts/index.html", "items": ["/" + path for path in pages[:3]] + ["/posts/archivado/index.html"]},
                {"listing": "/proyectos/index.html", "items": ["/" + pages[-1]]},
            ]))
            write("posts/index.html", "".join(
                f'<a class="quarto-grid-link" href="../{path}"><img class="card-img" src="../images/media.webp">'
                f'<h5 class="listing-title">{path[6]} &amp; texto</h5>'
                '<div class="listing-category">Ciencia</div></a>' for path in pages[:3]
            ))
            write("proyectos/index.html", "")
            write("images/media.webp", "")
            for path in pages:
                write(path, '<main><a class="article-back" href="/viejo/">Viejo</a><h1>Contenido</h1>'
                      '<div class="article-navigation"><div><a href="/archivado/">Retirado</a></div></div></main>')

            add_publication_navigation(files)
            first, middle, last, project = (files[path].read_text(encoding="utf-8") for path in pages)
            self.assertIn('rel="next" href="../a/"', first)
            self.assertNotIn('rel="prev"', first)
            self.assertIn('rel="prev" href="../b/"', middle)
            self.assertIn('rel="next" href="../z/"', middle)
            self.assertIn('src="../../images/media.webp"', middle)
            self.assertIn("Ciencia", middle)
            self.assertIn("b &amp; texto", middle)
            self.assertNotIn("archivado", last)
            self.assertNotIn('rel="next"', last)
            self.assertIn("Ver todos los proyectos", project)
            self.assertNotIn("publication-card", project)
            self.assertLess(project.index("Volver a los proyectos"), project.index("<h1>"))
            self.assertIn("<h1>Contenido</h1>", project)
