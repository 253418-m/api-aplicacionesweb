"""Inicializa por REST las dos landings como borradores sin reemplazar ediciones."""

import argparse
import os
from urllib.parse import urlsplit

import httpx2

from app.domain.public_landing import PUBLIC_LANDINGS


def h(level, text):
    return "HEADING", {"level": level, "text": text}


def p(text):
    return "PARAGRAPH", {"text": text}


def image(url, alt):
    return "IMAGE", {"url": url, "alt": alt}


_CREDENTIALS = (
    ("AWS Academy Graduate – Cloud Foundations", "AWS Academy · 28 nov. 2025", "01.png"),
    ("Introducción al Internet de las Cosas", "Cisco Networking Academy · 28 nov. 2025", "02.png"),
    ("Conceptos Básicos de Redes", "Cisco Networking Academy · 29 oct. 2025", "03.png"),
    ("Soporte de Sistemas Operativos", "Cisco Networking Academy · 22 mar. 2026", "04.png"),
    ("Aspectos Básicos de Android con Compose", "Google · 1 oct. 2026", "05.svg"),
    ("Fundamentos de Sistemas Operativos", "Cisco Networking Academy · 16 feb. 2026", "06.png"),
)

# Perfil y enlaces de about.qmd, proyectos y credenciales de la portada anterior.
_PROFESSIONAL = (
    h(1, "Miguel Angel Ramirez Molina"),
    p("Estudiante de Ingeniería en Tecnologías de la Información e Innovación Digital."),
    p("Documento proyectos académicos y aprendizajes sobre desarrollo de software, infraestructura y tecnología aplicada."),
    p("[Explorar proyectos](#proyectos) [Leer el blog](posts/)"),
    image("images/perfil.jpeg", "Retrato de Miguel Angel Ramirez Molina"),
    h(2, "Formación y áreas de interés"),
    p("Universidad Politécnica de Chiapas · Suchiapa, Chiapas."),
    h(3, "Software y aplicaciones"),
    p("Desarrollo web y móvil, arquitecturas modernas, bases de datos y modelado."),
    h(3, "Infraestructura e innovación"),
    p("Redes, sistemas operativos, cómputo en la nube, IA y ciencia de datos."),
    h(2, "Proyectos destacados"),
    h(3, "PuraVida"),
    image("images/proyectos/puravida.png", "Interfaz de la aplicación web PuraVida"),
    p("Proyecto integrador para digitalizar el menú, los pedidos y el registro de ventas de una fonda local."),
    p("[Ver proyecto](proyectos/puravida/)"),
    h(3, "CMS editorial multiproyecto"),
    p("Proyecto de software para administrar el portafolio, el blog y la página del producto desde un flujo editorial común."),
    p("[Ver el proyecto CMS](cms/)"),
    h(2, "Insignias y certificaciones"),
    *(block for title, issuer, suffix in _CREDENTIALS for block in (
        h(3, title), image("images/insignia-" + suffix, f"Insignia de {title}"), p(issuer),
    )),
    h(2, "Contacto"),
    p("[Correo institucional](mailto:253418@it2id.upchiapas.edu.mx) · [GitHub](https://github.com/253418-m) · "
      "[LinkedIn](https://www.linkedin.com/in/miguel-angel-ramirez-a98b54436/)"),
    p("[Sobre mí](about.html)"),
)

_PRODUCT = (
    h(1, "Tres sitios. Un solo lugar para crear."),
    p("Un CMS desacoplado para gestionar un portafolio, un blog técnico y la página del producto. "
      "Cada sitio mantiene su identidad y comparte el flujo editorial."),
    p("[Acceder al CMS](#acceso) [Ver funciones](#funciones) [Cómo funciona](#flujo)"),
    h(2, "Una operación editorial, tres destinos"),
    h(3, "Proyectos"),
    p("Clasifica y administra documentos por proyecto desde un Core común."),
    h(3, "Editor por bloques"),
    p("Combina encabezados, párrafos, imágenes y, en el blog, bloques de código. Las landings usan estructuras versionadas."),
    h(3, "Plantillas"),
    p("Define los metadatos y congela las reglas de la plantilla al publicar cada documento."),
    h(3, "Biblioteca multimedia"),
    p("Sube imágenes, reutilízalas en el editor y elige portadas para los artículos."),
    h(2, "Cómo funciona"),
    h(3, "Crear"), p("Prepara un borrador con la plantilla y los bloques del proyecto."),
    h(3, "Revisar"), p("Solicita una revisión y decide cómo responder a sus observaciones."),
    h(3, "Publicar"), p("Confirma la versión editorial. El CMS registra el trabajo pendiente."),
    h(3, "Entregar"), p("El generador compila con Quarto y la entrega verifica el artefacto antes de activarlo."),
    h(2, "Arquitectura"),
    p("La consola administrativa y el generador estático trabajan con la API del Core. PostgreSQL conserva los "
      "documentos y el historial, y Quarto compila las páginas públicas."),
    h(3, "Disponible"), p("API editorial, revisión, generación y promoción local verificable."),
    h(3, "Audiencia"), p("Consulta visitas y permanencia registradas por proyecto y periodo."),
    h(3, "Panel editorial"),
    image("images/cms/dashboard-demo.png", "Resumen editorial del CMS con documentos de demostración"),
    p("Captura de la aplicación con datos sintéticos."),
    h(3, "Editor por bloques"),
    image("images/cms/editor-demo.png", "Editor del CMS con el lienzo y el inspector para un artículo de prueba"),
    p("Captura de la aplicación con datos sintéticos."),
    h(2, "Acceso al CMS"),
    p("La consola es privada. Si tienes una cuenta autorizada, abre CMS Admin para continuar."),
)

_SEEDS = {
    "personal-landing": ("Landing profesional v1", "Miguel Angel Ramirez Molina",
                         "Portafolio académico, proyectos y publicaciones de Miguel Angel Ramirez Molina.", _PROFESSIONAL),
    "cms-product": ("Landing CMS v1", "CMS editorial multiproyecto",
                    "Gestión editorial desacoplada para un portafolio, un blog y una página de producto.", _PRODUCT),
}


def seed(client: httpx2.Client) -> dict[str, str]:
    def get(path, **params):
        return client.get(path, params=params).raise_for_status().json()

    def create(path, data, key):
        return client.post(path, json=data, headers={"Idempotency-Key": key}).raise_for_status().json()

    templates = {}
    needs_default = not get("templates", limit=1)["items"]
    cursor = None
    while True:
        params = {"target_type": "LANDING", "limit": 100}
        if cursor:
            params["cursor"] = cursor
        page = get("templates", **params)
        templates.update((row["name"], row) for row in page["items"])
        cursor = page.get("next_cursor")
        if not cursor:
            break

    result = {}
    for site, (name, title, description, blocks) in _SEEDS.items():
        layout, slug, _, _ = PUBLIC_LANDINGS[site]
        existing = get("documents", content_type="LANDING", site_key=site)["items"]
        document = next((row for row in existing if row["slug"] == slug), None)
        if document:
            result[site] = document["document_id"]
            continue
        template = templates.get(name)
        contract = [{"field_key": "description", "expected_type": "STRING", "is_required": True}]
        if template is None:
            template = create("templates", {
                "name": name, "is_default": needs_default, "target_type": "LANDING", "allow_published_edit": True,
                "metadata_contract": contract, "layout_structure": {"public_layout": layout},
            }, f"seed-template-{layout}")
            needs_default = False
        if (template["layout_structure"].get("public_layout") != layout
                or template["metadata_contract"] != contract or not template["allow_published_edit"]
                or template.get("retired_at") is not None):
            raise ValueError("La plantilla existente difiere del contrato de inicialización.")
        created = create("documents", {
            "site_key": site, "content_type": "LANDING", "slug": slug, "title": title,
            "template_id": template["template_id"], "metadata_values": {"description": description},
            "canvas_blocks": [{"order_index": i, "block_type": kind, "content_payload": data}
                              for i, (kind, data) in enumerate(blocks, 1)],
        }, f"seed-document-{layout}")
        result[site] = created["document_id"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="Origen del Core de pruebas en loopback")
    args = parser.parse_args()
    origin = urlsplit(args.origin)
    token = os.environ.get("CMS_SEED_TOKEN")
    if (not token or origin.scheme != "http" or origin.hostname not in {"127.0.0.1", "::1"}
            or origin.username or origin.password or origin.path not in {"", "/"} or origin.query or origin.fragment):
        parser.error("Indica un origen HTTP de loopback y CMS_SEED_TOKEN.")
    try:
        with httpx2.Client(base_url=args.origin.rstrip("/") + "/api/v1/", trust_env=False, timeout=15,
                           headers={"Authorization": f"Bearer {token}"}) as client:
            for site, document_id in seed(client).items():
                print(f"{site} {document_id}")
    except (httpx2.HTTPError, ValueError, KeyError):
        print("Inicialización incompleta. Revisa el Core de pruebas y repite el comando.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
