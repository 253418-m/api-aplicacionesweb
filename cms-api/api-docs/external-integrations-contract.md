# Contrato de integraciones externas del CMS

**PROPUESTA DE CONTRATO — PENDIENTE DE RATIFICACIÓN**  
Fase 1.4.2 · Revisión 0.1 · 30 de noviembre de 2026

## 1. Alcance y precedencia

El objetivo académico actualizado comprende **cuatro productos funcionales**. Tres se publican y un cuarto, CMS Admin, administra sus contenidos. El blog existe y está parcialmente integrado. La landing profesional y la landing del producto están pendientes de diseño y desarrollo. Las fuentes actuales de Inicio y Sobre mí forman parte del inventario histórico. CMS Admin está parcialmente implementado y seguirá siendo una aplicación separada del sitio público.

| Producto | Identidad y rutas propuestas | Alcance de administración |
| --- | --- | --- |
| Landing profesional | `personal-landing`, `/` | Plantilla visual propia y documento `LANDING` creado, editado, revisado, publicado y monitoreado desde CMS Admin. |
| Blog personal | `personal-blog`, `/posts/` y `/posts/{slug}/` | Documentos `POST`, catálogo derivado y preservación de publicaciones históricas. |
| Landing del producto CMS | `cms-product`, `/cms/` | Segunda plantilla visual propia y documento `LANDING` con el mismo flujo editorial. |
| CMS administrativo | Aplicación independiente y autenticada | Consola única de los tres proyectos. No ocupa un `site_key` público del catálogo. |

Las rutas son relativas al prefijo de despliegue. Antes de aprobarlas, comparar con la salida existente, incluyendo `/index.html`, `/about.html`, artículos, PuraVida, navegación y recursos. En ambas landings, la plantilla visual aporta el diseño y los bloques del CMS aportan el contenido mutable. Un conjunto acotado de secciones cubre el MVP.

**Académico** se refiere al requerimiento actualizado y al PDF, en particular pp. 8–11. **Actual** significa verificado en código o documentación. **Propuesto** se aplica a los contratos nuevos, incluidos los campos adicionales de ejemplos. Este documento complementa las decisiones aún pendientes de los [contratos editorial](editorial-workflow-contract.md) y [de dominio](projects-content-template-contract.md). La aclaración sobre el avance de la landing profesional actualiza la interpretación del inventario anterior. [Especificación CMS Core](<../../referencias-material/Especificacion_API_CMS_Core_v1 (2).pdf>) · [API-First](<../../referencias-material/api-first material (2).pdf>) · [REST](<../../referencias-material/API_REST_INFORMACION (1).pdf>) · [GraphQL](<../../referencias-material/GRAPHQL_INFORMACION (1).pdf>) · [Producción]

## 2. Arquitectura, autoridades y acceso

| Componente | Responsabilidad y fuente de verdad | Consumidores y protocolo | Datos y límite de acceso |
| --- | --- | --- | --- |
| CMS Core | Autoridad de proyectos, documentos, versiones, permisos, revisión aceptada y estado editorial. Registra los trabajos que autoriza. | Consola por REST y WS, vecinos por interfaces autenticadas. PostgreSQL propio. | Controla identidad editorial y asociación con rutas. El historial de eventos analíticos, el artefacto y su promoción pertenecen a sus vecinos. |
| Generador y entrega | El generador registra builds y artefactos. El mecanismo de entrega registra la versión promovida y su verificación pública. | Core por REST privado, worker de Quarto y almacenamiento propio. | Recibe versiones autorizadas y manifiestos. Sus credenciales de hosting se limitan al destino. |
| Metrics Navigation | Autoridad de propiedades analíticas, eventos válidos, cobertura y agregados. | Beacon/edge por REST de ingesta. Core por REST privado. GraphQL para consultas analíticas autorizadas. | Recibe claves de asociación y señales mínimas. Sin permisos editoriales ni lectura de borradores. |
| Agente revisor | Calcula y emite observaciones de una solicitud. El Core decide qué dictamen es vigente. | Core por request y callback REST autenticados. | Recibe texto y contexto mínimo de una versión. Su permiso se limita a entregar dictamen. |
| Previsualización | Reconstruye una vista efímera de una sesión. | Consola por WSS y Core por ámbito de documento. | Lee una versión permitida y deltas en memoria. Genera una proyección no pública y sin escrituras editoriales. |
| CMS Admin | Interfaz de edición, seguimiento y consultas. | Personas autenticadas. REST y WSS hacia el Core. | Las reglas de autoridad y los resultados verificables pertenecen al Core y a sus vecinos. |

Los vecinos acceden mediante contratos, con credenciales por operación y proyecto cuando aplique. Las tablas editoriales quedan bajo acceso exclusivo del Core. La separación es lógica. Agente y preview pueden compartir un proceso vecino en el MVP si mantienen permisos y límites distintos. Quarto ejecuta en un worker aislado del proceso HTTP del Core. El hosting sirve solo la salida promovida.

## 3. Generador estático y entrega

### Contrato docente verificado

Revisión `4b63d3120262734f90e4e47f1cb54c7f74330b59`. El router y el OpenAPI discrepan. FastAPI usa SQLite, almacenamiento de archivos y adaptadores que producen HTML por página. La respuesta `202` del router depende de `async_mode` y su trabajo en segundo plano reside en el proceso. El contrato describe un umbral de 10 s. La coincidencia de página se hace por slug. El adaptador denominado Quarto no ejecuta Quarto CLI. El Core local sí exporta QMD, ejecuta Quarto real y usa staging con compensación. [OpenAPI docente](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/static-sites-generator/blob/4b63d3120262734f90e4e47f1cb54c7f74330b59/api/openapi.yaml) · [Router docente](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/static-sites-generator/blob/4b63d3120262734f90e4e47f1cb54c7f74330b59/src/adapters/driving/router.py) · [Quarto local](../app/services/quarto_render.py)

| Ruta docente | OpenAPI y router observados | Uso o adaptación propuesta |
| --- | --- | --- |
| `POST /api/v1/pages` | Ambos. `201/202`. Selección asíncrona por bandera en router. | Adaptar a trabajo durable de sitio con identidad explícita. |
| `GET /api/v1/pages/{id}` | Ambos. Consulta estado de página. | Diagnóstico de página, con identidad de sitio y versión. |
| `GET /api/v1/pages/{id}/content` | Ambos. HTML de página. | Diagnóstico protegido. La salida pública proviene de promoción. |
| `GET /api/v1/pages/{id}/verify` | Router, ausente del OpenAPI. Puede reparar por defecto. | Verificación solo lectura. La reparación se solicita como mutación explícita. |
| `POST /api/v1/pages/{id}/rebuild` | Router, ausente del OpenAPI. | Volver a generar desde la versión inmutable autorizada. Sin promover automáticamente. |
| `GET /api/v1/builds/{id}` | Ambos. Consulta un build. | Conservar como consulta privada, separar build de entrega. |
| `GET /health` | Implementado en la app, ausente del OpenAPI inspeccionado. | Estado operativo sin secretos. Distinguir disponibilidad de persistencia y worker antes de aceptar trabajos. |
| `GET /api/v1/pages`, `DELETE /api/v1/pages/{id}`, `POST /api/v1/pages/{id}/publish` y `.../archive` | Declarados en OpenAPI, sin ruta equivalente en el router revisado. | No son dependencias disponibles. Se propone retiro por regeneración y promoción de manifiesto. |

### Interfaz objetivo y operación

**Propuesta.** La entrada privada del generador se adapta a `POST /api/v1/builds`. Su consumidor es el despachador del Core. El endpoint actual de página puede continuar como compatibilidad de diagnóstico hasta completar la transición.

| Grupo | Campos y semántica |
| --- | --- |
| Identidad de trabajo | `operation_id` estable del Core, `site_key`, `deployment_key`, `manifest_revision` monotónica por destino y `action` igual a `publish`, `withdraw` o `rebuild`. |
| Documento | `document_id`, `editorial_version`, `content_type`, `slug`, `canonical_path`, `frozen_template`, `canvas_blocks` ordenados, `metadata_values` y `engine=quarto`. En retiro, identidad y ruta bastan para la exclusión. Las demás entradas vienen del manifiesto autorizado. |
| Manifiesto | Snapshot inmutable identificado por revisión y hash, o referencia autenticada e inmutable verificable. Incluye versiones publicables de todos los proyectos del destino, lista de exclusiones, rutas reservadas y recursos autorizados con hash. Core emite la autorización editorial y el generador valida el alcance. |
| Recibo del generador | `operation_id`, `build_id`, `manifest_revision`, estado y ubicación de consulta. `201` si el artefacto ya quedó validado en el presupuesto o `202` si el trabajo quedó registrado y sigue pendiente. |
| Consulta de compilación | `GET /api/v1/builds/{build_id}` privado. Estado `QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED` o `SUPERSEDED`, con fase de error, código seguro, elegibilidad de reintento y digest del artefacto cuando corresponda. |
| Consulta de entrega | `GET /api/v1/operations/{operation_id}` del Core, para la consola autorizada. Proyecta build y entrega con `PENDING`, `LIVE`, `WITHDRAWN`, `FAILED` o `SUPERSEDED`, y estado editorial por separado. Incluye versión actualmente pública si existe. |

El Core valida y registra la transición y el trabajo autorizado en una transacción breve. En `publish` y edición publicada, entrega confirmada del encargo dentro de 10 s permite `200`. Aceptación durable con entrega pendiente devuelve `202`. Si no puede asumir el trabajo, devuelve `503` y preserva el estado anterior. `archive` devuelve `200` al confirmar estado `ARCHIVADO` y solicitud durable de retiro, sujeto a ratificación. La visibilidad se confirma por separado. Una operación de lectura puede devolver `200` con estado `FAILED`. [Contrato editorial, §§8 y 10](editorial-workflow-contract.md)

El generador devuelve `401/403` por acceso, `404` por un recurso consultado inexistente, `422` por entrada inválida o ruta fuera del manifiesto, `409` por ID reutilizado con una huella distinta o revisión incompatible, y `503` si no puede registrar el trabajo. Responder en un máximo propuesto de 10 s a la admisión. Reintentar únicamente cuando la causa es transitoria o el resultado del envío es incierto, con el mismo ID. Una consulta de build con fallo informa el intento y la causa sin exponer trazas.

Quarto recibe fuentes, `_quarto.yml`, QMD, recursos y snapshots permitidos en un directorio nuevo. Compila la salida completa del destino con Quarto CLI. Valida catálogo, enlaces, navegación, CSS, imágenes, rutas y ausencia material de borradores y previsualizaciones. El artefacto identifica revisión, archivos y SHA-256. La promoción es una etapa separada y aplica una comparación con la revisión deseada y con la revisión pública del **destino compartido**. Un recibo de build válido no acredita promoción. Para un build obsoleto se conserva la evidencia y se marca `SUPERSEDED`. Si varias claves usan el mismo sitio físico, el destino debe serializar la promoción para preservar el contenido de las tres.

En un retiro, el Core genera un manifiesto que excluye la versión archivada y revoca la elegibilidad de promoción de builds anteriores. La salida candidata elimina la ruta controlada, enlaces de catálogo y entradas en índices. Se marca `WITHDRAWN` tras verificar la revisión activa y que el contenido retirado ya no es accesible en el destino previsto. Si el retiro falla, se conserva `ARCHIVADO`, se reporta la visibilidad remanente y se reintenta la operación. Un rollback manual solo puede promover una salida todavía compatible con la autorización editorial vigente. En un fallo normal se mantiene la última salida válida y se informa su identidad. 

**Artículos recientes en la landing profesional.** Evaluar una sección derivada del manifiesto público de `personal-blog`, ordenada por fecha publicada descendente e ID como desempate, con un máximo configurable. Proyecta título y URL canónica de versiones autorizadas. Una publicación o retiro recalcula la sección al regenerar el destino compartido. Si se separan destinos, una promoción confirmada del blog dispara la regeneración de la landing a partir de ese manifiesto público. El contenido editorial de la landing conserva una sola fuente.

~~~mermaid
sequenceDiagram
    participant A as CMS Admin
    participant C as CMS Core
    participant G as Generador
    participant H as Entrega
    A->>C: Publicar con Idempotency-Key
    C->>C: Confirmar snapshot y operación durable
    C->>G: Entregar manifiesto autorizado
    alt Entrega confirmada dentro del presupuesto
        G-->>C: Recibo de build
        C-->>A: 200 estado editorial y operación
    else Entrega pendiente con aceptación durable
        C-->>A: 202 y operación consultable
    end
    G->>G: Ejecutar Quarto y verificar artefacto
    G->>H: Proponer promoción por revisión del destino
    H-->>G: Confirmar revisión activa o rechazo por obsoleta
    A->>C: Consultar estado de operación
    C-->>A: Estados editorial, de build y de entrega
~~~

## 4. Métricas reales

**Actual.** Metrics Navigation en `b1768d0133151d2eaa30823813e4cbab17f66bae` registra señales reales y agrega eventos por propiedad, ruta y periodo. El REST por documento devuelve constantes. El beacon emite pageviews y una señal de engagement con duración. [Router](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/metrics-navigation/blob/b1768d0133151d2eaa30823813e4cbab17f66bae/app/main.py) · [Beacon](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/metrics-navigation/blob/b1768d0133151d2eaa30823813e4cbab17f66bae/app/static/beacon.js) · [Agregador](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/metrics-navigation/blob/b1768d0133151d2eaa30823813e4cbab17f66bae/app/modules/navigation/application/reports.py) · [REST por documento](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/metrics-navigation/blob/b1768d0133151d2eaa30823813e4cbab17f66bae/app/entrypoints/query/rest/document_metrics.py)

| Ruta | Función y adaptación |
| --- | --- |
| `GET /v1/beacon.js` | Script público de captura para páginas promovidas. Sin credenciales administrativas ni carga en preview. |
| `POST /v1/collect` | Ingesta de navegador. El canal es específico de propiedad y origen, está acotado a escritura y sujeto a cuotas. |
| `POST /v1/collect/edge` | Ingesta de infraestructura. Autenticar el canal de servicio y deduplicar con navegador si ambos observan la misma vista. Optativa para el MVP. |
| `GET/POST /v1/query` | GraphQL para consultas flexibles de análisis autorizadas. Control de profundidad, coste y ámbito. Evitar exponer consultas privadas por GET cacheable. |
| `GET /api/v1/documents/{document_id}/metrics` | Sustituir constantes del vecino por una vista del agregador existente. Core usa REST por su contrato estable y consumidores identificados. |
| `GET /health` | Diagnóstico seguro. Confirmar readiness del almacenamiento para aceptar consultas operativas. |

Una clave de proyecto se vincula a una propiedad analítica y un canal por instalación. El Core resuelve `document_id` a `site_key`, propiedad y rutas canónicas/alias verificados con su vigencia. El render promovido emite contexto derivado del manifiesto. El colector valida origen y propiedad y autoriza la ruta dentro del canal. Dos proyectos pueden compartir dominio. Ante rutas históricas reutilizadas, la atribución exige vigencia y contexto verificable. La consulta del Core al vecino usa identidad técnica privada, propiedad y asociación por documento, con intervalo UTC `[date_from,date_to)` y límites acordados. Fechas inválidas devuelven `422`.

**Académico.** El endpoint del Core responde `409` para `BORRADOR` y `EN_REVISION`, y permite consultar historia de publicados y archivados. El presupuesto total es **15 s**, con `504` si el vecino no responde a tiempo y sin caché persistente de estadísticas en el Core. El Core valida permisos y versión, proyecta el contrato, y conserva la propiedad de la fase editorial. Metrics Navigation calcula las métricas de eventos.

| Campo requerido | Fuente, unidad y denominador | Disponibilidad |
| --- | --- | --- |
| `metric_reference_id` | Identificador opaco del resultado del vecino, vinculado a propiedad, documento, intervalo y versión de consulta o cobertura. Sin denominador. | Extender la consulta. El ID constante derivado solo del documento no identifica una observación real. |
| `views_total` | Recuento entero de `PAGEVIEW` válidos, únicos por evento atribuido. Sin denominador. | Agregación existente por propiedad/ruta. Adaptar atribución a documento y alias sin doble conteo. |
| `unique_visitors` | Cardinalidad de pseudónimos de visitante en pageviews atribuidos. Unidad visitante estimado. Sin denominador. | Existe estimación. La cobertura depende de consentimiento, retención y rotación. |
| `avg_dwell_time_sec` | Suma de duraciones válidas en ms dividida entre vistas con engagement correlacionado, luego entre 1000. Unidad segundos. | Hay engagement. Falta correlación fiable por vista, cálculo acordado y política de redondeo según tipo ratificado. |
| `bounce_rate_bp` | `round(10000 × sesiones de entrada elegibles con una vista y sin engagement calificado / sesiones de entrada elegibles que comenzaron en el documento)`. Unidad puntos base. | Requiere definición de sesión, ventana de cierre, umbral de engagement y cobertura. |
| `conversion_rate_bp` | `round(10000 × sesiones elegibles con conversión atribuida / sesiones elegibles con visita atribuida)`. Unidad puntos base. | Requiere evento de conversión, objetivo por proyecto, atribución y deduplicación. |
| `ad_impressions` | Recuento entero de eventos de impresión publicitaria válidos y deduplicados. Sin denominador. | Falta instrumentación y cobertura verificadas en los proyectos. |
| `post_lifecycle_stage` | Proyección editorial definida por Core. Unidad categoría, sin denominador. | Requiere confirmar taxonomía académica completa y su significado para ambos tipos. Mantener el campo de salida sin delegar su autoridad al vecino. |

Distinguir **cero observado** con cobertura válida de **dato no disponible** por instrumentación ausente, ventana incompleta o denominador cero. En este contrato se propone `503` con código `METRICS_INCOMPLETE` cuando no puede construirse la respuesta académica completa. La lista de campos no disponibles en el error es extensión. Una respuesta parcial `200` con disponibilidad explícita requiere ratificar una representación versionada. Hasta entonces el dashboard no presenta números ficticios ni sustituye valores obligatorios con `null`. Deduplicar lotes y eventos, minimizar datos, restringir retención y evitar query strings, IP cruda e identificadores personales en estadísticas. Los conteos editoriales de la consola conservan su origen en el Core.

Proyectar `404` si el documento no existe y `502` si el vecino responde con un payload incompatible o rechaza por un error en la credencial técnica. Aplicar un único presupuesto de 15 s a la consulta completa. Ante un fallo transitorio, solo se permite reintento si cabe en el mismo presupuesto.

## 5. Agente revisor

Core entrega al vecino un encargo propuesto `POST /v1/reviews`, con `review_request_id`, `document_id`, `site_key`, `editorial_version`, idioma y texto necesario, conservando referencias a bloques cuando existan. La URL de retorno se configura entre servicios. La solicitud de servicio es idempotente por ID y versión. Validar que un rechazo terminal sea distinguible de una falla transitoria. Como mínimo funcional, un worker con reglas reales de estructura y consistencia editorial puede generar hallazgos reproducibles sobre los bloques recibidos. Confirmar que ese alcance satisface la rúbrica antes de seleccionar un motor experto.

**Académico.** `submit-review` usa `Idempotency-Key` de **1 h**, plazo de 10 s y respuesta `200/202`. El contrato editorial propone `200` si se registró el dictamen en el plazo y `202` si el encargo quedó durable y sigue pendiente. `review-report` usa **24 h** y 10 s, respuesta `200` para dictamen aceptado. El cuerpo incluye `report_id`, `findings[]` y `audited_at`. El agente no decide la publicación. El autor y el Core conservan autoridad editorial.

**Propuesta de correlación.** `Review-Request-Id` vincula el callback al encargo y su versión inmutable. `findings` admite lista vacía o elementos con `code`, `severity`, `message` textual y referencia a bloque o posición cuando exista. El callback usa credencial exclusiva del agente, ámbito de solicitud e Idempotency-Key. Repetición exacta devuelve el recibo original. Un dictamen nuevo después de edición, publicación o cambio de revisión devuelve `409`. Una carga contradictoria con el mismo ID también devuelve `409`. Reintentar fallos transitorios con el mismo ID y backoff limitado. Si la aceptación durable falla, `503` y estado anterior. Si falla el agente tras aceptar, informar revisión pendiente o fallida en la consulta administrativa. El comportamiento de publicación mientras se espera y el override siguen sujetos al [contrato editorial, §§8–9](editorial-workflow-contract.md).

~~~mermaid
sequenceDiagram
    participant A as CMS Admin
    participant C as CMS Core
    participant R as Agente
    A->>C: submit-review
    C->>C: Registrar encargo para la versión
    C-->>A: 202 si el dictamen sigue pendiente
    C->>R: Revisar versión y texto autorizado
    R->>C: review-report con correlación y clave
    alt Solicitud vigente
        C-->>R: 200 dictamen registrado
    else Solicitud obsoleta
        C-->>R: 409 sin efecto editorial
    end
~~~

## 6. Previsualización efímera

**Académico.** `GET /api/v1/documents/{document_id}/live-preview` hace upgrade a WebSocket bidireccional. Entrada con `session_id`, `delta_canvas_blocks`, `delta_metadata_values?`. Salida con `session_id`, `rendered_preview_payload`, `sync_timestamp`. Heartbeat cada **30 s** y reconexión. Antes del upgrade, `409` para `ARCHIVADO` o `PUBLICADO` inmutable, `401/403` para credencial u origen no permitido y `404` para documento ausente.

**Propuesto.** La consola solicita un ticket de un solo uso y vida breve por HTTPS autenticado, mediante `POST /api/v1/documents/{document_id}/live-preview-ticket`. Core entrega el ticket en cookie `HttpOnly`, `Secure`, con ámbito de ruta y política de sitio estricta. El despliegue de la consola usa un origen compartido para ese acceso, mediante proxy si procede. El upgrade valida `Origin`, sesión, actor, documento y ticket antes del `101`; la credencial queda fuera de la URL, subprotocolos públicos y logs. Los límites iniciales propuestos son 64 KiB por mensaje, 1 MiB por snapshot reconstituido, 10 minutos de inactividad y una sesión activa por actor y documento. Expirar la sesión tras dos heartbeat sin respuesta o revocación de permisos.

Cada sesión comienza con el snapshot autorizado y versión base. Deltas llevan `seq` incremental y `base_version` como extensiones. El servidor confirma el último aplicado. Una repetición exacta es inocua. Huecos, versiones incompatibles o reconexión provocan resincronización con un snapshot autorizado y un nuevo contador. Al reconectar se emite ticket y sesión nuevos. Los cambios locales pendientes solo se reenvían si siguen siendo compatibles con la base. Tras el upgrade, usar un mensaje de error estructurado y cierre `1008` para incumplimiento o permiso revocado, `1009` para tamaño y `1011` para fallo interno. Un hueco de secuencia se resuelve mediante `resync_required`; el cierre normal usa `1000`.

El mensaje delta es atómico para la proyección. Puede añadir o quitar bloques, sustituir su payload y reordenar por una lista de IDs. Los bloques añadidos reciben identificadores locales de sesión hasta el guardado editorial. `delta_metadata_values` distingue asignaciones y eliminaciones de campo. El servidor valida el lienzo reconstituido antes de confirmar, e informa el último `seq` válido si rechaza el mensaje. La revisión base se contrasta de nuevo al guardar mediante el contrato editorial.

El delta solo cambia estado efímero. Guardar usa el endpoint editorial separado. Core y vecinos comparten el esquema versionado de bloques, validaciones de compatibilidad y fixtures de referencia para evitar divergencias. El preview puede producir HTML sanitizado o una proyección declarativa, con la misma interpretación de tipos y regiones del generador. La vista se aísla del origen y de la sesión administrativa, sin ejecutar código aportado por autores ni escribir en el artefacto público. CMS View aporta patrones de interacción y almacenamiento local de su demo, sin contrato servidor reutilizable de forma directa. [CMS View, revisión fd1de53](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/cms-view/blob/fd1de539937e337c9218fc37b976ab3c4c3338b1/src/editor/viewmodel/useEditorViewModel.ts)

~~~mermaid
sequenceDiagram
    participant A as CMS Admin
    participant C as CMS Core
    participant V as Preview efímero
    A->>C: Solicitar ticket por HTTPS autenticado
    C-->>A: Cookie de ticket limitada a la ruta
    A->>V: Upgrade con cookie y Origin
    V->>C: Validar ticket, documento y permisos
    V-->>A: 101 y snapshot de sesión
    A->>V: Delta con secuencia y versión base
    V-->>A: Vista sanitizada y secuencia aplicada
    Note over A,V: Heartbeat cada 30 s y resincronización al reconectar
~~~

## 7. Idempotencia, recuperación y seguridad

La clave HTTP se acota a actor, método, ruta concreta y clave, con huella de cuerpo y parámetros relevantes tras normalización contractual. Autorizar antes de devolver un recibo previo. Misma clave y huella devuelve código y cuerpo originales dentro de su TTL, incluso si cambió el estado. Distinta huella devuelve `409`. Solicitudes simultáneas reservan una sola ejecución. Mientras no haya recibo, la repetición devuelve `409` reintentable. El registro de efectos debe distinguir solicitudes aceptadas de fallos previos a aceptación. La ventana académica es **24 h** para altas de plantilla/documento, `publish`, `archive` y `review-report`, y **1 h** para `submit-review`. Los TTL pendientes de otras mutaciones se conservan como decisión abierta del contrato editorial.

La deduplicación de trabajos usa identidad de operación, versión y destino. Una misma operación conserva su `build_id` para repetición de la entrega. Un rebuild autorizado obtiene una operación nueva sobre la misma entrada inmutable y vuelve a comprobar elegibilidad. Los reintentos de un mismo trabajo registran intentos separados. Los eventos de analítica se deduplican por propiedad/canal e identidad de evento con una política explícita para fuentes superpuestas. Estos mecanismos tienen un ciclo de vida distinto del recibo HTTP.

**Durabilidad propuesta.** Registrar juntos la transición y el encargo en la persistencia del Core. Un despachador reclama trabajos con arrendamiento, confirma el reclamo y llama al vecino fuera de la transacción. El generador confirma su recibo solo tras persistir el trabajo en su almacenamiento. Para un despliegue de un solo nodo, evaluar SQLite y archivos del generador con comprobación de recuperación. Un reinicio recupera arrendamientos vencidos y reconcilia operación, build y revisión pública. Los reintentos transitorios respetan el ID y la versión, con backoff, máximo y observabilidad. Los fallos permanentes exponen un código seguro y una acción administrativa explícita. El Core puede usar PostgreSQL para el despacho. Redis, Kafka y RabbitMQ quedan fuera de este diseño mínimo. Las tablas definitivas se concretarán en otra fase.

**Seguridad mínima.**

- TLS/WSS en producción. Sesión administrativa existente con autorización por operación. Credenciales técnicas distintas, de alcance mínimo, rotables y restringidas a redes privadas cuando corresponda. CORS de consola y captación con orígenes explícitos. Validar callback, contexto, expiración y repetición.
- Validar tipos, tamaño, cardinalidad, propiedades y rutas normalizadas antes de aceptar. Revisar el uso de slug y rutas del generador docente, los fallos con mensajes internos y la exposición de consultas analíticas. Mantener servicios docentes fuera del acceso público hasta verificar autorización y límites.
- Quarto en cuenta sin privilegios, workspace por build, lista permitida de recursos, salida confinada y sin montajes de secretos. Limitar CPU, memoria, tiempo, disco y red. Desactivar ejecución de celdas, filtros y extensiones aportados por editores. Tratar Markdown, HTML y URLs como entradas no confiables. Sanitizar salida y aplicar CSP y aislamiento de preview. Rechazar symlinks y path traversal antes de promover.
- Logs con IDs de solicitud y operación, versión, destino, duración y códigos seguros. Excluir tokens, claves, cookies, datos de visitantes, cuerpo editorial y trazas internas innecesarias. Health distingue proceso vivo de readiness de dependencias, sin revelar configuración privada.
- Autorizar la estrategia AGPL-3.0 antes de incorporar código. Resolver atribución, distribución y oferta de código fuente cuando aplique. Los contratos de integración pueden diseñarse antes de elegir incorporación de código. [Licencia del generador en la revisión auditada](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/static-sites-generator/blob/4b63d3120262734f90e4e47f1cb54c7f74330b59/LICENSE)

## 8. Ejemplos de intercambio

**12 ejemplos conceptuales.** Identidades abreviadas y valores ficticios. Los campos `operation_id`, `build_id`, `deployment_key`, `manifest_revision`, `editorial_version`, `delivery_state`, `seq`, referencias de correlación y códigos de error de aplicación son extensiones propuestas frente al PDF. Las cabeceras de idempotencia y los plazos académicos conservan su semántica. Las filas abrevian el cuerpo a los campos que ilustran el caso.

| Ejemplo | Solicitud o mensaje | Respuesta esperada |
| --- | --- | --- |
| E01 · Publicación síncrona del blog | `POST /api/v1/documents/D1/publish`, clave `k1`, `{"override_review_warnings":false}`. El Core entrega al generador `{"operation_id":"O1","site_key":"personal-blog","document_id":"D1","editorial_version":3,"canonical_path":"/posts/mi-articulo/","engine":"quarto","manifest_revision":41}` más snapshot/manifiesto. | Core `200 {"status":"PUBLICADO","operation_id":"O1","delivery_state":"PENDING"}`, con snapshot y fecha editorial. Generador `201` si ya tiene artefacto verificado. |
| E02 · Publicación asíncrona de la landing profesional | `POST /api/v1/documents/D2/publish`, clave `k2`, `personal-landing`, ruta propuesta `/`, entrega diferida. | `202 {"status":"PUBLICADO","operation_id":"O2","delivery_state":"PENDING"}`. |
| E03 · Fallo de compilación del producto | `GET /api/v1/operations/O3` tras un fallo de Quarto para `cms-product` en `/cms/`. | `200 {"build_state":"FAILED","delivery_state":"FAILED","error_code":"QUARTO_RENDER_FAILED","retryable":false}`. Se informa versión pública previa si existe. |
| E04 · Reintento idempotente | Repetir exactamente E02 con `k2`. | Mismo `202` y `O2`; existe un solo trabajo. Misma clave con otra carga devuelve `409`. |
| E05 · Retiro de artículo | `POST /api/v1/documents/D1/archive`, clave `k5`. Core entrega `{"action":"withdraw","site_key":"personal-blog","document_id":"D1","manifest_revision":44}` y manifiesto sin el artículo. | `200 {"status":"ARCHIVADO","operation_id":"O5","delivery_state":"PENDING"}`. Consulta posterior informa `WITHDRAWN` cuando se verifica el retiro. |
| E06 · Métricas basadas en eventos | `GET /api/v1/documents/D2/metrics?date_from=2026-11-01&date_to=2026-12-01`. Ejemplo de fixture futura con cobertura completa: cuatro vistas válidas, tres visitantes y eventos de engagement, conversión y publicidad. | `200` con todos los campos académicos, por ejemplo `{"metric_reference_id":"M6","views_total":4,"unique_visitors":3}` como extracto de respuesta, obtenido de los eventos, no de constantes. |
| E07 · Timeout analítico | Misma consulta para `cms-product`, vecino excede el límite total de 15 s. | `504 {"code":"METRICS_TIMEOUT"}`. |
| E08 · Revisión válida | `submit-review` de `D2` con clave `k8`, Core entrega solicitud `R8` para versión 7. Callback `review-report`, cabeceras de correlación y clave, cuerpo `{"report_id":"F8","findings":[],"audited_at":"2026-11-30T18:00:00Z"}`. | Solicitud `202` si el dictamen está pendiente. Callback `200` y dictamen vigente para la versión 7. |
| E09 · Callback obsoleto | Callback nuevo para `R8` tras edición a versión 8 y nueva revisión activa. | `409 {"code":"STALE_REVIEW"}`. |
| E10 · Sesión de preview del producto | Tras ticket y `101`, mensaje `{"session_id":"S10","seq":1,"base_version":2,"delta_canvas_blocks":[{"op":"replace","block_id":"B1","content_payload":{"text":"Presentación del CMS"}}]}`. | `{"session_id":"S10","seq":1,"rendered_preview_payload":"<p>Presentación del CMS</p>","sync_timestamp":"2026-11-30T18:10:00Z"}`. |
| E11 · Reconexión | El navegador pierde heartbeat y solicita un nuevo ticket para `D2`. | Nueva sesión y snapshot de base. Un delta con secuencia inesperada recibe `resync_required`. |
| E12 · Builds concurrentes | El mismo destino recibe revisión 44 para retiro de blog y revisión 45 que incluye ese retiro y actualización de `/cms/`. Termina primero 45. | Se promueve 45. La finalización tardía de 44 queda `SUPERSEDED`. El retiro permanece aplicado y se conserva la landing profesional. |

## 9. Dependencias, prioridad y aceptación

Prioridades académicas de relevo **1**, **2** y **3**. Los prerrequisitos de esta tabla determinan el orden real. Un componente puede validar su frontera con un doble mientras el vecino se prepara, pero la aceptación de producto requiere el vecino real.

| Vecino · rol | Prioridad y obligación | Datos y estado actual | Prerrequisito y prueba |
| --- | --- | --- | --- |
| Agente · productor/soporte | 1 · Entregar dictamen autenticado y correlacionado | Texto, encargo y findings. Flujo pendiente en Core. | Identidad de versión, tiempos y permisos. A06–A07. |
| Generador/hosting · consumidor | 2 · Compilar snapshot y confirmar entrega o retiro | Manifiesto, build, artefacto y promoción. Generador docente por página y Quarto local con CLI. | Identidad de destino, durable y rutas verificadas. A01–A04, A09–A11. |
| Preview · soporte | 2 · Mantener canal continuo y efímero | Snapshot, deltas, secuencia y vista. Router pendiente, patrones locales en CMS View. | Modelo de bloques, autenticación y aislamiento. A08. |
| Métricas · soporte/autoridad | 2 · Resolver consultas atribuidas y deduplicadas | Eventos reales y REST fijo en revisión docente. | Propiedad, periodo, atribución, cobertura y autorización. A05. |
| Consola · consumidor/productor | 3 · Administrar contenido, seguimiento y permisos | Proyectos, estados, referencias y operaciones. Admin actual parcial. | Contratos de catálogo, edición y lectura de operaciones. A01, A05 y A08–A09. |

| Caso | Criterio de aceptación futuro |
| --- | --- |
| A01 | Crear y editar contenido de ambos proyectos LANDING y el blog desde una consola. Verificar ramas del flujo editorial, tres identidades públicas y admin independiente. |
| A02 | Verificar `200` y `202` con una sola operación durable, y comprobar que la entrega solo se confirma tras promoción y validación pública. |
| A03 | Compilar las tres superficies con Quarto real. Conservar catálogo, recursos, CSS, navegación, URLs históricas y PuraVida según inventario. Rechazar colisiones. |
| A04 | Retirar un artículo archivado del catálogo, índices y URL. Si el retiro falla, mostrar estado público pendiente y permitir recuperación. |
| A05 | Inyectar eventos controlados en los tres proyectos, deduplicar, separar por propiedad y documento, distinguir cero de indisponibilidad, y verificar `409` y `504`. |
| A06 | Entregar un dictamen válido, devolver el mismo recibo ante repetición exacta y rechazar un callback nuevo para una versión obsoleta. |
| A07 | Simular indisponibilidad del agente y verificar continuidad durable o `503` sin transición, según la aceptación lograda. Validar autoridad del autor con los casos editoriales previos. |
| A08 | Verificar upgrade autorizado, bloqueo por estado, heartbeat, delta fuera de orden, reconexión y límites. Renderizar un delta sin persistir cambios ni generar artefactos. |
| A09 | Confirmar que borradores, preview, materiales internos, secretos y aplicación administrativa quedan fuera del artefacto y de la analítica pública. |
| A10 | Interrumpir despachador o generador tras aceptación durable. Recuperar sin duplicar promoción y conservar evidencia de la última versión válida. |
| A11 | Finalizar builds en orden inverso y verificar que solo la revisión elegible del destino se promueve, incluidas dependencias derivadas de artículos recientes. |
| A12 | Verificar permisos por operación, aislamiento entre proyectos, rechazo de rutas no autorizadas y ausencia de credenciales en URLs, errores y registros. |

## 10. Decisiones y secuencia de implementación

| Momento | Decisiones pendientes de ratificación |
| --- | --- |
| Antes de la primera migración aditiva de dominio | Ratificar `site_key`, política de propiedad y asignación de históricos, tratamiento temporal de filas ambiguas y compatibilidad Markdown/bloques. Aprobar inventario de rutas y reservas antes de imponer unicidad de ruta o entregar artefactos. |
| Antes de escribir el primer flujo de revisión/publicación | Resolver publicación directa desde borrador, publicación con revisión pendiente, confirmación de override y referencia del dictamen, eliminación durante revisión, identidad de versión y significado de `200/202` y del `200` de archivado. |
| Antes de activar cambios de plantilla y publicaciones históricas | Ratificar fallback compatible, transferencia de default, retiro lógico frente a eliminación física y tratamiento de snapshots sin evidencia. Conservar el comportamiento vigente durante la transición. |
| Antes de integrar generación pública | Aprobar tipos externos para LANDING, layouts, manifiesto, rutas de las dos landings y destino compartido. Confirmar condiciones de licencia antes de incorporar código. |
| Antes de exponer métricas | Ratificar unidades, denominadores, cobertura, taxonomía de ciclo de vida, eventos faltantes, representación de datos no observables y privacidad. |
| Antes de habilitar preview y despliegue | Acordar contrato visual y ticket, topología de origen, límites y prueba de paridad con PostgreSQL 16. |

**Orden recomendado.** Ratificar los invariantes de dominio y los límites de acceso. Inventariar rutas, versiones y recursos. Luego desplegar identidad y bloques de forma compatible, activar revisión y snapshot, y validar el contrato de promoción y retiro antes de automatizar la entrega. Integrar preview y métricas sobre identidad y versiones estables, con instrumentación que sustente las respuestas públicas del Core.

La fase posterior de administración de proyectos incluye, en este orden, **diseñar y desarrollar la plantilla profesional**, **crear la landing profesional desde el CMS**, **adaptar el blog existente**, **diseñar y desarrollar la plantilla del producto**, **crear la landing del producto desde el CMS** y **validar los tres proyectos**. La validación abarca edición, revisión, publicación, monitoreo y aislamiento del contenido previo a la promoción.
