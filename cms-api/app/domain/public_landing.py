"""Contrato de plantillas públicas versionadas y sus rutas reservadas."""

from app.core.exceptions import BusinessRuleViolation
from app.domain.enums import DocumentContentType


PUBLIC_LANDINGS = {
    "personal-landing": ("professional-v1", "inicio", "/", 4),
    "cms-product": ("product-v1", "producto", "/cms/", 4),
}


def managed_landing(document, snapshot: dict | None) -> bool:
    if document.content_type != DocumentContentType.LANDING or not isinstance(snapshot, dict):
        return False
    layout = snapshot.get("layout_structure")
    if not isinstance(layout, dict) or "public_layout" not in layout:
        return False
    expected = PUBLIC_LANDINGS.get(document.site_key)
    if expected is None or (layout["public_layout"], document.slug) != expected[:2]:
        raise BusinessRuleViolation("La plantilla pública y el slug deben corresponder al proyecto LANDING.")
    return True


def validate_landing_canvas(document) -> None:
    headings = [block.content_payload["level"] for block in document.canvas_blocks if block.block_type == "HEADING"]
    expected = PUBLIC_LANDINGS[document.site_key][3]
    if (not document.canvas_blocks or document.canvas_blocks[0].block_type != "HEADING"
            or not headings or headings[0] != 1 or headings.count(1) != 1 or headings.count(2) != expected
            or any(level not in {1, 2, 3} for level in headings)
            or any(block.block_type not in {"HEADING", "PARAGRAPH", "IMAGE"}
                   for block in document.canvas_blocks)
            or any(block.block_type == "IMAGE" and not block.content_payload["url"].startswith("images/")
                   for block in document.canvas_blocks)):
        raise BusinessRuleViolation(
            "La landing requiere un H1 inicial, cuatro secciones H2 y bloques de texto o imágenes locales."
        )
