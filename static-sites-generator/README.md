# Generador estático independiente

Servicio privado de compilación para la raíz Quarto compartida. Recibe una revisión completa, conserva la entrada en SQLite y devuelve un identificador mientras un worker produce un ZIP verificable. La API y el worker operan con el mismo directorio de datos local.

## Ejecución local

Requiere Python 3.12 o superior y Quarto en PATH. La integración se realiza con Quarto 1.10.18. Ejecutar desde este directorio, con una copia auditada de las fuentes públicas y un directorio de datos local separado. En PowerShell:

~~~powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:GENERATOR_DATA_DIR = 'C:\ruta\datos-locales-generador'
$env:GENERATOR_TOKEN = & .\.venv\Scripts\python.exe -c "from secrets import token_urlsafe; print(token_urlsafe(32))"

& .\.venv\Scripts\python.exe -m site_generator.sources 'C:\ruta\copia-publica'
& .\.venv\Scripts\python.exe -m uvicorn site_generator.main:create_app --factory --host 127.0.0.1 --port 8015
~~~

En otra terminal con el mismo GENERATOR_DATA_DIR:

~~~powershell
& .\.venv\Scripts\python.exe -m site_generator.worker
~~~

El registro de fuentes devuelve el SHA-256 que se envía como source_revision. Es una operación local del operador. La API de compilación no recibe archivos, URLs de origen ni configuraciones Quarto. Para probar el servicio, ejecutar `python -m unittest discover -s tests -v` con el entorno virtual activo.

Para adoptar los QMD históricos registrados, usa el [procedimiento de adopción del Core](../cms-api/README.md#adopción-de-artículos-históricos). El manifiesto lleva `adopted_slugs` para omitir esas fuentes del workspace temporal, incluso cuando el documento archivado ya no figura entre los publicados. La opción anterior `--exclude-managed-slug` sigue disponible para destinos que ya conciliaron publicaciones externas al procedimiento.

| Variable | Valor o valor inicial |
| --- | --- |
| GENERATOR_DATA_DIR | Ruta absoluta en disco local con espacio para SQLite y los workspaces |
| GENERATOR_TOKEN | Credencial de servicio base64url de 32 a 256 caracteres para la API |
| GENERATOR_QUARTO | `quarto` o ruta absoluta al ejecutable |
| GENERATOR_TIMEOUT_SECONDS | 120 segundos para el procesamiento del build |
| GENERATOR_LEASE_SECONDS | 150 segundos. Debe superar el timeout |
| GENERATOR_POLL_SECONDS | 1 segundo entre consultas si no hay trabajo |
| GENERATOR_MAX_ATTEMPTS | 3 reclamaciones por encargo |

El worker acepta `--once` para procesar como máximo un encargo elegible. Su salida 0 indica que terminó la ejecución local. El estado del build se consulta por HTTP.

## Contrato HTTP

Todas las rutas de builds requieren `Authorization: Bearer <token>`. Usar `Content-Type: application/json` e `Idempotency-Key` al crear un encargo. La clave admite de 1 a 128 caracteres ASCII imprimibles sin espacios.

| Método y ruta | Respuesta |
| --- | --- |
| GET /health | 200 con `{"status":"ok"}` si SQLite responde. 503 si la persistencia falla |
| GET /api/v1/sources/{source_revision} | Inventario privado de rutas históricas reservadas y hashes de CSS e imágenes para verificar la configuración del Core |
| GET /api/v1/sources/{source_revision}/articles | Hash de cada QMD histórico registrado y rutas de sus recursos |
| POST /api/v1/builds | 202 con `build_id`, `operation_id`, `manifest_revision`, `status: QUEUED` y cabecera Location |
| GET /api/v1/builds/{build_id} | Estado, destino, revisiones, intentos, fecha, código de error y SHA-256 del artefacto si existe |
| GET /api/v1/builds/{build_id}/artifact | Revisión del manifiesto y de fuentes, SHA-256 del ZIP y ruta, tamaño y SHA-256 por archivo |
| GET /api/v1/builds/{build_id}/artifact/verify | Verifica ZIP e inventario en disco. Devuelve el SHA-256 y cantidad de archivos verificados |
| GET /api/v1/builds/{build_id}/artifact/download | Descarga application/zip con ETag derivado del SHA-256 |

El esquema OpenAPI está en `/openapi.json`. El error tiene la forma `{"error":{"code":"…","message":"…","retryable":false}}`. Los builds desconocidos devuelven 404 y los artefactos aún no disponibles, 409. El POST limita el cuerpo a 2 MiB y devuelve 413 al excederlo, 415 por tipo MIME incorrecto y 422 por entradas inválidas. La falta de autorización devuelve 401. Cada árbol admite hasta 5000 archivos, 20 MiB por archivo y 80 MiB sin comprimir.

El encargo incluye `operation_id` (UUID), `site_key` (destino), `deployment_key: shared-quarto`, `manifest_revision` (entero positivo), `action` y `manifest` con `source_revision` y `documents`. Los documentos son el conjunto completo de publicaciones gestionadas para la raíz compartida. Cada POST público incluye ID, revisión editorial SHA-256, ruta canónica `/posts/{slug}/`, título, fecha con zona horaria, `frozen_template`, `metadata_values` y `canvas_blocks`. Cada bloque lleva UUID, tipo, posición y payload. La revisión de fuentes incorpora las páginas y recursos base, incluidos los artículos históricos, y reserva sus rutas.

- `publish` añade o actualiza el POST. El `target` debe coincidir por ID y ruta con el documento incluido en el manifiesto.
- `withdraw` deja fuera el ID y la ruta del `target`. Se reconstruye el catálogo y se verifica la ausencia de la ruta retirada.
- `rebuild` compila el manifiesto completo sin `target`.
- `personal-blog`, `personal-landing` y `cms-product` admiten las tres acciones. Las landings se materializan en `/` y `/cms/` a partir de sus plantillas públicas congeladas y del lienzo. La landing profesional usa los artículos recientes de ese encargo o las referencias ordenadas de `featured_article_ids`. El catálogo mantiene todos los artículos públicos.

La misma clave, operación y carga validada reproducen el 202 original. Los conflictos de clave, operación o revisión devuelven 409. La revisión aceptada puede repetirse con el mismo manifiesto. Un encargo nuevo con una revisión anterior se rechaza. Cada ZIP queda ligado a su propio build y ninguna ruta de la API lo promueve al sitio público.

El destino compartido publica el portafolio en `/`, el blog en `/posts/` y el producto en `/cms/`. Quarto mantiene la navegación editorial del blog. Las landings administradas llevan navegación propia con enlaces relativos. En el registro de fuentes, `GENERATOR_PUBLIC_ADMIN_URL` admite una URL HTTPS de acceso al Admin. Si queda vacía, la navegación del producto remite a su sección de acceso.

## Persistencia, proyección y aislamiento

El registro de fuentes permite activar el beacon en los artefactos mediante la configuración de [métricas de navegación](../metrics-navigation/README.md). El contexto de proyecto y documento procede del manifiesto y se añade después de validar el HTML.

SQLite usa WAL, transacciones de escritura cortas y claves de reclamación por intento. El estado va de QUEUED a RUNNING y, según el resultado, a SUCCEEDED, FAILED o QUEUED con espera creciente para fallos transitorios. Al vencer un lease, otro worker puede reclamar el trabajo mientras queden intentos. El token y el plazo vigentes son condiciones necesarias para completar o fallar el build. ZIP, inventario y estado final se escriben en una sola transacción.

Cada intento reconstruye un workspace a partir del inventario registrado y lo verifica antes de usarlo. Los bloques se proyectan a Quarto y el Markdown heredado admitido conserva su texto al exportarse. El snapshot de plantilla se conserva íntegro en la carga y su contrato valida los metadatos. La composición visual de la plantilla y los estilos por bloque quedan para la integración posterior.

La generación deshabilita la ejecución editorial, usa una configuración Quarto propia y limita el entorno del proceso. Rechaza rutas inseguras, enlaces simbólicos, HTML crudo, directivas activas y medios remotos en contenido recibido por HTTP. Verifica las páginas, el catálogo, los recursos y el árbol de salida antes de empaquetarlo. Excluye servicios, materiales académicos, especificaciones de diseño, archivos Git y secretos. Las fuentes que registra el operador se consideran de confianza y deben revisarse antes de importarlas.

La configuración actual sirve para API y workers en un solo host con disco persistente. Preparar almacenamiento, copias coherentes de SQLite, retención de builds y métricas antes de operar en producción. La verificación SHA-256 comprueba integridad y no aporta firma. Los proxies restrictivos y los workspaces privados complementan el filtrado editorial. En producción se requiere aislamiento del worker a nivel del sistema operativo y control de egreso. Una interrupción abrupta puede dejar un workspace temporal huérfano. Limpiar esos directorios únicamente tras comprobar que ya no pertenecen a procesos activos.
