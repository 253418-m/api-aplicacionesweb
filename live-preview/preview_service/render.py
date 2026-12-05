"""Proyección HTML de datos tipados con recursos públicos autorizados."""

from html import escape
import re
from markdown_it import MarkdownIt


ASSET_PATH = re.compile(r"images/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.(?:png|jpe?g|webp|avif|svg)", re.I)
MANAGED_PATH = re.compile(r"images/media/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.webp")
MARKDOWN = MarkdownIt("commonmark", {"html": False}).disable(["image", "link", "autolink"])
STYLES = """
*{box-sizing:border-box}body{font:16px/1.65 system-ui,sans-serif;color:#102a43;margin:0;padding:clamp(16px,5vw,48px)}
.product{color:#142b2a}main{max-width:72ch;margin:auto;overflow-wrap:anywhere}
.landing{max-width:1120px}.hero{padding:clamp(16px,4vw,36px);background:#eaf7fb;border-radius:16px}
.product .hero{background:#e8f5f1}section{padding:1.4rem 0;border-bottom:1px solid #dce6ed}
h1{font-size:clamp(28px,5vw,54px);line-height:1.08;margin:0 0 .8em}h2,h3{line-height:1.2}
img{max-width:100%;max-height:380px;border-radius:12px;object-fit:contain}pre{overflow:auto;padding:1rem;background:#f5f7f8}
"""


def render(title: str, blocks, metadata: dict, layout: str | None, asset_base: str, cover=None) -> str:
    def figure(path: str, alt: str, caption: str) -> str:
        alt = escape(alt, quote=True)
        caption = escape(caption)
        managed = MANAGED_PATH.fullmatch(path)
        if managed:
            content = f'<img data-cms-media="{managed[1]}" alt="{alt}">'
        elif asset_base and ASSET_PATH.fullmatch(path) and not path.lower().startswith("images/media/"):
            content = f'<img src="{escape(asset_base + path, quote=True)}" alt="{alt}">'
        else:
            content = f"<p>Imagen · {alt}</p>"
        return f"<figure>{content}{f'<figcaption>{caption}</figcaption>' if caption else ''}</figure>"

    def block_html(block):
        data = block.content_payload
        kind = block.block_type
        if kind == "HEADING":
            level = data["level"]
            return f"<h{level}>{escape(data['text'])}</h{level}>"
        if kind == "PARAGRAPH":
            return f"<p>{escape(data['text'])}</p>"
        if kind == "IMAGE":
            return figure(data["url"], data["alt"], data.get("caption") or "")
        if kind == "CODE":
            return f"<pre>{escape(data['code'])}</pre>"
        return MARKDOWN.render(data["markdown"])

    landing = layout in {"professional-v1", "product-v1"}
    product = layout == "product-v1"
    description = metadata.get("description")
    parts = []
    if not landing or not blocks or blocks[0].block_type != "HEADING":
        parts.append(f"<h1>{escape(title)}</h1>")
    if isinstance(description, str) and description and not landing:
        parts.append(f"<p>{escape(description)}</p>")
    if cover is not None and not landing:
        parts.append(figure(f"images/media/{cover.media_id}.webp", cover.alt, cover.caption or ""))
    if landing:
        parts.append('<section class="hero">')
    for block in blocks:
        if landing and block.block_type == "HEADING" and block.content_payload["level"] == 2:
            parts.append("</section><section>")
        parts.append(block_html(block))
    if landing:
        parts.append("</section>")
    asset_origin = asset_base.split("/", 3)[:3]
    images = "/".join(asset_origin) if asset_base else ""
    return (
        '<!doctype html><html lang="es"><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="default-src &apos;none&apos;; '
        f'style-src &apos;unsafe-inline&apos;; img-src data: {escape(images, quote=True)}; base-uri &apos;none&apos;; form-action &apos;none&apos;">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1"><style>{STYLES}</style>'
        f'<body class="{"product" if product else "personal"}"><main class="{"landing" if landing else ""}">'
        + "".join(parts) + "</main></body></html>"
    )
