# Contrato de proyectos, documentos, bloques y plantillas

**PROPUESTA DE CONTRATO — PENDIENTE DE RATIFICACIÓN**  
Fase 1.4.1 · Revisión 0.1 · 30 de noviembre de 2026

## 1. Objetivo y alcance

Definir la identidad de los tres proyectos públicos del CMS y el modelo de contenido que consumen la consola, la previsualización, el generador y la analítica. La propuesta parte del esquema y de los clientes actuales. El [contrato editorial](editorial-workflow-contract.md) conserva la definición de transiciones, revisión, publicación y archivado, con sus decisiones todavía pendientes de ratificación.

**Académico** indica una regla legible del PDF o el requerimiento expreso de los tres proyectos. **Actual** indica evidencia del código o de la configuración. **Propuesta** indica una decisión de esta fase. Los nombres que aparecen en celdas truncadas se tratan como ejemplos verificables, sin inferir enumeraciones exhaustivas.

## 2. Fuentes y consumidores

- **Académico.** Glosario, entidades e invariantes en pp. 1–3, diccionario visible en pp. 4–6, y operaciones en pp. 6–8. [Especificación CMS Core](<../../referencias-material/Especificacion_API_CMS_Core_v1 (2).pdf>)
- **Metodología.** Consumidores, semántica HTTP, condiciones operativas y contratos de relevo. [Material API-First](<../../referencias-material/api-first material (2).pdf>) · [Material REST](<../../referencias-material/API_REST_INFORMACION (1).pdf>)
- **Actual.** DTO, enums, servicios, persistencia y clientes de API. [Dominio](../app/domain/enums.py) · [DTO de documentos](../app/schemas/document.py) · [DTO de plantillas](../app/schemas/template.py) · [Servicio de documentos](../app/services/document_service.py) · [Servicio de plantillas](../app/services/template_service.py) · [Cliente de documentos](https://github.com/253418-m/frontend-aplicacionesweb/blob/main/cms-admin/src/api/documents.js) · [Cliente de plantillas](https://github.com/253418-m/frontend-aplicacionesweb/blob/main/cms-admin/src/api/templates.js)
- **Consumidores.** CMS Admin administra los contenidos de los tres proyectos desde una consola. Previsualización consulta la versión autorizada. El pipeline estático recibe una versión editorial y su destino. El agente consume contenido para revisión según el contrato editorial. El Core resuelve la vinculación con analítica y conserva el control de acceso.

## 3. Modelo de proyectos

| Alternativa | Cobertura e integridad | Complejidad y evolución |
| --- | --- | --- |
| A. Solo `content_type` | `LANDING` no distingue autor y producto. Acoplar variantes de tipo a destinos repetiría reglas de plantillas, compilación, métricas y selección en la consola. | Cambio inicial pequeño. Cada proyecto futuro exigiría otro tipo o heurísticas de ruta. |
| B. Catálogo controlado por `site_key` | Identifica los tres proyectos, valida combinaciones de tipo y ofrece una sola fuente para consola, generación y analítica. La integridad se verifica en Core y puede reforzarse con un `CHECK` en documentos. | Baja complejidad. Añadir un proyecto exige un cambio coordinado de configuración y de la restricción si existe. |
| C. Entidad persistente `Site` | Permite FK real, alta dinámica, configuración administrable y relaciones explícitas con plantillas. | Justificada si se requieren altas desde la consola, permisos por proyecto, dominios o destinos editables. Introduce un ciclo de vida adicional. |

**Propuesta B para el MVP.** El Core mantiene un catálogo versionado con clave estable, etiqueta, tipos permitidos, política de rutas, destino de generación y vínculo analítico lógico. Persistir `site_key` en cada documento, con obligatoriedad después de la asignación histórica. La clave se asigna al crear o importar y solo cambia mediante una futura operación explícita de traslado. La consola consume el catálogo del Core. Un cambio de dominio, etiqueta o destino conserva la clave. El catálogo habilita administración de contenido en los tres proyectos. El alta dinámica queda fuera del MVP.

| `site_key` | Proyecto | Tipo permitido en el MVP | Destino lógico |
| --- | --- | --- | --- |
| `personal-blog` | Blog personal | `POST` | Artículos y catálogo Quarto |
| `personal-landing` | Landing personal | `LANDING` | Inicio y Sobre mí |
| `cms-product` | Landing del producto CMS | `LANDING` | Página pública del producto |

## 4. Entidades y relaciones

| Concepto | Identidad y relación | Estado |
| --- | --- | --- |
| Proyecto | `site_key` estable del catálogo. Un proyecto puede tener varios documentos. | Propuesto como configuración, sin tabla nueva. |
| Document | `document_id` UUIDv7. Pertenece a un proyecto, referencia una plantilla y posee el lienzo. | Modelo existente. Se propone persistir proyecto y activar relaciones ya modeladas. |
| Template | `template_id` UUIDv7. Reutilizable por documentos de proyectos que admitan su `target_type`. | Modelo existente. Sin asignación adicional proyecto–plantilla en el MVP. |
| CanvasBlock | `block_id` UUIDv7. Pertenece a un solo documento y tiene posición única dentro del lienzo. | Tabla existente. Falta activarla en CRUD y generación. |
| Frozen template | Copia JSONB en el documento, capturada al publicar. | Columna existente. Falta conectarla al ciclo editorial normal. |
| ReviewReport | Dictamen asociado a documento y, según la propuesta editorial, a la versión revisada. | Tabla existente. Consulta y correlación siguen el contrato editorial. |

~~~mermaid
erDiagram
    PROYECTO_CATALOGO ||--o{ DOCUMENT : agrupa
    TEMPLATE ||--o{ DOCUMENT : referencia
    DOCUMENT ||--|{ CANVAS_BLOCK : ordena
    DOCUMENT ||--o| FROZEN_TEMPLATE : congela
    DOCUMENT ||--o{ REVIEW_REPORT : registra
~~~

El diagrama representa el modelo objetivo. El mínimo de un bloque aplica al lienzo estructurado y quedan temporalmente documentos históricos con `content` sin adaptar. `PROYECTO_CATALOGO` y `FROZEN_TEMPLATE` representan, respectivamente, configuración y una columna. [Document ORM](../app/infrastructure/database/models/document.py) · [CanvasBlock ORM](../app/infrastructure/database/models/canvas_block.py) · [Template ORM](../app/infrastructure/database/models/template.py) · [ReviewReport ORM](../app/infrastructure/database/models/review_report.py)

## 5. Tipos de contenido

| Tipo operativo conservado | Evidencia académica | Correspondencia propuesta |
| --- | --- | --- |
| `POST` | `DEV_BLOG` es un ejemplo visible de `content_type` en p. 4. | Mantener `POST` en persistencia y cliente. Traducir a `DEV_BLOG` en el adaptador del generador cuando se requiera, con motor Quarto indicado explícitamente. |
| `LANDING` | `LANDING_CV` es un ejemplo visible de `target_type` en p. 4. | Mantener `LANDING` para ambas páginas de aterrizaje. Tratar `LANDING_CV` como correspondencia semántica de la landing personal, pendiente de confirmar su uso como `content_type` externo. Para el producto, intercambiar `LANDING` y su destino hasta ratificar un literal académico. |

**Actual.** El generador docente acepta `content_type` como cadena y usa `DEV_BLOG` por defecto. Su selector asocia tipos que contienen `BLOG` a Hugo si no hay preferencia de motor válida. CMS View modela un `PostDocument` y bloques de edición. Su modelo no aporta un enum contractual para los tres proyectos. El mapeo en el adaptador evita migrar los tipos almacenados o cambiar los filtros React antes de ratificar las variantes externas. [Payload docente](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/static-sites-generator/blob/4b63d3120262734f90e4e47f1cb54c7f74330b59/src/adapters/driving/schemas.py#L11) · [Selección de motor](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/static-sites-generator/blob/4b63d3120262734f90e4e47f1cb54c7f74330b59/src/slices/generate_sources/service.py#L16) · [Modelo de CMS View](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/cms-view/blob/fd1de539937e337c9218fc37b976ab3c4c3338b1/src/editor/model/editor.model.ts#L65)

## 6. Identidad y rutas públicas

`document_id` identifica el registro editorial y se usa para correlacionar versiones, builds y consultas. `site_key` identifica al propietario. `slug` es una etiqueta estable compatible con la regex actual `^[a-z0-9]+(?:-[a-z0-9]+)*$`. La ruta canónica se resuelve mediante proyecto y política de rutas. El destino del build designa el artefacto lógico que aloja esa ruta. La asociación analítica usa `document_id` más la identidad analítica del proyecto y el historial de rutas verificadas.

| Superficie | Propietario propuesto | Ruta relativa al prefijo del despliegue |
| --- | --- | --- |
| Inicio | `personal-landing`, posición reservada `inicio` | `/`, con `/index.html` como forma existente del mismo recurso |
| Sobre mí | `personal-landing`, posición reservada `sobre-mi` | `/about.html` |
| Catálogo | `personal-blog`, página derivada de Quarto | `/posts/` y `/posts/index.html` |
| Artículos | `personal-blog` | `/posts/{slug}/`, preservando su acceso por `index.html` |
| PuraVida | Portafolio asociado a `personal-landing`, fuente Quarto existente | `/proyectos/puravida/` y su `index.html`, conservando el enlace del catálogo |
| Producto CMS | `cms-product`, posición reservada `producto` | `/cms/` propuesta, sujeta a inventario y aprobación |

Las rutas se expresan respecto de la base del sitio, por ejemplo bajo `/blog-personal/` cuando corresponda. Los enlaces que ya existen se conservan. En el MVP, Inicio, Sobre mí y Producto tienen posiciones explícitas. Reservar una posición para un documento administrado requiere una asignación explícita del inventario, incluso si hoy la ruta procede de un QMD. El catálogo y PuraVida pueden seguir como fuentes del sitio mientras se verifica su incorporación al CMS. [Configuración Quarto](https://github.com/253418-m/frontend-aplicacionesweb/blob/main/_quarto.yml) · [Inicio](https://github.com/253418-m/frontend-aplicacionesweb/blob/main/index.qmd) · [Sobre mí](https://github.com/253418-m/frontend-aplicacionesweb/blob/main/about.qmd) · [Catálogo](https://github.com/253418-m/frontend-aplicacionesweb/blob/main/posts/index.qmd) · [PuraVida](https://github.com/253418-m/frontend-aplicacionesweb/blob/main/proyectos/puravida/index.qmd)

**Propuesta.** Conservar la unicidad global de slug durante el MVP. Validar además la ruta contra un inventario de recursos públicos existentes, rutas reservadas y rutas reclamadas por documentos. Tratar `/x/` y `/x/index.html` como un único destino de directorio. Comparar rutas normalizadas sin fragmento ni query, conservar el prefijo y el camino aprobado de las URLs históricas, y rechazar segmentos vacíos internos, `.`, `..`, delimitadores codificados o separadores incompatibles. Reservar raíces de catálogo, activos y navegación, y tratar las formas heredadas equivalentes como una sola reclamación. Un cliente jamás elige un filesystem de destino. Un slug válido que colisiona con una ruta o reserva devuelve `409`. El chequeo de colisiones se repite al promover la salida. Una versión publicada conserva proyecto, slug, ruta y plantilla de procedencia según el contrato editorial.

Los tres proyectos pueden compartir host, prefijo general y artefacto Quarto mientras sus rutas no colisionen. Generación recibe proyecto y ruta como datos de un manifiesto confiable. Analítica conserva alias históricos dentro del proyecto para agrupar visitas de un mismo documento cuando cambie el host. Un slug por sí solo no cuenta como identidad analítica.

## 7. Contrato de bloques

**Académico.** El documento estructurado contiene uno o más bloques ordenados. Cada bloque tiene ID, tipo, índice entero, payload JSON y configuración visual opcional. El diccionario muestra un índice positivo secuencial y ejemplos legibles de `HEADING` y `CODE`. **Actual.** La tabla ya impone FK con borrado en cascada para el documento y unicidad de `(document_id, order_index)`. El orden, el payload por tipo y la cardinalidad del documento deben validarse en el caso de uso.

| `block_type` propuesto | Payload mínimo | Correspondencia externa |
| --- | --- | --- |
| `HEADING` | `text` con contenido, `level` entero de 1 a 6 | PDF y generador. CMS View usa `h2` y `h3`. |
| `PARAGRAPH` | `text` con prosa y Markdown en línea | Concepto de párrafo del PDF, `PARAGRAPH` del generador y `paragraph` de CMS View. |
| `CODE` | `code` literal, `language` opcional como indicación de sintaxis | Ejemplo del PDF y ambos consumidores. El generador debe tratar el código como contenido literal. |
| `IMAGE` | `url` de recurso permitido y `alt` obligatorio por campo. `caption` opcional. `alt` vacío solo para una imagen declarada decorativa. | Generador y CMS View. `alt` y la declaración decorativa son requisitos propuestos. |
| `SECTION` | `title` y `text` en una sección plana | Concepto de sección visual del PDF y `SECTION` en el generador. Extensión operativa propuesta. |
| `MARKDOWN_LEGACY` | `markdown` íntegro del documento | Extensión de conservación. Requiere adaptación de vista previa y exportación Quarto. |

**Propuesta de escritura.** Core asigna UUIDv7 a bloques nuevos y devuelve sus IDs. Un reemplazo completo puede conservar un ID existente del mismo documento. Rechazar IDs repetidos, ajenos o inventados por el cliente, índices duplicados o con huecos, payloads mal formados y tipos desconocidos. El orden de la lista concuerda con índices `1..N`. Validar y persistir lienzo y reordenamiento en una sola transacción. Un borrador nuevo puede contener un párrafo vacío como marcador explícito. No cuenta como texto revisable ni como contenido suficiente para publicar. `style_config` admite solo valores visuales tipados reconocidos. Las URLs de recursos se validan contra la política del sitio y el adaptador aplica escape y render seguro. Los formatos avanzados de CMS View quedan sujetos a soporte de ambos consumidores. [Compilador de bloques docente](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/static-sites-generator/blob/4b63d3120262734f90e4e47f1cb54c7f74330b59/src/slices/compile_artifact/adapters/quarto_compiler.py#L127) · [Tipos de CMS View](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/cms-view/blob/fd1de539937e337c9218fc37b976ab3c4c3338b1/src/editor/model/editor.model.ts#L9)

| Alternativa Markdown | Evaluación |
| --- | --- |
| A. Parseo automático completo | Riesgo de perder front matter, atributos Quarto, enlaces, imágenes y fences de código. Posponer hasta tener muestras y pruebas de ida y vuelta. |
| B. Bloque Markdown heredado | Conserva el texto sin descomponerlo. Propuesto para artículos históricos y escrituras heredadas representables como un solo bloque. |
| C. Compatibilidad temporal controlada | Aceptar `content` o `canvas_blocks` en la frontera durante el despliegue coordinado. Propuesta junto con B. Una escritura que envía ambos recibe `422`. |

Cada documento tiene una sola fuente editable. Una vez adoptados los bloques, `content` es compatibilidad derivada solo cuando la proyección es exacta. Antes de habilitar edición estructurada en la consola se coordina el soporte de lectura por bloques. Una escritura heredada sobre un lienzo que no puede representarse íntegramente en Markdown devuelve `409`. Los originales importados se conservan como evidencia de procedencia fuera del editor. La exportación comprueba front matter, referencias relativas, recursos y código con una muestra histórica. Se pospone el retiro de la columna hasta verificar consumidores y reversibilidad.

## 8. Contrato de plantillas y metadatos

| Campo | Regla objetivo |
| --- | --- |
| `template_id`, `name`, `created_at` | ID UUIDv7 generado por el Core, nombre único y fecha inmutable en UTC. |
| `target_type` | Inmutable. Debe coincidir con `Document.content_type`, y ese tipo debe estar permitido en el proyecto. La misma plantilla `LANDING` puede servir a ambos proyectos. |
| `is_default` | Booleano estricto. Una única predeterminada activa global tras inicializar el catálogo. Su condición de default no exime la validación de compatibilidad. |
| `allow_published_edit` | Booleano estricto e inmutable para una plantilla. Su valor decide la edición publicada al quedar congelado. |
| `metadata_contract` | Lista no vacía de reglas con `field_key` no vacía y única tras recorte, `expected_type` e `is_required` booleano estricto. Comparación de claves sensible a mayúsculas, sin coerciones. |
| `layout_structure` | Objeto JSON que define la presentación. Propuesta inicial con `regions` ordenadas, no duplicadas, que incluyen `main_canvas`. Puede incluir `header` y `footer`. Su versión y extensiones visuales se negocian con el generador y la vista previa. |
| `metadata_values` | Objeto JSON clave–valor del documento. En borrador se admiten ausencias. Valores presentes inválidos, claves desconocidas o repetidas en el JSON crudo devuelven `422`. En publicación y edición publicada se exigen todos los campos obligatorios. |

**Actual y compatibilidad.** Core acepta un diccionario JSON genérico para `layout_structure`. El generador docente consulta `frozen_template.layout_structure.regions`, además de ajustes visuales como `theme` fuera de ese mapa. CMS View separa tokens de blog, tipo de artículo y bloque. El MVP comparte el contrato de regiones y usa adaptadores para traducirlo. El inventario de plantillas existentes debe preceder a la aplicación de esta forma en la API. Una forma antigua que no pueda adaptarse de manera verificable se conserva y se marca para revisión. Validar compatibilidad de la plantilla y sus consumidores antes de autorizar una publicación. [DTO actual](../app/schemas/template.py) · [Compilador docente](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/static-sites-generator/blob/4b63d3120262734f90e4e47f1cb54c7f74330b59/src/slices/compile_artifact/adapters/quarto_compiler.py#L241) · [Modelo de plantillas de CMS View](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/cms-view/blob/fd1de539937e337c9218fc37b976ab3c4c3338b1/src/templates/model/templates.model.ts)

| Tipo operativo | Validación | Evidencia académica y externa |
| --- | --- | --- |
| `STRING` | Cadena JSON. Se propone considerar vacía o solo espacios como incompleta para un campo obligatorio al publicar. | El diccionario muestra ejemplos de cadenas. El generador recibe metadatos JSON genéricos. |
| `INTEGER` | Entero JSON. Rechazar booleanos y cadenas numéricas. | `INT` aparece como ejemplo académico. Normalizar ese alias en el adaptador cuando lo requiera un consumidor. |
| `BOOLEAN` | Solo `true` o `false` JSON. | Existente en Core y cliente. Alias académico para `expected_type` por ratificar. |
| `DATE` | Cadena `YYYY-MM-DD` que representa una fecha válida. | Existente en Core y cliente. Alias académico para `expected_type` por ratificar. |

`null` se rechaza para los cuatro tipos. Las validaciones se aplican contra la plantilla activa en edición previa a publicación y contra el snapshot en una edición publicada. Un cambio de contrato de plantilla puede dejar borradores con incompatibilidades. Sus valores se conservan para corrección explícita. [Validador vigente](../app/services/metadata_validation.py)

## 9. Invariantes, predeterminada y reasignación

**Académico.** Debe existir al menos una plantilla y exactamente una marcada como default. La eliminación híbrida contempla un reemplazo explícito y un camino automático que elige la plantilla más reciente y transfiere la bandera. El PDF menciona ese camino cuando falta fallback o se elimina la predeterminada. Una predeterminada global de tipo `LANDING` puede ser incompatible con un `POST`. Además, la FK local `RESTRICT` impide borrar físicamente una plantilla con publicaciones que la referencian. [Servicio local](../app/services/template_service.py) · [Bloqueo y orden del catálogo](../app/infrastructure/database/template_repository.py) · [FK de documentos](../alembic/versions/0001_initial_cms_schema.py#L52)

**Propuesta conservadora**, pendiente de ratificación.

1. Bloquear el retiro de la última plantilla activa con `409`. Serializar retiros y cambios de default en el catálogo. En una instalación vacía, el arranque administrativo debe inicializar una primera plantilla predeterminada antes de habilitar operaciones editoriales.
2. Evaluar los documentos en `BORRADOR` o `EN_REVISION` que referencian la plantilla. El orden de fallback es explícito válido, predeterminada activa compatible distinta de la retirada, y plantilla activa compatible más reciente por `(created_at DESC, template_id DESC)`. El candidato debe haber pasado las reglas de tipo, proyecto y metadatos presentes para todos los documentos afectados. No se rellenan ni descartan metadatos. Una referencia explícita inexistente, inactiva, igual a la retirada o incompatible obtiene `422`. Sin candidato automático para documentos afectados, devolver `409` sin cambios.
3. Si se retira la default, asignar la bandera al reemplazo dentro de la misma transacción. Si no hay documentos afectados, usar el fallback explícito válido o la activa más reciente como sucesora. Si se retira una plantilla que no es default, conservar la bandera actual. Dar prioridad al fallback explícito válido al retirar la default y transferir la bandera solo cuando se retira la default son interpretaciones propuestas frente al texto académico.
4. Reasignar documentos y resolver el retiro en una sola transacción. Si la reasignación cambia el contexto de un documento `EN_REVISION`, cerrar el encargo y devolverlo a `BORRADOR` como en una edición, conservando dictámenes históricos. En otro caso se conserva su estado. Esta transición por reasignación automática amplía el disparador de edición del contrato editorial y necesita ratificación.
5. Preferir retiro lógico del catálogo al existir referencias históricas. La plantilla queda visible como procedencia para el documento y resulta inelegible para nuevas asociaciones. Preservar sus referencias y datos históricos. El borrado físico puede evaluarse solo sin referencias restantes y bajo una política aprobada. La diferencia frente al DELETE académico debe ratificarse antes de habilitar la operación híbrida. Mientras tanto rige el bloqueo actual de plantillas utilizadas.

La unicidad de slug, el máximo de una predeterminada activa y las FK se protegen en persistencia cuando sea viable. La existencia de una predeterminada y los cambios de layout, metadatos y asignaciones se preservan bajo la misma transacción de dominio. Un índice único parcial solo garantiza el máximo de una.

## 10. Contratos HTTP afectados

Rutas relativas a `/api/v1`. **A** indica consola con autorización administrativa. **V** indica previsualización con identidad de servicio limitada. **G** indica generador con acceso a versiones autorizadas. Las filas académicas especificadas tienen un presupuesto de 10 s y solo los POST de alta de esta tabla declaran `Idempotency-Key` con vigencia de 24 h. Aplicar la semántica y los errores comunes del [contrato editorial §8](editorial-workflow-contract.md#8-contratos-http-editoriales). En las extensiones, proponer 10 s y ausencia de TTL para lecturas. No se define aquí infraestructura de idempotencia.

| Método y ruta · consumidor | Académico y actual | Contrato propuesto |
| --- | --- | --- |
| `POST /templates` · A | PDF p. 6. Entrada con nombre, tipo, flags, reglas de metadatos y layout. `201`, `409` por nombre y `422` por contrato vacío. Actual devuelve DTO completo. | Mantener `201` con ID y DTO vigente como extensión compatible. Validar flags, layout, reglas y primera default. Idempotencia 24 h. |
| `GET /templates` · A, V | PDF p. 6. `target_type`, `cursor`, `limit`; `200` con items y cursor. Actual omite paginación y filtra por tipo. | Paginación por cursor optativa durante la transición. Añadir filtro `site_key` que aplica compatibilidad. La consola elige entre plantillas activas. Una plantilla retirada solo se consulta como procedencia histórica bajo permiso. |
| `PUT /templates/{template_id}` · A | PDF p. 7. `200` con ID, nombre, default, metadatos y layout. `409` para cambios de campos inmutables. `422` si se desmarca la única default. Actual rechaza los campos inmutables como datos fuera de esquema. | Actualizar nombre, default, reglas y layout. Adoptar `409` para intento de cambio de `target_type` o `allow_published_edit`, `404` si falta y `422` según PDF. Mantener campos de respuesta consumidos por la consola. |
| `DELETE /templates/{template_id}` · A | PDF p. 7. Fallback opcional, `200` con `deleted_template_id`, `reassigned_drafts_count` y `active_fallback_template_id`. Actual devuelve solo el ID y bloquea plantillas utilizadas. | Proponer `fallback_template_id` como query opcional para preservar el DELETE sin cuerpo de la consola. Aplicar §9 y declarar en respuesta un indicador `retired` si el retiro es lógico. El contador incluye borradores y revisiones reasignadas. ID de fallback nulo si no se usó. `409`, `422` y `404` conforme a las reglas de §9 y a existencia del recurso. |
| `POST /documents` · A | PDF p. 7. Tipo, slug, título, plantilla, bloques y metadatos opcionales. `201`, `409` por slug y `422` por plantilla inexistente o incompatible. Actual usa Markdown y respuesta amplia. | Añadir `site_key` obligatorio al contrato objetivo. Durante la transición, una alta legada `POST` sin proyecto resuelve a `personal-blog`. Una `LANDING` sin destino explícito recibe `422`. Conservar `201` y los campos vigentes. Añadir proyecto, validar ruta, aceptar una forma de contenido e idempotencia 24 h. |
| `GET /documents` · A | Extensión actual para listados y dashboard, con filtros `content_type` y `status`. | Conservar `200` con `items`. Añadir `site_key`, `cursor`, `limit` y `next_cursor` opcionales. El listado sin proyecto conserva alcance administrativo previo, incluidos históricos sin asignar durante la transición. |
| `GET /documents/{document_id}` · A, V, G | PDF pp. 7–8. `200` con identidad, estado, metadatos, lienzo, snapshot, dictamen y fechas, o `404`. Actual devuelve DTO Markdown. | Añadir `site_key` y `canonical_path` de solo lectura. Proyectar snapshot, bloques y dictamen cuando correspondan. La generación usa una versión editorial autorizada. |
| `PUT /documents/{document_id}` · A | PDF p. 8. Título, slug, bloques, plantilla y metadatos opcionales. `200/202` con señal de recompilación. Actual exige plantilla y Markdown y aplica política de plantilla activa. | Usar contrato editorial §8 para sustitución, campos omitidos y recompilación. El proyecto permanece fijo. Aplicar reglas de ruta, compatibilidad y snapshot. Mantener `200` para edición local y `202` cuando se acepte recompilación diferida. |
| `GET /projects` · A | Extensión propuesta, sin equivalente actual o académico. | `200` con claves, etiquetas y tipos permitidos del catálogo del Core. La consola carga esta lista para selección y filtros. Sin endpoints de escritura de proyectos en el MVP. |
| `GET /templates/{template_id}` · A, V | Extensión identificada. La vista de detalle hoy busca en el listado completo. | Agregar cuando el detalle de la consola adopte listados paginados. Devuelve DTO `200` o `404`; el acceso a retiradas queda limitado al contexto histórico autorizado. |

En ambos listados, el cursor opaco se liga a los filtros y al orden estable `(created_at, id)`, y un cursor incompatible devuelve `422`. El listado legado permanece completo hasta que el dashboard y el detalle de plantilla puedan recorrer todas las páginas o consultar por ID. Acordar valores de `limit` y retirada gradual de esa compatibilidad con la consola. Los cambios de forma, códigos y exigencia de `Idempotency-Key` se habilitan en coordinación con los consumidores. El catálogo de proyectos solo expone datos necesarios para la consola, sin configuración interna de generación o analítica.

## 11. Publicaciones históricas y snapshot

**Académico.** Capturar una copia independiente de `layout_structure`, `metadata_contract` y `allow_published_edit` al autorizar una primera publicación, usando la misma plantilla validada dentro de la operación. El snapshot y la referencia histórica se conservan en las ediciones publicadas. La plantilla activa o retirada no cambia los permisos ni las validaciones de dicha publicación.

| Situación | Tratamiento propuesto |
| --- | --- |
| Publicación nueva | Snapshot obligatorio antes de emitir el trabajo de generación. La ruta autorizada y los recursos deben correlacionarse con la misma versión. |
| Publicación existente con snapshot verificable | Conservar snapshot, fecha, ruta y referencia de procedencia. Editar solo según el contrato congelado. |
| Publicación existente sin snapshot confiable | Mantener `NULL` y registrar la condición para auditoría. Lectura y archivado se conservan. La edición devuelve `409`. Mantener la última salida disponible mientras se decide cómo reconstruirla. |
| Artefacto o fuentes históricas fuera del CMS | Inventariar ruta, QMD, front matter, recursos y procedencia. Asociar a un documento solo con evidencia y tras verificar colisiones. Preservar contenido, fecha conocida y URL. La importación histórica no equivale a una nueva publicación. |

La plantilla actual no acredita el estado histórico. Cualquier recuperación posterior necesita evidencia de la versión original. Una reconstrucción inferida queda identificada como tal y requiere una decisión explícita antes de usarla. Los archivados conservan su condición terminal. Véanse los casos 13–18 y 29 del [contrato editorial](editorial-workflow-contract.md#11-casos-de-aceptación).

## 12. Estrategia incremental de implementación

| Orden | Cambio futuro | Dependencia y migración posible |
| --- | --- | --- |
| 1 | Ratificar identidad, rutas, retirada de plantilla y reglas de compatibilidad. Preparar inventario de rutas, QMD y documentos. | Sin migración. Resolver posiciones históricas, títulos ambiguos y propiedad. |
| 2 | Persistir proyecto y exponer catálogo/filtros de lectura. | Migración aditiva `documents.site_key` inicialmente nullable, índice de filtrado, validación de claves y obligatoriedad tras completar un backfill verificable. Los registros ambiguos se conservan sin inferir proyecto. |
| 3 | Activar el lienzo y la compatibilidad Markdown. | Reutilizar `canvas_blocks`; considerar un `CHECK` de índice positivo tras inventariar datos. Desplegar lectura en consola antes de habilitar escrituras estructuradas. |
| 4 | Activar `EN_REVISION` y snapshot en el flujo normal. | El `CHECK` de estado y `frozen_template` ya existen. El envío a revisión depende de extraer texto de una versión revisable. Se puede adelantar el enum operativo sin habilitar transiciones. Activar congelación antes de habilitar edición publicada y retiro de plantillas utilizadas. |
| 5 | Adaptar plantillas, paginación y consola. | Reutilizar bloqueo de catálogo. Si se aprueba retiro lógico, agregar marca de retiro e índice único parcial para máximo una default activa. Conservar FK restrictiva. Coordinar selector de proyectos, detalle, filtros y validación. |
| 6 | Incorporar históricos y retirar compatibilidad transitoria. | Importación incremental con asignación verificable, pruebas de ida y vuelta y comparación del artefacto. Retirar `content` solo tras validar proyecciones, datos y consumidores. |

Se preservan las revisiones [0001](../alembic/versions/0001_initial_cms_schema.py), [0002](../alembic/versions/0002_add_admin_users.py) y [0003](../alembic/versions/0003_simplify_documents.py). Los cambios deben ser aditivos y conservar las FK y los registros históricos durante la transición. La validación previa disponible corresponde a PostgreSQL 18.6. La paridad con 16 queda pendiente.

## 13. Casos de aceptación

Estos casos complementan los 31 casos previos. **A** identifica un requisito académico, **P** una regla propuesta.

| Caso | Escenario | Resultado esperado | Fuente |
| --- | --- | --- | --- |
| M01 | La consola consulta el catálogo | Presenta tres claves distintas, con tipos permitidos y una sola fuente de configuración. | A/P |
| M02 | Crear un POST del blog y una LANDING de cada proyecto | Tres altas `201`, cada una con su `site_key` y destino propios. | A/P |
| M03 | Elegir una plantilla LANDING para dos proyectos LANDING | La misma plantilla puede aplicarse a ambos. | P |
| M04 | Asociar plantilla LANDING a POST o usar un tipo no permitido en el proyecto | `422`, sin alta ni reasignación. | A/P |
| M05 | Filtrar documentos por proyecto y recorrer páginas | Se recuperan solo los documentos del proyecto, sin repetir filas en un conjunto estable. El cursor ajeno al filtro se rechaza. | P |
| M06 | Generar a partir del inventario histórico | Se conservan Inicio, Sobre mí, catálogo, publicaciones, PuraVida, recursos y enlaces internos. | P |
| M07 | Reclamar una ruta existente o reservada con un slug válido | `409`, incluidas las formas equivalentes de `index.html`. | P |
| M08 | Guardar y reordenar encabezado, párrafo, código, imagen y sección | Se conserva el orden previsto. Se rechazan payloads, índices o IDs inválidos sin persistencia parcial. | A/P |
| M09 | Adaptar un Markdown con código, enlaces, recursos y front matter | Se conserva contenido y referencias. Rechazar una escritura heredada que destruiría bloques no representables. | P |
| M10 | Guardar borrador incompleto o con claves desconocidas, duplicadas o de tipo incorrecto | Se permite ausencia de obligatorios en borrador. Se rechazan valores inválidos. Para publicar aplica caso editorial 12. | A/P |
| M11 | Dos operaciones competidoras intentan cambiar la default | Tras confirmar persiste exactamente una plantilla activa default. | A/P |
| M12 | Retirar la última plantilla activa | `409`, sin efectos. | A |
| M13 | Retirar plantilla con borradores y revisión usando fallback compatible | Cambio atómico. La revisión cuyo contexto cambió vuelve a borrador y conserva sus dictámenes previos. | A/P |
| M14 | Fallback explícito inexistente o incompatible, o ningún candidato automático | `422` para el explícito. `409` sin candidato automático. Sin cambios parciales ni pérdida de la default. | A/P |
| M15 | Retirar una plantilla referenciada por una publicación | Retiro lógico si se ratifica. Se conservan FK, publicación y snapshot. Véanse casos editoriales 13–18. | A/P |
| M16 | Consultar o editar una publicación sin snapshot verificable | Lectura y archivado disponibles. Edición `409`; no se fabrica snapshot. Véase caso editorial 29. | P |
| M17 | Usar consola legada durante la transición | Listados y filtros vigentes operan; una alta POST conserva destino blog y una LANDING debe indicar proyecto. | P |
| M18 | Enviar dos versiones de un documento a generación y consultar métricas | Se distingue la versión y la ruta autorizada del documento. El tráfico se atribuye al proyecto correcto aunque comparta host. | P |

## 14. Decisiones pendientes

- Ratificar el catálogo cerrado, las posiciones de landing, la ruta propuesta `/cms/` y la titularidad del contenido histórico. Definir cuándo un proyecto requiere administrar su propio destino desde la consola.
- Ratificar los literales académicos completos, el uso de `LANDING_CV` como tipo externo, los alias de metadatos y la forma de layout que soportarán preview y compilación.
- Ratificar la precedencia de fallback, cuándo transferir la bandera, el retiro lógico frente al DELETE físico y el retorno a borrador al reasignar una revisión. Mantener la política editorial vigente hasta que se resuelva esta ampliación.
- Ratificar el tratamiento de snapshots sin evidencia, el alcance del adaptador Markdown y cuándo retirar la compatibilidad de escrituras y respuestas de la consola actual.
- Acordar con el generador la asignación de ruta canónica, los conflictos entre fuentes Quarto y documentos y la validación pública de alias. Mantener pendiente la paridad PostgreSQL 16.

## 15. Dependencias de servicios vecinos

| Vecino | Acuerdo requerido |
| --- | --- |
| Generador docente y Quarto | Adaptar el contrato de páginas para transportar proyecto, versión y ruta pública mediante un manifiesto. El esquema docente inspeccionado recibe slug, tipo, snapshot, bloques y metadatos sin `site_key` ni ruta canónica. Integrar Quarto real con preservación de CSS, recursos, catálogo e históricos. |
| CMS Admin y preview | Consumir catálogo y contrato de bloques y regiones, renderizar con el mismo mapeo que el generador y mostrar el estado de compatibilidad histórica. CMS View aporta modelos de editor y estilos como referencia. |
| Agente experto | Recibir contenido textual correlacionado con documento y versión según el contrato editorial, con extracción compatible para Markdown heredado. |
| Metrics Navigation | Vincular `document_id`, `site_key` y ruta mediante la identidad canónica de la propiedad. El REST docente por documento devuelve constantes en la revisión inspeccionada. Sustituir ese resultado por agregación de eventos reales antes de conectar el dashboard. [Implementación REST docente](https://github.com/C1-2026-UPCHIAPAS-Aplicaciones-Web/metrics-navigation/blob/b1768d0133151d2eaa30823813e4cbab17f66bae/app/entrypoints/query/rest/document_metrics.py#L24) |
