# Previsualización editorial

FastAPI entrega una representación HTML efímera del lienzo. El Core conserva la autoridad sobre usuarios, documentos y permisos. El servicio de vista previa funciona en un proceso independiente y no escribe en PostgreSQL ni prepara artefactos públicos.

1. Exporta un valor aleatorio dedicado de al menos 32 bytes en la variable de entorno `PREVIEW_TICKET_SECRET` de los dos procesos. En el Core exporta también `PREVIEW_WS_ORIGIN`, por ejemplo `ws://127.0.0.1:8012`. Fuera de loopback usa WSS.
2. En el servicio define `PREVIEW_ALLOWED_ORIGINS` con los orígenes exactos de la consola, separados por comas. `PREVIEW_PUBLIC_ASSET_BASE` es opcional. Si se configura, el navegador puede cargar imágenes bajo `images/` desde esa base pública. Las URLs arbitrarias de los bloques se representan como texto alternativo.
3. Desde `live-preview/`, usa el entorno virtual local con `requirements.txt` y ejecuta `python -m uvicorn preview_service.main:create_app --factory --host 127.0.0.1 --port 8012 --ws-max-size 65536`. Ejecuta `python -m unittest discover -s tests -v` con las dependencias de desarrollo para comprobar el protocolo.

El Markdown heredado se renderiza como CommonMark con HTML, enlaces e imágenes Markdown deshabilitados. Los bloques de imagen tipados mantienen la restricción a recursos públicos locales. La previsualización conserva su iframe aislado y su política de seguridad de contenido.

## Protocolo

1. El cliente autenticado solicita `POST /api/v1/documents/{document_id}/live-preview-ticket` al Core. El ticket firmado vence a los 45 segundos y queda ligado al documento y la cuenta. La respuesta se marca `Cache-Control: no-store`. Documentos archivados y publicaciones inmutables reciben 409.
2. El servicio verifica `Origin` antes de aceptar el upgrade de `GET /api/v1/documents/{document_id}/live-preview`. El primer mensaje, `authorize`, entrega el ticket efímero. Hasta validarlo el socket carece de acceso a la vista previa. Las URLs quedan libres del JWT administrativo y del ticket.
3. `ready` devuelve `session_id`. `sync` envía el estado completo con `seq`, `title`, `delta_canvas_blocks` y `delta_metadata_values`. En `delta` los campos presentes reemplazan su colección o valor dentro de la sesión. La respuesta `render` incluye el HTML en `rendered_preview_payload` y `sync_timestamp`. `resync` solicita un nuevo estado completo tras un salto o repetición de secuencia.
4. `heartbeat` se emite cada 30 segundos y recibe `pong`. El cliente reconecta con un ticket nuevo y reenvía el lienzo actual. Hay un máximo de 64 KiB por mensaje, 64 conexiones simultáneas y 10 minutos de sesión. Los permisos se vuelven a comprobar al emitir otro ticket.

La vista usa la familia visual y la agrupación de cada plantilla pública. El código se muestra como texto. El iframe aislado carece de permisos para scripts, formularios o navegación superior. La vista final de listados, recursos, Markdown Quarto y navegación se valida sobre el artefacto publicado. Para producción quedan TLS, el proxy con soporte de upgrade, el aislamiento de orígenes y una estrategia de sesión y revocación si se usan varias réplicas. El registro de tickets consumidos vive en memoria de un único proceso.
