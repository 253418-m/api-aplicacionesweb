# API Aplicaciones Web

Backend editorial de MIGUELBLOG. La entrega pública comparte una sola raíz Quarto para el portafolio, los artículos, los proyectos y la presentación del CMS.

| Directorio | Responsabilidad |
| --- | --- |
| `cms-api/` | Core FastAPI, persistencia, Alembic, outbox, workers y contratos |
| `review-agent/` | Agente HTTP de revisión |
| `static-sites-generator/` | Registro de fuentes, cola SQLite y render Quarto |
| `live-preview/` | Previsualización WebSocket |
| `metrics-navigation/` | Ingesta y consulta de métricas |
| `infra/production/` | Contenedores, proxy, respaldo y preparación operativa |

```mermaid
flowchart LR
    Admin["Admin React"] -->|REST y autenticación| Core["CMS Core"]
    Admin -->|WSS| Preview["Live Preview"]
    Core --> DB[("PostgreSQL")]
    Core --> Outbox["Workers"]
    Outbox --> Review["Review Agent"]
    Outbox --> Gen["Generador Quarto"]
    Front["Frontend versionado"] -->|registro SHA-256| Gen
    Media[("Multimedia")] --> Gen
    Gen --> Artifact["Artefacto público verificado"]
    Artifact --> Vercel["Vercel público"]
    Vercel --> Metrics["Metrics Navigation"]
    Core --> Metrics
```

## Instalación local

Requiere Python 3.12 o posterior, PostgreSQL, Quarto 1.10.18 y un checkout del frontend compatible. Usa un entorno virtual y una base nueva. Instala los requisitos con las restricciones que usan los contenedores.

```bash
python -m venv .venv
. .venv/bin/activate
for component in cms-api review-agent static-sites-generator live-preview; do
  python -m pip install -c infra/production/constraints.txt -r "$component/requirements-dev.txt"
done
python -m pip install -c infra/production/constraints.txt -r metrics-navigation/requirements.txt
export PUBLIC_SOURCES_DIR=/ruta/al/frontend
cd cms-api
# Carga DATABASE_URL y JWT_SECRET_KEY desde un entorno local privado.
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Los servicios y sus variables están documentados por componente. Utiliza `TEST_DATABASE_URL` para el ensayo PostgreSQL de Core con una base de pruebas llamada `cms_core`. Ejecuta `python -m unittest discover -s tests` desde cada componente. Con `PUBLIC_SOURCES_DIR` se habilitan además las pruebas cruzadas de Quarto.

[Core y OpenAPI](cms-api/README.md) · [Contratos API](cms-api/api-docs/) · [Generador](static-sites-generator/README.md) · [Live Preview](live-preview/README.md) · [Review Agent](review-agent/README.md) · [Métricas](metrics-navigation/README.md)

## Integración y operación

El repositorio [frontend-aplicacionesweb](https://github.com/253418-m/frontend-aplicacionesweb) entrega el contrato `cms-public-sources-v1` con `public-sources.lock.json`. Fija el commit de ese repositorio en el acta de entrega. Ejecuta `python -m site_generator.sources "$PUBLIC_SOURCES_DIR" --require-lock` desde `static-sites-generator` con el entorno del generador. Usa el SHA-256 devuelto como `DELIVERY_SOURCE_REVISION`. La revisión calculada también incorpora la configuración pública de esa instancia. El worker compila desde el inventario SQLite y el volumen multimedia.

[Despliegue y operación](infra/production/README.md) · [Preparación AWS](infra/production/AWS.md) · [Migración selectiva](cms-api/api-docs/selective-migration.md) · [Procedencia y derechos](PROVENANCE.md) · [Atribuciones de portadas](static-sites-generator/CREDITOS-PORTADAS.md)

El código propio se distribuye bajo AGPL-3.0-only. [Licencia](LICENSE) · [Avisos](NOTICE.md)
